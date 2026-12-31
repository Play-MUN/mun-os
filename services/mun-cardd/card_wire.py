"""What crosses the card service's two sockets.

The public socket (`Server`) tells every client the state of the cards:
a greeting on connection, then each change. The control socket
(`ControlServer`) takes the launcher's requests, one JSON line each, and
answers each with one line. Both write through an `Outbox`, which keeps
what a peer has not taken yet, within bounds, instead of blocking the
service or dropping the peer at the first full buffer.

This module holds no card state. The manager is handed to the servers
as an object and reached through the methods named in `Greeter` and
`Requests`; where the journal goes is the `log` each server is given.
It imports nothing of the service that uses it.

It needs the card library (`mun_card`) to be importable: the bound on a
request line is the bound on a save's envelope, and a request is parsed
with the envelope's bounded parser. The card service puts the library
on the path before it imports this module.

Contract: no method raises for anything a peer does (a peer that
misbehaves or goes is dropped); a frame is always valid UTF-8 within
`MAX_FRAME_BYTES`; a request line over `CONTROL_LINE_MAX_BYTES` is
refused before it is decoded, however it was cut into reads; what one
client leaves unread is bounded, and so is what all leave together. The
servers are used from the service's one loop: nothing here is safe to
call from another thread."""
import json
import os
import selectors
import socket
import sys
import traceback
from functools import partial
from pathlib import Path
from typing import Callable, Dict, List, Optional, Protocol

from mun_card.saves import SAVE_FILE_MAX_BYTES, parse_envelope

# One JSON line, including a base64 cover: a 1 MiB PNG (the validator's limit)
# becomes ~1.37 MiB of base64 plus metadata. Every consumer of this socket
# (shell CardClient, launchd feed reader) accepts at least this much per line.
MAX_FRAME_BYTES = 2 * 1024 * 1024
# Bytes a client may leave unread before it is considered dead and dropped:
# room for a snapshot and a run of card events with covers while a reader is
# busy for a moment.
OUTBOX_MAX_BYTES = 8 * 1024 * 1024
# Bytes all clients together may leave unread. Past it, the clients with the
# most unread bytes are dropped first (the newest of equals): a reader that
# keeps up has next to nothing queued, so it is never the one chosen while one
# that does not read holds more.
OUTBOX_TOTAL_MAX_BYTES = 16 * 1024 * 1024
# Connections kept at once. The socket's readers are the shell, the launcher
# (its feed, and a short read when it starts) and the console reset: four at
# most, with room for a reconnection that overlaps the connection it
# replaces. A connection past this replaces a client that leaves bytes unread,
# here or in the kernel's buffers (unread_by_peer), or is refused when every
# client has read everything.
MAX_CLIENTS = 8
# The longest line the control socket takes, its newline included, finished
# or not. The largest request is a save, whose line carries the payload with
# a space after each separator, as the envelope does: the envelope's own
# bound admits every save within its limit. This is not the public socket's
# line (MAX_FRAME_BYTES), which carries covers.
CONTROL_LINE_MAX_BYTES = SAVE_FILE_MAX_BYTES


class Greeter(Protocol):
    """What the public socket needs of the card manager."""

    def greeting(self) -> List[dict]: ...


class Requests(Protocol):
    """What the control socket needs of the card manager: one method for
    each request, answered through `reply` now or later, and one to be told
    that whoever asked for a release is gone."""

    def stage(self, request: dict, reply: Callable[[dict], None]) -> None: ...

    def save(self, request: dict, reply: Callable[[dict], None]) -> None: ...

    def save_state(self, request: dict, reply: Callable[[dict], None]) -> None: ...

    def release(self, request: dict, reply: Callable[[dict], None]) -> None: ...

    def select(self, request: dict, reply: Callable[[dict], None]) -> None: ...

    def world(self, request: dict, reply: Callable[[dict], None]) -> None: ...

    def release_abandoned(self, reply: Callable[[dict], None]) -> None: ...


def unread_by_peer(conn: socket.socket) -> Optional[int]:
    """How much of what was sent on `conn` its peer has not read yet and the
    kernel still holds, or None where the kernel does not say.

    Linux, where this service runs, says (SIOCOUTQ): for a Unix socket it is
    the memory of the messages the peer has not wholly read, so not their
    exact bytes, and 0 once the peer has read everything. Elsewhere (macOS
    answers 0 for a Unix socket whatever is unread) it is None.
    """
    if not sys.platform.startswith("linux"):
        return None
    try:
        import fcntl
        import termios
        return int.from_bytes(fcntl.ioctl(conn.fileno(), termios.TIOCOUTQ, bytes(4)), sys.byteorder, signed=True)
    except (ImportError, OSError, ValueError):
        return None


def _without_cover(value):
    """Copy of a message with every `cover_data` removed and `cover_omitted` set."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key == "cover_data":
                out["cover_omitted"] = True
            else:
                out[key] = _without_cover(item)
        return out
    if isinstance(value, list):
        return [_without_cover(item) for item in value]
    return value


class FrameUnsendable(ValueError):
    """A message that does not fit in a line of the socket even without its
    covers. A fault of this service, said in its journal by whoever sends."""


def encode_frame(message: dict, log: Callable[[str], None]) -> bytes:
    """Serialize one line within MAX_FRAME_BYTES.

    Covers are size-checked before they are attached, so a frame over budget
    should not happen; if it does, the card state still travels, without the
    picture, instead of a line no consumer will accept. The line is measured
    again after that: one still over the limit raises FrameUnsendable.

    A frame is always valid UTF-8. Its strings may quote a card (a note
    about a card's file) or a request, and JSON can spell a code point that
    UTF-8 cannot carry (a lone surrogate): each is sent as "?", so that
    nothing a card or a request holds can make a frame fail to encode, and
    no consumer is handed text it cannot decode.

    `log` is told when a cover had to be left out.
    """
    data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8", "replace")
    if len(data) > MAX_FRAME_BYTES:
        log(f"warning: frame of {len(data)} bytes exceeds {MAX_FRAME_BYTES}; cover omitted")
        data = (json.dumps(_without_cover(message), ensure_ascii=False) + "\n").encode("utf-8", "replace")
        if len(data) > MAX_FRAME_BYTES:
            # Nothing the service tells is this long once what it carries is
            # bounded (a card's record by its manifest, a library part by
            # LIBRARY_PART_MAX_BYTES, an error by its detail). A line every
            # reader would refuse is not sent: each would reconnect to be
            # told the same, and the launcher ends a game it cannot follow.
            raise FrameUnsendable(f"a {message.get('type')} message of {len(data)} bytes without its covers "
                                  f"exceeds {MAX_FRAME_BYTES}")
    return data


class Outbox:
    """Per-client write queues for nonblocking sockets.

    A partial write (the peer has not drained its buffer yet) keeps the rest
    queued and asks the selector for a writable event instead of dropping the
    client; a peer that leaves more than `limit` bytes unread is dropped.
    send()/flush() return False when the client must be dropped.
    """

    def __init__(self, limit: int = OUTBOX_MAX_BYTES):
        self.pending: Dict[socket.socket, bytearray] = {}
        self.limit = limit
        self.selector: Optional[selectors.BaseSelector] = None

    def send(self, conn: socket.socket, data: bytes) -> bool:
        self.pending.setdefault(conn, bytearray()).extend(data)
        return self.flush(conn)

    def flush(self, conn: socket.socket) -> bool:
        buf = self.pending.get(conn)
        if buf is None:
            return True
        while buf:
            try:
                sent = conn.send(buf)
            except BlockingIOError:
                break
            except OSError:
                return False
            del buf[:sent]
        if len(buf) > self.limit:
            return False
        self._interest(conn, bool(buf))
        return True

    def interest(self, conn: socket.socket) -> int:
        return selectors.EVENT_READ | (selectors.EVENT_WRITE if self.pending.get(conn) else 0)

    def forget(self, conn: socket.socket) -> None:
        self.pending.pop(conn, None)

    def total(self) -> int:
        """Bytes all clients leave unread."""
        return sum(len(queued) for queued in self.pending.values())

    def most_behind(self) -> Optional[socket.socket]:
        """The client with the most unread bytes, or None when none has any.

        Of clients equally behind, the one that connected last: the
        long-lived readers (the launcher's feed, the shell) connected first,
        and a frame just sent leaves them as far behind as any other until
        they read it.
        """
        conn = max(reversed(list(self.pending)), key=lambda key: len(self.pending[key]), default=None)
        return conn if conn is not None and self.pending[conn] else None

    def _interest(self, conn: socket.socket, want_write: bool) -> None:
        if self.selector is None:
            return
        try:
            key = self.selector.get_key(conn)
        except (KeyError, ValueError):
            return   # not registered yet (snapshot sent from accept); the loop registers with interest()
        mask = selectors.EVENT_READ | (selectors.EVENT_WRITE if want_write else 0)
        if key.events != mask:
            self.selector.modify(conn, mask, key.data)


class Server:
    """Newline-delimited JSON over a UNIX socket; snapshot on connect, events after."""

    def __init__(self, path: Path, group: str, *, log: Callable[[str], None]):
        self.path = path
        self.group = group
        self.log = log
        self.clients: List[socket.socket] = []
        self.listener: Optional[socket.socket] = None
        self.manager: Optional[Greeter] = None
        self.outbox = Outbox()
        self._selector: Optional[selectors.BaseSelector] = None

    @property
    def selector(self) -> Optional[selectors.BaseSelector]:
        return self._selector

    @selector.setter
    def selector(self, value: Optional[selectors.BaseSelector]) -> None:
        self._selector = value
        self.outbox.selector = value

    def drop(self, conn: socket.socket) -> None:
        """Forget a client everywhere: a closed fd number is reused by the next accept."""
        if conn in self.clients:
            self.clients.remove(conn)
        self.outbox.forget(conn)
        if self.selector is not None:
            try:
                self.selector.unregister(conn)
            except (KeyError, ValueError):
                pass
        conn.close()

    def start(self) -> socket.socket:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            self.path.unlink()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.path))
        os.chmod(self.path, 0o660)
        try:
            import grp
            os.chown(self.path, 0, grp.getgrnam(self.group).gr_gid)
        except (KeyError, PermissionError, ImportError):
            self.log(f"warning: could not chown socket to group {self.group}")
        listener.listen(8)
        listener.setblocking(False)
        self.listener = listener
        return listener

    def accept(self) -> Optional[socket.socket]:
        if self.listener is None:
            return None
        conn, _ = self.listener.accept()
        if len(self.clients) >= MAX_CLIENTS:
            behind = self.outbox.most_behind() or self._behind_in_kernel()
            if behind is None:
                self.log(f"refusing a connection: {len(self.clients)} clients already read card events")
                conn.close()
                return None
            self.log("dropping a client that does not read its card events, to admit a new connection")
            self.drop(behind)
        conn.setblocking(False)
        self.clients.append(conn)
        if self.manager:
            for message in self.manager.greeting():
                self._send(conn, message)
        # The snapshot send may already have dropped a dead peer.
        return conn if conn in self.clients else None

    def _behind_in_kernel(self) -> Optional[socket.socket]:
        """The client that has left the most unread in the kernel's buffers
        (the one that connected last, of equals), or None when every client
        has read everything or the kernel does not say.

        A client that never reads but was sent only what the kernel's buffers
        hold (a small snapshot, a console with no disk) has nothing queued in
        the outbox: without this, clients like that would hold every slot and
        keep a reader that reconnects out until a larger event arrived.
        """
        unread = [(unread_by_peer(conn) or 0, conn) for conn in self.clients]
        most, conn = max(reversed(unread), key=lambda item: item[0], default=(0, None))
        return conn if most > 0 else None

    def broadcast(self, message: dict) -> None:
        try:
            frame = encode_frame(message, self.log)
        except FrameUnsendable as exc:
            # Clients keep what they were told last; they are not dropped
            # into a reconnection that would be answered the same.
            self.log(f"not told to any client: {exc}")
            return
        self._make_room(len(frame), everyone=True)
        for conn in list(self.clients):
            self._send_frame(conn, frame)

    def _make_room(self, frame: int, everyone: bool) -> None:
        """Drop the clients furthest behind until a frame of `frame` bytes
        fits, sent to every client or to one.

        Judged before a frame goes out, on what each client has left unread
        of earlier frames: during a broadcast the client sent the frame first
        would otherwise look furthest behind only for having been first.
        """
        while self.outbox.total() + frame * (len(self.clients) if everyone else 1) > OUTBOX_TOTAL_MAX_BYTES:
            behind = self.outbox.most_behind()
            if behind is None:
                return
            self.log(f"dropping the client furthest behind: clients would leave over {OUTBOX_TOTAL_MAX_BYTES} bytes unread")
            self.drop(behind)

    def _send(self, conn: socket.socket, message: dict) -> None:
        try:
            frame = encode_frame(message, self.log)
        except FrameUnsendable as exc:
            self.log(f"not told to a client: {exc}")
            return
        self._make_room(len(frame), everyone=False)
        if conn in self.clients:
            self._send_frame(conn, frame)

    def _send_frame(self, conn: socket.socket, frame: bytes) -> None:
        if not self.outbox.send(conn, frame):
            self.log("dropping a client that does not read its card events")
            self.drop(conn)
            return
        queued = len(self.outbox.pending.get(conn, b""))
        if queued:
            # Evidence that backpressure was handled, not dropped; one line per large frame at most.
            self.log(f"client fd {conn.fileno()}: {queued} of {len(frame)} bytes queued until the socket is writable")

    def interest(self, conn: socket.socket) -> int:
        """Selector mask for a just-accepted client (the snapshot may be partly queued)."""
        return self.outbox.interest(conn)

    def on_event(self, conn: socket.socket, mask: int) -> None:
        if mask & selectors.EVENT_WRITE and not self.outbox.flush(conn):
            self.drop(conn)
            return
        if mask & selectors.EVENT_READ:
            self.drop_dead(conn)

    def drop_dead(self, conn: socket.socket) -> None:
        try:
            if conn.recv(4096) == b"":
                raise OSError("closed")
        except BlockingIOError:
            return
        except OSError:
            self.drop(conn)


class ControlServer:
    """Root-only request socket (mode 0600). One JSON request per line, one reply."""

    REPLIES = {"stage": "staged", "save": "saved", "save_state": "save_state", "release": "released", "select": "selected",
               "world": "world"}

    def __init__(self, path: Path, manager: Requests, *, log: Callable[[str], None]):
        self.path = path
        self.manager = manager
        self.log = log
        self.listener: Optional[socket.socket] = None
        self.buffers: Dict[socket.socket, bytes] = {}
        # The releases each connection asked for, to tell the manager when
        # the connection goes that nobody is left to answer.
        self.releases: Dict[socket.socket, List[Callable[[dict], None]]] = {}
        self.outbox = Outbox()
        self._selector: Optional[selectors.BaseSelector] = None

    @property
    def selector(self) -> Optional[selectors.BaseSelector]:
        return self._selector

    @selector.setter
    def selector(self, value: Optional[selectors.BaseSelector]) -> None:
        self._selector = value
        self.outbox.selector = value

    def drop(self, conn: socket.socket) -> None:
        self.buffers.pop(conn, None)
        for reply in self.releases.pop(conn, []):
            self.manager.release_abandoned(reply)
        self.outbox.forget(conn)
        if self.selector is not None:
            try:
                self.selector.unregister(conn)
            except (KeyError, ValueError):
                pass
        conn.close()

    def start(self) -> socket.socket:
        if self.path.exists():
            self.path.unlink()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.path))
        os.chmod(self.path, 0o600)
        listener.listen(4)
        listener.setblocking(False)
        self.listener = listener
        return listener

    def accept(self) -> socket.socket:
        if self.listener is None:
            raise RuntimeError("the control socket is not listening")
        conn, _ = self.listener.accept()
        conn.setblocking(False)
        self.buffers[conn] = b""
        return conn

    def on_event(self, conn: socket.socket, mask: int) -> bool:
        if mask & selectors.EVENT_WRITE and not self.outbox.flush(conn):
            self.drop(conn)
            return False
        if mask & selectors.EVENT_READ:
            return self.handle(conn)
        return True

    def handle(self, conn: socket.socket) -> bool:
        """Read available bytes; dispatch complete lines. Returns False when the peer closed."""
        try:
            data = conn.recv(65536)
        except BlockingIOError:
            return True
        except OSError:
            data = b""
        if not data:
            self.drop(conn)
            return False
        self.buffers[conn] += data
        # A reply that cannot be sent drops the connection, its buffer with it.
        while conn in self.buffers:
            line = self._next_line(conn)
            if line is None:
                break
            try:
                # Bounded in depth and in values before it is parsed, as a
                # save read from a card is: the parser and whatever walks
                # the request afterwards recurse once per level.
                request = parse_envelope(line)
            except ValueError:
                self._reply(conn, {"type": "error", "error": {"code": "bad_request", "message": "JSON inválido"}})
                continue
            if not isinstance(request, dict):
                self._reply(conn, {"type": "error", "error": {"code": "bad_request", "message": "La petición no es un objeto JSON"}})
                continue
            kind = request.get("type")
            reply = partial(self._reply, conn)
            try:
                if kind == "stage":
                    self.manager.stage(request, reply)
                elif kind == "save":
                    self.manager.save(request, reply)
                elif kind == "save_state":
                    self.manager.save_state(request, reply)
                elif kind == "release":
                    self.releases.setdefault(conn, []).append(reply)
                    self.manager.release(request, reply)
                elif kind == "select":
                    self.manager.select(request, reply)
                elif kind == "world":
                    self.manager.world(request, reply)
                else:
                    self._reply(conn, {"type": "error", "error": {"code": "bad_request", "message": "Petición desconocida"}})
            except Exception as exc:  # noqa: BLE001 - this request's failure, said to who asked; not the service's
                self.log(f"internal error handling a {kind} request; it fails and the service goes on\n"
                    f"{traceback.format_exc().rstrip()}")
                self._reply(conn, {"type": self.REPLIES.get(str(kind), "error"), "session": request.get("session"), "ok": False,
                                   "error": {"code": "internal_error", "message": "Fallo interno del servicio de tarjetas",
                                             "detail": type(exc).__name__}})
        return conn in self.buffers

    def _next_line(self, conn: socket.socket) -> Optional[bytes]:
        """The next whole request of `conn`, without its newline, or None
        when there is none yet. A line over CONTROL_LINE_MAX_BYTES with its
        newline, whether it has ended or not, is refused and the connection
        dropped: the same line is refused however it was cut into reads.
        The requests before it on the connection were already handled."""
        buffer = self.buffers[conn]
        newline = buffer.find(b"\n")
        # With its newline still to come, a line already at the limit cannot
        # end within it.
        too_long = len(buffer) >= CONTROL_LINE_MAX_BYTES if newline < 0 else newline + 1 > CONTROL_LINE_MAX_BYTES
        if too_long:
            self._reply(conn, {"type": "error", "error": {"code": "bad_request", "message": "Petición demasiado grande"}})
            self.drop(conn)
            return None
        if newline < 0:
            return None
        self.buffers[conn] = buffer[newline + 1:]
        return buffer[:newline]

    def _reply(self, conn: socket.socket, message: dict) -> None:
        if conn not in self.buffers:
            return   # peer already gone (e.g. a stage reply after the launcher disconnected)
        try:
            frame = encode_frame(message, self.log)
        except FrameUnsendable as exc:
            # No answer of this service is that long; whoever asked is still
            # answered, and does not wait out its timeout.
            self.log(f"an answer could not be sent as it was: {exc}")
            frame = encode_frame({"type": message.get("type"), "session": message.get("session"), "ok": False,
                                  "error": {"code": "internal_error", "message": "Fallo interno del servicio de tarjetas"}}, self.log)
        if not self.outbox.send(conn, frame):
            self.drop(conn)
