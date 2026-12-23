"""The display of one session, from the shell's stop to its return.

What a profile's games draw on differs (RuntimeProfile.display): the kernel
console, the display with the mode and the black picture the launcher leaves
on it (DisplayHold), or a window of the session's own compositor
(SessionScreen). The session goes through the same steps with all three, and
SessionDisplay is those steps: read, take, ready, watch the first picture,
lost, close. The launcher asks them in that order and never which kind it is.

Contract: one thread, the launcher's loop. take() and ready() raise
DisplayLost, only for a compositor: the other two have nothing to lose.
"""
from typing import Callable, Optional

from display_hold import DisplayHold
from first_image import FirstImage
from session_compositor import CompositorStatus, CompositorUnit, DisplayLost, SessionScreen

# How often the compositor of a running game is looked at. A game whose
# compositor is gone ends by itself, as a rule at once, and that is seen
# at the next tick; this is for one that stays.
LOOK_EVERY = 2.0


class SessionDisplay:
    def __init__(self, kind: str, sid: str, hold: Optional[DisplayHold], unit: Optional[CompositorUnit],
                 clock: Callable[[], float]):
        self.hold = hold if kind != "console" else None
        self.unit = unit if kind == "compositor" else None
        if kind == "compositor" and self.unit is None:
            raise DisplayLost("this launcher opens no compositor")
        self.screen = SessionScreen(self.unit, sid, clock) if self.unit is not None else None
        self.clock = clock
        self.mode: Optional[str] = None      # WIDTHxHEIGHT, once known
        self._shown: Optional[tuple] = None
        self._look_next = 0.0

    @property
    def composed(self) -> bool:
        return self.screen is not None

    # --- its start
    def read(self) -> None:
        """The console's mode, while the shell still shows it."""
        self._shown = self.hold.current() if self.hold is not None else None

    def take(self) -> None:
        """The shell has stopped: its mode is put back, for a game or a
        compositor that asks the display for it, and the compositor is asked for."""
        if self._shown is not None and self.hold is not None:
            self.mode = self.hold.hold(self._shown)
        if self.screen is not None:
            self.screen.open()

    def resume(self) -> None:
        """Of a session taken up after a restart of the launcher: its compositor is watched again."""
        if self.screen is not None:
            self.screen.watch()

    def check(self) -> None:
        """The last look before the game's start; raises DisplayLost when the compositor fell since it was ready."""
        if self.screen is not None and self.screen.fallen:
            raise DisplayLost("the compositor fell before the game was started")

    def ready(self) -> bool:
        """Whether the game can start: at once, or when the compositor has its loading picture up."""
        if self.screen is None:
            return True
        picture = self.screen.opened()
        if picture is None:
            return False
        self.mode = f"{picture.width}x{picture.height}"      # what is on the display, not what was asked for
        self._look_next = self.clock() + LOOK_EVERY
        return True

    # --- the game on it
    def first_image(self, since: float) -> Optional[FirstImage]:
        """The wait for the game's first picture, or None when it cannot be
        told. With a held display, only while the black picture is up:
        without it there is nothing a first picture would be told from."""
        if self.screen is not None:
            return FirstImage(since, report=self.screen.first_image)
        if self.hold is not None and self.mode is not None:
            return FirstImage(since, look=self.hold.replaced)
        return None

    def lost(self) -> bool:
        """Whether the compositor of a running game has ended (looked at every LOOK_EVERY)."""
        if self.screen is None or self.clock() < self._look_next:
            return False
        self._look_next = self.clock() + LOOK_EVERY
        self.screen.watch()                  # one that did not answer as the session was taken up is asked again
        return self.screen.status().state == "ended"

    def status(self) -> Optional[CompositorStatus]:
        """The compositor's own state, now; None with no compositor."""
        return self.screen.status() if self.screen is not None else None

    # --- its end
    def close(self) -> bool:
        """After the game: True once the display is free for the shell. Asked again until it is."""
        return self.screen is None or self.screen.close()

    @property
    def stuck(self) -> bool:
        """The compositor did not end however it was asked: it is still waited for, and no longer asked."""
        return self.screen is not None and self.screen.stuck
