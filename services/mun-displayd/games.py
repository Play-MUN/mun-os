"""A game's access to the front display: the `mun-display/1` wire and a session's endpoint.

A game reaches the panel only through the endpoint of its own session. The
launcher asks for one when a game that declares `mun-display/1` starts
(`session_open` on the control socket, with the session and the game user's
uid) and gives it back when the session ends, whatever its reason
(`session_close`). An endpoint is an AF_UNIX SOCK_SEQPACKET socket made for
that session alone, in the service's runtime directory, which the launcher
bind-mounts into the game's unit; only a peer with the game user's uid is
taken, one at a time. Its path gives no authority by itself: closing the
session removes it, and what it received goes with it. There is one session
at a time; opening another closes the one before.

Wire, version 1: one datagram a message, a 16-byte header and a payload.

    magic    4 bytes  b"MUND"
    version  u8       1
    kind     u8       1 hello, 2 frame, 3 clear
    flags    u16      0
    expiry   u32      a frame's: milliseconds it may stay up without a newer one (0: until replaced)
    spare    u32      0

little-endian. A frame's payload is the panel's picture, as panel.py keeps
it: 256 x 64 pixels of levels 0..15, two a byte (the left one in the high
nibble), rows top to bottom, 8,192 bytes; hello and clear have none. hello
is answered with a hello whose payload is width u16, height u16, depth u8
(4), rate u8 (frames a second the service shows) and a spare u16; nothing
else is answered. A frame is never acknowledged, nor whether it was seen:
the player's Off, sleep and panel care decide that (player.py). The newest
frame wins; nothing queues. A datagram that is malformed, of another
version, oversized or of the wrong length is dropped and counted; a session
sends no more than READS_PER_TURN of them a turn of the service's loop, and
what it sends faster waits in its socket and then fails for the game."""
import errno
import os
import selectors
import socket
import struct
from typing import Any, Dict, Optional, Tuple

import journal
from panel import FPS, FRAME, H, W
from player import Player, check_scope

MAGIC = b"MUND"
VERSION = 1
HELLO, FRAME_KIND, CLEAR = 1, 2, 3
HEADER = struct.Struct("<4sBBHII")
DATAGRAM_MAX = HEADER.size + FRAME
READS_PER_TURN = 8
EXPIRY_MAX_MS = 600_000   # a frame can ask to stay at most ten minutes without a newer one


def parse(datagram: bytes) -> Tuple[int, int, bytes]:
    """(kind, expiry in ms, payload) of one datagram; ValueError says why it is refused."""
    if len(datagram) < HEADER.size:
        raise ValueError("short")
    magic, version, kind, flags, expiry, spare = HEADER.unpack_from(datagram)
    payload = datagram[HEADER.size:]
    if magic != MAGIC:
        raise ValueError("magic")
    if version != VERSION:
        raise ValueError("version")
    if flags or spare:
        raise ValueError("reserved")
    if kind == FRAME_KIND:
        if len(payload) != FRAME:
            raise ValueError("frame length")
        if expiry > EXPIRY_MAX_MS:
            raise ValueError("expiry")
    elif kind in (HELLO, CLEAR):
        if payload or expiry:
            raise ValueError("payload")
    else:
        raise ValueError("kind")
    return kind, expiry, payload


def message(kind: int, payload: bytes = b"", expiry: int = 0) -> bytes:
    return HEADER.pack(MAGIC, VERSION, kind, 0, expiry, 0) + payload


HELLO_REPLY = message(HELLO, struct.pack("<HHBBH", W, H, 4, FPS, 0))


class Endpoint:
    """One session's listening socket and its one connection, and what they refused."""

    def __init__(self, sid: str, uid: int, path: str):
        self.sid, self.uid, self.path = sid, uid, path
        self.conn: Optional[socket.socket] = None
        self.refused = 0
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            self.listener.bind(path)
            # Anyone may connect as far as the file goes; the peer's uid is what
            # is checked (Games._accept). The game reaches it through a bind
            # mount, and the runtime directory keeps the path itself.
            os.chmod(path, 0o666)
            self.listener.listen(1)
            self.listener.setblocking(False)
        except OSError:
            self.listener.close()
            raise

    def close(self) -> None:
        for sock in (self.conn, self.listener):
            if sock is not None:
                sock.close()
        self.conn = None
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass


class Games:
    """The sessions' endpoints, inside the service's loop: control requests in, frames to the player."""

    def __init__(self, player: Player, directory: str, selector: selectors.BaseSelector):
        self.player, self.directory, self.selector = player, directory, selector
        # No session outlives the service: the sockets an earlier run left are no one's.
        try:
            for name in os.listdir(directory):
                if name.endswith(".sock"):
                    os.unlink(os.path.join(directory, name))
        except FileNotFoundError:
            pass
        self.endpoint: Optional[Endpoint] = None

    # -- Control requests (from the launcher, on the control socket)
    def request(self, request: Dict[str, Any], now: float) -> Dict[str, Any]:
        op = request["op"]
        sid = check_scope(request.get("session"))
        if op == "session_open":
            uid = request.get("uid")
            if isinstance(uid, bool) or not isinstance(uid, int) or uid < 0:
                raise ValueError("uid must be a number")
            return self.open(sid, uid, now)
        return {"closed": self.close(sid, now)}

    def open(self, sid: str, uid: int, now: float) -> Dict[str, Any]:
        if self.endpoint is not None:
            self.close(self.endpoint.sid, now)
        os.makedirs(self.directory, mode=0o755, exist_ok=True)
        endpoint = Endpoint(sid, uid, os.path.join(self.directory, sid + ".sock"))
        self.selector.register(endpoint.listener, selectors.EVENT_READ, "game-listen")
        self.endpoint = endpoint
        self.player.session_open(sid, now)
        journal.log("session %s: endpoint %s for uid %d" % (sid, endpoint.path, uid))
        return {"socket": endpoint.path}

    def close(self, sid: str, now: float) -> bool:
        endpoint = self.endpoint
        if endpoint is None or endpoint.sid != sid:
            return False
        for sock in (endpoint.conn, endpoint.listener):
            if sock is not None:
                self._forget(sock)
        endpoint.close()
        self.endpoint = None
        self.player.session_close(sid, now)
        journal.log("session %s: endpoint closed (%d datagrams refused)" % (sid, endpoint.refused))
        return True

    def close_all(self, now: float) -> None:
        if self.endpoint is not None:
            self.close(self.endpoint.sid, now)

    # -- The endpoint's sockets
    def event(self, key: selectors.SelectorKey, now: float) -> None:
        endpoint = self.endpoint
        if endpoint is None:
            self._forget(key.fileobj)  # type: ignore[arg-type]
            return
        if key.data == "game-listen":
            self._accept(endpoint)
        elif key.fileobj is endpoint.conn:
            self._receive(endpoint, now)

    def _accept(self, endpoint: Endpoint) -> None:
        try:
            conn, _ = endpoint.listener.accept()
        except (BlockingIOError, InterruptedError):
            return
        except OSError as error:
            # A connection gone before it was taken (ECONNABORTED), or no descriptor left: that game is not
            # connected, and the service and the session go on.
            journal.log("session %s: a connection not taken: %s" % (endpoint.sid, error))
            return
        try:
            uid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                                       struct.calcsize("3i")))[1]
            if uid != endpoint.uid or endpoint.conn is not None:
                journal.log("session %s: refusing a connection (uid %d%s)" % (
                    endpoint.sid, uid, ", one already open" if endpoint.conn is not None else ""))
                conn.close()
                return
            conn.setblocking(False)
            self.selector.register(conn, selectors.EVENT_READ, "game-conn")
        except OSError as error:
            journal.log("session %s: a connection dropped on the way in: %s" % (endpoint.sid, error))
            conn.close()
            return
        endpoint.conn = conn

    def _receive(self, endpoint: Endpoint, now: float) -> None:
        conn = endpoint.conn
        for _ in range(READS_PER_TURN):
            try:
                datagram = conn.recv(DATAGRAM_MAX + 1)
            except (BlockingIOError, InterruptedError):
                return
            except OSError as error:
                if error.errno not in (errno.ECONNRESET, errno.EPIPE):
                    journal.log("session %s: %s" % (endpoint.sid, error))
                datagram = b""
            if not datagram:   # the game let go: the session stays, a frame already up goes on under care
                self._forget(conn)
                conn.close()
                endpoint.conn = None
                return
            self._handle(endpoint, datagram, now)

    def _handle(self, endpoint: Endpoint, datagram: bytes, now: float) -> None:
        try:
            if len(datagram) > DATAGRAM_MAX:
                raise ValueError("oversized")
            kind, expiry, payload = parse(datagram)
        except ValueError as why:
            endpoint.refused += 1
            if endpoint.refused in (1, 10, 100) or endpoint.refused % 1000 == 0:
                journal.log("session %s: refused a datagram (%s), %d so far" % (endpoint.sid, why, endpoint.refused))
            return
        if kind == HELLO:
            try:
                endpoint.conn.send(HELLO_REPLY)   # type: ignore[union-attr]
            except OSError:
                pass   # a game that cannot take the answer learns nothing from it
        elif kind == FRAME_KIND:
            self.player.game_frame(endpoint.sid, payload, expiry / 1000.0, now)
        else:
            self.player.game_clear(endpoint.sid, now)

    def _forget(self, sock: socket.socket) -> None:
        try:
            self.selector.unregister(sock)
        except (KeyError, ValueError):
            pass
