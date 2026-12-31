"""The wait for a game's first picture (docs/runtime.md, "First picture").

The launcher learns of it in one of two ways, by what its profile's display is:
it sees that the black picture it holds has been replaced (DisplayHold), and
then the picture's time is the look's, up to a tick late; or the session's
compositor reports it with the time it was presented (session_compositor.py).

FirstImage says at each look what is known: "waiting", "shown", "absent" (the
time is over) or "untold" (it can no longer be told). It decides nothing else.
"""

from typing import Callable, Optional

from session_compositor import Report

# How long a game whose first picture can be told may run without showing one.
# A choice, open to measurement: three times the longest start to a first
# picture measured for a game on the reference board, 40 s. Past it the
# session ends as `no_image`, so a console is never left on a black display
# with no way back but its player.
FIRST_IMAGE_TIMEOUT = 120.0
# How long past the deadline a report may still arrive of a picture presented
# before it. The compositor writes the report one refresh after the picture
# (a sixtieth of a second); a second is that with room for a busy console. It
# waits for the report, never for the picture: one presented later than the
# deadline is late whenever its report comes.
REPORT_GRACE = 1.0

Look = Callable[[], Optional[bool]]
ReadReport = Callable[[], Optional[Report]]


class FirstImage:
    """`since` is when the game's unit started, on the launcher's clock: set
    again once systemd has said when. One of `look` and `report`."""

    def __init__(self, since: float, *, look: Optional[Look] = None, report: Optional[ReadReport] = None):
        self.since = since
        self.at: Optional[float] = None  # when it was presented, or seen; None when the compositor cannot say
        self.told: Optional[Report] = None  # the compositor's own words, when it is it that tells
        self.state = "waiting"
        self._look, self._report = look, report

    @property
    def waiting(self) -> bool:
        return self.state == "waiting"

    @property
    def reported(self) -> bool:
        """Whether its time is the picture's own, and not that of a look."""
        return self._report is not None

    def check(self, now: float) -> str:
        """`now` is read before this look: what was reported by then is seen by it."""
        if self.waiting:
            self.state = self._seen(now) if self._report is None else self._reported(now)
        return self.state

    def _seen(self, now: float) -> str:
        shown = self._look() if self._look is not None else None
        if shown is None:
            return "untold"
        if shown:
            self.at = now
            return "shown"
        return "absent" if now > self.since + FIRST_IMAGE_TIMEOUT else "waiting"

    def _reported(self, now: float) -> str:
        report = self._report() if self._report is not None else None
        deadline = self.since + FIRST_IMAGE_TIMEOUT
        if report is None:
            return "absent" if now > deadline + REPORT_GRACE else "waiting"
        self.told, self.at = report, report.at
        # Exactly at the deadline is in time; so is a picture that may have
        # been, within the error of its time.
        if report.at is not None and report.at - report.error > deadline:
            return "absent"
        return "shown"

    def shown_by(self, instant: float) -> bool:
        """Whether a reported first picture was on the display at `instant`:
        a last look, for what the player did with the console then. The same
        instant counts as on the display. So does a picture whose time is
        not known: it was there when the launcher learned of it."""
        self.check(instant)
        return self.at <= instant if self.at is not None else self.state == "shown"
