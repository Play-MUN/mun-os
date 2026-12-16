"""Late replies belong to the connection and session that submitted the save."""

import json
import selectors
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "mun-launchd"))

from save_gate import SaveGate  # noqa: E402


class SaveConnections(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gate-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.selector = selectors.DefaultSelector()
        self.addCleanup(self.selector.close)
        self.requests = []
        self.gate = SaveGate(self.selector, self.listen, self.dispatch, line_limit=256, request_timeout=10)
        self.addCleanup(self.gate.close)

    def listen(self, sid):
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(str(self.root / sid))
        listener.listen()
        listener.setblocking(False)
        return listener

    def dispatch(self, sid, message, reply):
        self.requests.append((sid, message, reply))
        return True

    def submit(self, sid):
        self.gate.open(sid)
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(conn.close)
        conn.settimeout(2)
        conn.connect(str(self.root / sid))
        self.gate.accept()
        conn.sendall(b'{"type":"save"}\n{"type":"save"}\n')
        (event,) = self.selector.select(timeout=2)
        key, _ = event
        self.assertEqual(key.data, "save-client")
        self.gate.read(key.fileobj)
        return conn

    def test_a_request_followed_by_a_line_over_the_limit_is_taken_once_in_one_read_or_two(self):
        long = b"A" * 300  # the gate's limit here is 256
        for n, pieces in enumerate(([b'{"type":"save","n":1}\n' + long], [b'{"type":"save","n":1}\n', long])):
            with self.subTest(reads=len(pieces)):
                sid = f"session{n}"
                self.gate.open(sid)
                conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.addCleanup(conn.close)
                conn.settimeout(2)
                conn.connect(str(self.root / sid))
                self.gate.accept()
                for piece in pieces:
                    conn.sendall(piece)
                    for key, _ in self.selector.select(timeout=2):
                        if key.data == "save-client":
                            self.gate.read(key.fileobj)
                mine = [message for session, message, _ in self.requests if session == sid]
                self.assertEqual(mine, [{"type": "save", "n": 1}])
                self.gate.close()

    def test_previous_reply_cannot_reach_the_next_session(self):
        first = self.submit("first")
        second = self.submit("second")
        self.assertEqual(first.recv(1), b"")
        self.assertEqual([sid for sid, _, _ in self.requests], ["first", "second"])
        self.requests[0][2]({"ok": False})
        self.requests[1][2]({"ok": True})
        with second.makefile("rb") as stream:
            self.assertEqual(json.loads(stream.readline()), {"ok": True})
            self.assertEqual(stream.read(), b"")

    def test_listener_is_closed_if_registration_fails(self):
        listener = self.listen("unregistered")
        with (
            patch.object(self.gate, "listen", return_value=listener),
            patch.object(self.selector, "register", side_effect=OSError("no descriptors")),
        ):
            with self.assertRaises(OSError):
                self.gate.open("unregistered")
        self.assertEqual(listener.fileno(), -1)
        self.assertIsNone(self.gate.sid)
        self.submit("next")
        self.assertEqual(self.requests[0][0], "next")
