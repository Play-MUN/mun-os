"""When a compositor fell, on real sockets (services/mun-launchd/lifeline.py)."""
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))

from lifeline import ANSWER_TIMEOUT, Lifeline  # noqa: E402


def message(sender, opcode, *arguments):
    """One of Wayland's messages: the object, its size and opcode in one word, 32-bit arguments, in the machine's order."""
    return struct.pack(f"=II{len(arguments)}I", sender, (8 + 4 * len(arguments)) << 16 | opcode, *arguments)


# To wl_display.sync(callback 2): wl_callback.done(serial 7) and wl_display.delete_id(2).
ANSWER = message(2, 0, 7) + message(1, 1, 2)
# Listens as a compositor does, says so, answers what its first client asks with
# argv[2] and says what it was (nothing, after 2 s), and closes its connection
# only by dying.
SERVER = """
import socket, sys, time
s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(4); print("up", flush=True)
c, _ = s.accept(); c.settimeout(2)
try: asked = c.recv(4096)
except OSError: asked = b""
if asked: c.sendall(bytes.fromhex(sys.argv[2]))
print(asked.hex(), flush=True); time.sleep(60)
"""


def until(true, seconds=5.0):
    limit = time.monotonic() + seconds
    while not true() and time.monotonic() < limit:
        time.sleep(0.005)
    return true()


class Falls(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a socket's path is short
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "wayland"

    def serve(self, answer=ANSWER):
        server = subprocess.Popen([sys.executable, "-c", SERVER, str(self.path), answer.hex()], stdout=subprocess.PIPE)
        self.addCleanup(lambda: (server.kill(), server.wait(), server.stdout.close()))
        self.assertEqual(server.stdout.readline(), b"up\n")
        return server

    def dies_of(self, number):
        server = self.serve()
        line = Lifeline(self.path)
        time.sleep(0.05)
        self.assertIsNone(line.fell_at, "up")
        before = time.monotonic()
        os.kill(server.pid, number)
        self.assertTrue(until(lambda: line.fell_at is not None))
        self.assertTrue(before <= line.fell_at <= time.monotonic())
        kept = line.fell_at
        line.close()
        self.assertEqual(line.fell_at, kept, "closing changes nothing that was seen")

    def test_a_death_is_dated_between_its_signal_and_now(self):
        self.dies_of(signal.SIGKILL)

    def test_so_is_one_that_leaves_a_core(self):
        self.dies_of(signal.SIGABRT)

    def test_one_that_was_closed_first_records_no_fall(self):
        server = self.serve()
        line = Lifeline(self.path)
        line.close()
        self.assertTrue(until(lambda: line._socket.fileno() == -1), "its thread is over and the socket closed")
        server.kill(); server.wait()
        line.close()
        self.assertIsNone(line.fell_at)

    def test_what_it_asks_is_a_sync_and_nothing_else(self):
        server = self.serve()
        self.addCleanup(Lifeline(self.path).close)
        self.assertEqual(bytes.fromhex(server.stdout.readline().decode()), message(1, 0, 2))

    def test_what_listens_and_does_not_answer_as_a_compositor_is_an_error_too_and_soon(self):
        # Nothing at all; and a display that says it failed: wl_display.error(object, code, "").
        for answer in (b"", message(1, 0, 1, 0, 1, 0)):
            with self.subTest(answer=answer):
                server, threads, before = self.serve(answer), threading.active_count(), time.monotonic()
                with self.assertRaises(OSError):
                    Lifeline(self.path)
                self.assertLess(time.monotonic() - before, 2 * ANSWER_TIMEOUT + 1.0, "bounded, on a busy host too")
                self.assertEqual(threading.active_count(), threads)
                server.kill(); server.wait(); self.path.unlink()

    def test_one_that_hangs_up_before_answering_is_an_error_and_no_fall(self):
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(self.path)); listener.listen(1)
            hangs_up = threading.Thread(target=lambda: listener.accept()[0].close())
            hangs_up.start()
            with self.assertRaises(OSError):
                Lifeline(self.path)
            hangs_up.join()

    def test_nothing_that_listens_is_an_error_and_leaves_no_socket(self):
        with self.assertRaises(OSError):
            Lifeline(self.path)
        with socket.socket(socket.AF_UNIX) as bound:
            bound.bind(str(self.path))
            with self.assertRaises(OSError):
                Lifeline(self.path)


if __name__ == "__main__":
    unittest.main()
