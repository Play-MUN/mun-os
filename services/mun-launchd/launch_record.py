"""The launcher's durable record of each stage of a launch.

Everything else the launcher keeps about a session lives under /run and is
gone when the console loses power, which is exactly when the question "how
far did that launch get?" is asked. This record answers it: one JSON line
per stage, appended and synced to permanent storage before the launcher
goes on, so the last line of a session is the last stage it reached.

A line holds the stage, the session, the boot it happened in and the time
since that boot started (the console may have no battery-backed clock, so
the calendar time is kept too but proves nothing on its own):

    {"v": 1, "boot": "…", "up": 93.4, "at": 1797214784.2,
     "session": "s0123456789", "stage": "unit_started", …}

The stages, in order (docs/runtime.md, "Launch record"): `accepted`,
`staged`, `cache`, `shell_stopped`, `compositor_started`, `compositor_ready`,
`unit_started`, `running`, `first_image`, `result`, `stopped` (only when the
launcher ended the game), `compositor_closed` or `display_stuck`,
`shell_restored`. `cache` and the compositor's are only of a profile that has
them. A session whose last line is not `shell_restored` did not come back to the
shell under this launcher; the next launcher to start closes it with
`not_finished`, saying whether the console or only the launcher restarted.

A launch refused before it became a session (preflight.py: no display, too
hot) leaves a line too, kept apart from the sessions: it has no session and
no stage, so the walk that closes sessions never meets it, and a launcher
that does not know such lines skips them (read()). It says what was asked
for and why it was refused (LaunchRecord.refused):

    {"v": 1, "boot": "…", "up": 41.2, "at": 1797214790.5, "event": "refused",
     "attempt": {"card_id": "…", "version": "…", "where": "card", …},
     "refusal": {"code": "too_hot", "detail": "…"}}

The record is bounded: past `MAX_BYTES` the file becomes its one kept
predecessor (`.1`), so at most twice that is ever on disk. A record that
cannot be written never stops a launch: the failure is logged once per
launcher and the game starts all the same, or is refused all the same.
"""

import json
import os
import time
from pathlib import Path
from typing import Collection, Callable, Dict, List, Optional

VERSION = 1
# A stage is about 200 bytes and a session about ten of them: this holds
# over a hundred sessions in each of the two files.
MAX_BYTES = 256 * 1024
# The stage after which a session owes nothing more.
LAST_STAGE = "shell_restored"
NOT_FINISHED = "not_finished"
# The event of a launch refused before it became a session.
REFUSED = "refused"
BOOT_ID_FILE = Path("/proc/sys/kernel/random/boot_id")


def boot_id() -> str:
    """This boot's identity, or "" where the kernel does not give one."""
    try:
        return BOOT_ID_FILE.read_text().strip()
    except OSError:
        return ""


def since_boot() -> float:
    """Seconds since the console started, counting time spent suspended."""
    clock = getattr(time, "CLOCK_BOOTTIME", None)
    return time.clock_gettime(clock) if clock is not None else time.monotonic()


def read(path: Path) -> List[dict]:
    """The stages in `path`, oldest first. A line that is not a JSON object
    is skipped: power lost during an append leaves at most one, the last,
    and the next append starts on a line of its own (LaunchRecord._append).
    Lines end at LF alone: a title may hold characters that str.splitlines()
    would also break at, such as U+2028, which JSON keeps as they are."""
    return [entry for entry in _objects(path)
            if isinstance(entry.get("session"), str) and isinstance(entry.get("stage"), str)]


def read_refused(path: Path) -> List[dict]:
    """The launches refused before they became sessions in `path`, oldest
    first, read the way read() reads the stages."""
    return [entry for entry in _objects(path)
            if entry.get("event") == REFUSED and isinstance(entry.get("attempt"), dict)]


def _objects(path: Path) -> List[dict]:
    objects: List[dict] = []
    try:
        lines = path.read_text(errors="replace").split("\n")
    except OSError:
        return objects
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            objects.append(entry)
    return objects


class LaunchRecord:
    """Appends stages to the record at `path`; with no path it keeps nothing."""

    def __init__(self, path: Optional[Path], *, boot: Optional[str] = None, max_bytes: int = MAX_BYTES,
                 uptime: Callable[[], float] = since_boot, wall: Callable[[], float] = time.time,
                 log: Callable[[str], None] = lambda message: None):
        self.path = path
        self.boot = boot_id() if boot is None else boot
        self.max_bytes = max_bytes
        self.uptime, self.wall, self.log = uptime, wall, log
        self._failed = False

    @property
    def previous(self) -> Optional[Path]:
        return _predecessor(self.path) if self.path else None

    def stage(self, session: str, stage: str, **detail) -> None:
        """Append one stage and sync it. Never raises."""
        entry = {"session": session, "stage": stage}
        entry.update({key: value for key, value in detail.items() if value is not None})
        self._write(entry)

    def refused(self, attempt: dict, code: str, detail: Optional[str] = None) -> None:
        """Append a launch refused before it became a session and sync it:
        `attempt` is what was asked for, `code` and `detail` the refusal.
        Never raises: a refusal is answered the same whether or not it could
        be kept."""
        refusal = {"code": code, "detail": detail}
        self._write({"event": REFUSED, "attempt": {key: value for key, value in attempt.items() if value is not None},
                     "refusal": {key: value for key, value in refusal.items() if value is not None}})

    def entries(self) -> List[dict]:
        """Every kept stage, oldest first."""
        if self.path is None:
            return []
        return read(_predecessor(self.path)) + read(self.path)

    def refusals(self) -> List[dict]:
        """Every kept launch refused before it became a session, oldest
        first. Nothing that closes or tells about sessions reads them."""
        if self.path is None:
            return []
        return read_refused(_predecessor(self.path)) + read_refused(self.path)

    def unfinished(self) -> Dict[str, dict]:
        """The last stage of each session that never reached the shell again
        and was not closed by a later launcher, by session id."""
        last: Dict[str, dict] = {}
        for entry in self.entries():
            last[entry["session"]] = entry
        return {sid: entry for sid, entry in last.items() if entry["stage"] not in (LAST_STAGE, NOT_FINISHED)}

    def close_unfinished(self, keep: Collection[str] = ()) -> Dict[str, dict]:
        """Close every unfinished session but those in `keep` (one this launcher
        took over, or whose game has not ended yet) with a `not_finished` stage that names the
        last stage it reached and what restarted. Returns what was closed:
        the last stage of each, as unfinished() gives it."""
        closed = {sid: entry for sid, entry in self.unfinished().items() if sid not in keep}
        for sid, entry in closed.items():
            cause = "launcher_restarted" if self.boot and entry.get("boot") == self.boot else "console_restarted"
            self.stage(sid, NOT_FINISHED, last_stage=entry["stage"], cause=cause)
        return closed

    def _write(self, fields: dict) -> None:
        path = self.path
        if path is None:
            return
        try:
            entry = {"v": VERSION, "boot": self.boot, "up": round(self.uptime(), 3), "at": round(self.wall(), 3)}
            entry.update(fields)
            self._rotate(path)
            _append(path, json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
        except (OSError, TypeError, ValueError) as exc:
            if not self._failed:
                self._failed = True
                self.log(f"warning: the launch record {self.path} could not be written: {exc}")

    def _rotate(self, path: Path) -> None:
        try:
            if path.stat().st_size < self.max_bytes:
                return
        except FileNotFoundError:
            return
        os.replace(path, _predecessor(path))
        _sync_directory(path)


def _predecessor(path: Path) -> Path:
    """The one earlier file kept beside the record at `path`."""
    return path.with_name(path.name + ".1")


def _append(path: Path, line: str) -> None:
    created = not path.exists()
    # Read as well as write: the last byte says whether the file ends on
    # a line cut short (power lost during an append). The next stage then
    # starts on a new line; written onto the end of that one, it would be
    # lost with it, and a session it closes would be closed again by
    # every launcher after.
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o640)
    try:
        end = os.lseek(fd, 0, os.SEEK_END)
        data = line.encode()
        if end and os.pread(fd, 1, end - 1) != b"\n":
            data = b"\n" + data
        _write_whole(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    if created:
        # A new file is only as durable as its directory entry.
        _sync_directory(path)


def _sync_directory(path: Path) -> None:
    fd = os.open(path.parent, os.O_RDONLY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_whole(fd: int, data: bytes) -> None:
    """Write all of `data`: a write may take less than it was given. One
    that takes nothing would never finish, and is a failure."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("the launch record took no more bytes")
        view = view[written:]
