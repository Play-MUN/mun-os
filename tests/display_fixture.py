"""Startup of the recorder-backed front display in the integration tests."""

import socket
import time


def connect_control(proc, path, timeout=10):
    """Return the first connection that works. The path exists after bind(),
    while the service is still setting permissions, before listen(). Retry
    only that startup gap, never a request sent to the service."""
    deadline = time.monotonic() + timeout
    while True:
        if proc.poll() is not None:
            raise AssertionError(f"display service exited with {proc.returncode} before accepting a connection")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"display service did not accept a connection within {timeout} s")
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.settimeout(min(5, remaining))
        try:
            conn.connect(path)
        except (FileNotFoundError, ConnectionRefusedError):
            conn.close()
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        except OSError:
            conn.close()
            raise
        else:
            conn.settimeout(5)
            return conn
