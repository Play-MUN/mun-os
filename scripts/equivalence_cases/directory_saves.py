"""The behaviour case `directory_saves`: what the launcher does with the
save directory of one session, from the save restored before the game
starts to what the player is told at the end (docs/saves.md).

Each scene is one session played step by step against the launcher's own
`DirectorySync`: the game writes a unit, the launcher's tick comes, the
card service answers or does not, a file of the session's private
directory cannot be made or removed, the launcher is restarted and
another adopts the session, the game stops. After every step the whole
of what can be told is recorded: the files the session keeps and what
each holds, what the launcher believes of the card, the write in flight,
the requests sent, the lines of the journal, the freezes, and
what the player would be told were the session to end there, for a game
that exited and for a card taken out. A scene may end with the next
session: what a game started from the card as the scene left it finds
in its directory.

Stood in for: the game (files and the events of its directory), the
clock, the freezer and the read lease, and the card service, which here
only keeps a save and answers it when the scene says so, and answers a
question about what the card holds at once, from what the scene says the
card holds. The files,
the renames and their failures are real, in a temporary directory;
a failure is put on one operation and one name.

`observe_directory_saves(service)` is given the tree's launcher module.
The class is read through it and made by the session manager's own
method; every figure, and everything a scene replaces, belongs to the
module that defines the class."""
import base64
import errno
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Dict, List, Optional

UNIT = "save-0000.sav"

# The directory whose listing is refused on opening, while a scene says so.
# An audit hook cannot be taken out again: it is put in once and does
# nothing unless a directory is named. It refuses the call itself, however
# the caller came by the function, so it reaches a tree that lists through
# pathlib as it does one that calls os.scandir.
_NOT_OPENED: List[Path] = []


def _refuse_opening(event: str, args: tuple) -> None:
    if _NOT_OPENED and event == "os.scandir" and isinstance(args[0], (str, Path)) and Path(args[0]) == _NOT_OPENED[0]:
        raise OSError(errno.EMFILE, "Too many open files")


sys.addaudithook(_refuse_opening)


def _state(flag: int) -> bytes:
    return zlib.compress(b"<Flag a='%d'/><Pos x='%d' y='%d'/>\n\0" % (flag, flag + 1, flag + 2))


# What a unit holds, by name: four whole states, a thumbnail of the other
# declared kind, and a stream that is not complete.
STATES: Dict[str, bytes] = {"A": _state(1), "B": _state(2), "C": _state(3), "D": _state(4),
                            "thumb": zlib.compress(b"\x00\x10" * 500), "cut short": _state(5)[:-3]}
SPEC = {"directory": ".Sample/save", "units": ["*.sav", "screen-*.zsc"], "checks": ["zlib-xml", "zlib"],
        "max_bytes": 64 * 1024, "card_id": "sample.lab"}


def _told(data: bytes) -> str:
    for name, state in STATES.items():
        if data == state:
            return name
    return f"{len(data)} bytes {hashlib.sha256(data).hexdigest()[:8]}"


def _files_told(files: Dict[str, bytes]) -> Dict[str, str]:
    return {name: _told(data) for name, data in sorted(files.items())}


def _marks_told(marks: Dict[str, object]) -> Dict[str, str]:
    """Units given by their SHA-256 (bytes or hex), told as the state each is."""
    by_digest = {hashlib.sha256(data).hexdigest(): name for name, data in STATES.items()}
    return {name: by_digest.get(mark.hex() if isinstance(mark, bytes) else str(mark), "another state")
            for name, mark in sorted(marks.items())}


def _payload_told(raw: bytes) -> dict:
    """What a payload file of the session says, or that it is not whole."""
    try:
        payload = json.loads(raw)
        files = {entry["path"]: base64.b64decode(entry["data"]) for entry in payload["files"]}
    except (ValueError, KeyError, TypeError):
        return {"not whole": len(raw)}
    return {"holds": _files_told(files), "carried": payload.get("carried"), "captured_at": payload.get("captured_at"),
            "restored": bool(payload.get("restored"))}


class _Clock:
    """The launcher's `time`, with a monotonic clock that goes on by four
    milliseconds every time it is read: a freeze lasts the same in every run."""

    def __init__(self):
        self.read = 0

    def monotonic(self) -> float:
        self.read += 1
        return self.read * 0.004

    def __getattr__(self, name):
        return getattr(time, name)


class _Watch:
    def __init__(self):
        self.events: List[tuple] = []
        self.watched: List[str] = []

    def add(self, path) -> int:
        self.watched.append(str(path))
        return 1

    def read(self) -> List[tuple]:
        events, self.events = self.events, []
        return events

    def close(self) -> None:
        pass


class Stage:
    """One session's directory and everything around its `DirectorySync`."""

    def __init__(self, service, spec: Optional[dict] = None):
        self.service = service
        self.home = sys.modules[service.DirectorySync.__module__]
        self.tmp = Path(tempfile.mkdtemp(prefix="equivalence-saves-")).resolve()
        self.root, self.uid, self.gid = self.tmp, os.getuid(), os.getgid()     # as the runner has them
        self.dest = self.tmp / "s1"
        (self.dest / "work").mkdir(parents=True)
        self.spec = dict(SPEC, **(spec or {}))
        self.savedir = self.dest / "work" / self.spec["directory"]
        self.now = 1_790_000_000.0
        self.journal: List[str] = []
        self.host: List[str] = []
        self.sent: List[tuple] = []
        self.told_of = 0                         # requests already recorded
        self.asked: List[dict] = []              # questions about what the card holds, as answered
        self.asked_told_of = 0
        self.finished = 0
        self.free: Optional[bool] = True         # what the read lease answers
        self.freezable = True
        # How the card service takes a save: "held" until the scene answers
        # it, "out of reach" (the save does not reach it), or the code it
        # refuses it with at once. A question about what the card holds is
        # taken apart: answered at once from `card`, "out of reach",
        # "unanswered" (never), or refused with a code (`question_is`).
        self.service_is = "held"
        self.question_is = "answered"
        self.card: Optional[Dict[str, bytes]] = None    # what the scene says the card holds
        self.card_recovered = False
        self.undo: List[Callable[[], None]] = []
        self.faults: List[Callable[[], None]] = []
        for module in {self.home, service}:
            if hasattr(module, "log"):
                self._swap(module, "log", self.journal.append, self.undo)
        self._swap(self.home, "time", _Clock(), self.undo)
        self.watch = _Watch()
        self.sync = self._launcher()

    @staticmethod
    def _swap(holder, name: str, value, undo: List[Callable[[], None]]) -> None:
        kept = getattr(holder, name)
        setattr(holder, name, value)
        undo.append(lambda: setattr(holder, name, kept))

    def _launcher(self):
        self.watch = _Watch()
        platform = self.home.CapturePlatform(wall=lambda: self.now, inotify_factory=lambda: self.watch,
                                             root_ids=(os.getuid(), os.getgid()), lease=self._lease)
        # Made as the launcher's session manager makes it, by its own
        # method, so that whatever it passes the class is passed here.
        # A tree whose sender names a base passes it before `done`; one
        # that asks what the card holds calls `_ask_directory_save`.
        manager = SimpleNamespace(
            runner=self, sync_factory=lambda *given, **named: self.service.DirectorySync(*given, platform=platform, **named),
            _send_directory_save=lambda sid, path, size, digest, *rest: self._send(path, size, digest, rest[-1],
                                                                                    rest[0] if len(rest) == 2 else None),
            _ask_directory_save=lambda sid, done: self._ask(done))
        return self.service.SessionManager._new_sync(manager, "s1", dict(self.spec))

    def end(self) -> None:
        for undo in reversed(self.faults + self.undo):
            undo()
        self.sync.close()
        shutil.rmtree(self.tmp, True)

    def _event_bit(self, name: str) -> int:
        """A bit of the directory watch: the class's module has those the
        class reads; the others are the watch's, wherever that is."""
        return getattr(self.home, name) if hasattr(self.home, name) else getattr(self.service, name)

    # --- what the launcher is given ----------------------------------------
    def freeze(self, sid: str) -> bool:
        self.host.append("freeze")
        return self.freezable

    def thaw(self, sid: str) -> None:
        self.host.append("thaw")

    def _lease(self, fd: int) -> Optional[bool]:
        self.host.append("lease")
        return self.free

    def _send(self, path, size: int, digest: str, done: Callable[[dict], None], base: Optional[dict] = None) -> None:
        raw = Path(path).read_bytes()
        request = dict(_payload_told(raw), file=Path(path).name, size=size, sha256=digest,
                       whole=(size, digest) == (len(raw), hashlib.sha256(raw).hexdigest()))
        if base is not None:
            request["over"] = _marks_told(base)
        files = {entry["path"]: base64.b64decode(entry["data"]) for entry in json.loads(raw)["files"]}
        self.sent.append((request, done, files))
        if self.service_is == "out of reach":
            raise ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
        if self.service_is != "held":
            done({"ok": False, "error": {"code": self.service_is, "message": f"refused: {self.service_is}"}})

    def _ask(self, done: Callable[[dict], None]) -> None:
        card = self.card or {}
        self.asked.append({"card holds": _files_told(card), "answered": self.question_is})
        if self.question_is == "out of reach":
            raise ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
        if self.question_is == "unanswered":
            return
        if self.question_is != "answered":
            done({"ok": False, "error": {"code": self.question_is, "message": f"refused: {self.question_is}"}})
            return
        done({"ok": True, "units": {name: hashlib.sha256(data).hexdigest() for name, data in card.items()}})

    # --- the steps of a scene -------------------------------------------------
    def do_prepare(self, card: Optional[Dict[str, str]] = None, staged: Optional[dict] = None, raw: Optional[str] = None,
                   entry: Optional[dict] = None, **over) -> None:
        """The launch: `card` is the save the card service staged ({unit:
        state}), `over` what its envelope says otherwise, `entry` what the
        first file's record says otherwise, `raw` the staged bytes as they are."""
        path = self.dest / "work" / "save.json"
        if card is not None or raw is not None:
            self.card = {name: STATES[state] for name, state in (card or {}).items()}
            files = [{"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                      "data": base64.b64encode(data).decode("ascii")} for name, data in sorted(self.card.items())]
            if entry:
                files[0].update(entry)
            document = {"format": self.home.SAVE_FORMATS[self.home.card_naming(self.spec)], "game": self.spec["card_id"],
                        "schema": self.home.DIRECTORY_SAVE_SCHEMA, "payload_kind": "files",
                        "saved_at": "2026-10-01T10:20:30Z", "payload": {"files": files}}
            if self.card_recovered:
                document["recovered_from"] = "save.json.prev"
            document.update(over)
            path.write_bytes(raw.encode("utf-8") if raw is not None else json.dumps(document).encode("utf-8"))
        present = card is not None or raw is not None
        self.sync.prepare(path, staged if staged is not None else {"present": present, "copied": present})

    def do_writes(self, state: str, unit: str = UNIT, closed: bool = True) -> None:
        (self.savedir / unit).write_bytes(STATES[state])
        self.watch.events.append((self._event_bit("IN_CREATE"), unit))
        if closed:
            self.watch.events.append((self._event_bit("IN_CLOSE_WRITE"), unit))

    def do_writes_units(self, beyond: int) -> None:
        """As many units as a snapshot may hold, and `beyond` more."""
        for number in range(self.home.MAX_UNIT_FILES + beyond):
            self.do_writes("A", f"save-{number:04d}.sav")

    def do_deletes(self, unit: str = UNIT) -> None:
        (self.savedir / unit).unlink()
        self.watch.events.append((self._event_bit("IN_DELETE"), unit))

    def do_makes_a_directory(self, unit: str = UNIT) -> None:
        (self.savedir / unit).mkdir()
        self.watch.events.append((self._event_bit("IN_CREATE") | self._event_bit("IN_ISDIR"), unit))
        self.watch.events.append((self._event_bit("IN_CLOSE_WRITE"), unit))

    def do_links(self, unit: str, other: str) -> None:
        os.link(self.savedir / unit, self.savedir / other)
        self.watch.events.append((self._event_bit("IN_CREATE"), other))
        self.watch.events.append((self._event_bit("IN_CLOSE_WRITE"), other))

    def do_event(self, kind: str) -> None:
        self.watch.events.append(({"lost": self._event_bit("IN_Q_OVERFLOW"), "moved": self._event_bit("IN_MOVE_SELF"),
                                   "deleted": self._event_bit("IN_DELETE_SELF")}[kind], ""))

    def do_poll(self) -> None:
        self.sync.poll()

    def do_passes(self, seconds: float) -> None:
        self.now += seconds

    def do_card_wrote(self, index: int = -1) -> None:
        """The card holds that request's save; the launcher is told nothing."""
        self.card, self.card_recovered = dict(self.sent[index][2]), False

    def do_answered(self, code: Optional[str] = None, index: int = -1, **error) -> None:
        request, done, files = self.sent[index]
        if code is None:
            self.card, self.card_recovered = dict(files), False
            done({"ok": True, "bytes": request["size"]})
        else:
            done({"ok": False, "error": dict({"code": code, "message": f"refused: {code}"}, **error)})

    def do_answered_without_a_word(self, index: int = -1) -> None:
        self.sent[index][1]({"ok": False})

    def do_stops(self, write: bool = True) -> None:
        def done() -> None:
            self.finished += 1
        self.sync.final(done, write=write)

    def do_deadline(self) -> None:
        self.sync.abandon()

    def do_restarts(self) -> None:
        """The launcher is gone as it stood; another adopts the session.
        The record of the last save is as old as the scene's clock says,
        not as the machine's: the adopting launcher reads its time."""
        self.sync.close()
        record = self.sync.sync_dir / "synced.json"
        if record.is_file():
            os.utime(record, (self.now, self.now))
        self.sync = self._launcher()
        self.sync.resume()

    def do_service(self, how: str) -> None:
        self.service_is = how

    def do_question(self, how: str) -> None:
        self.question_is = how

    def do_lease(self, free: Optional[bool]) -> None:
        self.free = free

    def do_freezable(self, freezable: bool) -> None:
        self.freezable = freezable

    def do_no_room_for(self, *names: str) -> None:
        """A rename onto one of these names, or creating it, finds no space."""
        replace, opening = os.replace, os.open

        def refuse(path) -> None:
            if Path(path).name in names:
                raise OSError(errno.ENOSPC, "No space left on device")

        def replacing(source, target, *args, **kwargs):
            refuse(target)
            return replace(source, target, *args, **kwargs)

        def opened(path, flags, *args, **kwargs):
            if flags & os.O_CREAT and isinstance(path, (str, Path)):
                refuse(path)
            return opening(path, flags, *args, **kwargs)
        self._swap(os, "replace", replacing, self.faults)
        self._swap(os, "open", opened, self.faults)

    def do_cannot_remove(self, prefix: str) -> None:
        unlink = Path.unlink

        def unlinking(path, *args, **kwargs):
            if path.name.startswith(prefix):
                raise OSError(errno.EIO, "Input/output error")
            return unlink(path, *args, **kwargs)
        self._swap(Path, "unlink", unlinking, self.faults)

    def do_cannot_rename(self, prefix: str) -> None:
        rename = os.rename

        def renaming(source, target, *args, **kwargs):
            if Path(source).name.startswith(prefix):
                raise OSError(errno.EIO, "Input/output error")
            return rename(source, target, *args, **kwargs)
        self._swap(os, "rename", renaming, self.faults)

    def do_payloads_stop_midway(self) -> None:
        def half(fd: int, data: bytes) -> None:
            os.write(fd, data[:len(data) // 2])
            raise OSError(errno.ENOSPC, "No space left on device")
        self._swap(self.home, "_write_all", half, self.faults)

    def do_units_cannot_be_checked(self, failure: str) -> None:
        def broken(check: str, data: bytes, share: int):
            raise {"an error of the system": OSError(errno.EIO, "Input/output error"),
                   "a fault of the check": RuntimeError("the check broke")}[failure]
        self._swap(self.home, "unit_check", broken, self.faults)

    def do_cannot_list(self, how: str) -> None:
        """What the session keeps cannot be listed: "on opening", or
        "after N", once that many of its entries were given."""
        folder = self.sync.sync_dir
        if how == "on opening":
            _NOT_OPENED.append(folder)
            self.faults.append(_NOT_OPENED.clear)
            return
        given, scandir = int(how.split()[-1]), os.scandir

        class Cut:
            def __init__(self, entries):
                self.entries, self.count = entries, 0

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.entries.close()

            def close(self):
                self.entries.close()

            def __iter__(self):
                return self

            def __next__(self):
                if self.count >= given:
                    raise OSError(errno.EIO, "Input/output error")
                self.count += 1
                return next(self.entries)

        def listing(path="."):
            if isinstance(path, (str, Path)) and Path(path) == folder:
                return Cut(scandir(path))
            return scandir(path)
        self._swap(os, "scandir", listing, self.faults)

    def do_heals(self) -> None:
        for undo in reversed(self.faults):
            undo()
        self.faults = []

    def do_spoils(self, name: str, keep: int = 40) -> None:
        path = self.sync.sync_dir / name
        path.write_bytes(path.read_bytes()[:keep])

    def do_loses(self, name: str) -> None:
        (self.sync.sync_dir / name).unlink()

    def do_leaves_a_half(self, number: int, suffix: str) -> None:
        """A payload the launcher was writing when it stopped: the first
        bytes of one, under the name it would have had then."""
        raw = self.home._payload_bytes({UNIT: STATES["D"]}, [], self.now)
        (self.sync.sync_dir / f"payload-{number}.json{suffix}").write_bytes(raw[:len(raw) // 2])

    def do_puts_in_the_way(self, what: str) -> None:
        """The game replaces its save directory while no launcher watches."""
        self.sync.close()
        shutil.rmtree(self.savedir)
        if what == "a file":
            self.savedir.write_bytes(b"not a directory")
        else:
            (self.tmp / "elsewhere").mkdir()
            self.savedir.symlink_to(self.tmp / "elsewhere")

    def do_closes(self) -> None:
        self.sync.close()

    def do_next_session(self) -> dict:
        """A game started from the card as this scene left it: what the
        launcher restores and what the game finds in its directory. The
        failures put on this session are its own."""
        self.do_heals()
        after = Stage(self.service, self.spec)
        try:
            after.card_recovered = self.card_recovered
            card = None if self.card is None else {name: _told(data) for name, data in self.card.items()}
            after.do_prepare(card)
            return {"restore": dict(after.sync.restore),
                    "finds": {path.name: _told(path.read_bytes()) for path in sorted(after.savedir.iterdir())},
                    "journal": after._plain(after.journal)}
        finally:
            after.end()

    # --- what is recorded ---------------------------------------------------------
    def _plain(self, value):
        return json.loads(json.dumps(value).replace(json.dumps(str(self.tmp))[1:-1], "<session>"))

    def seen(self) -> dict:
        sync = self.sync
        # The stage's own look at the directory is not the launcher's: it
        # goes by another call than the one a scene may be refusing
        # (_refuse_opening), which pathlib's iterdir() is on some Pythons.
        kept = sorted(sync.sync_dir / name for name in os.listdir(sync.sync_dir)) if sync.sync_dir.is_dir() else []
        units = sorted(self.savedir.iterdir()) if self.savedir.is_dir() and not self.savedir.is_symlink() else []
        flight = sync.in_flight
        journal, self.journal[:] = [line.split("\n")[0] for line in self.journal], []
        host, self.host[:] = list(self.host), []
        requests, self.told_of = [request for request, _, _ in self.sent[self.told_of:]], len(self.sent)
        questions, self.asked_told_of = self.asked[self.asked_told_of:], len(self.asked)
        on_card = getattr(sync, "on_card", None)
        return self._plain({
            "kept": {path.name: _payload_told(path.read_bytes()) for path in kept},
            "directory": {path.name: _told(path.read_bytes()) if path.is_file() else "not a file" for path in units},
            "card known": sync.card_known, "unanswered": sync.unanswered, "newer refused": sync.newer_refused,
            "may be on the card": None if sync.unanswered_snapshots is None
            else [_files_told(files) for files in sync.unanswered_snapshots],
            "evidence": [path.name for path in sync.evidence], "stale": [path.name for path in sync.stale],
            "not listed": getattr(sync, "unlisted", None) is not None,
            "in flight": None if flight is None else {"file": flight["path"].name, "holds": _files_told(flight["snapshot"]),
                                                      "generation": flight["gen"], "abandoned": bool(flight.get("abandoned"))},
            "last synced": _files_told(sync.last_synced), "generations": [sync.event_gen, sync.synced_gen],
            "pending": sync.pending, "sequence": sync.sequence, "error": sync.last_error, "lost": sync.lost,
            "carried": sync.carried, "omitted": sync.omitted, "restore": sync.restore,
            "last ok": sync.last_ok_at, "card saved at": sync.card_saved_at,
            "watched": [path == f"/proc/self/fd/{sync.dir_fd}" for path in self.watch.watched],
            "told": {reason: sync.summary(reason) for reason in ("exited", "card_removed")},
            "requests": requests, "sent": len(self.sent), "finished": self.finished,
            "questions": questions, "asking": bool(getattr(sync, "asking", False)),
            "on card": None if on_card is None else _marks_told(on_card),
            "journal": journal, "host": host})


def _play(service, records: dict, told: str, steps: List[tuple], spec: Optional[dict] = None) -> None:
    stage = Stage(service, spec)
    try:
        for number, step in enumerate(steps, 1):
            verb, arguments = step[0], list(step[1:])
            options = arguments.pop() if arguments and isinstance(arguments[-1], dict) else {}
            record: dict = {}
            try:
                returned = getattr(stage, "do_" + verb.replace(" ", "_"))(*arguments, **options)
                if returned is not None:
                    record["returned"] = returned
            except Exception as exc:       # noqa: BLE001 - what is raised is what is observed
                record["raised"] = type(exc).__name__
                record["message"] = str(exc)
            record["then"] = stage.seen()
            said = " ".join([verb] + [str(argument) for argument in arguments] + [f"{key}={value}" for key, value in options.items()])
            records[f"{told}: {number:02d} {said}"] = stage._plain(record)
    finally:
        stage.end()


# ------------------------------------------------------------------ the scenes

def _saved(state: str = "A") -> List[tuple]:
    """The launch, and one state written and confirmed."""
    return [("prepare",), ("writes", state), ("poll",), ("answered",)]


def _unanswered(state: str) -> List[tuple]:
    """A state the card writes and whose answer never comes: the
    launcher's wait for it ends."""
    return [("writes", state), ("poll",), ("card wrote",), ("passes", 30), ("answered", "save_timeout")]


def _ordinary() -> Dict[str, list]:
    return {
        "a first save, the same again, a newer one at the end": _saved() + [
            ("writes", "A"), ("poll",), ("writes", "B"), ("stops",), ("answered",), ("next session",), ("closes",)],
        "a session that saves nothing": [("prepare",), ("poll",), ("stops",), ("next session",)],
        "a save restored and played on": [
            ("prepare", {"card": {UNIT: "A", "screen-1.zsc": "thumb"}}), ("poll",), ("writes", "B"), ("poll",), ("answered",),
            ("stops",), ("next session",)],
        "a save restored and left as it was": [("prepare", {"card": {UNIT: "A"}}), ("writes", "A"), ("poll",), ("stops",)],
        "two units and one of them changed": _saved() + [
            ("writes", "thumb", "screen-1.zsc"), ("poll",), ("answered",), ("writes", "C"), ("poll",), ("answered",),
            ("stops",), ("next session",)],
        "a final capture behind a write still under way": [
            ("prepare",), ("writes", "A"), ("poll",), ("writes", "B"), ("stops",), ("answered",), ("answered",), ("next session",)],
        "a save point while a write is under way": [
            ("prepare",), ("writes", "A"), ("poll",), ("writes", "B"), ("poll",), ("answered",), ("poll",), ("answered",)],
    }


def _restores() -> Dict[str, list]:
    def launched(**options) -> list:
        return [("prepare", options), ("writes", "B"), ("poll",), ("answered",), ("stops",), ("next session",)]
    card = {UNIT: "A"}
    return {
        "restore: a save recovered from the previous copy": [("prepare", {"card": card, "recovered_from": "save.json.prev"}),
                                                              ("stops",)],
        "restore: a save the card service could not read": launched(
            card=card, staged={"present": True, "copied": False, "error": {"code": "save_invalid", "detail": "dañada"}}),
        "restore: one it could not read and said no more": launched(card=card, staged={"present": True, "copied": False}),
        "restore: staged and not there": launched(staged={"present": True, "copied": True}),
        "restore: not JSON": launched(raw="{ no"),
        "restore: JSON that is not a save": launched(raw="[1, 2]"),
        "restore: a save of another game": launched(card=card, game="other.game"),
        "restore: a save of the other generation": launched(card=card, format="mun-save/1"),
        "restore: no format the console has": launched(card=card, format="save/9"),
        "restore: a save of one blob": launched(card=card, payload_kind="blob"),
        "restore: another schema": launched(card=card, schema=2),
        "restore: no list of files": launched(card=card, payload={"files": "none"}),
        "restore: a size that is not the data's": launched(card=card, entry={"size": 3}),
        "restore: a digest that is not the data's": launched(card=card, entry={"sha256": "0" * 64}),
        "restore: data that is not base64": launched(card=card, entry={"data": "@@"}),
        "restore: a name with a directory": launched(card=card, entry={"path": "../" + UNIT}),
        "restore: a file the card does not declare": launched(card=card, entry={"path": "notes.txt"}),
        "restore: a unit that is not complete": launched(card={UNIT: "cut short"}),
        "restore: a time that is not one": [("prepare", {"card": card, "saved_at": "yesterday"}), ("stops",)],
        "restore: no time": [("prepare", {"card": card, "saved_at": None}), ("stops",)],
    }


def _captures() -> Dict[str, list]:
    return {
        "capture: a unit still open for writing": [
            ("prepare",), ("lease", False), ("writes", "A"), ("poll",), ("poll",), ("lease", True), ("writes", "A"), ("poll",),
            ("answered",)],
        "capture: open files cannot be checked": [
            ("prepare",), ("lease", None), ("writes", "A"), ("poll",), ("stops",), ("answered",)],
        "capture: open files cannot be checked and the card is taken out": [
            ("prepare",), ("lease", None), ("writes", "A"), ("poll",), ("stops", {"write": False})],
        "capture: a game that cannot be frozen": [
            ("prepare",), ("freezable", False), ("writes", "A"), ("poll",), ("freezable", True), ("poll",), ("writes", "A"),
            ("poll",), ("answered",)],
        "capture: a unit written and not closed": [("prepare",), ("writes", "A", UNIT, False), ("poll",), ("stops",), ("answered",)],
        "capture: an incomplete unit keeps its previous version": _saved() + [
            ("writes", "cut short"), ("poll",), ("writes", "thumb", "screen-1.zsc"), ("poll",), ("answered",), ("stops",),
            ("next session",)],
        "capture: a new unit incomplete is left out": [
            ("prepare",), ("writes", "A"), ("writes", "cut short", "save-0001.sav"), ("poll",), ("answered",), ("stops",)],
        "capture: nothing but an incomplete unit": [("prepare",), ("writes", "cut short"), ("poll",), ("stops",)],
        "capture: a unit deleted stays on the card": _saved() + [
            ("deletes",), ("writes", "B", "save-0001.sav"), ("poll",), ("answered",), ("next session",)],
        "capture: a directory under a unit's name": [("prepare",), ("makes a directory",), ("poll",), ("stops",)],
        "capture: a unit with a second name": _saved() + [("links", UNIT, "save-0001.sav"), ("poll",), ("answered",)],
        "capture: a file the card does not declare": [("prepare",), ("writes", "A", "notes.txt"), ("poll",), ("stops",)],
        "capture: events lost": _saved() + [("event", "lost"), ("poll",), ("writes", "B"), ("event", "lost"), ("poll",)],
        "capture: the directory moved away": _saved() + [("writes", "B"), ("event", "moved"), ("poll",), ("stops",)],
        "capture: the directory deleted at the end": _saved() + [("writes", "B"), ("event", "deleted"), ("stops",)],
        "capture: a check that fails as the system does": [
            ("prepare",), ("units cannot be checked", "an error of the system"), ("writes", "A"), ("poll",), ("heals",),
            ("stops",), ("answered",)],
        "capture: a check that fails as a fault": [
            ("prepare",), ("units cannot be checked", "a fault of the check"), ("writes", "A"), ("poll",), ("stops",)],
        "capture: one file more than a snapshot may hold": [("prepare",), ("writes units", 1), ("poll",), ("stops",)],
        "capture: as many files as a snapshot may hold": [("prepare",), ("writes units", 0), ("poll",), ("answered",)],
    }


def _bounds() -> Dict[str, "tuple[list, dict]"]:
    one = len(STATES["A"])
    return {
        "bound: two units over the card's bound": ([("prepare",), ("writes", "A"), ("writes", "B", "save-0001.sav"), ("poll",),
                                                    ("stops",)], {"max_bytes": one + 1}),
        "bound: a unit of exactly the card's bound": ([("prepare",), ("writes", "A"), ("poll",), ("answered",)], {"max_bytes": one}),
        "bound: with the unit the card still holds, over the bound": (
            _saved() + [("deletes",), ("writes", "B", "save-0001.sav"), ("poll",), ("stops",)], {"max_bytes": one + 1}),
        "bound: a card of the mun generation": (
            [("prepare", {"card": {UNIT: "A"}}), ("writes", "B"), ("poll",), ("answered",), ("stops",), ("next session",)],
            {"naming": "mun"}),
        "bound: a save of the earlier generation on a mun card": (
            [("prepare", {"card": {UNIT: "A"}, "format": "neptune-save/1"}), ("stops",)], {"naming": "mun"}),
    }


def _doubts() -> Dict[str, list]:
    refused = [("service", "save_failed")]
    return {
        "doubt: back to the confirmed state after an answer that never came": _saved() + _unanswered("B") + [
            ("writes", "A"), ("poll",), ("answered",), ("stops",), ("next session",)],
        "doubt: back to it after a write that failed in the writing": _saved() + [
            ("writes", "B"), ("poll",), ("answered", "save_io_error", {"detail": "EIO"}), ("writes", "A"), ("poll",),
            ("answered",), ("stops",), ("next session",)],
        "doubt: back to it after a write refused before writing": _saved() + [
            ("writes", "B"), ("poll",), ("answered", "save_busy"), ("writes", "A"), ("poll",), ("stops",)],
        "doubt: a refusal with no reason given": _saved() + [("writes", "B"), ("poll",), ("answered without a word",), ("stops",),
                                                         ("answered",)],
        "doubt: the same contents refused after the unanswered write": _saved() + _unanswered("B") + refused + [
            ("passes", 90), ("stops",), ("next session",)],
        "doubt: other contents refused after the unanswered write": _saved() + _unanswered("B") + refused + [
            ("writes", "C"), ("stops",), ("next session",)],
        "doubt: a write that fails after the unanswered write": _saved() + _unanswered("B") + [
            ("writes", "C"), ("poll",), ("answered", "save_io_error"), ("stops",), ("answered", "save_io_error")],
        "doubt: a newer write unanswered in its turn": _saved() + _unanswered("B") + _unanswered("C") + refused + [
            ("writes", "B"), ("stops",)],
        "doubt: the first write of the session never answered": [("prepare",)] + _unanswered("A") + [("stops",), ("answered",)],
        "doubt: never answered by the deadline": _saved() + [("writes", "B"), ("stops",), ("card wrote",), ("deadline",),
                                                             ("answered",), ("next session",)],
        "doubt: the deadline with nothing in flight": _saved() + [("stops",), ("deadline",)],
        "doubt: the card taken out with a write unanswered": _saved() + [("writes", "B"), ("poll",), ("stops", {"write": False}),
                                                                         ("deadline",)],
        "doubt: the card taken out with changes not captured": _saved() + [("writes", "B"), ("stops", {"write": False})],
        "doubt: the card service out of reach": _saved() + [("service", "out of reach"), ("writes", "B"), ("poll",),
                                                            ("service", "held"), ("writes", "B"), ("poll",), ("answered",)],
        "doubt: the session unknown to the card service at the end": _saved() + [("service", "no_session"), ("writes", "B"),
                                                                                 ("stops",)],
        "doubt: a write refused at the end is tried once": _saved() + [("writes", "B"), ("poll",), ("answered", "save_busy"),
                                                                       ("stops",), ("answered", "save_busy")],
    }


def _adoptions() -> Dict[str, list]:
    refused = [("service", "save_failed")]
    return {
        "adopted: nothing in doubt": _saved() + [("restarts",), ("poll",), ("stops",)],
        "adopted: before the first save": [("prepare",), ("restarts",), ("poll",), ("writes", "A"), ("poll",), ("answered",)],
        "adopted: before the first save, its record gone": [("prepare",), ("loses", "synced.json"), ("restarts",), ("poll",),
                                                            ("stops",)],
        "adopted: before the first save is confirmed, nothing whole to save": [("prepare",)] + _unanswered("A") + [
            ("spoils", "unanswered.json"), ("restarts",), ("writes", "cut short"), ("poll",), ("stops",)],
        "adopted: before the first save is confirmed, which did not land, nothing whole to save": [
            ("prepare",), ("writes", "A"), ("poll",), ("passes", 30), ("answered", "save_timeout"), ("spoils", "unanswered.json"),
            ("restarts",), ("writes", "cut short"), ("poll",), ("stops",)],
        "adopted: a restored save and nothing written": [("prepare", {"card": {UNIT: "A"}}), ("restarts",), ("poll",), ("stops",)],
        "adopted: a write in flight": _saved() + [
            ("writes", "B"), ("poll",), ("card wrote",), ("restarts",), ("poll",), ("answered",), ("stops",), ("next session",)],
        "adopted: the unanswered write, then back to the confirmed state": _saved() + _unanswered("B") + [
            ("restarts",), ("writes", "A"), ("poll",), ("answered",), ("stops",), ("next session",)],
        "adopted: the same contents refused": _saved() + _unanswered("B") + refused + [
            ("restarts",), ("passes", 90), ("stops",), ("next session",)],
        "adopted: other contents refused": _saved() + _unanswered("B") + refused + [
            ("restarts",), ("writes", "C"), ("stops",), ("next session",)],
        "adopted: a witness that cannot be read back": _saved() + _unanswered("B") + refused + [
            ("spoils", "unanswered.json"), ("restarts",), ("writes", "C"), ("stops",)],
        "adopted: twice": _saved() + _unanswered("B") + refused + [("restarts",), ("restarts",), ("stops",)],
        "adopted: a write that failed in the writing": _saved() + [
            ("writes", "B"), ("poll",), ("answered", "save_io_error"), ("restarts",), ("poll",), ("answered",), ("stops",)],
        "adopted: a failed write and the card service refusing": _saved() + [
            ("writes", "B"), ("poll",), ("answered", "save_io_error")] + refused + [("restarts",), ("stops",)],
        "adopted: the record of the last save damaged": _saved() + [
            ("spoils", "synced.json"), ("restarts",), ("writes", "cut short"), ("writes", "B", "save-0001.sav"), ("poll",),
            ("answered",), ("stops",)],
        "adopted: the record of the last save gone": _saved() + [("loses", "synced.json"), ("restarts",), ("poll",), ("answered",)],
        "adopted: a file where the save directory was": _saved() + [("puts in the way", "a file"), ("restarts",)],
        "adopted: a link where the save directory was": _saved() + [("puts in the way", "a link"), ("restarts",)],
        "adopted: a payload under a name that is no number": _saved() + [("leaves a half", 0, ".bak"), ("restarts",), ("stops",)],
    }


def _no_room() -> Dict[str, list]:
    witnesses = ("no room for", "unanswered.json", "failed.json")
    record = ("no room for", "synced.json")
    return {
        "no room: for the witness of the unanswered write": _saved() + [witnesses] + _unanswered("B") + [
            ("restarts",), ("writes", "A"), ("poll",), ("answered",), ("heals",), ("stops",), ("next session",)],
        "no room: for the witness at the adoption either": _saved() + [
            ("writes", "B"), ("poll",), ("card wrote",), witnesses, ("restarts",), ("restarts",), ("writes", "A"), ("poll",),
            ("answered",), ("stops",)],
        "no room: for the witness of a failed write": _saved() + [witnesses, ("writes", "B"), ("poll",),
                                                                  ("answered", "save_io_error"), ("restarts",), ("stops",)],
        "no room: for the record of a confirmed write": _saved() + [
            record, ("writes", "B"), ("poll",), ("answered",), ("writes", "C"), ("poll",), ("answered",), ("writes", "D"),
            ("poll",), ("answered",), ("restarts",), ("poll",), ("answered",), ("heals",), ("writes", "A"), ("poll",),
            ("answered",), ("stops",), ("next session",)],
        "no room: for the first record": [record, ("prepare",)],
        "no room: nor can a payload be removed": _saved() + [
            record, ("cannot remove", "payload-"), ("writes", "B"), ("poll",), ("answered",), ("writes", "C"), ("poll",),
            ("answered",), ("writes", "D"), ("poll",), ("answered",), ("writes", "A"), ("poll",), ("heals",), ("writes", "B"),
            ("poll",), ("answered",), ("stops",), ("next session",)],
        "no room: for a payload": _saved() + [("no room for", "payload-2.json.tmp"), ("writes", "B"), ("poll",), ("heals",),
                                              ("writes", "C"), ("poll",), ("answered",)],
    }


def _left_behind() -> Dict[str, list]:
    failing = [("writes", "B"), ("poll",), ("writes", "C"), ("poll",), ("writes", "B"), ("poll",), ("writes", "C"), ("poll",)]
    saves_again = [("heals",), ("service", "held"), ("writes", "D"), ("poll",), ("answered",), ("stops",), ("next session",)]
    out = [("service", "out of reach")]
    return {
        "left behind: payloads that stop midway": _saved() + [("payloads stop midway",)] + failing + saves_again,
        "left behind: halves that cannot be removed": _saved() + [("payloads stop midway",), ("cannot remove", "payload-")]
        + failing + saves_again,
        "left behind: halves that cannot be removed, adopted, the card service refusing": _saved() + [
            ("payloads stop midway",), ("cannot remove", "payload-")] + failing + [
            ("restarts",), ("service", "save_failed"), ("poll",), ("stops",), ("next session",)],
        "left behind: halves that cannot be removed, adopted, then saved": _saved() + [
            ("payloads stop midway",), ("cannot remove", "payload-")] + failing + [("restarts",)] + saves_again,
        "left behind: refused payloads that can be removed": _saved() + out + failing + saves_again,
        "left behind: refused payloads that cannot be removed": _saved() + out + [("cannot remove", "payload-")] + failing
        + saves_again,
        "left behind: refused payloads that cannot be removed, adopted": _saved() + out + [("cannot remove", "payload-")]
        + failing + [("restarts",)] + failing + saves_again,
        "left behind: payloads refused before writing that cannot be removed": _saved() + [
            ("service", "save_busy"), ("cannot remove", "payload-")] + failing + saves_again,
        "left behind: a payload that cannot take its name": _saved() + [("cannot rename", "payload-")] + failing[:4] + saves_again,
        "left behind: one that can neither take its name nor be removed": _saved() + [
            ("cannot rename", "payload-"), ("cannot remove", "payload-")] + failing + saves_again,
        "left behind: a launcher stopped while it prepared a payload": _saved() + [
            ("writes", "B"), ("leaves a half", 2, ".tmp"), ("restarts",), ("service", "save_failed"), ("stops",),
            ("next session",)],
        "left behind: stopped so, and the half cannot be removed": _saved() + [
            ("writes", "B"), ("leaves a half", 2, ".tmp"), ("cannot remove", "payload-"), ("restarts",), ("poll",), ("answered",),
            ("heals",), ("writes", "C"), ("poll",), ("answered",), ("stops",)],
        "left behind: a half under a payload's own name": _saved() + [
            ("writes", "B"), ("leaves a half", 2, ""), ("restarts",), ("service", "save_failed"), ("stops",)],
    }


def _beside_the_witness() -> Dict[str, list]:
    refused = [("service", "save_failed")]
    a_refused_stays = [("prepare",), ("cannot remove", "payload-"), ("service", "save_failed"), ("writes", "A"), ("poll",),
                       ("service", "held")] + _unanswered("B") + [("heals",)]
    # The record cannot be kept until the next write is in doubt: it is
    # tried again at every tick, and kept, the payload would be the record.
    a_confirmed_stays = [("no room for", "synced.json")] + _saved()[1:] + [("cannot remove", "payload-")] \
        + _unanswered("B") + [("heals",)]
    a_confirmed_stays = [("prepare",)] + a_confirmed_stays
    c_in_flight = _saved() + _unanswered("B") + [("writes", "C"), ("poll",), ("card wrote",)]
    scenes: Dict[str, list] = {}
    for told, before in (("an older payload refused", a_refused_stays), ("an older payload confirmed", a_confirmed_stays),
                         ("a newer payload in flight", c_in_flight)):
        scenes.update({
            f"beside the witness: {told}, not adopted": before + refused + [("passes", 90), ("stops",), ("next session",)],
            f"beside the witness: {told}, adopted, nothing changed": before + refused + [
                ("restarts",), ("passes", 90), ("stops",), ("next session",)],
            f"beside the witness: {told}, adopted twice": before + refused + [("restarts",), ("restarts",), ("stops",)],
            f"beside the witness: {told}, adopted, back to the other": before + refused + [
                ("restarts",), ("writes", "A" if told.startswith("an older") else "B"), ("stops",), ("next session",)],
            f"beside the witness: {told}, adopted, contents in neither": before + refused + [
                ("restarts",), ("writes", "D"), ("stops",), ("next session",)],
            f"beside the witness: {told}, adopted, a write confirmed": before + [
                ("restarts",), ("writes", "D"), ("poll",), ("answered",), ("stops",), ("next session",)],
            f"beside the witness: {told}, adopted, a newer write unanswered": before + [("restarts",)] + _unanswered("D")
            + refused + [("stops",)],
            f"beside the witness: {told}, adopted, the card taken out": before + [("restarts",), ("stops", {"write": False})],
        })
    scenes.update({
        "beside the witness: the older payload unreadable": a_refused_stays + refused + [
            ("spoils", "payload-1.json"), ("restarts",), ("writes", "D"), ("stops",)],
        "beside the witness: the witness unreadable": a_refused_stays + refused + [
            ("spoils", "unanswered.json"), ("restarts",), ("writes", "D"), ("stops",)],
        "beside the witness: an older payload and a later one, both refused": a_refused_stays[:-1] + refused + [
            ("writes", "C"), ("poll",), ("restarts",), ("heals",), ("restarts",), ("stops",), ("next session",)],
        "beside the witness: a failed write and an older payload": [
            ("prepare",), ("cannot remove", "payload-"), ("service", "save_failed"), ("writes", "A"), ("poll",),
            ("service", "held"), ("writes", "B"), ("poll",), ("answered", "save_io_error"), ("heals",)] + refused + [
            ("restarts",), ("stops",)],
        "beside the witness: no witness could be made and an older payload stays": [
            ("prepare",), ("cannot remove", "payload-"), ("service", "save_failed"), ("writes", "A"), ("poll",),
            ("service", "held"), ("no room for", "unanswered.json")] + _unanswered("B") + refused + [
            ("restarts",), ("heals",), ("stops",), ("next session",)],
        "beside the witness: halves, an unanswered write, adopted, the card taken out": _saved() + [
            ("payloads stop midway",), ("cannot remove", "payload-"), ("writes", "C"), ("poll",), ("heals",),
            ("cannot remove", "payload-")] + _unanswered("B") + [("restarts",), ("heals",), ("stops", {"write": False})],
    })
    return scenes


def _carried() -> Dict[str, list]:
    """Two units on the card, one of them then missing from the game's
    directory while what the card holds of it is or is not known."""
    other = "save-0001.sav"
    both = _saved() + [("writes", "B", other), ("poll",), ("answered",)]
    not_recorded = both + [("no room for", "synced.json"), ("writes", "B"), ("poll",), ("answered",)]
    goes_on = [("deletes",), ("writes", "C", other), ("poll",)]
    ends = [("stops",), ("next session",)]
    return {
        "carried: a confirmed write not recorded, by the launcher that was told": not_recorded + goes_on + [("answered",)] + ends,
        "carried: a confirmed write not recorded, adopted": not_recorded + [("restarts",)] + goes_on + [("answered",)] + ends,
        "carried: a confirmed write not recorded, adopted, every unit in place": not_recorded + [
            ("restarts",), ("writes", "C", other), ("poll",), ("answered",)] + ends,
        "carried: a confirmed write recorded at the next tick, adopted": not_recorded + [("heals",), ("poll",), ("restarts",)]
        + goes_on + [("answered",)] + ends,
        "carried: an unanswered write the card made": both + _unanswered("B") + goes_on + [("answered",)] + ends,
        "carried: an unanswered write the card made, adopted": both + _unanswered("B") + [("restarts",)] + goes_on
        + [("answered",)] + ends,
        "carried: an unanswered write that cannot be read back, adopted": both + _unanswered("B") + [
            ("spoils", "unanswered.json"), ("restarts",)] + goes_on + ends,
        "carried: a unit only the unanswered write held": _saved() + [
            ("writes", "B", other), ("poll",), ("card wrote",), ("passes", 30), ("answered", "save_timeout"), ("deletes", other),
            ("writes", "C"), ("poll",), ("answered",)] + ends,
        "carried: a unit only the unanswered write held, its payload since unreadable": _saved() + [
            ("writes", "B", other), ("poll",), ("card wrote",), ("passes", 30), ("answered", "save_timeout"), ("deletes", other),
            ("spoils", "unanswered.json"), ("writes", "C"), ("poll",), ("answered",)] + ends,
        "carried: in doubt, a unit the record and the write agree on": both + _unanswered("B") + [
            ("deletes", other), ("writes", "C"), ("poll",), ("answered",)] + ends,
        "carried: a write refused before writing leaves the record's unit": both + [
            ("service", "save_busy"), ("writes", "B"), ("poll",), ("service", "held")] + goes_on + [("answered",)] + ends,
    }


def _asked() -> Dict[str, list]:
    """A write in doubt (A confirmed, B on the card with no answer), and
    what the card service says the card holds when the launcher asks
    before its next save."""
    in_doubt = _saved() + _unanswered("B")
    ends = [("stops",), ("next session",)]
    return {
        "asked: answered, and the next save written over what the card holds": in_doubt + [
            ("writes", "C"), ("poll",), ("answered",)] + ends,
        "asked: the question out of reach, back at the unanswered state": in_doubt + [
            ("question", "out of reach"), ("writes", "B"), ("poll",)] + ends,
        "asked: the question refused, other contents": in_doubt + [
            ("question", "card_unavailable"), ("writes", "C"), ("poll",)] + ends,
        "asked: the question refused, then answered at the last capture": in_doubt + [
            ("question", "card_unavailable"), ("writes", "C"), ("poll",), ("question", "answered"), ("stops",), ("answered",),
            ("next session",)],
        "asked: the question unanswered by the deadline": in_doubt + [
            ("question", "unanswered"), ("writes", "C"), ("poll",), ("stops",), ("deadline",), ("next session",)],
        "asked: refused as changed, asked again once, and written at the last capture": in_doubt + [
            ("service", "save_changed"), ("writes", "C"), ("poll",), ("service", "held"), ("stops",), ("answered",),
            ("next session",)],
        "asked: a write in doubt again after an answer": in_doubt + [
            ("writes", "C"), ("poll",), ("passes", 30), ("answered", "save_timeout"), ("writes", "D"), ("poll",),
            ("answered",)] + ends,
    }


def _kept() -> Dict[str, list]:
    """Every kind of file a session keeps, at once."""
    failed = _saved() + [("writes", "B"), ("poll",), ("answered", "save_io_error")]
    refused = [("writes", "C"), ("poll",), ("writes", "D"), ("poll",), ("writes", "C"), ("poll",), ("writes", "D"), ("poll",)]
    saves_again = [("heals",), ("service", "held"), ("writes", "A"), ("poll",), ("answered",), ("stops",), ("next session",)]
    return {
        "kept: a failed write, payloads refused that cannot be removed, adopted again and again": failed + [
            ("cannot remove", "payload-"), ("service", "out of reach")] + refused + [("restarts",)] + refused + [("restarts",)]
        + refused + saves_again,
        "kept: the same, and no payload can be set aside": failed + [
            ("cannot remove", "payload-"), ("no room for", "others.json"), ("service", "out of reach")] + refused + [("restarts",)]
        + refused + [("restarts",)] + refused + saves_again,
    }


def _listings() -> Dict[str, list]:
    """A launcher adopts the session and cannot list what it keeps: B is
    on the card unanswered, its payload where it was written, and the game
    back at A, which the record names."""
    b_in_flight = _saved() + [("writes", "B"), ("poll",), ("card wrote",), ("writes", "A")]
    scenes: Dict[str, list] = {}
    for how in ("on opening", "after 0", "after 1"):
        adopted = [("cannot list", how), ("restarts",), ("poll",)]
        scenes.update({
            f"not listed, {how}: listed again and settled": b_in_flight + adopted + [
                ("heals",), ("poll",), ("answered",), ("stops",), ("next session",)],
            f"not listed, {how}: listed again, the card service refusing": b_in_flight + adopted + [
                ("heals",), ("service", "save_failed"), ("poll",), ("stops",), ("next session",)],
            f"not listed, {how}: listed only for the last capture": b_in_flight + adopted + [
                ("heals",), ("stops",), ("answered",), ("next session",)],
            f"not listed, {how}: never listed": b_in_flight + adopted + [("passes", 90), ("stops",), ("next session",)],
            f"not listed, {how}: never listed, the card taken out": b_in_flight + adopted + [("stops", {"write": False})],
            f"not listed, {how}: nothing in doubt": _saved() + adopted + [("heals",), ("poll",), ("stops",), ("next session",)],
            f"not listed, {how}: nothing in doubt, never listed": _saved() + adopted + [("stops",), ("next session",)],
        })
    return scenes


def _restarts_again() -> Dict[str, list]:
    """Writes that may be on the card, and launcher after launcher."""
    # B on the card unanswered, no witness could be made; C refused, and
    # its payload could not be removed.
    b_and_c = [("prepare",), ("no room for", "unanswered.json")] + _unanswered("B") + [
        ("heals",), ("cannot remove", "payload-"), ("service", "save_failed"), ("writes", "C"), ("poll",), ("heals",)]
    scenes: Dict[str, list] = {}
    for last in ("B", "A"):
        for adoptions in (1, 2, 3):
            scenes[f"adopted again: {adoptions} time(s), the game at {last}"] = b_and_c + [("writes", last)] \
                + [("restarts",)] * adoptions + [("stops",), ("next session",)]
    scenes["adopted again: 3 time(s), the card service back"] = b_and_c + [("writes", "A")] + [("restarts",)] * 3 + [
        ("service", "held"), ("poll",), ("answered",), ("stops",), ("next session",)]

    def each_unanswered(states: str) -> list:
        steps: list = [("prepare",)]
        for state in states:
            steps += [("writes", state), ("poll",), ("card wrote",), ("restarts",)]
        return steps
    refused = [("service", "save_failed")]
    scenes.update({
        "adopted again: two unanswered, each known": each_unanswered("AB") + refused + [("writes", "D"), ("stops",), ("next session",)],
        "adopted again: three unanswered, set aside": each_unanswered("ABC") + refused + [
            ("writes", "D"), ("poll",), ("restarts",), ("stops",), ("next session",)],
        "adopted again: five unanswered, set aside": each_unanswered("ABCDA") + refused + [
            ("writes", "B"), ("poll",), ("restarts",), ("stops",), ("next session",)],
        "adopted again: three unanswered, then one confirmed": each_unanswered("ABC") + [
            ("writes", "D"), ("poll",), ("answered",), ("stops",), ("next session",)],
        "adopted again: three unanswered that cannot be set aside": each_unanswered("ABC")[:-1] + [
            ("no room for", "others.json"), ("restarts",)] + refused + [("writes", "D"), ("poll",), ("heals",), ("restarts",),
                                                                        ("stops",), ("next session",)],
        # Never set aside: they stay where they were written and are
        # counted, and at the bound no further one is added to them.
        "adopted again: seven unanswered, never set aside": [("prepare",), ("no room for", "others.json")]
        + each_unanswered("ABCDABC")[1:] + [("stops",), ("next session",)],
        "adopted again: seven unanswered, never set aside, then one confirmed": [("prepare",), ("no room for", "others.json")]
        + each_unanswered("ABCDABC")[1:] + [("heals",), ("writes", "D"), ("poll",), ("answered",), ("stops",), ("next session",)],
        "adopted again: one set aside cannot be read back": each_unanswered("ABC") + [
            ("spoils", "others.json"), ("restarts",)] + refused + [("writes", "D"), ("stops",)],
    })
    # One launcher, two writes it gave up on: A still being written, B
    # behind it. The card comes to hold A.
    neither = [("prepare",), ("writes", "A"), ("poll",), ("passes", 30), ("answered", "save_timeout"),
               ("writes", "B"), ("poll",), ("passes", 30), ("answered", "save_timeout")]
    for last in ("A", "B", "D"):
        scenes[f"two unanswered in one session: the game at {last}"] = neither + refused + [
            ("writes", last), ("stops",), ("card wrote", 0), ("next session",)]
    scenes.update({
        "two unanswered in one session: adopted": neither + [("restarts",)] + refused + [("writes", "A"), ("stops",)],
        "two unanswered in one session: the same contents twice": [("prepare",)] + _unanswered("B") + [
            ("writes", "B"), ("poll",), ("passes", 30), ("answered", "save_timeout"), ("stops", {"write": False})],
        "two unanswered in one session: a third sets the first aside": neither + [
            ("writes", "C"), ("poll",), ("passes", 30), ("answered", "save_timeout")] + refused + [("writes", "D"), ("stops",)],
    })
    return scenes


def _refusals() -> Dict[str, list]:
    """B on the card unanswered and A refused; then the last capture,
    which ends before anything is sent."""
    b_then_a = [("prepare",)] + _unanswered("B") + [("service", "save_failed"), ("writes", "A"), ("poll",)]
    at_the_bound = [("prepare",)] + _unanswered("B") + [("cannot remove", "payload-"), ("service", "save_failed"),
                                                        ("writes", "A"), ("poll",), ("writes", "C"), ("poll",)]
    scenes: Dict[str, list] = {}
    for last, told in (("B", "back at the unanswered state"), ("D", "other contents")):
        scenes.update({
            f"a refusal and its capture: sent and refused, {told}": b_then_a + [("writes", last), ("stops",), ("next session",)],
            f"a refusal and its capture: at the bound, {told}": at_the_bound + [("writes", last), ("poll",), ("stops",), ("next session",)],
            f"a refusal and its capture: no payload can be finished, {told}": b_then_a + [
                ("payloads stop midway",), ("writes", last), ("poll",), ("stops",), ("next session",)],
            f"a refusal and its capture: no payload can be begun, {told}": b_then_a + [
                ("no room for", "payload-3.json.tmp", "payload-4.json.tmp"), ("writes", last), ("stops",), ("next session",)],
            f"a refusal and its capture: the card taken out, {told}": b_then_a + [("writes", last), ("stops", {"write": False})],
        })
    scenes.update({
        "a refusal and its capture: more units than a save may hold": b_then_a + [("writes units", 1), ("stops",), ("next session",)],
        "a refusal and its capture: the game cannot be frozen": b_then_a + [("freezable", False), ("writes", "B"), ("poll",)],
        "a refusal and its capture: no save point": b_then_a + [("lease", False), ("writes", "B"), ("poll",)],
        "a refusal and its capture: the units cannot be checked": b_then_a + [
            ("units cannot be checked", "an error of the system"), ("writes", "B"), ("stops",)],
        "a refusal and its capture: the card service back": b_then_a + [
            ("service", "held"), ("writes", "D"), ("poll",), ("answered",), ("stops",), ("next session",)],
    })
    return scenes


def observe_directory_saves(service) -> dict:
    os.environ["TZ"] = "UTC"
    time.tzset()
    records: dict = {}
    for scenes in (_ordinary(), _restores(), _captures(), _doubts(), _adoptions(), _no_room(), _left_behind(),
                   _beside_the_witness(), _carried(), _asked(), _kept(), _listings(), _restarts_again(), _refusals()):
        for told, steps in scenes.items():
            _play(service, records, told, steps)
    for told, (steps, spec) in _bounds().items():
        _play(service, records, told, steps, spec)
    home = sys.modules[service.DirectorySync.__module__]
    records["figures"] = {"returned": {
        "stale payloads": home.STALE_PAYLOADS_MAX, "unfinished": home.PAYLOAD_UNFINISHED,
        "kept apart": getattr(home, "UNANSWERED_APART_MAX", None), "kept in all": getattr(home, "KEPT_PAYLOADS_MAX", None),
        "nothing written": sorted(home.NOTHING_WRITTEN), "witnesses": list(service.DirectorySync.WITNESSES),
        "no lease": home.NO_LEASE, "unverified": home.SAVE_UNVERIFIED, "schema": home.DIRECTORY_SAVE_SCHEMA}}
    return records
