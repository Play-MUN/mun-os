"""When a compositor fell, on real sockets (services/mun-launchd/lifeline.py)."""
import itertools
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
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))

import lifeline  # noqa: E402
from lifeline import ANSWER_TIMEOUT, Lifeline  # noqa: E402


def message(sender, opcode, *arguments):
    """One of Wayland's messages: the object, its size and opcode in one word, 32-bit arguments, in the machine's order."""
    return struct.pack(f"=II{len(arguments)}I", sender, (8 + 4 * len(arguments)) << 16 | opcode, *arguments)


# To wl_display.sync(callback 2): wl_callback.done(serial 7) and wl_display.delete_id(2).
ANSWER = message(2, 0, 7) + message(1, 1, 2)
DONE = message(2, 0, 7)
# Listens as a compositor does, says so, answers what its first client asks with
# argv[2], in pieces argv[3] seconds apart, and says what it was (nothing, after
# 2 s). It closes its connection only by dying, or at once with argv[4].
SERVER = """
import socket, sys, time
s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(4); print("up", flush=True)
c, _ = s.accept(); c.settimeout(2)
try: asked = c.recv(4096)
except OSError: asked = b""
try:
    for piece in sys.argv[2].split(",") if asked else (): c.sendall(bytes.fromhex(piece)); time.sleep(float(sys.argv[3]))
except OSError: pass
if sys.argv[4:]: c.close()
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
        self.path, self.numbers = Path(tmp.name) / "wayland", itertools.count()

    def serve(self, *answer, apart=0.0, hang_up=False):
        self.path = self.path.with_name(f"wayland-{next(self.numbers)}")
        pieces = ",".join(piece.hex() for piece in answer or (ANSWER,))
        server = subprocess.Popen([sys.executable, "-c", SERVER, str(self.path), pieces, str(apart), *["close"] * hang_up],
                                  stdout=subprocess.PIPE)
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

    def refused(self, *answer, **how):
        """No connection, no thread and no fall, and within the bound of one attempt, on a busy host too."""
        server, threads, before = self.serve(*answer, **how), threading.active_count(), time.monotonic()
        with self.assertRaises(OSError):
            Lifeline(self.path).close()
        self.assertLess(time.monotonic() - before, ANSWER_TIMEOUT + 1.0)
        self.assertEqual(threading.active_count(), threads)
        server.kill(); server.wait()

    def test_what_listens_and_does_not_answer_as_a_compositor_is_an_error_too_and_soon(self):
        # Nothing at all; and a display that says it failed: wl_display.error(object, code, "").
        for answer in (b"", message(1, 0, 1, 0, 1, 0)):
            with self.subTest(answer=answer):
                self.refused(answer)

    def test_a_part_of_the_answer_is_no_answer(self):
        """One that stalls in the middle, with its connection open, serves nobody; nor does one that ends there."""
        for size in range(1, len(DONE)):
            with self.subTest(size=size, then="hangs up"):
                self.refused(DONE[:size], hang_up=True)
        for size in (1, 4, 8, 11):
            with self.subTest(size=size, then="stalls"):
                self.refused(DONE[:size])

    def test_an_answer_is_the_callback_s_done_and_nothing_like_it(self):
        for what, answer in {"another object": message(3, 0, 7), "another event": message(2, 1, 7), "too short": struct.pack("=III", 2, 8 << 16, 7),
                             "too long": message(2, 0, 7, 7), "after something else": message(1, 1, 2) + DONE}.items():
            with self.subTest(what):
                self.refused(answer)

    def test_a_stream_may_part_the_answer_anywhere_and_bring_more_with_it(self):
        after = message(1, 1, 2)
        ways = {"in the object": (DONE[:2], DONE[2:]), "after it": (DONE[:4], DONE[4:]), "in the size": (DONE[:7], DONE[7:]), "before the last byte": (DONE[:11], DONE[11:]),
                "in four": (DONE[:3], DONE[3:5], DONE[5:9], DONE[9:] + after), "alone": (DONE,), "in the next message": (DONE + after[:5], after[5:])}
        for way, pieces in ways.items():
            # The bound is another test's: here a host that is slow to pass the pieces on fails nothing.
            with self.subTest(way), unittest.mock.patch.object(lifeline, "ANSWER_TIMEOUT", 10.0):
                server = self.serve(*pieces, apart=0.02)
                line = Lifeline(self.path)
                self.assertEqual(server.stdout.readline().strip().decode(), message(1, 0, 2).hex())
                self.assertIsNone(line.fell_at, "up, whatever came after its answer")
                server.kill(); server.wait()
                self.assertTrue(until(lambda line=line: line.fell_at is not None), "and watched")

    def test_the_pieces_of_an_answer_have_one_bound_between_them(self):
        """A byte now and then, each well within the bound, does not renew it: whole, this one would take 1.1 s."""
        self.refused(*(DONE[at:at + 1] for at in range(len(DONE))), apart=0.1)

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
