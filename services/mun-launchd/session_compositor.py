"""The compositor of one game's session (docs/runtime.md, "Compositor").

A game of a profile whose display is the compositor's draws in a window of
mun-compositor@SESSION.service, which the launcher starts before the game and
stops after it. The two halves here:

- CompositorUnit asks systemd and reads the two reports the compositor
  writes in its runtime directory (services/mun-compositor/src/report.h).
- SessionScreen is that compositor's life in one session: opening within a
  bound, up, lost, and closed only once systemd says that it has ended.

A report is trusted only as far as its place is: the directory is the
compositor's and a game cannot write in it. It is still read bounded and
checked, and one that is not as agreed counts as none.

When it fell is not asked of systemd alone: lifeline.py says why.

Contract: one thread, the launcher's loop. A question to systemd is bounded
(QUERY_TIMEOUT); one that is not answered is "unknown", which confirms
nothing and ends nothing.
"""

import json
import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from lifeline import Lifeline

UNIT = "mun-compositor@{sid}.service"
RUN_DIR = Path(os.environ.get("MUN_COMPOSITOR_RUN", "/run/mun-compositor"))
PREFIX = Path(os.environ.get("MUN_COMPOSITOR_PREFIX", "/usr/lib/mun/weston"))
SYSTEMD_UNITS = Path("/etc/systemd/system")
SOCKET = "wayland-0"
# The same clock in both: the reports' times are CLOCK_MONOTONIC, which is
# what time.monotonic() reads on Linux.
REPORT_CLOCK, REPORT_FORMAT, REPORT_MAX = "monotonic", 1, 4096

QUERY_TIMEOUT = 5.0
# How long a compositor may take to put its loading picture up. It took 0.3 s
# in a QEMU guest and under 1 s on the reference board (2026-12-20); the rest
# is room for a cold disk.
OPEN_TIMEOUT = 10.0
# Closing. The unit kills a compositor that does not answer SIGTERM after 5 s
# (TimeoutStopSec=). STOP_WAIT is how long the first request is waited for in
# place: an ordinary close takes a tenth of a second, and the dashboard comes
# back that much sooner. Past it the launcher goes on, and looks at every
# tick; every STOP_RETRY it kills what is left, STOP_TRIES times.
STOP_WAIT = 1.5
STOP_RETRY = 7.0
STOP_TRIES = 3


def socket_path(sid: str) -> Path:
    """Where the session's game finds its compositor."""
    return RUN_DIR / sid / SOCKET


def missing(prefix: Path = PREFIX, units: Path = SYSTEMD_UNITS) -> Optional[str]:
    """What this console lacks to open a compositor, or None."""
    program = prefix / "bin" / "weston"
    if not os.access(program, os.X_OK):
        return f"no compositor at {program}"
    for needed in (
        prefix / "lib" / "weston" / "mun-session.so",
        prefix / "weston.ini",
        units / UNIT.format(sid=""),
    ):
        if not needed.is_file():
            return f"no {needed}"
    return None


class DisplayLost(RuntimeError):
    """The session's compositor could not be opened, or is gone."""


@dataclass(frozen=True)
class Report:
    """A picture the compositor presented. `at` is when, in seconds of the
    launcher's own clock, within `error`; None when the compositor could not
    relate its clock to it: the picture was presented, and when is unknown.
    `published` is when it wrote the report, in the same seconds."""

    at: Optional[float]
    error: float
    published: float
    width: int
    height: int


def parse_report(text: str, sid: str) -> Optional[Report]:
    """The report of session `sid` in `text`, or None when it is not one."""
    try:
        found = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(found, dict):
        return None
    if (found.get("format"), found.get("session"), found.get("clock")) != (REPORT_FORMAT, sid, REPORT_CLOCK):
        return None

    def whole(key: str, least: int) -> Optional[int]:
        value = found.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= least else None

    published, width, height = whole("published_ns", 1), whole("width", 1), whole("height", 1)
    if published is None or width is None or height is None:
        return None
    if found.get("presented_ns") is None and found.get("error_ns") is None:
        return Report(None, 0.0, published / 1e9, width, height)
    at, error = whole("presented_ns", 1), whole("error_ns", 0)
    if at is None or error is None:
        return None
    return Report(at / 1e9, error / 1e9, published / 1e9, width, height)


@dataclass(frozen=True)
class CompositorStatus:
    """`state`: "up" (or coming up), "ended", or "unknown" when systemd did
    not say. `exited_at`: when it fell or its process ended, in systemd's
    monotonic microseconds, or None."""

    state: str
    exited_at: Optional[int] = None


Command = Callable[[List[str], float], "subprocess.CompletedProcess[str]"]


def _systemctl(arguments: List[str], timeout: float) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        ["systemctl", *arguments], capture_output=True, text=True, check=False, timeout=timeout
    )


class CompositorUnit:
    """systemd and the runtime directory, for any session."""

    def __init__(self, run_dir: Path = RUN_DIR, systemctl: Command = _systemctl):
        self.run_dir, self.systemctl = run_dir, systemctl

    def start(self, sid: str) -> None:
        """Ask for the session's compositor; raises DisplayLost when systemd refuses."""
        try:
            done = self.systemctl(["start", "--no-block", UNIT.format(sid=sid)], QUERY_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as exc:
            raise DisplayLost(f"the compositor could not be started: {exc}") from exc
        if done.returncode != 0:
            raise DisplayLost((done.stderr or done.stdout).strip() or "the compositor could not be started")

    def status(self, sid: str) -> CompositorStatus:
        try:
            done = self.systemctl(
                ["show", UNIT.format(sid=sid), "-p", "ActiveState,Job,ExecMainExitTimestampMonotonic"],
                QUERY_TIMEOUT,
            )
        except (OSError, subprocess.SubprocessError):
            return CompositorStatus("unknown")
        props = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
        active = props.get("ActiveState")
        if done.returncode != 0 or not active:
            return CompositorStatus("unknown")
        # Inactive with a job waiting: it was asked for and has not begun.
        ended = active in ("inactive", "failed") and props.get("Job", "") in ("", "0")
        stamp = props.get("ExecMainExitTimestampMonotonic", "")
        return CompositorStatus("ended" if ended else "up", int(stamp) or None if stamp.isdigit() else None)

    def report(self, sid: str, name: str) -> Optional[Report]:
        """The report `name` ("ready", "first_image") of the session, or None while there is none."""
        try:
            fd = os.open(
                self.run_dir / sid / name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
            )
        except OSError:
            return None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            return parse_report(os.read(fd, REPORT_MAX).decode("utf-8", "replace"), sid)
        except OSError:
            return None
        finally:
            os.close(fd)

    def line(self, sid: str) -> Optional[Lifeline]:
        """A connection to the session's compositor, or None when it takes none."""
        try:
            return Lifeline(self.run_dir / sid / SOCKET)
        except OSError:
            return None

    def stop(self, sid: str, wait: float = 0.0, kill: bool = False) -> None:
        """Ask for its end, waiting for it up to `wait` seconds. What came of it is status()'s to say."""
        unit = UNIT.format(sid=sid)
        try:
            if kill:
                self.systemctl(["kill", "--kill-whom=all", "--signal=SIGKILL", unit], QUERY_TIMEOUT)
            self.systemctl(["stop", unit] if wait else ["stop", "--no-block", unit], wait or QUERY_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            pass

    def forget(self, sid: str) -> None:
        """Clear what an ended compositor leaves: its failed state and its runtime directory."""
        unit = UNIT.format(sid=sid)
        for verb in (["reset-failed", unit], ["clean", "--what=runtime", unit]):
            try:
                self.systemctl(verb, QUERY_TIMEOUT)
            except (OSError, subprocess.SubprocessError):
                pass

    def sessions(self) -> List[str]:
        """The sessions whose compositor systemd still knows, in any state, or whose directory is still there."""
        prefix, suffix = UNIT.split("{sid}")
        found: Dict[str, None] = {}
        try:
            listed = self.systemctl(
                ["list-units", "--plain", "--no-legend", "--all", prefix + "*"], QUERY_TIMEOUT
            ).stdout
            for name in (line.split()[0] for line in listed.splitlines() if line.strip()):
                if name.startswith(prefix) and name.endswith(suffix):
                    found[name[len(prefix) : -len(suffix)]] = None
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            found.update((entry.name, None) for entry in self.run_dir.iterdir())
        except OSError:
            pass
        return list(found)


class SessionScreen:
    """One session's compositor, from its start to its end."""

    def __init__(self, unit: CompositorUnit, sid: str, clock: Callable[[], float]):
        self.unit, self.sid, self.clock = unit, sid, clock
        self.open_until = 0.0
        self.line: Optional[Lifeline] = None
        self.close_next: Optional[float] = None  # when to insist, once closing
        self.tries = 0

    # --- opening
    def open(self) -> None:
        """Start it; raises DisplayLost when systemd refuses."""
        self.open_until = self.clock() + OPEN_TIMEOUT
        self.unit.start(self.sid)

    def opened(self) -> Optional[Report]:
        """Its loading picture, once it is up; None while it is coming; raises
        DisplayLost when it ended first or took too long. The file alone is
        not enough: it counts while systemd says the compositor is up."""
        ready = self.unit.report(self.sid, "ready")
        state = self.unit.status(self.sid).state
        if state == "ended":
            raise DisplayLost("the compositor ended before it was ready")
        # Judged when the answer is in: asking takes time of its own.
        if self.clock() > self.open_until:
            raise DisplayLost(f"the compositor was not ready in {OPEN_TIMEOUT:.0f} s")
        if ready is None or state != "up":
            return None
        self.watch()
        return ready

    # --- open
    def watch(self) -> None:
        """From here on its fall is known at its instant. Without a
        connection (it fell this moment) there is systemd's word."""
        self.line = self.unit.line(self.sid)

    def first_image(self) -> Optional[Report]:
        return self.unit.report(self.sid, "first_image")

    def status(self) -> CompositorStatus:
        """Whether it is up, for its game. One that fell is ended here from
        that instant, though its process may still be letting go of the display."""
        told = self.unit.status(self.sid)
        if self.line is None or self.line.fell_at is None:
            return told
        fell = int(self.line.fell_at * 1e6)
        return CompositorStatus("ended", fell if told.exited_at is None else min(fell, told.exited_at))

    # --- closing
    @property
    def closing(self) -> bool:
        return self.close_next is not None

    @property
    def stuck(self) -> bool:
        """Every attempt was made, and systemd has not said that it ended."""
        return self.tries > STOP_TRIES

    def close(self) -> bool:
        """Ask for its end, or see whether it has come: True once systemd
        says that it has ended, and what it left is cleared. Until then the
        display is not free, and nothing else may take it."""
        if self.close_next is None:
            if self.line is not None:
                self.line.close()
            self.unit.stop(self.sid, wait=STOP_WAIT)
            self.close_next = self.clock() + STOP_RETRY
            self.tries = 1
        if self.unit.status(self.sid).state == "ended":
            self.unit.forget(self.sid)
            return True
        if self.clock() > self.close_next and not self.stuck:
            self.tries += 1
            if not self.stuck:
                self.unit.stop(self.sid, kill=True)
            self.close_next = self.clock() + STOP_RETRY
        return False
