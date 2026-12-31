"""The games that an earlier launcher left and this one cannot take up.

A launcher that starts supervises the game it finds, by the session's record.
One whose record is missing or cannot be used has to end, and asking systemd
for that does not end it: `systemctl stop --no-block` is a request, and the game
may go on drawing and writing for as long as its unit gives it. Until systemd
says that it is over, its session stays as it was found: its directory, the
console's speed, the display, its place in the launch record. Then, and once,
it is closed.

Contract: one thread, the launcher's loop, and nothing here waits. A question
that systemd does not answer confirms nothing; it is asked again after PAUSE. A
game that is still there is asked to stop again every STOP_RETRY: that request
may have been refused, or lost.
"""

import subprocess
from typing import Any, Callable, Dict, Optional, Protocol, Set, Tuple

# The unit kills a game that does not answer SIGTERM after 3 s (STOP_TIMEOUT in
# runtime_profiles.py): one that is there after this was not asked, or cannot go.
STOP_RETRY = 5.0
# Between a question without an answer, which may have held the loop for its
# whole bound, and the next one.
PAUSE = 1.0
# A wait that goes on is said again this often.
REMIND = 60.0


class Units(Protocol):
    """What is needed of the launcher's Runner."""

    def unit_status(self, sid: str) -> Dict[str, Any]:
        """parse_unit_status(); raises when systemd does not answer."""

    def stop_unit(self, sid: str) -> None:
        """Ask for the unit's end, without waiting for it."""


class LostGames:
    """`finish(sid, status)` closes the session of a game that is over; it is called once for each."""

    def __init__(
        self,
        units: Units,
        finish: Callable[[str, Dict[str, Any]], None],
        clock: Callable[[], float],
        log: Callable[[str], None],
    ):
        self.units, self.finish, self.clock, self.log = units, finish, clock, log
        self.stop_at: Dict[str, float] = {}  # by session, when to ask for its end (again)
        self.look_at = float("-inf")  # no question before this
        self.told: Dict[str, Tuple[str, float]] = {}

    def add(self, sid: str) -> None:
        self.stop_at[sid] = float("-inf")

    @property
    def sessions(self) -> Set[str]:
        """Those that systemd has not said to be over."""
        return set(self.stop_at)

    def gone(self) -> bool:
        """End them, or see whether they have ended: True once none is left. Asked again until then."""
        for sid in list(self.stop_at):
            if self.clock() < self.look_at:
                break
            status = self._status(sid)
            if status is not None and not status["over"] and self.clock() >= self.stop_at[sid]:
                self.units.stop_unit(sid)
                self.stop_at[sid] = self.clock() + STOP_RETRY
                status = self._status(sid)  # some end at once
            if status is not None and status["over"]:
                del self.stop_at[sid]
                self.log(f"session {sid}: its game is over")
                self.finish(sid, status)
        return not self.stop_at

    def _status(self, sid: str) -> Optional[Dict[str, Any]]:
        """What systemd says of the game; None when it does not."""
        try:
            status = self.units.unit_status(sid)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
            self.look_at = self.clock() + PAUSE
            self._say(sid, f"systemd does not say how its game is ({type(exc).__name__})")
            return None
        if not status["over"]:
            self._say(sid, "its game cannot be taken up and is being ended")
        return status

    def _say(self, sid: str, what: str) -> None:
        """At once when it changes, and every REMIND."""
        before, at = self.told.get(sid, ("", 0.0))
        if what != before or self.clock() - at >= REMIND:
            self.told[sid] = (what, self.clock())
            self.log(f"session {sid}: {what}; the shell waits for its end")
