"""When a session's compositor fell, by a connection of the launcher's own.

systemd says when the compositor's process was gone, and that is too late to
tell what brought a game down: a compositor that dies first closes its
clients' connections and only then lets go of the display, which takes some
eighty milliseconds, while a game that finds its connection cut is gone in
ten. By the two units' times the game always ended first (measured in a QEMU
guest: twelve falls of twelve).

So the launcher is one more client: it connects, binds nothing and draws
nothing. The kernel cuts its connection in the same breath as the game's, and
the instant it learns of that is the fall's, at most as late as a thread takes
to wake up. The launcher closes the connection before it ends a compositor
itself: only a fall that nobody asked for is one.

Contract: made and closed by the launcher's loop. A thread of its own waits in
the kernel, writes `fell_at` once, and closes the socket.
"""

import socket
import threading
import time
from pathlib import Path
from typing import Callable, Optional

CONNECT_TIMEOUT = 1.0


class Lifeline:
    def __init__(self, path: Path, clock: Callable[[], float] = time.monotonic):
        """Raises OSError when nothing listens at `path`. `clock` is the one
        systemd's times are on (CLOCK_MONOTONIC)."""
        self.fell_at: Optional[float] = None
        self._clock, self._closed = clock, False
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._socket.settimeout(CONNECT_TIMEOUT)
            self._socket.connect(str(path))
            self._socket.settimeout(None)
        except OSError:
            self._socket.close()
            raise
        threading.Thread(target=self._wait, name="lifeline", daemon=True).start()

    def _wait(self) -> None:
        try:
            while self._socket.recv(4096):
                pass  # nothing is asked for, so nothing it says matters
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
