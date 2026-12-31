"""The shell's unit, stopped before a game and brought back after it.

Asking systemd to start the dashboard does not put it on the screen: the
session is over once its unit is seen running (ShellReturn), and until then
the launcher asks again, a bounded number of times.
"""

import subprocess
from typing import Callable

SHELL_UNIT = "mun-shell.service"
QUERY_TIMEOUT = 5.0
# The shell runs within a second of being asked for. Every START_RETRY it
# is asked for again, START_TRIES times in all; its own unit restarts it after
# a failure, without a limit, so past that it is only waited for.
START_RETRY = 5.0
START_TRIES = 3


class ShellControl:
    def stop(self) -> None:
        subprocess.run(["systemctl", "stop", SHELL_UNIT], capture_output=True, check=False)

    def start(self) -> None:
        subprocess.run(["systemctl", "start", "--no-block", SHELL_UNIT], capture_output=True, check=False)

    def running(self) -> bool:
        """Whether systemd says that it runs; no answer is not a yes."""
        try:
            state = subprocess.run(
                ["systemctl", "show", SHELL_UNIT, "-p", "ActiveState", "--value"],
                capture_output=True,
                text=True,
                check=False,
                timeout=QUERY_TIMEOUT,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        return state.strip() == "active"


class ShellReturn:
    """The way back to the dashboard after session `sid`."""

    def __init__(self, shell: ShellControl, sid: str, clock: Callable[[], float], log: Callable[[str], None]):
        self.shell, self.sid, self.clock, self.log = shell, sid, clock, log
        shell.start()
        self.tries, self.next_try = 1, clock() + START_RETRY

    def arrived(self) -> bool:
        """Whether the shell runs; asks for it again when it is taking too long."""
        if self.shell.running():
            return True
        if self.tries <= START_TRIES and self.clock() >= self.next_try:
            if self.tries < START_TRIES:
                self.log(f"session {self.sid}: the shell is not running yet; asked for again")
                self.shell.start()
            else:
                self.log(
                    f"session {self.sid}: the shell did not come back after {START_TRIES} requests; still waiting for it"
                )
            self.tries, self.next_try = self.tries + 1, self.clock() + START_RETRY
        return False
