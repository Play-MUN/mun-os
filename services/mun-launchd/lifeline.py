"""When a session's compositor fell, by a connection of the launcher's own.

systemd says when the compositor's process was gone, and that is too late to
tell what brought a game down: a compositor that dies first closes its
clients' connections and only then lets go of the display, which takes some
eighty milliseconds, while a game that finds its connection cut is gone in
ten. By the two units' times the game always ended first (measured in a QEMU
guest: twelve falls of twelve).

So the launcher is one more client. It connects and asks for the one thing any
compositor answers, a wl_display.sync, which also shows before a game is
started that this one serves its clients and is not merely there: the whole
answer does, and nothing less, for one that stalls or falls in the middle of
it would do the same to the game. It binds nothing and draws nothing. The
kernel cuts its connection in the same breath as the game's.

`fell_at` is when this process learned of the cut: never before the fall, and
after it by what a thread takes to wake up. It is an upper bound, as systemd's
time for the game's end is (game_end.py compares the two). The launcher closes
the connection before it ends a compositor itself: only a fall that nobody
asked for is one.

Contract: made and closed by the launcher's loop; making one takes at most
ANSWER_TIMEOUT. A thread of its own waits in the kernel, writes `fell_at` once,
and closes the socket.
"""

import socket
import struct
import threading
import time
from pathlib import Path
from typing import Callable, Optional

# A compositor that serves its clients answers in under a millisecond. One that
# is late is asked again by whoever needed it: this only bounds one attempt, from
# connecting to the last byte of the answer.
ANSWER_TIMEOUT = 0.25
# Wayland's wire format, in the machine's byte order: the object, its size and
# request in one word, the arguments. Here wl_display (1), request 0 (sync), with
# the id its answer will come from.
CALLBACK = 2
SYNC = struct.pack("=III", 1, 12 << 16, CALLBACK)
# The answer, wl_callback.done: that object, size 12 and event 0, and a serial that
# may be any. libwayland sends it before anything else to a client that has only
# asked this.
DONE = struct.pack("=II", CALLBACK, 12 << 16)
DONE_SIZE = 12


def _ask(sock: socket.socket, path: Path) -> None:
    """Connect to the compositor at `path` and have its whole answer to a sync.
    A stream may bring it in any pieces, and they share one bound. What comes
    after it is left in the socket. Raises OSError for anything else."""
    until = time.monotonic() + ANSWER_TIMEOUT

    def bounded() -> socket.socket:
        left = until - time.monotonic()
        if left <= 0:
            raise TimeoutError("the compositor did not answer in time")
        sock.settimeout(left)
        return sock

    bounded().connect(str(path))
    bounded().sendall(SYNC)
    answer = b""
    while len(answer) < DONE_SIZE:
        piece = bounded().recv(DONE_SIZE - len(answer))
        if not piece:
            raise ConnectionError("the compositor hung up before it had answered")
        answer += piece
    if not answer.startswith(DONE):
        raise ConnectionError("what listens there does not answer as a compositor")


class Lifeline:
    def __init__(self, path: Path, clock: Callable[[], float] = time.monotonic):
        """Raises OSError when no compositor answers at `path`. `clock` is
        the one systemd's times are on (CLOCK_MONOTONIC)."""
        self.fell_at: Optional[float] = None
        self._clock, self._closed = clock, False
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            _ask(self._socket, path)
            self._socket.settimeout(None)
        except OSError:
            self._socket.close()
            raise
        threading.Thread(target=self._wait, name="lifeline", daemon=True).start()

    def _wait(self) -> None:
        try:
            while self._socket.recv(4096):
                pass  # nothing else was asked for, so nothing it says matters
        except OSError:
            pass  # cut with a reset
        at = self._clock()
        if not self._closed:
            self.fell_at = at
        self._socket.close()

    def close(self) -> None:
        """No longer watched; what was seen until now stays."""
        self._closed = True
        try:
            self._socket.shutdown(socket.SHUT_RDWR)  # wakes the thread, which closes it
        except OSError:
            pass  # cut already
