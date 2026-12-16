"""The launcher asking the card service: its requests and its two commands
against a scripted service, and everything that crossed the socket.

The launcher's side of the same sockets, reached by the names the
launcher holds and, for its two commands, through its `main`. The other
end is a real socket with a script behind it: one script for each
connection, in turn.

`observe_card_link(service)` is given the tree's launcher module and
returns what the comparison reads (scripts/equivalence.py)."""
import argparse
import contextlib
import io
import json
import shutil
import socket
import tempfile
import threading
from pathlib import Path
from typing import List, Optional

from .card_wire import _sent


class Scripted:
    """A service on a socket of its own. Each connection is handled by the
    next script, a list of steps: ("line",) reads one line and keeps it,
    ("send", bytes), ("pieces", bytes, size) sends in pieces of that size,
    ("until closed",) reads until the peer goes."""

    def __init__(self, path: Path, *scripts: list):
        self.heard: list = []
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(path))
        self.listener.listen(4)
        self.listener.settimeout(20)
        self.thread = threading.Thread(target=self._serve, args=(scripts,), daemon=True)
        self.thread.start()

    def _serve(self, scripts: tuple) -> None:
        for script in scripts:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(20)
                try:
                    for step in script:
                        if step[0] == "line":
                            line = bytearray()
                            while not line.endswith(b"\n"):
                                byte = conn.recv(1)
                                if not byte:
                                    break
                                line.extend(byte)
                            self.heard.append(_sent(bytes(line)))
                        elif step[0] == "send":
                            conn.sendall(step[1])
                        elif step[0] == "pieces":
                            for at in range(0, len(step[1]), step[2]):
                                conn.sendall(step[1][at:at + step[2]])
                        elif step[0] == "until closed":
                            while conn.recv(65536):
                                pass
                except OSError:
                    pass              # the peer went while it was written to: its own outcome says what it made of that

    def close(self) -> list:
        self.thread.join(20)
        self.listener.close()
        return self.heard


class _Waiting(socket.socket):
    """A socket that keeps the waits it is given, for the scene to tell."""
    waits: List[float] = []

    def settimeout(self, value) -> None:
        self.waits.append(value)
        super().settimeout(value)


class _Sockets:
    """The socket module as the link sees it: the same, with sockets that
    keep their waits."""
    socket = _Waiting

    def __getattr__(self, name: str):
        return getattr(socket, name)


def _one_refusal(value):
    """A line over the limit is refused when its end arrives or before,
    as the reads fall: one wording for both, so that how the kernel cut
    the stream is not observed as a difference."""
    if isinstance(value, str):
        return value.replace("unfinished line over", "line over")
    if isinstance(value, list):
        return [_one_refusal(item) for item in value]
    if isinstance(value, dict):
        return {key: _one_refusal(item) for key, item in value.items()}
    return value


def _asked(service, request: dict) -> object:
    """What the launcher's request to the card service is answered with."""
    answered = threading.Event()
    answers: list = []

    def reply(answer: dict) -> None:
        answers.append(answer)
        answered.set()
    service.stage_via_cardd(request, reply)
    answered.wait(30)
    return answers if len(answers) != 1 else answers[0]


def _command(service, *arguments) -> list:
    """One of the launcher's commands: its exit status and what it printed."""
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        status = service.main(list(arguments))
    return [status, printed.getvalue().splitlines()]


def observe_card_link(service) -> dict:
    link = service.stage_via_cardd.__globals__      # the module that holds the link, wherever that is
    seen: dict = {"limits": {name: link[name] for name in ("PREPARE_TIMEOUT", "SAVE_TIMEOUT")},
                  "the manager's waits": {name: getattr(service, name) for name in ("PREPARE_TIMEOUT", "SAVE_TIMEOUT")},
                  "sockets": {name: str(link[name]) for name in ("CARDD_SOCKET", "CARDD_CONTROL")}}
    seen["what a release asks"] = [service.release_for(request) for request in (
        {"serial": "NPT-a"}, {"serial": "NPT-a", "insertion": "3f9a"}, {"serial": "NPT-a", "insertion": ""},
        {"serial": "NPT-a", "insertion": 7}, {"serial": "NPT-a", "insertion": "i" * 80}, {"insertion": "3f9a"},
        {"serial": None, "insertion": None}, {"type": "eject", "serial": "NPT-a", "session": "s1", "other": [1]})]
    folder = Path(tempfile.mkdtemp(prefix="eq-"))
    control = link["CARDD_CONTROL"] = folder / "control.sock"
    sockets = link["socket"]
    link["socket"] = _Sockets()

    def waits(prepare: float, save: float) -> None:
        link["PREPARE_TIMEOUT"], link["SAVE_TIMEOUT"] = prepare, save

    def waited() -> list:
        made, _Waiting.waits[:] = list(_Waiting.waits), []
        return made
    limit = service.LineReader().limit
    requests = {kind: {"type": kind, "session": "s1", "serial": "NPT-a"} for kind in ("stage", "save", "release", "select")}
    answer = b'{"type": "saved", "session": "s1", "ok": true, "detail": "\xc3\xb1and\xc3\xba \xe2\x82\xac5 \xf0\x9f\x98\x80"}\n'
    refusal = b'{"type": "saved", "session": "s1", "ok": false, "error": {"code": "card_full", "message": "No queda sitio"}}\n'

    def exchange(request: dict, *script, silent: bool = False) -> list:
        # Where nothing more will come the wait is cut short; what it would
        # be is in "limits", and which of the two was taken is in what
        # follows. Everywhere else it is long enough for a busy machine.
        waits(*((0.05, 0.06) if silent else (5.0, 6.0)))
        service_end = Scripted(control, list(script))
        try:
            return [_asked(service, request), service_end.close(), waited()]
        finally:
            control.unlink()

    try:
        waits(5.0, 6.0)
        asks = seen["a request and its answer"] = {}
        for kind, request in requests.items():
            asks[f"{kind}: answered"] = exchange(request, ("line",), ("send", answer))
            asks[f"{kind}: nobody listens"] = [_asked(service, request), waited()]
            asks[f"{kind}: read and closed"] = exchange(request, ("line",))
            asks[f"{kind}: never answered"] = exchange(request, ("line",), ("until closed",), silent=True)
        save = requests["save"]
        asks["refused by the card service"] = exchange(save, ("line",), ("send", refusal))
        asks["answered a byte at a time"] = exchange(save, ("line",), ("pieces", answer, 1))
        asks["answered in sevens"] = exchange(save, ("line",), ("pieces", answer, 7))
        asks["two answers: the first"] = exchange(save, ("line",), ("send", refusal + answer))
        asks["lines that are no answer, then one"] = exchange(
            save, ("line",), ("send", b"\n{not json\n[1, 2]\n\"text\"\n\xff\xfe\n" + b"[" * 200 + b"]" * 200 + b"\n" + answer))
        asks["half an answer, then closed"] = exchange(save, ("line",), ("send", answer[:30]))
        asks["half an answer, then nothing"] = exchange(save, ("line",), ("send", answer[:30]), ("until closed",), silent=True)
        asks["an answer that never ends"] = exchange(save, ("line",), ("send", b"a" * (limit + 1)), ("until closed",))
        asks["a line over the limit, then an answer"] = exchange(save, ("line",), ("send", b"a" * limit + b"\n" + answer), ("until closed",))
        asks["an answer one byte under the limit"] = exchange(
            save, ("line",), ("send", b'{"type": "saved", "ok": true, "pad": "' + b"p" * (limit - 42) + b'"}\n'))
        asks["an answer at the limit"] = exchange(
            save, ("line",), ("send", b'{"type": "saved", "ok": true, "pad": "' + b"p" * (limit - 41) + b'"}\n'))
        asks["an answer one byte over"] = exchange(
            save, ("line",), ("send", b'{"type": "saved", "ok": true, "pad": "' + b"p" * (limit - 40) + b'"}\n'), ("until closed",))
        asks["what is sent: characters of several bytes, and half of one"] = exchange(
            {**save, "payload": {"name": "ñandú €5 😀", "half": "\ud83d", "nested": [1, 2.5, None, True]}}, ("line",), ("send", answer))
        asks["a large save"] = exchange({**save, "payload": {"k": "é" * 30000}}, ("line",), ("send", answer))
        control.write_bytes(b"not a socket")
        asks["the socket is a file"] = [_asked(service, save), _asked(service, requests["stage"])]
        control.unlink()
        first = _asked(service, save)
        asks["nobody listens, then the service is back"] = [first] + exchange(save, ("line",), ("send", answer))

        threads = link["threading"]
        try:
            def no_thread(*arguments, **options):
                raise RuntimeError("can't start new thread")
            link["threading"] = argparse.Namespace(Thread=no_thread)
            asks["no thread to ask on"] = {kind: _asked(service, request) for kind, request in requests.items()}
        finally:
            link["threading"] = threads

        # `launchd.py release`: the launcher's own socket, asked by a command.
        launcher = folder / "launcher.sock"
        released = b'{"type": "released", "serial": "NPT-a", "ok": true}\n'
        kept = b'{"type": "released", "serial": "NPT-a", "ok": false, "error": {"code": "in_use", "message": "En uso"}}\n'
        before = b'{"type": "snapshot", "sessions": []}\n{"type": "result", "ok": true}\nnoise\n'
        releases = seen["the release command"] = {}

        def release(*arguments, script: Optional[list] = None) -> list:
            if script is None:
                return [_command(service, "release", *arguments, "--socket", str(launcher)), waited()]
            other_end = Scripted(launcher, script)
            try:
                return [_command(service, "release", *arguments, "--socket", str(launcher)), other_end.close(), waited()]
            finally:
                launcher.unlink()
        releases["released"] = release("NPT-a", script=[("line",), ("send", released)])
        releases["not released"] = release("NPT-a", script=[("line",), ("send", kept)])
        releases["with its insertion"] = release("NPT-a", "--insertion", "3f9a" * 20, script=[("line",), ("send", released)])
        releases["after other messages, a byte at a time"] = release("NPT-ñ", script=[("line",), ("pieces", before + released, 1)])
        releases["closed without an answer"] = release("NPT-a", script=[("line",), ("send", before)])
        releases["a line over the limit"] = release("NPT-a", script=[("line",), ("send", before + b"a" * (limit + 1)), ("until closed",)])
        releases["nobody listens"] = release("NPT-a")
        waits(5.0, -4.95)                     # the command waits five seconds more than a save: 0.05 s here
        releases["never answered"] = release("NPT-a", script=[("line",), ("send", before), ("until closed",)])

        # `launchd.py cards`: the card service's public socket, read by a command.
        public = vars(service)["CARDD_SOCKET"] = folder / "cardd.sock"
        snapshot = json.dumps({"type": "snapshot", "protocol": 1, "reader": "ready", "cards": [
            {"slot": "c1", "serial": "NPT-a", "state": "valid", "insertion": "3f9a", "active": True, "device": "vdc",
             "info": {"title": "ñandú"}, "cover_data": "c" * 4096},
            {"slot": "c2", "serial": "NPT-b"}, "not a card", 7, None]}, ensure_ascii=False).encode() + b"\n"
        records = seen["the cards command"] = {}

        def cards(*script) -> list:
            other_end = Scripted(public, list(script))
            try:
                return [_command(service, "cards"), other_end.close(), waited()]
            finally:
                public.unlink()
        records["a snapshot"] = cards(("send", snapshot))
        records["after other messages, in pieces"] = cards(("pieces", b'{"type": "library", "parts": 2}\n[]\n' + snapshot, 5))
        records["a snapshot without cards"] = cards(("send", b'{"type": "snapshot"}\n'))
        records["closed before a snapshot"] = cards(("send", b'{"type": "library", "parts": 2}\n'))
        records["a line over the limit"] = cards(("send", b"a" * (limit + 1)), ("until closed",))
        records["nobody listens"] = _command(service, "cards")
        other_end = Scripted(public, [("until closed",)])
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            status = service.card_records(public, 0.05)
        records["nothing said, with a wait of its own"] = [status, printed.getvalue().splitlines(), other_end.close(), waited()]
    finally:
        link["socket"] = sockets
        shutil.rmtree(folder, ignore_errors=True)
    return _one_refusal(seen)
