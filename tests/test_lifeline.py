"""When a compositor fell, on real sockets (services/mun-launchd/lifeline.py)."""
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))

from lifeline import Lifeline  # noqa: E402

# Listens as a compositor does, says so, and closes its clients' connections
# only by dying.
SERVER = """
import socket, sys, time
s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(4); print("up", flush=True)
c = s.accept(); time.sleep(60)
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

    def serve(self):
        server = subprocess.Popen([sys.executable, "-c", SERVER, str(self.path)], stdout=subprocess.PIPE)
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

    def test_nothing_that_listens_is_an_error_and_leaves_no_socket(self):
        with self.assertRaises(OSError):
            Lifeline(self.path)
        with socket.socket(socket.AF_UNIX) as bound:
            bound.bind(str(self.path))
            with self.assertRaises(OSError):
                Lifeline(self.path)


if __name__ == "__main__":
    unittest.main()
