"""The save directory of one session (docs/saves.md): games that write
their own save files.

The console keeps a snapshot only at an instant it can show to be a save
point: the game is frozen, no process of the game holds a unit open for
writing (or mapped shared and writable), and every unit passes its
completeness check. Quiet time proves nothing and is never used.

`DirectorySync` is the whole of it for one session: the save restored
before the game starts, the watch on the directory, the captures, the
payload handed to the card service, what is kept in the session's
private directory for a launcher that adopts it, and what the player is
told. It is given the session's paths, the runner that freezes the game,
the function that sends a payload and the journal; it never reaches the
card service or the session manager itself. What a unit may be is
`save_units.py`."""
import base64
import calendar
import ctypes
import fcntl
import fnmatch
import hashlib
import json
import os
import stat as statmod
import struct
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Protocol, Set

from launch_frames import parse_envelope
from save_units import (INFLATING_CHECKS, MAX_UNIT_FILES, SAVE_FORMATS, _SEGMENT, card_naming, inflate_limit, inflate_share,
                        unit_check)

IN_MODIFY, IN_CLOSE_WRITE = 0x2, 0x8
IN_MOVED_FROM, IN_MOVED_TO, IN_CREATE, IN_DELETE = 0x40, 0x80, 0x100, 0x200
IN_DELETE_SELF, IN_MOVE_SELF, IN_Q_OVERFLOW, IN_IGNORED, IN_ISDIR = 0x400, 0x800, 0x4000, 0x8000, 0x40000000
IN_NONBLOCK, IN_CLOEXEC, IN_ONLYDIR = 0o4000, 0o2000000, 0x01000000
# IN_MODIFY marks a unit changed (a crash may leave it torn with no clean close
# to trigger on); only a close after writing or a rename into place triggers.
WATCH_MASK = (IN_MODIFY | IN_CLOSE_WRITE | IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO
              | IN_DELETE_SELF | IN_MOVE_SELF)
DIRECTORY_SAVE_SCHEMA = 1
# Why a capture was given up when no read lease can be taken at all, and what
# the session's result then carries: unlike a writer in the middle, whose
# close brings the next save point, nothing can be copied while the game runs.
NO_LEASE = "open files cannot be checked (no read lease)"
# Answers to a directory save that say nothing of it was written: it never
# left the console (`save_failed`, `no_session`), or the card service
# refused it before writing because another write was under way
# (`save_busy`) or because the card no longer held what it was prepared
# over (`save_changed`). After any other failure the card may hold the
# save or not (DirectorySync.card_known).
NOTHING_WRITTEN = frozenset({"save_failed", "no_session", "save_busy", "save_changed"})
# How many payloads that could not be removed a session may leave in its
# directory before it prepares no further one (DirectorySync._write). Each
# is at most one save of the card's size, and the directory is in RAM.
STALE_PAYLOADS_MAX = 2
# The most files a session has beside its record, of whatever kind and
# however they came to stay: payloads in doubt under any name, payloads that
# could not be removed, and the one being prepared or sent. A payload is
# prepared only below it (DirectorySync._write), and no file is made in the
# session's directory any other way, so it holds for every combination of
# those. Each file is at most one payload, and the directory is in RAM beside
# the staged game and the game's own directory: with the record that makes
# five payloads of the largest save a card may declare, which fit in the
# launch store together with the largest game that is staged and that save in
# the game's directory; six would not.
KEPT_PAYLOADS_MAX = 4
# Added to a payload's name while it is being written (DirectorySync._write).
PAYLOAD_UNFINISHED = ".tmp"
# How many payloads that may be on the card unanswered a session keeps
# apart, each readable for what it carried. One more than that and they are
# no longer told apart (DirectorySync._set_aside): what the card may hold
# is then not known, to this launcher or to any that adopts the session.
UNANSWERED_APART_MAX = 2
SAVE_UNVERIFIED = {"code": "save_unverified",
                   "message": "No se pudo comprobar si el juego estaba escribiendo sus partidas, y no se copiaron mientras se jugaba"}
# Why nothing was written while what the card holds was in doubt and the card
# service did not say what it holds (DirectorySync._told): the card's save
# is left as it was, and the player is told.
CARD_UNVERIFIED = {"code": "card_unverified",
                   "message": "No se pudo comprobar qué guarda la tarjeta; su partida se conservó sin cambios"}


class Inotify:
    """The three libc calls inotify needs, through ctypes (no dependency)."""

    def __init__(self):
        self._libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self._libc.inotify_init1(IN_NONBLOCK | IN_CLOEXEC)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1 failed")

    def add(self, path: Path) -> int:
        wd = self._libc.inotify_add_watch(self.fd, os.fsencode(str(path)), WATCH_MASK | IN_ONLYDIR)
        if wd < 0:
            raise OSError(ctypes.get_errno(), f"inotify_add_watch {path} failed")
        return wd

    def read(self) -> List[tuple]:
        """Every queued event as (mask, name); never blocks."""
        events: List[tuple] = []
        while True:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                return events
            offset = 0
            while offset + 16 <= len(data):
                _wd, mask, _cookie, length = struct.unpack_from("iIII", data, offset)
                name = data[offset + 16:offset + 16 + length].split(b"\0", 1)[0].decode("utf-8", "replace")
                events.append((mask, name))
                offset += 16 + length

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


def read_lease(fd: int) -> Optional[bool]:
    """Take a read lease on `fd` (opened read-only): the kernel grants it only
    when no process holds the file open for writing, and a shared writable
    mapping keeps it open for writing even after its descriptor is closed.
    True: no writer (the lease is held until the descriptor is closed).
    False: a writer. None: leases cannot be taken here (no CAP_LEASE, a file
    system without leases), which is no proof either way."""
    try:
        fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_RDLCK)
    except BlockingIOError:
        return False
    except OSError:
        return None
    return True


def _payload_bytes(snapshot: Dict[str, bytes], carried: List[str], captured_at: float, restored: bool = False) -> bytes:
    payload: Dict[str, object] = {"captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(captured_at)),
               "files": [{"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                          "data": base64.b64encode(data).decode("ascii")} for name, data in sorted(snapshot.items())],
               "carried": sorted(carried)}
    if restored:
        payload["restored"] = True    # the launcher's own record only: what the card held at the start
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _unit_marks(files: Dict[str, bytes]) -> Dict[str, bytes]:
    """What a save carried, unit by unit, as a digest of each: enough to tell
    whether two saves agree on a unit without keeping the bytes of both."""
    return {name: hashlib.sha256(data).digest() for name, data in files.items()}


@dataclass(frozen=True)
class SaveDirectory:
    """Paths and game credentials fixed for one session, including after adoption."""
    sid: str
    dest: Path
    uid: int
    gid: int


@dataclass(frozen=True)
class CapturePlatform:
    """OS operations used to capture files and the owner of the private sync directory."""
    wall: Callable[[], float] = time.time
    inotify_factory: Callable[[], Inotify] = Inotify
    root_ids: tuple[int, int] = (0, 0)
    lease: Callable[[int], Optional[bool]] = read_lease


class GameHost(Protocol):
    """What a capture asks of whoever runs the game: every process of the
    session stopped where it is, and let go on."""

    def freeze(self, sid: str) -> bool: ...

    def thaw(self, sid: str) -> None: ...


# The reasons a session ends for without its card shown to be in the slot:
# the card was taken out, the card service was lost, or the card in the
# slot could not be shown to be the session's edition. Nothing more is
# written for such a session, and progress the card has not confirmed is
# told as lost or unconfirmed.
CARD_NOT_HELD = ("card_removed", "reader_lost", "edition_unverified")


class DirectorySync:
    """The save directory of one session (docs/saves.md).

    `prepare()` restores the card's save into the directory and starts the
    watch before the game exists (`resume()` does the same for a session
    adopted after a launcher restart); `poll()` runs from the launcher's tick
    and captures after a unit was closed for writing; `final()` captures once
    the game has stopped. `summary()` is what the player is told.

    `host` freezes and thaws the unit; `sender(path, size, sha256, base,
    done)` hands one payload file to the card service, with the units it
    was prepared over (`base`: each name and its SHA-256, what the card
    service writes it over and nothing else), and calls `done(outcome)` on
    the launcher's loop; `asker(done)` asks the card service which units
    the card holds of this session's save and calls `done(outcome)` the
    same way. Everything else runs on that loop too. `log` writes one line
    of the launcher's journal."""

    def __init__(self, directory: SaveDirectory, spec: dict, host: GameHost,
                 sender: Callable[[Path, int, str, Dict[str, str], Callable[[dict], None]], None],
                 *, asker: Callable[[Callable[[dict], None]], None],
                 platform: Optional[CapturePlatform] = None, log: Callable[[str], None]):
        ops = platform if platform is not None else CapturePlatform()
        self.log = log
        self.sid, self.spec, self.dest = directory.sid, spec, directory.dest
        self.uid, self.gid = directory.uid, directory.gid
        self.root_ids, self.lease = ops.root_ids, ops.lease
        self.host, self.sender, self.asker = host, sender, asker
        self.wall, self.inotify_factory = ops.wall, ops.inotify_factory
        self.patterns = list(zip(spec["units"], spec["checks"]))
        self.max_bytes = int(spec["max_bytes"])
        self.inflate_limit = inflate_limit(self.max_bytes)
        self.sync_dir = self.dest / "sync"
        self.dir_fd = -1
        self.watch: Optional["Inotify"] = None
        self.event_gen = 0          # bumped by every change to a unit name
        self.synced_gen = 0         # event_gen the card is known to hold
        self.pending = False        # a unit was closed for writing since the last capture
        self.in_flight: Optional[dict] = None
        self.last_synced: Dict[str, bytes] = {}   # what the card holds, as far as this session knows
        self.last_ok_at: Optional[float] = None     # this session's last confirmed write
        self.card_saved_at: Optional[float] = None  # when the save restored at the start was written
        self.last_error: Optional[dict] = None
        # A write was sent and never answered, and none has been confirmed
        # since: what the card holds of this session is not known, whatever
        # a later attempt is told (a refusal of the same contents does not
        # make the unanswered write a failed one).
        self.unanswered = False
        # What the writes left unanswered carried, and whether a later
        # attempt with other contents was refused since: any of the first
        # may be on the card, the second is known not to be (summary()).
        # One snapshot for each payload kept apart (`evidence`), whoever
        # sent it, this launcher or one before it, in no order the files
        # can tell; None when what they carried is not all known: one of
        # them cannot be read back, or there were more than are kept apart
        # (`others.json`). Never more than UNANSWERED_APART_MAX.
        # `newer_refused` is about the last capture and no other: each
        # capture starts without it (_attempt) and says it only of what it
        # held itself (_not_written).
        self.unanswered_snapshots: Optional[List[Dict[str, bytes]]] = None
        self.newer_refused = False
        # Whether `last_synced` is known to be what the card holds. It is
        # after a restore and after a confirmed write; it is not once a
        # write may have been made without this session learning of it
        # (no answer, or a failure that is not a refusal before writing):
        # until the next confirmed write nothing is skipped as "already
        # on the card", or a game that went back to the state last
        # confirmed would leave the unknown write as its save. Kept in the
        # session's directory too (_in_doubt): a launcher that adopts the
        # session after a restart must not take the record of the last
        # confirmed write for what the card holds.
        self.card_known = True
        # The files in the session's directory that say so to a launcher
        # adopting it: the payload of the write in doubt, under a witness
        # name or, when it could not be renamed, where it was written.
        # Never empty while a write is in doubt: such a payload is removed
        # only once a newer one stands in its place or a later write was
        # confirmed and recorded.
        self.evidence: List[Path] = []
        # What the card holds of this session's save, unit by unit
        # (_unit_marks), as the card service said when asked (_ask), while
        # `card_known` is not: what a unit missing from the game's
        # directory is carried from, and what the next write is made over.
        # None until it has answered, and again once this session sends
        # anything that may change it. `asking` while a question is out.
        self.on_card: Optional[Dict[str, bytes]] = None
        self.asking = False
        # A capture made while that was not known: its event generation and
        # the units the game had in place, completed once the card service
        # has answered (_told).
        self.captured: Optional[tuple] = None
        # A save was refused as made over other units than the card holds
        # (`save_changed`) and its save point captured again at once: a
        # second such refusal waits for the next save point, or the last
        # capture, so that a card service that refuses so again and again
        # is not asked without end. Until a write is confirmed.
        self.changed_again = False
        # The payload of a write that was confirmed and could not take the
        # record's place (_written): the card holds it, this launcher
        # knows it, and one adopting the session would read the older
        # record. Tried again at every tick (_record_again).
        self.unrecorded: Optional[Path] = None
        # Payloads that say nothing more and could not be removed. Tried
        # again at every later chance; while as many as the bound stay, no
        # further payload is prepared (_write).
        self.stale: List[Path] = []
        # Why a session adopted does not know yet what its directory keeps
        # (resume()): the record of the last save written could not be
        # read, or the listing could not be opened or read to its end.
        # Until both can, nothing is captured and nothing is called saved.
        self.unlisted: Optional[str] = None
        self.lost: Optional[str] = None           # the directory itself was moved or deleted
        self.carried: List[str] = []
        self.omitted: List[str] = []
        self.restore: dict = {"state": "none"}
        self.sequence = 0
        self.frozen_ms: Optional[int] = None     # the last capture's freeze, freeze to thaw
        self._final_done: Optional[Callable[[], None]] = None
        self._final_write = True
        self._final_captured = False

    def unit_pattern(self, name: str) -> Optional[str]:
        """The check for a file name that is a unit, or None."""
        for pattern, check in self.patterns:
            if fnmatch.fnmatchcase(name, pattern):
                return check
        return None

    # --- start -------------------------------------------------------------
    def prepare(self, envelope_path: Path, staged_save: Optional[dict]) -> None:
        """Before the game runs: create the directory, restore the card's save, watch.
        `envelope_path` is `work/<name>` as staged by the card service."""
        self.sync_dir.mkdir(mode=0o700)
        os.chown(self.sync_dir, *self.root_ids)
        work_fd = self._walk(self.dest, ["work"], create=False)
        try:
            self.dir_fd = self._walk(work_fd, self.spec["directory"].split("/"), create=True)
            self._restore(work_fd, envelope_path.name, staged_save or {})
        finally:
            os.close(work_fd)
        self._keep_synced(_payload_bytes(self.last_synced, [], self.wall(), restored=True))
        self._start_watch()

    def resume(self) -> None:
        """A session adopted after a launcher restart: nothing to restore; what
        the card holds is the last snapshot the previous launcher saw written.
        Captures work at once: the writer check does not depend on history.
        Raises OSError if any component of the directory is no longer a plain
        directory (the game may have replaced one while no launcher watched)."""
        self.dir_fd = self._walk(self.dest, ["work"] + self.spec["directory"].split("/"), create=False)
        self.restore = {"state": "adopted"}
        self._take_stock()
        self._start_watch()
        self.event_gen, self.pending = 1, True   # closes before the restart went unseen

    def _take_stock(self) -> bool:
        """What the previous launcher left in the session's directory, read
        once and whole; False while it cannot be. A listing that fails says
        nothing, least of all that no write is in doubt: the record of the
        last confirmed write is then no ground to skip a write, to number
        a payload or to say saved, and the listing is tried again at every
        tick and before the last capture (poll(), _final_step()).

        The record itself is read first, and on the same terms. It is what
        a unit missing from the game's directory, or incomplete in it, is
        carried from: a snapshot taken without it would be written as the
        whole save and drop every unit the game did not have in place at
        that instant. So a record that cannot be read is not an empty
        one, and nothing is captured on it."""
        try:
            self.last_synced, restored = self._load_synced()
            if not restored:
                self.last_ok_at = os.stat(self.sync_dir / "synced.json").st_mtime
        except (OSError, ValueError) as exc:
            if self.unlisted is None:
                self.log(f"session {self.sid}: the record of the last save written could not be read ({exc}); "
                         "nothing is captured until it can")
            self.unlisted = f"synced.json: {exc}"
            return False
        try:
            with os.scandir(self.sync_dir) as entries:
                names = {entry.name for entry in entries if entry.is_file(follow_symlinks=False)}
        except OSError as exc:
            if self.unlisted is None:
                self.log(f"session {self.sid}: the saves kept for this session could not be listed ({exc}); "
                         "nothing is captured until they can")
            self.unlisted = str(exc)
            return False
        self.unlisted = None
        # What the previous launcher did not know of the card, this one does
        # not either: the witness it left (_in_doubt), or a payload still
        # where it was written, which is a write whose answer died with it
        # (or one whose witness could not be made). With no witness the
        # newest payload becomes it, in one rename; it is never removed for
        # the sake of tidiness, so a launcher dying here, or a third one
        # after it, finds the doubt too. Unknown, the record of the last
        # confirmed write still serves to carry a unit, never to skip a
        # write or to say saved.
        self.evidence = [self.sync_dir / f"{kind}.json" for kind in self.WITNESSES if f"{kind}.json" in names]
        # A payload still being prepared when the previous launcher stopped
        # was never handed to the card service: it is no witness of
        # anything, and goes (counted, if it cannot).
        unfinished = sorted(self._leftover_payloads(names, PAYLOAD_UNFINISHED))
        for _, path in unfinished:
            self._remove(path)
        leftovers = sorted(self._leftover_payloads(names))
        # Numbered on from the last one, finished or not: a payload kept
        # where it was written is never written over.
        self.sequence = max([number for number, _ in unfinished + leftovers], default=0)
        # A payload under its own name beside a witness, of any kind,
        # was sent after it and never answered, or is an older one that
        # could not be removed: a number says nothing against a witness,
        # which has none. Neither takes the other's place, and what a
        # launcher before this one could not tell apart, this one cannot
        # either: every one of them stays in the directory, apart while
        # they are few and set aside under one name beyond that, so that
        # the launcher after this one knows as much. What those kept apart
        # carried is read back before anything is renamed or removed: a
        # later attempt refused is told from them by its files, whenever
        # each was captured.
        named = [path for path in self.evidence if path.name == "unanswered.json"]
        others = [path for path in self.evidence if path.name == "others.json"]
        numbered = [path for _, path in leftovers]
        if numbered and not self.evidence:
            self._in_doubt("unanswered", numbered.pop())
        self.evidence.extend(numbered)
        every_one_apart = self._set_aside() and not others
        # The unanswered writes kept apart are read back once each, under
        # the names they have now.
        apart = [self._read_back(path) for path in self.evidence
                 if path.name == "unanswered.json" or path.name.startswith("payload-")]
        if self.evidence:
            self.card_known = False
        if named or others or leftovers:
            self.unanswered, self.newer_refused = True, False
            known = [files for files in apart if files is not None]
            self.unanswered_snapshots = known if every_one_apart and len(known) == len(apart) else None
        return True

    def _walk(self, start, parts: List[str], create: bool) -> int:
        """A descriptor for `start`/`parts`, resolved one component at a time
        without following a link, each step relative to the descriptor of the
        step before. The game owns `work/` and everything below it, so any
        component may have been replaced by a link or a file; that is ELOOP or
        ENOTDIR here, never a path outside the session. `start` is the
        session directory (root-owned, not writable by the game) or a
        descriptor already obtained this way. With `create`, missing
        components are made and every one is given to the game user."""
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(start, flags) if not isinstance(start, int) else os.dup(start)
        try:
            for part in parts:
                if create:
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                step = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = step
                if create:
                    os.fchown(fd, self.uid, self.gid)
        except BaseException:
            os.close(fd)
            raise
        return fd

    def _start_watch(self) -> None:
        # Watch the directory the descriptor holds, not a path: /proc/self/fd/N
        # resolves to that very inode, so a component replaced after the walk
        # cannot redirect the watch.
        self.watch = self.inotify_factory()
        self.watch.add(Path(f"/proc/self/fd/{self.dir_fd}"))

    def _restore(self, work_fd: int, envelope_name: str, staged: dict) -> None:
        try:
            if staged.get("present") and not staged.get("copied"):
                error = staged.get("error") or {}
                self.restore = {"state": "damaged", "detail": error.get("detail") or error.get("message") or "no se pudo leer"}
                return
            try:
                fd = os.open(envelope_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=work_fd)
            except FileNotFoundError:
                return
            with os.fdopen(fd, "rb") as handle:
                raw = handle.read(self.max_bytes * 2 + 256 * 1024)
            problem, files, document = self._check_envelope(raw)
            recovered = bool(document.get("recovered_from"))
            if problem:
                self.restore = {"state": "damaged", "detail": problem}
                self.log(f"session {self.sid}: the card's save was refused: {problem}")
                return
            for name, data in sorted(files.items()):
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                             dir_fd=self.dir_fd)
                try:
                    _write_all(fd, data)
                    os.fchown(fd, self.uid, self.gid)
                finally:
                    os.close(fd)
            self.last_synced = dict(files)
            try:
                self.card_saved_at = float(calendar.timegm(time.strptime(document.get("saved_at", ""), "%Y-%m-%dT%H:%M:%SZ")))
            except (TypeError, ValueError):
                self.card_saved_at = None
            self.restore = {"state": "recovered" if recovered else "restored", "units": len(files)}
            self.log(f"session {self.sid}: restored {len(files)} save unit(s) into {self.spec['directory']}"
                + (" from the previous copy" if recovered else ""))
        finally:
            try:
                os.unlink(envelope_name, dir_fd=work_fd)
            except FileNotFoundError:
                pass

    def _check_envelope(self, raw: bytes) -> "tuple[Optional[str], Dict[str, bytes], dict]":
        """Refuse the whole envelope for any flaw; nothing is unpacked outside the directory."""
        try:
            document = parse_envelope(raw)
        except ValueError:
            return "no es JSON", {}, {}
        if not isinstance(document, dict) or document.get("format") not in SAVE_FORMATS.values():
            return "no es una partida de la consola", {}, {}
        if document.get("format") != SAVE_FORMATS[card_naming(self.spec)]:
            return f"es una partida {document.get('format')} y esta tarjeta guarda {SAVE_FORMATS[card_naming(self.spec)]}", {}, {}
        if document.get("game") != self.spec.get("card_id"):
            return "la partida es de otro juego", {}, {}
        if document.get("payload_kind") != "files" or document.get("schema") != DIRECTORY_SAVE_SCHEMA:
            return "no es una partida de carpeta de esta versión", {}, {}
        problem, files = self._check_files(document.get("payload"))
        return problem, files, document

    def _check_files(self, payload: object) -> "tuple[Optional[str], Dict[str, bytes]]":
        if not isinstance(payload, dict) or not isinstance(payload.get("files"), list) \
                or len(payload["files"]) > MAX_UNIT_FILES:
            return "partida sin lista de archivos válida", {}
        files: Dict[str, bytes] = {}
        total = 0
        share = inflate_share(self.inflate_limit, sum(
            1 for entry in payload["files"]
            if isinstance(entry, dict) and isinstance(entry.get("path"), str)
            and self.unit_pattern(entry["path"]) in INFLATING_CHECKS))
        for entry in payload["files"]:
            name = entry.get("path") if isinstance(entry, dict) else None
            if not isinstance(name, str) or not _SEGMENT.fullmatch(name) or name in (".", "..") or name in files:
                return f"nombre no permitido: {str(name)[:40]}", {}
            check = self.unit_pattern(name)
            if check is None:
                return f"{name} no es un archivo de partida declarado", {}
            try:
                data = base64.b64decode(entry.get("data", ""), validate=True)
            except (ValueError, TypeError):
                return f"{name}: datos no válidos", {}
            total += len(data)
            if total > self.max_bytes:
                return "la partida supera el tamaño declarado", {}
            if len(data) != entry.get("size") or hashlib.sha256(data).hexdigest() != entry.get("sha256"):
                return f"{name}: tamaño o huella no coinciden", {}
            problem = unit_check(check, data, share)
            if problem:
                return f"{name}: {problem}", {}
            files[name] = data
        return None, files

    def _keep_synced(self, raw: bytes, source: Optional[Path] = None) -> None:
        """Remember what the card holds (root-only, in RAM) for a launcher restart."""
        target = self.sync_dir / "synced.json"
        if source is not None:
            os.replace(source, target)
            return
        tmp = self.sync_dir / "synced.json.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            _write_all(fd, raw)
        finally:
            os.close(fd)
        os.replace(tmp, target)

    # The names a payload in doubt is kept under: a write sent and not
    # answered, one that failed in the writing, and one of the unanswered
    # writes that were more than are kept apart (_set_aside).
    WITNESSES = ("unanswered", "failed", "others")

    def _in_doubt(self, kind: str, payload: Path) -> None:
        """What the card holds is not known: `payload` is the write that may
        or may not be on it ("unanswered": sent and not answered; "failed":
        it failed in the writing). In memory, and for a launcher that
        adopts the session: the payload itself is kept as the witness, by
        renaming it. Nothing new is written, so there is nothing a full
        directory can refuse; if even the rename fails, the payload stays
        where it is, which says the same. Either way it stands before any
        earlier witness is removed: stopped between any two steps, or
        refused at any of them, the files still say unknown."""
        self.card_known, self.on_card = False, None
        self.unrecorded = None
        witness = self.sync_dir / f"{kind}.json"
        try:
            os.replace(payload, witness)
        except OSError as exc:
            self.log(f"session {self.sid}: the save in doubt is kept where it was written ({exc})")
            witness = payload
        earlier, self.evidence = [path for path in self.evidence if path != witness], [witness]
        for path in earlier:
            self._remove(path)

    def _set_aside(self, apart: int = UNANSWERED_APART_MAX) -> bool:
        """Keep apart no more payloads that may be on the card unanswered
        than UNANSWERED_APART_MAX: the witness and the newest under their
        own names. Whether all of them still are. The older ones beyond
        that go, but not without a trace: one of them is kept as
        `others.json`, which says to this launcher and to any after it
        that the card may hold something none of the payloads kept apart
        carried. A rename, like every witness: nothing new is written.
        If it fails they all stay where they are, counted with what
        cannot be removed, and say the same by being there. `apart` is
        how many stay under their own names: fewer when room is made for
        another payload (_write)."""
        numbered = sorted((int(path.name[len("payload-"):-len(".json")]), path)
                          for path in self.evidence if path.name.startswith("payload-"))
        named = sum(1 for path in self.evidence if path.name == "unanswered.json")
        excess = [path for _, path in numbered[:max(0, len(numbered) + named - apart)]]
        if not excess:
            return True
        marker = self.sync_dir / "others.json"
        try:
            os.replace(excess[-1], marker)
        except OSError as exc:
            self.log(f"session {self.sid}: an earlier save in doubt is kept where it was written ({exc})")
            self.stale.extend(path for path in excess if path not in self.stale)
            return False
        self.evidence = [path for path in self.evidence if path not in excess and path != marker] + [marker]
        for path in excess[:-1]:
            self._remove(path)
        return False

    def _kept(self) -> int:
        """The files this session has beside its record."""
        return len(set(self.evidence).union(self.stale))

    def _read_back(self, payload: Path) -> Optional[Dict[str, bytes]]:
        """The files of a write that may have been sent, from the payload
        kept, or None when they cannot be read whole: then what it carried
        is not known, and nothing is said to differ from it."""
        try:
            with open(payload, "rb") as handle:
                raw = handle.read(self.max_bytes * 2 + 256 * 1024)
            problem, files = self._check_files(json.loads(raw))
        except (OSError, ValueError) as exc:
            problem, files = str(exc), {}
        if problem:
            self.log(f"session {self.sid}: the save left unanswered cannot be read back ({problem}); what it held is not known")
            return None
        return files

    def _settled(self) -> None:
        """A write was confirmed and is the record of what the card holds:
        nothing is in doubt any more."""
        self.card_known = True
        self.unrecorded = None
        earlier, self.evidence = self.evidence, []
        for path in earlier:
            self._remove(path)
        self._clear_stale()

    def _record_again(self) -> None:
        """Another try at keeping the record of a write that was confirmed
        (`unrecorded`). While it cannot be kept, a launcher adopting the
        session finds an older record beside this payload and cannot tell
        which of the two the card holds."""
        if self.unrecorded is None:
            return
        try:
            self._keep_synced(b"", source=self.unrecorded)
        except OSError:
            return
        self.log(f"session {self.sid}: the record of the last save is kept now")
        self._settled()

    def _copies(self, wanted: Dict[str, bytes]) -> Dict[str, bytes]:
        """Of the units the card holds and a capture needs (`wanted`: each
        name and its digest), the bytes this session keeps of each with that
        digest: the record, the unanswered writes in memory, then each
        payload kept in its directory, read back one at a time and only
        while some unit is still wanted. A unit with no copy is not in the
        answer: it cannot be carried. A payload that cannot be read is said
        in the journal (_read_back) and tried again at the next capture."""
        found: Dict[str, bytes] = {}

        def take(files: Optional[Dict[str, bytes]]) -> None:
            for name, data in (files or {}).items():
                if name in wanted and name not in found and hashlib.sha256(data).digest() == wanted[name]:
                    found[name] = data
        take(self.last_synced)
        for files in self.unanswered_snapshots or []:
            take(files)
        for path in self.evidence:
            if len(found) == len(wanted):
                break
            take(self._read_back(path))
        return found

    def _card_unknown(self) -> bool:
        """Whether a capture must wait for the card service to say what the
        card holds: a write is in doubt and it has not said since."""
        return not self.card_known and self.on_card is None

    def _ask(self) -> None:
        """Ask the card service which units the card holds of this
        session's save (`asker`). The answer comes back to _told, on the
        launcher's loop; one question at a time."""
        self.asking = True
        try:
            self.asker(self._told)
        except Exception as exc:  # noqa: BLE001 - nothing was asked, and no answer will come back
            self._told({"ok": False, "error": {"code": "save_failed", "message": "No se pudo hablar con el lector de tarjetas",
                                               "detail": str(exc)}})

    def _told(self, outcome: dict) -> None:
        """The card service's answer to _ask. With the units the card holds,
        the capture kept for it is completed from them and written. Without
        them nothing is written over the card's save, the player is told
        why, and the next save point, or the last capture, asks again."""
        if not self.asking:
            return                        # given up (abandon())
        self.asking = False
        captured, self.captured = self.captured, None
        units = outcome.get("units") if outcome.get("ok") else None
        marks = self._marks(units)
        if marks is not None:
            self.on_card = marks
            self.log(f"session {self.sid}: the card holds {len(marks)} unit(s) of this save")
            if captured is not None:
                try:
                    self._compose(*captured)
                except Exception as exc:  # noqa: BLE001 - whatever it is, it is this capture's failure
                    self.last_error = {"code": "save_failed", "message": "No se pudieron leer los archivos de partida",
                                       "detail": str(exc)}
                    self.log(f"session {self.sid}: save capture failed: {exc}"
                             + ("" if isinstance(exc, OSError) else "\n" + traceback.format_exc().rstrip()))
        else:
            error = outcome.get("error") or {}
            detail = error.get("detail") or error.get("message") or (error.get("code") or "respuesta no válida")
            self.last_error = dict(CARD_UNVERIFIED, detail=str(detail)[:200])
            self.newer_refused = captured is not None and self._other_than_unanswered(captured[1])
            self.log(f"session {self.sid}: the card service did not say what the card holds ({error.get('code')}); "
                     "nothing is written over it")
        if self._final_done is not None and self.in_flight is None:
            self._final_step()

    def _other_than_unanswered(self, found: Dict[str, Optional[bytes]]) -> bool:
        """Whether a capture that was not written is, as far as can be told
        without what the card holds, other contents than every write left
        unanswered: a unit the game had complete that each of them lacks or
        carried with other bytes. Units it did not have complete would have
        come from the card, and say nothing either way (_not_written)."""
        if not self.unanswered or self.unanswered_snapshots is None:
            return False
        share = inflate_share(self.inflate_limit, sum(1 for name in found if self.unit_pattern(name) in INFLATING_CHECKS))
        own = {name: data for name, data in found.items()
               if data is not None and unit_check(self.unit_pattern(name) or "any", data, share) is None}
        return bool(own) and all(any(files.get(name) != data for name, data in own.items())
                                 for files in self.unanswered_snapshots)

    def _marks(self, units: object) -> Optional[Dict[str, bytes]]:
        """The units of an answer to _ask as digests, or None when the answer
        is not a list this card's save could hold: unit names, within the
        card service's ceiling, each with a SHA-256."""
        if not isinstance(units, dict) or len(units) > MAX_UNIT_FILES:
            return None
        marks: Dict[str, bytes] = {}
        for name, digest in units.items():
            if not isinstance(name, str) or self.unit_pattern(name) is None or not isinstance(digest, str) \
                    or len(digest) != 64:
                return None
            try:
                marks[name] = bytes.fromhex(digest)
            except ValueError:
                return None
        return marks

    def _remove(self, path: Path) -> None:
        """Remove a payload that something newer has replaced. One that
        cannot be removed is counted (`stale`) and goes at the next chance;
        until then a launcher adopting the session reads it as a doubt,
        which costs a write and never a save."""
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            self.log(f"session {self.sid}: an earlier record of a save could not be removed: {exc}")
            if path not in self.stale:
                self.stale.append(path)

    def _clear_stale(self) -> None:
        """Another try at what could not be removed. Never a payload that
        is evidence now: a name is used again when a later doubt is kept
        under it."""
        earlier, self.stale = [path for path in self.stale if path not in self.evidence], []
        for path in earlier:
            self._remove(path)

    def _leftover_payloads(self, names: Set[str], suffix: str = "") -> "List[tuple[int, Path]]":
        """Of the files listed, the payloads still where they were written,
        with their numbers; with `suffix`, those still under the name they
        are prepared under."""
        found = []
        for name in names:
            if name.startswith("payload-") and name.endswith(".json" + suffix):
                number = name[len("payload-"):-len(".json" + suffix)]
                if number.isdigit():
                    found.append((int(number), self.sync_dir / name))
        return found

    def _load_synced(self) -> "tuple[Dict[str, bytes], bool]":
        with open(self.sync_dir / "synced.json", "rb") as handle:
            raw = handle.read(self.max_bytes * 2 + 256 * 1024)
        payload = json.loads(raw)
        problem, files = self._check_files(payload)
        if problem:
            raise ValueError(problem)
        return files, bool(payload.get("restored"))

    # --- watch -------------------------------------------------------------
    def _drain(self) -> None:
        if self.watch is None:
            return
        for mask, name in self.watch.read():
            if mask & IN_Q_OVERFLOW:
                self.event_gen += 1
                self.pending = True       # a close may be among the lost events: try once
                continue
            if mask & (IN_DELETE_SELF | IN_MOVE_SELF | IN_IGNORED):
                if self.lost is None:
                    self.lost = "El juego movió o borró su carpeta de partidas"
                    self.log(f"session {self.sid}: the save directory was moved or deleted; no further captures")
                continue
            if mask & IN_ISDIR or not name or self.unit_pattern(name) is None:
                continue
            self.event_gen += 1
            if mask & (IN_CLOSE_WRITE | IN_MOVED_TO):
                self.pending = True

    def poll(self) -> None:
        """From the launcher's tick while the game runs."""
        try:
            self._drain()
            if self.unlisted is not None and not self._take_stock():
                return
            self._record_again()
            if self.pending and self.in_flight is None and not self.asking and self.lost is None:
                self._attempt(frozen=True)
        except Exception as exc:  # noqa: BLE001 - whatever it is, it is this capture's failure
            # The loop must go on; the failure is the player's to know.
            self.last_error = {"code": "save_failed", "message": "No se pudieron leer los archivos de partida", "detail": str(exc)}
            self.log(f"session {self.sid}: save capture failed: {exc}"
                + ("" if isinstance(exc, OSError) else "\n" + traceback.format_exc().rstrip()))

    # --- capture -------------------------------------------------------------
    def _read_units(self, check_writers: bool) -> "tuple[Dict[str, Optional[bytes]], bool, Optional[str]]":
        """Every unit's bytes (None when it is not a plain file within bounds),
        whether the directory holds more than a snapshot may, and, with
        `check_writers`, why there is no save point (a unit open for writing,
        or no way to tell), which abandons the capture."""
        found: Dict[str, Optional[bytes]] = {}
        total = 0
        # Listed through a descriptor opened for this listing. A directory
        # descriptor remembers what it listed, and on overlayfs the one held
        # for the whole session went on serving an earlier listing: a unit
        # created since was not seen. "." from the held descriptor is that
        # same directory, with no path resolved again and nothing to follow.
        listing = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=self.dir_fd)
        try:
            names = sorted(os.listdir(listing))
        finally:
            os.close(listing)
        for name in names:
            if self.unit_pattern(name) is None:
                continue
            if len(found) >= MAX_UNIT_FILES:
                return found, True, None
            found[name] = None
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=self.dir_fd)
            except OSError:
                continue
            try:
                st = os.fstat(fd)
                # A hard link could be written through another name the watch never sees.
                if not statmod.S_ISREG(st.st_mode) or st.st_nlink != 1:
                    continue
                if check_writers:
                    # The lease stays held while the unit is read: no writer
                    # can even open it until the descriptor is closed.
                    free = self.lease(fd)
                    if free is None:
                        return found, False, NO_LEASE
                    if not free:
                        return found, False, f"{name} is open for writing"
                chunks, size = [], 0
                while size <= self.max_bytes - total:
                    chunk = os.read(fd, 1 << 20)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                total += size
                if total > self.max_bytes:
                    return found, True, None
                found[name] = b"".join(chunks)
            finally:
                os.close(fd)
        return found, False, None

    def _attempt(self, frozen: bool) -> None:
        """One capture. `frozen` while the game runs; after the stop nothing can write."""
        self.pending = False
        # What an earlier capture was told says nothing of this one: until
        # this one is compared, nothing it holds is called lost.
        self.newer_refused = False
        started = time.monotonic()
        if frozen:
            if not self.host.freeze(self.sid):
                self.log(f"session {self.sid}: could not freeze the game for a save capture; waiting for the next save point")
                self.host.thaw(self.sid)
                return
        try:
            self._drain()                 # every event up to the freeze is queued by now
            gen = self.event_gen
            found, too_many, no_point = self._read_units(check_writers=frozen)
            if no_point:
                self.log(f"session {self.sid}: no save point: {no_point}")
                if no_point == NO_LEASE:
                    self.last_error = dict(SAVE_UNVERIFIED)    # until a capture succeeds: summary()
                return                    # the writer's close triggers the next attempt
        finally:
            if frozen:
                self.host.thaw(self.sid)
                self.frozen_ms = int((time.monotonic() - started) * 1000)
        if too_many:
            self.last_error = {"code": "save_too_large", "message": "La partida supera el tamaño declarado por el juego"}
            self.log(f"session {self.sid}: the save directory exceeds {self.max_bytes} bytes or {MAX_UNIT_FILES} files; not written")
            self._not_written(None)
            return
        if self._card_unknown():
            # Captured at its save point and kept until the card service
            # has said what the card holds (_told), which is what it is
            # completed from.
            self.captured = (gen, found)
            if not self.asking:
                self._ask()
            return
        self._compose(gen, found)

    def _compose(self, gen: int, found: Dict[str, Optional[bytes]]) -> None:
        """The snapshot of one capture, from the units the game had in place
        (`found`) and what the card holds; written unless nothing needs it."""
        previous = self.last_synced
        # A snapshot is written as the whole save, so a unit the game does
        # not have in place, missing or not complete, has to come from what
        # the card holds. That is the record while nothing is in doubt.
        # With a write in doubt it is what the card service says the card
        # holds, asked before this capture (_ask): the units' digests, and
        # their bytes from whatever this session keeps with the same digest
        # (_copies). A unit the card holds and this session has no copy of
        # cannot be carried, and nothing is written over it.
        on_card = _unit_marks(previous) if self.card_known else self.on_card
        if on_card is None:
            return                        # not reached: _attempt asks first
        snapshot: Dict[str, bytes] = {}
        carried, omitted, unsure, own = [], [], [], 0
        share = inflate_share(self.inflate_limit, sum(1 for name in found if self.unit_pattern(name) in INFLATING_CHECKS))
        problems: Dict[str, Optional[str]] = {
            name: "no es un archivo normal" if data is None else unit_check(self.unit_pattern(name) or "any", data, share)
            for name, data in found.items()}
        copies = self._copies({name: mark for name, mark in on_card.items() if problems.get(name, "") is not None})
        for name, data in found.items():
            problem = problems[name]
            if data is not None and problem is None:
                snapshot[name] = data
                own += 1
            elif name not in on_card:
                omitted.append(name)
                self.log(f"session {self.sid}: {name} is not complete ({problem}) and has no previous version; left out")
            elif name in copies:
                snapshot[name] = copies[name]
                carried.append(name)
                self.log(f"session {self.sid}: {name} is not complete ({problem}); its previous version is kept")
            else:
                unsure.append(name)
        for name in sorted(set(on_card).difference(found)):
            if name in copies:
                snapshot[name] = copies[name]   # a deleted unit stays on the card in v0
            else:
                unsure.append(name)
        if unsure and not own:
            # Nor has the game a complete unit of its own in place: there
            # is nothing of this capture to lose by not writing, and
            # nothing is said of it.
            self.synced_gen = gen
            return
        if unsure:
            names = ", ".join(sorted(unsure))
            self.last_error = {"code": "save_failed", "message": "No se pudo guardar sin arriesgar una ranura guardada antes",
                               "detail": names[:200]}
            self.log(f"session {self.sid}: {names} cannot be taken from the game's directory, and this session keeps no "
                     "copy of what the card holds of it; nothing is written over it")
            # Nothing was written, and what the card holds is known unit by
            # unit: progress of the game's own that it does not hold is
            # known not to be on it.
            self.newer_refused = self.unanswered and any(hashlib.sha256(data).digest() != on_card.get(name)
                                                         for name, data in snapshot.items())
            return
        self.carried, self.omitted = carried, omitted
        if sum(len(d) for d in snapshot.values()) > self.max_bytes or len(snapshot) > MAX_UNIT_FILES:
            self.last_error = {"code": "save_too_large", "message": "La partida supera el tamaño declarado por el juego"}
            self.log(f"session {self.sid}: the snapshot exceeds the card's bound; not written")
            self._not_written(None)
            return
        if not snapshot and not on_card:
            # Nothing to save and nothing on the card: no write. An empty
            # save is never made, and one written but unanswered is not
            # replaced by nothing.
            self.synced_gen = gen
            if self.card_known:
                self.last_error = None
            return
        if snapshot == previous and self.card_known:
            # The card already holds exactly this (or there is nothing yet: a new
            # game before its first save). Not written again. Only while what
            # the card holds is known: after a write of unknown outcome the
            # same bytes are written again, which settles it.
            self.synced_gen, self.last_error = gen, None
            return
        self._write(snapshot, carried, gen, {name: mark.hex() for name, mark in on_card.items()})

    def _write(self, snapshot: Dict[str, bytes], carried: List[str], gen: int, base: Dict[str, str]) -> None:
        self._clear_stale()
        # Payloads in doubt that could not be set aside are evidence, never
        # removed for the sake of the count, so the try above drops them
        # from it; this one counts again those that still cannot be.
        self._set_aside()
        if self._kept() >= KEPT_PAYLOADS_MAX and self.sync_dir / "others.json" in self.evidence:
            # Every kind of witness is there and as many payloads apart as
            # may be: all of those but one join the ones `others.json`
            # stands for, or no save could be prepared again, since only a
            # write confirmed removes a witness. With `others.json` there
            # no later save is compared with what they carried as it is.
            self._set_aside(apart=1)
        kept = self._kept()
        if len(self.stale) >= STALE_PAYLOADS_MAX or kept >= KEPT_PAYLOADS_MAX:
            # Payloads this session cannot remove are piling up in its
            # directory, or it keeps as many files as it may, whatever
            # they are: no further one is added to them. Nothing is sent,
            # so nothing new is in doubt, and the next save point tries again.
            self.last_error = {"code": "save_failed", "message": "No se pudo preparar la partida para guardarla",
                               "detail": f"{len(self.stale)} copias anteriores no se pudieron borrar"
                               if len(self.stale) >= STALE_PAYLOADS_MAX else f"la sesión conserva ya {kept} copias anteriores"}
            self.log(f"session {self.sid}: {len(self.stale)} earlier payloads could not be removed or set aside, {kept} are kept in all; "
                     "no save is prepared until they can")
            self._not_written(snapshot)
            return
        raw = _payload_bytes(snapshot, carried, self.wall())
        self.sequence += 1
        path = self.sync_dir / f"payload-{self.sequence}.json"
        # Prepared under another name and given its own only when whole: a
        # payload that could not be finished was never sent, so it must not
        # read as a write in doubt to a launcher adopting the session, and
        # it goes at once (counted with the others, if it cannot).
        unfinished = path.with_name(path.name + PAYLOAD_UNFINISHED)
        try:
            fd = os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            try:
                _write_all(fd, raw)
            finally:
                os.close(fd)
            if os.path.lexists(path):
                raise FileExistsError(f"{path.name} is kept and is not written over")
            os.rename(unfinished, path)
        except OSError:
            self._remove(unfinished)
            self._not_written(snapshot)
            raise
        self.in_flight = {"snapshot": snapshot, "gen": gen, "path": path}
        self.log(f"session {self.sid}: saving {len(snapshot)} unit(s), {sum(len(d) for d in snapshot.values())} bytes, to the card"
            + (f" (game frozen {self.frozen_ms} ms)" if self.frozen_ms is not None else " (game stopped)"))
        self.frozen_ms = None
        try:
            self.sender(path, len(raw), hashlib.sha256(raw).hexdigest(), base, self._written)
        except Exception as exc:
            # Nothing was sent and no answer will come back: a write that
            # stayed in flight would keep every later save point from writing.
            self.log(f"session {self.sid}: save could not be sent to the card service: {exc}")
            if self.in_flight is not None and self.in_flight.get("path") == path:
                self._written({"ok": False, "error": {"code": "save_failed",
                                                      "message": "No se pudo enviar la partida al lector de tarjetas",
                                                      "detail": str(exc)}})

    def _written(self, outcome: dict) -> None:
        flight, self.in_flight = self.in_flight, None
        if flight is None or flight.get("abandoned"):
            return
        if outcome.get("ok"):
            self.unanswered, self.unanswered_snapshots, self.newer_refused = False, None, False
            self.changed_again = False
            try:
                self._keep_synced(b"", source=flight["path"])
                self._settled()
            except OSError as exc:
                # This launcher knows what the card holds; one that adopted
                # the session would read the record of an earlier write.
                # The payload stays where it is, and tells it otherwise. It
                # alone: it stands, so whatever said so before it goes, or
                # every write confirmed while the record cannot be kept
                # would leave its whole payload behind.
                self.log(f"session {self.sid}: could not keep the record of the last save: {exc}")
                self.card_known = True
                earlier, self.evidence = self.evidence, [flight["path"]]
                self.unrecorded = flight["path"]
                for path in earlier:
                    self._remove(path)
            self.last_synced = flight["snapshot"]
            self.synced_gen = max(self.synced_gen, flight["gen"])
            self.last_ok_at = self.wall()
            self.last_error = None
            self.log(f"session {self.sid}: save written to the card ({outcome.get('bytes')} bytes)")
        else:
            self.last_error = outcome.get("error") or {"code": "save_failed", "message": "No se pudo guardar"}
            code = self.last_error.get("code")
            if code == "save_timeout":
                self._left_unanswered(flight["snapshot"], flight["path"])
            else:
                self._not_written(flight["snapshot"])
                if code not in NOTHING_WRITTEN and self.card_known:
                    self._in_doubt("failed", flight["path"])
                else:
                    # Refused before anything was written, or what the card
                    # holds was in doubt already and its witness stands:
                    # this payload says nothing more.
                    self._remove(flight["path"])
                if code == "save_changed":
                    # The card holds other units than this save was made
                    # over: what this session took for it is not so, and it
                    # is asked again. The save point is captured again at
                    # once, also as the last capture of the session; once
                    # (`changed_again`).
                    self.card_known, self.on_card = False, None
                    if not self.changed_again:
                        self.changed_again = self.pending = True
                        self._final_captured = False
            self.log(f"session {self.sid}: save to the card failed: {self.last_error.get('code')} {self.last_error.get('detail', '')}")
        if self._final_done is not None:
            self._final_step()
        elif self.pending and (outcome.get("error") or {}).get("code") == "save_changed":
            self.poll()                   # the same save point, asked and captured again at once

    # --- end of session ------------------------------------------------------
    def final(self, done: Callable[[], None], write: bool = True) -> None:
        """The game has stopped: nothing runs that could be mid-write, so one last
        capture without the freeze. `done` is called once the card has answered,
        or at once when there is nothing to write. With `write` False (the card
        is gone) only the accounting is completed.

        Every process of the game is gone, so every event it caused is queued
        now; the events are accounted for before anything is decided, and again
        after a write that was still in flight, since a game can save and quit
        between the last poll and the moment its stop is seen."""
        self._final_done = done
        self._final_write = write
        self._final_captured = False
        self._drain()
        if self.in_flight is None:
            self._final_step()

    def _final_step(self) -> None:
        """Runs once no write is in flight: drain, then one capture of whatever
        the card does not hold yet (a failed write is tried once more), then
        done. Bounded: at most one final capture, whatever the answers."""
        self._drain()
        if self.unlisted is not None:
            self._take_stock()
        self._record_again()
        if (not self._final_captured and self._final_write and self.lost is None and self.unlisted is None
                and (self.event_gen > self.synced_gen or self.last_error is not None)):
            self._final_captured = True
            try:
                self._attempt(frozen=False)
            except Exception as exc:  # noqa: BLE001 - the session must still end, with this as its last save
                self.last_error = {"code": "save_failed", "message": "No se pudieron leer los archivos de partida", "detail": str(exc)}
                self.log(f"session {self.sid}: the last save capture failed: {exc}"
                    + ("" if isinstance(exc, OSError) else "\n" + traceback.format_exc().rstrip()))
            if self.in_flight is not None or self.asking:
                return                    # _written() or _told() comes back here with the answer
        self._finish_final()

    def _finish_final(self) -> None:
        done, self._final_done = self._final_done, None
        if done is not None:
            done()

    def abandon(self) -> None:
        """The card never answered the last write, or the last question,
        before the deadline."""
        if self.asking:
            # An answer that still comes is not waited for. The capture
            # kept for it is told apart as a refused one is (_told).
            captured, self.asking, self.captured = self.captured, False, None
            self.last_error = dict(CARD_UNVERIFIED, detail="el lector no respondió a tiempo")
            self.newer_refused = captured is not None and self._other_than_unanswered(captured[1])
        if self.in_flight is not None:
            self.in_flight["abandoned"] = True
            flight_snapshot, flight_path = self.in_flight["snapshot"], self.in_flight["path"]
            self.in_flight = None
            self.last_error = {"code": "save_timeout", "message": "El lector no respondió a tiempo"}
            self._left_unanswered(flight_snapshot, flight_path)
        self._final_done = None

    def _not_written(self, snapshot: Optional[Dict[str, bytes]]) -> None:
        """What this capture held is not on the card through this capture:
        it was refused, or it never left (no payload could be prepared, or
        it is more than a save may be: `snapshot` None, which no write
        ever carried). Said apart from a write still unanswered only when
        it is other contents than any of those, as far as they are known:
        without knowing, it is not said."""
        self.newer_refused = (self.unanswered and self.unanswered_snapshots is not None
                              and snapshot not in self.unanswered_snapshots)

    def _left_unanswered(self, snapshot: Dict[str, bytes], payload: Path) -> None:
        """A write was sent and not answered: the card may hold it or not.
        `payload` is what was sent, kept as the witness; `snapshot` what it
        carried. With a write already unanswered the card may hold either:
        the card service writes one at a time and in order, but neither
        was confirmed, so this one stands beside the first and does not
        replace it."""
        already, self.unanswered, self.newer_refused = self.unanswered, True, False
        if not already:
            self.unanswered_snapshots = [snapshot]
            self._in_doubt("unanswered", payload)
            return
        self.card_known, self.on_card = False, None
        if self.unanswered_snapshots is not None and snapshot in self.unanswered_snapshots:
            self._remove(payload)     # a payload kept apart already says so
            return
        self.evidence.append(payload)
        if not self._set_aside() or self.unanswered_snapshots is None:
            self.unanswered_snapshots = None
        else:
            self.unanswered_snapshots = self.unanswered_snapshots + [snapshot]

    # --- what the player is told ---------------------------------------------
    def summary(self, reason: str) -> dict:
        at = time.strftime("%H:%M", time.localtime(self.last_ok_at)) if self.last_ok_at else None
        # What the card still holds if nothing was written this session.
        held = self.last_ok_at or self.card_saved_at
        held_at = time.strftime("%H:%M", time.localtime(held)) if held else None
        unsynced = self.event_gen > self.synced_gen or self.in_flight is not None
        # A write the card service was sent and has not answered, or never
        # did (`save_timeout`), may be on the card or not: it is said as
        # unconfirmed, never as lost or not saved, until a later write is
        # confirmed. One it refused, or one that never left, was not
        # written, when nothing before it is still unknown.
        # So may one a previous launcher left, while this one could not
        # even list what it left (`unlisted`).
        unanswered = self.in_flight is not None or self.unanswered or self.unlisted is not None
        unconfirmed = ["No se pudo confirmar el último guardado",
                       *([f"Antes se confirmó una partida guardada en la tarjeta ({at})"] if at else [])]
        unconfirmed_notes: List[dict] = [{"code": "save_unconfirmed"},
                                         *([{"code": "saved_earlier", "saved_at": self.last_ok_at}] if at else [])]
        # `notes` says the same as `message`, one stable code a sentence
        # (docs/runtime.md): the shell words them in the player's language;
        # the sentences here are for the journal and for an earlier shell.
        lines: List[str] = []
        notes: List[dict] = []
        ok = True
        if self.restore.get("state") == "recovered":
            lines.append("Partida recuperada de la copia anterior")
            notes.append({"code": "restored_previous"})
        elif self.restore.get("state") == "damaged":
            lines.append(f"La partida de la tarjeta no se pudo cargar: {self.restore.get('detail')}")
            notes.append({"code": "restore_damaged"})
            ok = False
        if reason in CARD_NOT_HELD and unsynced and unanswered:
            lines.extend(unconfirmed)
            notes.extend(unconfirmed_notes)
            ok = False
        elif reason in CARD_NOT_HELD and unsynced:
            lines.append(f"Se perdieron los cambios de la partida posteriores a las {held_at}" if held_at
                         else "Los cambios de la partida de esta sesión no llegaron a la tarjeta")
            notes.append({"code": "lost_after", "held_at": held} if held else {"code": "not_delivered"})
            if self.last_error is not None and self.last_error.get("code") == SAVE_UNVERIFIED["code"]:
                lines.append(self.last_error["message"])
                notes.append({"code": SAVE_UNVERIFIED["code"]})
            ok = False
        elif self.lost is not None:
            lines.append(f"La última partida no se guardó: {self.lost}")
            notes.append({"code": "not_saved"})
            ok = False
        elif unanswered and self.newer_refused and self.in_flight is None and self.last_error is not None:
            # Two facts, said apart: the newest progress was refused and is
            # not on the card; the write before it, with other contents,
            # was never answered and may be.
            lines.append(f"La última partida no se guardó: {self.last_error.get('message', 'error desconocido')}")
            lines.append("No se pudo confirmar un guardado anterior de esta sesión")
            notes.append({"code": "not_saved", "error": self.last_error.get("code")})
            notes.append({"code": "earlier_unconfirmed"})
            ok = False
        elif unanswered:
            lines.extend(unconfirmed)
            notes.extend(unconfirmed_notes)
            ok = False
        elif self.last_error is not None:
            lines.append(f"La última partida no se guardó: {self.last_error.get('message', 'error desconocido')}")
            notes.append({"code": "not_saved", "error": self.last_error.get("code")})
            ok = False
        elif unsynced:
            lines.append("La última partida no se pudo comprobar completa y no se guardó")
            notes.append({"code": "not_saved"})
            ok = False
        elif self.last_ok_at is not None:
            lines.append(f"Partida guardada en la tarjeta ({at})")
            notes.append({"code": "saved", "saved_at": self.last_ok_at})
        if self.carried:
            lines.append("Una ranura no estaba completa; se conservó su versión anterior")
            notes.append({"code": "slot_kept_previous"})
            ok = False
        if self.omitted:
            lines.append("Una ranura nueva estaba incompleta y no se guardó")
            notes.append({"code": "slot_left_out"})
            ok = False
        return {"ok": ok, "message": "\n".join(lines), "notes": notes, "synced_at": self.last_ok_at,
                "carried": list(self.carried), "omitted": list(self.omitted),
                "error": self.last_error, "restore": dict(self.restore)}

    def close(self) -> None:
        # A question still out is nobody's once the session is closed: its
        # answer completes nothing and writes nothing (_told).
        self.asking, self.captured = False, None
        if self.watch is not None:
            self.watch.close()
            self.watch = None
        if self.dir_fd >= 0:
            os.close(self.dir_fd)
            self.dir_fd = -1


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]
