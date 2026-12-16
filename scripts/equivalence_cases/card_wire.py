"""The card service's two sockets: its servers given scripted connections,
and everything they did with them.

The two servers are reached as the service's own `main` reaches them: by
the names the service module holds, built with the arguments `main` gives
them. Their connections, listener, selector and manager are stand-ins
with a script in place of a kernel and of cards, the same for both trees.

`observe_card_wire(service)` is given the tree's card service module and
returns what the comparison reads (scripts/equivalence.py)."""
import argparse
import ast
import contextlib
import errno
import hashlib
import inspect
import io
import json
import selectors
import shutil
import socket
import stat
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Optional


class Peer:
    """A connection as the servers use one. `room` is how many bytes send()
    takes before it would block (None: any number); `reads` is what recv()
    gives in turn: bytes, "block" or "error"."""

    def __init__(self, name: str, fd: int, note: Callable, room: Optional[int] = None):
        self.name, self.fd, self.note, self.room = name, fd, note, room
        self.reads: list = []
        self.got = bytearray()
        self.broken = False
        self.unread = 0               # what the kernel would say the peer has not read

    def setblocking(self, flag: bool) -> None:
        pass

    def fileno(self) -> int:
        return self.fd

    def send(self, data) -> int:
        if self.broken:
            raise OSError(errno.EPIPE, "the peer is gone")
        if self.room == 0:
            raise BlockingIOError
        taken = len(data) if self.room is None else min(self.room, len(data))
        if self.room is not None:
            self.room -= taken
        self.got.extend(bytes(data[:taken]))
        return taken

    def recv(self, size: int) -> bytes:
        if not self.reads:
            raise BlockingIOError
        chunk = self.reads.pop(0)
        if chunk == "block":
            raise BlockingIOError
        if chunk == "error":
            raise OSError(errno.ECONNRESET, "reset by the peer")
        if len(chunk) > size:
            self.reads.insert(0, chunk[size:])
            chunk = chunk[:size]
        return chunk

    def close(self) -> None:
        self.note(["closed", self.name])

    def take(self) -> list:
        """What the peer was sent since it was last asked."""
        got, self.got = bytes(self.got), bytearray()
        return _sent(got)


def _sent(data: bytes) -> list:
    """Bytes sent on a connection, line by line: short lines as text, long
    ones as their length and digest, an unfinished one marked."""
    lines = data.split(b"\n")
    rest = lines.pop()
    out: list = []
    for line in lines:
        out.append(line.decode("utf-8") if len(line) <= 400
                   else {"bytes": len(line) + 1, "sha256": hashlib.sha256(line).hexdigest(),
                         "starts": line[:60].decode("utf-8", "replace"), "utf-8": _is_utf8(line)})
    if rest:
        out.append({"unfinished": len(rest), "sha256": hashlib.sha256(rest).hexdigest()})
    return out


def _is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


class Listener:
    def __init__(self):
        self.waiting: List[Peer] = []

    def accept(self):
        return self.waiting.pop(0), None


class Watch:
    """The selector, as far as the servers use it."""

    def __init__(self, note: Callable):
        self.keys: dict = {}
        self.note = note

    def register(self, conn, events, data=None):
        self.keys[conn] = argparse.Namespace(events=events, data=data, fileobj=conn)

    def get_key(self, conn):
        return self.keys[conn]

    def modify(self, conn, events, data=None):
        self.get_key(conn)
        self.note(["watch", conn.name, events])
        self.register(conn, events, data)

    def unregister(self, conn):
        del self.keys[conn]


class Asked:
    """The manager behind the control socket: it records what it is asked
    and answers as the request's `do` says. `greeting` is what the public
    socket tells a client that connects."""

    ANSWERS = {"stage": "staged", "save": "saved", "release": "released", "select": "selected"}

    def __init__(self, note: Callable, greeting: Optional[list] = None):
        self.note, self.hello, self.later = note, greeting or [], []

    def greeting(self) -> list:
        return list(self.hello)

    def _asked(self, kind: str, request: dict, reply: Callable) -> None:
        self.note([kind, request if len(json.dumps(request)) < 300 else {"n": request.get("n"), "long": True}])
        do = request.get("do")
        if do == "raise":
            raise RuntimeError("the manager failed")
        if do == "later":
            self.later.append(reply)
        elif do == "large":
            reply({"type": request.get("as", "saved"), "session": request.get("session"), "ok": True, "detail": "d" * request["size"]})
        elif do != "never":
            reply({"type": self.ANSWERS[kind], "session": request.get("session"), "ok": True, "n": request.get("n")})

    def stage(self, request, reply):
        self._asked("stage", request, reply)

    def save(self, request, reply):
        self._asked("save", request, reply)

    def release(self, request, reply):
        self._asked("release", request, reply)

    def select(self, request, reply):
        self._asked("select", request, reply)

    def release_abandoned(self, reply) -> None:
        self.note(["release abandoned", self.later.index(reply) if reply in self.later else "one the manager did not keep"])


def as_main_makes(service, name: str, *arguments):
    """`name(*arguments, ...)` of the service with the keyword arguments its
    own `main` passes, read from `main` and evaluated among the service's
    names: what is observed is the server the service runs, however the
    way to make one changes."""
    if name not in _MAIN_GIVES:
        calls = [node for node in ast.walk(ast.parse(inspect.getsource(service.main)))
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name]
        if len(calls) != 1:
            raise SystemExit(f"main makes {len(calls)} {name}, not one")
        _MAIN_GIVES[name] = {keyword.arg: eval(compile(ast.Expression(keyword.value), "<main>", "eval"), vars(service))  # noqa: S307
                             for keyword in calls[0].keywords}
    return getattr(service, name)(*arguments, **_MAIN_GIVES[name])


_MAIN_GIVES: Dict[str, dict] = {}     # read once: an observation runs one service of one tree


def _scene(work: Callable) -> dict:
    """Run one scripted exchange: what happened in order, and the journal.
    A traceback in the journal keeps its text and loses its paths and line
    numbers, which a move changes and no reader of the socket sees."""
    lines = io.StringIO()
    seen: list = []
    with contextlib.redirect_stdout(lines):
        try:
            work(seen.append)
        except Exception as exc:  # noqa: BLE001 - an exception that escapes is an observation too
            seen.append(["raised", type(exc).__name__, str(exc)])
    log = []
    for line in lines.getvalue().splitlines():
        if line.startswith('  File "'):
            log.append("  File …" + line[line.rindex(", in "):])
        elif not line.startswith("    "):
            log.append(line)
    return {"seen": seen, "log": log}


def _padded(message: dict, size: int, key: str = "pad") -> dict:
    """`message` with `key` filled so that its line is `size` bytes long."""
    empty = len((json.dumps({**message, key: ""}, ensure_ascii=False) + "\n").encode("utf-8", "replace"))
    return {**message, key: "a" * (size - empty)}


def _public(service, note: Callable, greeting: Optional[list] = None, manager: bool = True):
    server = as_main_makes(service, "Server", Path("/nonexistent/cardd.sock"), "no-such-group")
    server.listener = Listener()
    server.selector = Watch(note)
    server.manager = Asked(note, greeting) if manager else None
    # What the kernel says a peer has left unread is the stand-in's to say.
    type(server)._behind_in_kernel.__globals__["unread_by_peer"] = lambda conn: conn.unread

    def connect(name: str, fd: int, room: Optional[int] = None, broken: bool = False) -> Peer:
        peer = Peer(name, fd, note, room)
        peer.broken = broken
        server.listener.waiting.append(peer)
        conn = server.accept()
        if conn is not None:                       # as the service's loop does
            server.selector.register(conn, server.interest(conn), "client")
        note(["accepted", name, conn is peer, server.interest(peer) if conn is peer else None])
        return peer

    def state() -> list:
        return ["state", [conn.name for conn in server.clients],
                {conn.name: len(queued) for conn, queued in server.outbox.pending.items()},
                {conn.name: key.events for conn, key in server.selector.keys.items()}]
    return server, connect, state


def _public_scenes(service, limits: dict) -> dict:
    frame, read, write = limits["MAX_FRAME_BYTES"], selectors.EVENT_READ, selectors.EVENT_WRITE
    scenes: Dict[str, Callable] = {}
    hello = [{"type": "snapshot", "protocol": 1, "cards": []},
             {"type": "library", "name": "ñandú €5 😀", "parts": [1, 2.5, None, True]},
             {"type": "note", "text": "half a character \ud83d here", "\udc00key": ["\ud800"]}]

    def greeting(note):
        server, connect, state = _public(service, note, hello)
        first = connect("first", 11)
        note(["first", first.take()])
        server.broadcast({"type": "removed", "slot": "c1"})
        second = connect("second", 12)
        server.broadcast({"type": "inserted", "slot": "c2", "cover_data": "kept, the frame is small"})
        note(["first", first.take(), "second", second.take()])
        note(state())
    scenes["a client is told the state, then what changes"] = greeting

    def nobody_to_ask(note):
        server, connect, state = _public(service, note, manager=False)
        peer = connect("early", 11)
        server.broadcast({"type": "removed", "slot": "c1"})
        note(["early", peer.take()])
    scenes["a client before there is a manager"] = nobody_to_ask

    def slow(note):
        server, connect, state = _public(service, note, hello[:1])
        peer = connect("slow", 11, room=10)
        note(["slow", peer.take()])
        note(state())
        peer.room = 7
        server.on_event(peer, write)
        note(["slow", peer.take()])
        note(state())
        server.broadcast({"type": "removed", "slot": "c1"})     # queued behind what is left
        note(state())
        peer.room = None
        server.on_event(peer, write | read)
        note(["slow", peer.take()])
        note(state())
        for reads in (["block"], [b"anything"], [b""]):
            peer.reads = list(reads)
            server.on_event(peer, read)
            note(state())
        server.drop(peer)                                       # twice is once
        other = connect("reset", 12)
        other.reads = ["error"]
        server.on_event(other, read)
        gone = connect("gone while written to", 13, room=4)
        gone.broken = True
        server.on_event(gone, write)
        note(state())
    scenes["a client that reads slowly, stops, or goes"] = slow

    def gone_at_once(note):
        server, connect, state = _public(service, note, hello)
        connect("gone", 11, broken=True)
        note(state())
    scenes["a client gone before its first frame"] = gone_at_once

    def sizes(note):
        server, connect, state = _public(service, note)
        peer = connect("reader", 11)
        cover = {"type": "card", "slot": "c1", "cover_data": "c" * 4096, "cards": [{"cover_data": "d" * 4096, "id": 1}]}
        for name, message in (
                ("one byte under", _padded({"type": "card"}, frame - 1)),
                ("at the limit", _padded({"type": "card"}, frame)),
                ("one byte over, no cover to lose", _padded({"type": "card"}, frame + 1)),
                ("over with its covers, under without", _padded(cover, frame + 1)),
                ("at the limit with its covers", _padded(cover, frame)),
                ("over even without its covers", _padded(cover, frame + 8192 + 64)),
                ("over, and its type cannot be written", _padded({"type": "\ud800"}, frame + 1)),
                ("characters of several bytes at the limit", _padded({"type": "card", "name": "é€😀" * 1000}, frame)),
                ("a lone surrogate over the limit with a cover", _padded({"type": "card", "t": "\udfff", "cover_data": "c" * 64}, frame + 1))):
            server.broadcast(message)
            note([name, peer.take()])
        note(state())
    scenes["frames at the limit of a line"] = sizes

    def one_behind(note):
        server, connect, state = _public(service, note)
        reader, stalled = connect("reader", 11), connect("stalled", 12, room=0)
        for n in range(1 + limits["OUTBOX_MAX_BYTES"] // (frame // 2) + 1):
            if stalled not in server.clients:
                break
            server.broadcast(_padded({"type": "card", "n": n}, frame // 2))
            note(["sent", n, len(reader.take())])
        note(state())
    scenes["one client leaves too much unread"] = one_behind

    def all_behind(note):
        server, connect, state = _public(service, note)
        reader = connect("reader", 11)
        stalled = [connect(f"stalled {n}", 12 + n, room=0) for n in range(3)]
        stalled[1].room = 100                       # a little less behind than the others
        for n in range(8):
            server.broadcast(_padded({"type": "card", "n": n}, frame - 4096))
            note(["sent", n, len(reader.take())])
            note(state())
    scenes["all clients together leave too much unread"] = all_behind

    def full(note):
        server, connect, state = _public(service, note, hello[:1])
        peers = [connect(f"client {n}", 20 + n) for n in range(limits["MAX_CLIENTS"])]
        refused = connect("one more", 40)
        note(["one more", refused.take()])
        peers[3].room = 0
        peers[5].room = 0
        server.broadcast({"type": "removed", "slot": "c1"})
        connect("admitted for the newest of those behind", 41)
        note(state())
        connect("admitted for the other", 42)
        note(state())
        peers[1].unread = peers[6].unread = 700     # nothing queued here; the kernel holds it
        peers[2].unread = 300
        connect("admitted for the newest the kernel says is behind", 43)
        note(state())
        for peer in server.clients:
            peer.unread = 0
        connect("refused again", 44)
        note(state())
    scenes["more connections than are kept"] = full
    return scenes


def _control(service, note: Callable):
    manager = Asked(note)
    control = as_main_makes(service, "ControlServer", Path("/nonexistent/cardd-control.sock"), manager)
    control.listener = Listener()
    control.selector = Watch(note)

    def connect(name: str, fd: int, room: Optional[int] = None) -> Peer:
        peer = Peer(name, fd, note, room)
        control.listener.waiting.append(peer)
        control.selector.register(control.accept(), selectors.EVENT_READ, "control")
        return peer

    def deliver(peer: Peer, *chunks) -> None:
        """Each chunk is one read; then what the peer was sent, in one note."""
        alive: list = []
        for chunk in chunks:
            peer.reads.append(chunk)
            while peer.reads and (not alive or alive[-1]):
                alive.append(control.on_event(peer, selectors.EVENT_READ))
        note(["read", peer.name, alive, "open" if peer in control.buffers else "dropped", peer.take()])
    return control, manager, connect, deliver


def _line(request: dict, size: int = 0) -> bytes:
    """One request line, with spaces before its newline up to `size` bytes."""
    head = json.dumps(request, ensure_ascii=False).encode("utf-8", "surrogatepass")
    return head + b" " * (size - len(head) - 1) + b"\n"


REQUESTS = [
    _line({"type": "stage", "session": "s1", "n": 1}),
    _line({"type": "save", "session": "s1", "n": 2, "payload": {"name": "ñandú €5 😀"}}),
    _line({"type": "release", "session": "s1", "n": 3, "do": "later"}),
    _line({"type": "select", "session": "s1", "n": 4}),
    _line({"type": "eject", "n": 5}),
    b"{not json\n",
    b"[1, 2, 3]\n",
    b"\n",
    b"\xff\xfe not utf-8\n",
    _line({"type": "save", "n": 6, "payload": {"lone": "\ud800"}}),
    b'{"type":"save","n":7,"payload":' + b"[" * 70 + b"]" * 70 + b"}\n",
    _line({"type": "stage", "session": "s2", "n": 8, "do": "raise"}),
    _line({"type": "release", "session": "s2", "n": 9, "do": "raise"}),
    _line({"session": "s3", "n": 10}),
    _line({"type": 7, "n": 11}),
    _line({"type": "release", "session": "s4", "n": 12, "do": "later"}),
    _line({"type": "save", "session": "s4", "n": 13}),
]


def _control_scenes(service, limits: dict) -> dict:
    limit, frame = limits["CONTROL_LINE_MAX_BYTES"], limits["MAX_FRAME_BYTES"]
    read, write = selectors.EVENT_READ, selectors.EVENT_WRITE
    stream = b"".join(REQUESTS)
    scenes: Dict[str, Callable] = {}

    def requests(note):
        control, manager, connect, deliver = _control(service, note)
        peer = connect("launcher", 31)
        deliver(peer, stream)
        manager.later[0]({"type": "released", "session": "s1", "ok": True})
        note(["answered later", peer.take()])
        deliver(peer, b"")                                      # the launcher goes: one release was never answered
        manager.later[1]({"type": "released", "session": "s4", "ok": True})
        note(["answered to nobody", peer.take(), len(control.buffers), len(control.releases)])
    scenes["every kind of request, and the launcher going"] = requests

    def cut(note):
        # The same bytes, cut into reads in every way of two pieces, and
        # one byte at a time: what is asked and answered, each time.
        def outcome(chunks: list) -> str:
            seen: list = []
            journal = io.StringIO()
            with contextlib.redirect_stdout(journal):          # its journal is part of the outcome, not of this scene's
                control, manager, connect, deliver = _control(service, seen.append)
                deliver(connect("launcher", 31), *chunks)
            said = [line for line in journal.getvalue().splitlines() if not line.startswith(" ")]
            asked = [entry for entry in seen if entry[0] != "read"]
            return hashlib.sha256(json.dumps([asked, seen[-1][3:], said]).encode()).hexdigest()
        whole = outcome([stream])
        note(["whole", len(stream), whole])
        note(["two pieces, differing from whole at", [at for at in range(1, len(stream)) if outcome([stream[:at], stream[at:]]) != whole]])
        note(["byte by byte the same as whole", outcome([stream[at:at + 1] for at in range(len(stream))]) == whole])
        note(["in sevens the same as whole", outcome([stream[at:at + 7] for at in range(0, len(stream), 7)]) == whole])
    scenes["requests however their bytes are cut"] = cut

    def long_lines(note):
        ask = {"type": "select", "session": "s1"}
        cases = {
            "one byte under the limit": [_line({**ask, "n": 1}, limit - 1)],
            "at the limit": [_line({**ask, "n": 2}, limit)],
            "one byte over": [_line({**ask, "n": 3}, limit + 1)],
            "at the limit and not ended": [_line({**ask, "n": 4}, limit + 1)[:limit]],
            "one byte under and not ended, then its end": [_line({**ask, "n": 5}, limit)[:limit - 1], b"\n"],
            "over, after two requests and before one": [_line({**ask, "n": 6}) + _line({**ask, "n": 7}) + _line({**ask, "n": 8}, limit + 1)
                                                        + _line({**ask, "n": 9})],
        }
        over = _line({**ask, "n": 10}) + _line({**ask, "n": 11}, limit + 1) + _line({**ask, "n": 12})
        for size in (1 << 20, 65536, 4096, 61, limit - 1, limit, limit + 1):
            cases[f"over after a request, in reads of {size}"] = [over[at:at + size] for at in range(0, len(over), size)]
        for name, chunks in cases.items():
            control, manager, connect, deliver = _control(service, note)
            note([name])
            deliver(connect("launcher", 31), *chunks)
    scenes["a request line at its limit"] = long_lines

    def answers(note):
        control, manager, connect, deliver = _control(service, note)
        slow = connect("slow", 31, room=5)
        deliver(slow, _line({"type": "save", "session": "s1", "n": 1}))
        note(["queued", {conn.name: len(queued) for conn, queued in control.outbox.pending.items()}])
        slow.room = 9
        note(["writable", control.on_event(slow, write), slow.take()])
        slow.room = None
        slow.reads = [_line({"type": "select", "session": "s1", "n": 2})]
        note(["writable and readable", control.on_event(slow, write | read), slow.take()])
        slow.room = 3
        deliver(slow, _line({"type": "save", "session": "s1", "n": 3}))
        slow.broken = True
        note(["writable, and the peer is gone", control.on_event(slow, write), slow in control.buffers])

        large = connect("asks for too much", 32)
        deliver(large, _line({"type": "save", "session": "s2", "n": 4, "do": "large", "size": frame - 4096}))
        deliver(large, _line({"type": "save", "session": "s2", "n": 5, "do": "large", "size": frame + 1}))
        # An answer whose kind the journal cannot write as it is: the line
        # about it goes through the journal the server was given.
        deliver(large, b'{"type": "save", "session": "s2", "n": 6, "do": "large", "size": %d, "as": "half \\ud83d"}\n' % (frame + 1))

        stalled = connect("never reads its answers", 33, room=0)
        for n in range(1 + limits["OUTBOX_MAX_BYTES"] // (frame // 2) + 1):
            if stalled not in control.buffers:
                break
            deliver(stalled, _line({"type": "save", "session": "s3", "n": n, "do": "large", "size": frame // 2}))

        reset = connect("reset", 34)
        deliver(reset, "error")
        note(["left", len(control.buffers), len(control.outbox.pending), len(control.selector.keys)])
        control.listener = None
        control.accept()
    scenes["answers to a launcher that is slow, or gone"] = answers
    return scenes


def _real_sockets(service) -> Callable:
    """The two sockets as files, and one exchange over each with the
    kernel's own connections."""
    def scene(note):
        folder = Path(tempfile.mkdtemp(prefix="equivalence-sockets-"))
        opened: list = []
        try:
            server = as_main_makes(service, "Server", folder / "made" / "cardd.sock", "no-such-group-on-any-system")
            server.manager = Asked(note, [{"type": "snapshot", "protocol": 1, "cards": []}])
            control = as_main_makes(service, "ControlServer", folder / "made" / "control.sock", server.manager)
            for made in (server, control):
                opened.append(made.start())
                made.path.chmod(0o777)             # a stale socket of an earlier run, with other permissions
                opened[-1].close()
                opened.append(made.start())
                note([type(made).__name__, oct(stat.S_IMODE(made.path.stat().st_mode)), stat.S_ISSOCK(made.path.stat().st_mode),
                      opened[-1].getblocking()])
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            opened.append(client)
            client.settimeout(5)
            client.connect(str(server.path))
            conn = server.accept()
            opened.append(conn)
            server.broadcast({"type": "removed", "slot": "c1"})
            note(["public", _sent(client.recv(65536)), conn.getblocking()])
            client.close()
            server.drop_dead(conn)
            note(["public after the client went", len(server.clients), conn.fileno()])
            asker = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            opened.append(asker)
            asker.settimeout(5)
            asker.connect(str(control.path))
            conn = control.accept()
            opened.append(conn)
            asker.sendall(_line({"type": "stage", "session": "s1", "n": 1}))
            note(["control", control.handle(conn), _sent(asker.recv(65536))])
            asker.close()
            note(["control after the launcher went", control.handle(conn), len(control.buffers), conn.fileno()])
        finally:
            for one in opened:
                one.close()
            shutil.rmtree(folder, ignore_errors=True)
    return scene


def observe_card_wire(service) -> dict:
    owner = service.Server.accept.__globals__      # the module that holds the servers, wherever that is
    limits = {name: owner[name] for name in ("MAX_FRAME_BYTES", "OUTBOX_MAX_BYTES", "OUTBOX_TOTAL_MAX_BYTES",
                                             "MAX_CLIENTS", "CONTROL_LINE_MAX_BYTES")}
    seen: dict = {"limits": limits, "answers by request": dict(service.ControlServer.REPLIES)}
    scenes = {**_public_scenes(service, limits), **_control_scenes(service, limits),
              "the sockets as files, and one exchange over each": _real_sockets(service)}
    for name, work in scenes.items():
        seen[name] = _scene(work)
    return seen
