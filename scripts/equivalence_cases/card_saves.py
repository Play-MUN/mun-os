"""The files of a save on a card: written, kept as the previous copy, read
back for the next launch, and the launcher's payload file read.

The functions are reached by the names the card service module holds and
called with the keyword arguments its own manager passes them, read from
the manager. They work on real directories made for each scene; what is
compared is the value returned or the refusal, every call made to the
file system in its order (`fsync` and the remounts among them: the order
is what makes a save durable), the files left afterwards and the lines
logged.

`observe_card_saves(service)` is given the tree's card service module and
returns what the comparison reads (scripts/equivalence.py)."""
import ast
import base64
import contextlib
import errno
import hashlib
import inspect
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Dict, List, Optional

# The save formats of the two card generations (docs/game-cards.md), written
# here from the contract and not read from either tree.
FORMATS = {"earlier": "neptune-save/1", "mun": "mun-save/1"}
OBJECT_GAME = {"id": "mun.collect", "saves": "saves", "version": "0.1.0", "naming": "mun"}
FILES_GAME = {"id": "sample.lab", "saves": "saves", "version": "1.1.3", "naming": "mun",
              "saves_directory": ".Sample/save", "saves_units": ["*.sav"], "saves_checks": ["zlib-xml"],
              "saves_max_bytes": 64 * 1024}
UNITS = [zlib.compress(text) for text in (b"<?xml version='1.0'?>\n<Flag a='1'/><Pos x='2' y='3'/>\n\0",
                                          b"<Flag a='2'/><Pos x='9' y='9'/>\n\0",
                                          b"<Flag a='3'/><Pos x='4' y='4'/>\n\0")]
FLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_EXCL", "O_TRUNC", "O_APPEND", "O_NOFOLLOW", "O_DIRECTORY",
         "O_CLOEXEC", "O_NONBLOCK", "O_NOCTTY")
STAMP = re.compile(r"damaged-\d{8}T\d{6}Z")
_JOURNAL: List[str] = []     # the service's `log` writes here while it is observed


class Scene:
    """A directory of its own with a card's mount, the console's store, a
    session's work directory and the launch root in it, and the journal of
    what the code asked of the file system there. Calls that do not touch
    the scene (the interpreter's own) are neither recorded nor counted."""
    RECORDED = ("open", "close", "read", "write", "fsync", "stat", "lstat", "fstat", "mkdir", "link", "replace",
                "unlink", "fchown")

    def __init__(self, service):
        self.service = service
        self.root = Path(tempfile.mkdtemp(prefix="equivalence-saves-")).resolve()
        for name in ("card", "work", "launch"):
            (self.root / name).mkdir()
        self.calls: List[list] = []
        del _JOURNAL[:]
        self.lines = _JOURNAL                 # what the service logs, as the scene finds it
        self.fds: Dict[int, str] = {}
        self.fail_at: Optional[int] = None
        self.fail_with = errno.EIO
        self.real = {name: getattr(os, name) for name in self.RECORDED}
        self.real_sleep = time.sleep

    # --- names as the comparison reads them ---------------------------------
    def plain(self, text) -> str:
        return STAMP.sub("damaged-<time>", str(text).replace(str(self.root), "."))

    def where(self, path, dir_fd=None) -> Optional[str]:
        if dir_fd is not None:
            return f"{self.fds[dir_fd]}/{os.fsdecode(path)}" if dir_fd in self.fds else None
        if isinstance(path, int):
            return self.fds.get(path)
        text = os.fsdecode(path)
        if text == str(self.root) or text.startswith(str(self.root) + "/"):
            return self.plain(text)
        return None

    def note(self, *entry) -> None:
        number = len(self.calls)
        self.calls.append([self.plain(item) if isinstance(item, str) else item for item in entry])
        if number == self.fail_at:
            self.calls[-1].append(f"refused: {errno.errorcode[self.fail_with]}")
            raise OSError(self.fail_with, os.strerror(self.fail_with))

    # --- the file system, recorded -------------------------------------------
    def _open(self, path, flags, mode=0o777, *, dir_fd=None):
        place = self.where(path, dir_fd)
        if place is None:
            return self.real["open"](path, flags, mode, dir_fd=dir_fd)
        named = [name for name in FLAGS if flags & getattr(os, name, 0)]
        self.note("open", place, named, *([oct(mode)] if flags & os.O_CREAT else []))
        fd = self.real["open"](path, flags, mode, dir_fd=dir_fd)
        self.fds[fd] = place
        return fd

    def _close(self, fd):
        if fd in self.fds:
            self.calls.append(["close", self.plain(self.fds.pop(fd))])    # recorded, never refused
        return self.real["close"](fd)

    def _on_fd(self, name):
        def call(fd, *arguments):
            if fd in self.fds:
                extra = [len(arguments[0])] if name == "write" else list(arguments[:1]) if name == "read" else []
                self.note(name, self.fds[fd], *extra)
            return self.real[name](fd, *arguments)
        return call

    def _on_path(self, name):
        def call(path, *arguments, dir_fd=None, **options):
            place = self.where(path, dir_fd)
            if place is not None:
                self.note(name, place, *([oct(arguments[0])] if name == "mkdir" and arguments else []),
                          *(["no link followed"] if options.get("follow_symlinks") is False else []))
            if dir_fd is not None:
                options["dir_fd"] = dir_fd
            return self.real[name](path, *arguments, **options)
        return call

    def _on_two(self, name):
        def call(source, target, *, src_dir_fd=None, dst_dir_fd=None, **options):
            places = self.where(source, src_dir_fd), self.where(target, dst_dir_fd)
            if None not in places:
                self.note(name, *places)
            return self.real[name](source, target, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd, **options)
        return call

    @contextlib.contextmanager
    def recording(self):
        """While the code under observation runs. `time.sleep` is recorded in
        the same journal and not slept."""
        wrapped = {"open": self._open, "close": self._close,
                   **{name: self._on_fd(name) for name in ("read", "write", "fsync", "fstat", "fchown")},
                   **{name: self._on_path(name) for name in ("stat", "lstat", "mkdir", "unlink")},
                   **{name: self._on_two(name) for name in ("link", "replace")}}
        for name, function in wrapped.items():
            setattr(os, name, function)
        time.sleep = lambda seconds: self.calls.append(["sleep", seconds])
        try:
            yield
        finally:
            for name, function in self.real.items():
                setattr(os, name, function)
            time.sleep = self.real_sleep
            self.fds.clear()

    # --- what a scene leaves ---------------------------------------------------
    def left(self) -> List[list]:
        found = []
        for path in sorted(self.root.rglob("*")):
            status = path.lstat()
            kind = ("link" if stat.S_ISLNK(status.st_mode) else "directory" if stat.S_ISDIR(status.st_mode)
                    else "file" if stat.S_ISREG(status.st_mode) else "other")
            entry = [self.plain(path), kind]
            if kind == "file":
                entry += [status.st_size, hashlib.sha256(path.read_bytes()).hexdigest()[:16], status.st_nlink,
                          oct(status.st_mode & 0o777)]
            found.append(entry)
        return found

    def record(self, outcome: dict, also: Optional[dict] = None) -> dict:
        record = {**outcome, "calls": self.calls, "left": self.left(), "log": [self.plain(line) for line in self.lines],
                  **(also or {})}
        shutil.rmtree(self.root, ignore_errors=True)
        return record

    def outcome(self, function: Callable[[], object]) -> dict:
        """What the call came to: its value, the service's own refusal, or
        whatever else it raised."""
        try:
            with self.recording():
                value = function()
        except self.service.CardError as exc:
            return {"refused": [exc.code, self.plain(exc.message), self.plain(exc.detail)]}
        except Exception as exc:  # noqa: BLE001 - what it raised is the observation
            return {"raised": [type(exc).__name__, self.plain(exc)]}
        return {"returned": json.loads(self.plain(json.dumps(value, sort_keys=True, default=repr)))}


def as_the_manager_calls(service, name: str, *arguments, **options):
    """`name(*arguments, ...)` of the service with the keyword arguments its
    own manager passes that function at every call it makes of it, read
    from the manager and evaluated among the service's names: what is
    observed is the call the service makes, however the way to make it
    changes. A keyword only some of its calls pass is the scene's to give
    (`options`)."""
    if name not in _MANAGER_GIVES:
        calls = [node for node in ast.walk(ast.parse(inspect.getsource(service.CardManager).lstrip()))
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name]
        if not calls:
            raise SystemExit(f"the manager never calls {name}")
        every = set.intersection(*({(keyword.arg, ast.dump(keyword.value)) for keyword in call.keywords} for call in calls))
        _MANAGER_GIVES[name] = {keyword.arg: eval(compile(ast.Expression(keyword.value), "<manager>", "eval"), vars(service))  # noqa: S307
                                for keyword in calls[0].keywords if (keyword.arg, ast.dump(keyword.value)) in every}
    return getattr(service, name)(*arguments, **_MANAGER_GIVES[name], **options)


_MANAGER_GIVES: Dict[str, dict] = {}     # read once: an observation runs one service of one tree


def _home_of(service, name: str):
    """The module that defines the function the service holds under `name`:
    where that function reads its constants."""
    return sys.modules[getattr(service, name).__module__]


# ------------------------------------------------------------- what is saved
def _files(unit: bytes) -> dict:
    return {"files": [{"path": "save-0000.sav", "size": len(unit), "sha256": hashlib.sha256(unit).hexdigest(),
                       "data": base64.b64encode(unit).decode("ascii")}]}


def _envelope(service, info: dict, payload: object, **over) -> bytes:
    """The bytes the manager hands the write: the console's envelope around
    the payload, as `CardManager.save` builds it."""
    document = {"format": FORMATS[info.get("naming", "earlier")], "game": info["id"], "content_version": info["version"],
                "schema": 1, "saved_at": "2026-01-02T03:04:05Z", "session": "s1", "insertion": "ins-1", "payload": payload}
    if info.get("saves_directory"):
        document["payload_kind"] = "files"
    document.update(over)
    return as_the_manager_calls(service, "_save_bytes", document) + b"\n"


def _saves(service, info: dict) -> List[bytes]:
    """Three successive saves of the game, each different from the others."""
    if info.get("saves_directory"):
        return [_envelope(service, info, _files(unit)) for unit in UNITS]
    return [_envelope(service, info, {"level": level, "name": "Ñu"}) for level in (1, 2, 3)]


class Mount:
    """The mounter as the write uses it: asked to remount, and able to refuse."""

    def __init__(self, scene: Scene, refuse: Optional[dict] = None):
        self.scene, self.refuse = scene, refuse or {}

    def remount(self, card, rw: bool) -> None:
        self.scene.calls.append(["remount", "read-write" if rw else "read-only"])
        if rw in self.refuse:
            raise self.scene.service.CardError(*self.refuse[rw])


def _card(scene: Scene, store: bool = False) -> SimpleNamespace:
    return SimpleNamespace(slot="c1", serial="NPT-observed", mount=str(scene.root / "card"),
                           store=str(scene.root / "store" / "mun.collect") if store else None, writable=False)


def _write(scene: Scene, card, info: dict, data: bytes, generations=(7, 7, 7), refuse: Optional[dict] = None) -> dict:
    """One write through `_write_save`, the card's generation answering
    `generations` in turn (the last one for ever)."""
    answers = list(generations[1:])

    def current() -> int:
        return answers.pop(0) if len(answers) > 1 else answers[0]
    return scene.outcome(lambda: as_the_manager_calls(scene.service, "_write_save", Mount(scene, refuse), card, info, data,
                                                      generations[0], current))


def _written(service, info: dict, count: int, store: bool = False) -> "tuple[Scene, SimpleNamespace]":
    """A scene in which `count` saves were already written, by the code
    observed and unrecorded: the state a later step starts from."""
    scene = Scene(service)
    card = _card(scene, store)
    for data in _saves(service, info)[:count]:
        done = _write(scene, card, info, data)
        if "returned" not in done:
            raise SystemExit(f"a scene could not be prepared: {done}")
    del scene.calls[:], scene.lines[:]
    return scene, card


def _garbage(scene: Scene, folder: Path) -> None:
    (folder / "save.json").write_bytes(b"{ not a save")


def _missing(scene: Scene, folder: Path) -> None:
    (folder / "save.json").unlink()


def _write_scenes(service, records: dict) -> None:
    for info, game in ((OBJECT_GAME, "an object save"), (FILES_GAME, "a directory save")):
        saves = _saves(service, info)
        for count, told in ((0, "the first save of a card"), (1, "the second keeps the first as the previous copy"),
                            (2, "the third replaces the previous copy")):
            scene, card = _written(service, info, count)
            records[f"write, {game}: {told}"] = scene.record(_write(scene, card, info, saves[count]),
                                                             {"writable afterwards": card.writable})
        scene, card = _written(service, info, 1, store=True)
        records[f"write, {game}: in the console's store nothing is remounted"] = scene.record(
            _write(scene, card, info, saves[1]), {"writable afterwards": card.writable})

    info, saves = OBJECT_GAME, _saves(service, OBJECT_GAME)

    def prepared(told: str, arrange: Callable[[Scene, Path], None], count: int = 1, **options) -> None:
        scene, card = _written(service, info, count)
        arrange(scene, scene.root / "card" / "saves" / info["id"])
        records[f"write: {told}"] = scene.record(_write(scene, card, info, saves[count], **options),
                                                 {"writable afterwards": card.writable})

    def linked(scene: Scene, folder: Path) -> None:
        (scene.root / "elsewhere").mkdir()
        shutil.rmtree(scene.root / "card" / "saves")
        (scene.root / "card" / "saves").symlink_to(scene.root / "elsewhere")

    def current_is_a_link(scene: Scene, folder: Path) -> None:
        (scene.root / "content").write_bytes(b"the card's own content")
        (folder / "save.json").unlink()
        (folder / "save.json").symlink_to(scene.root / "content")

    prepared("the saves location is a link", linked)
    prepared("the current save is not an envelope, and is kept aside", _garbage)
    prepared("the current save is a link, moved aside and never opened", current_is_a_link)
    prepared("a temporary file was left by an earlier write", lambda scene, folder: (folder / "save.json.tmp").write_bytes(b"half"))
    prepared("a link was left under the temporary name",
             lambda scene, folder: (folder / "save.json.tmp").symlink_to(folder / "save.json"))
    prepared("the previous copy's name is a directory", lambda scene, folder: (folder / "save.json.prev").mkdir(), count=1)
    prepared("the card was taken out before the write", lambda scene, folder: None, generations=(7, 8))
    prepared("the card was taken out while the temporary file was written", lambda scene, folder: None, generations=(7, 7, 8))
    prepared("the card cannot be made writable", lambda scene, folder: None,
             refuse={True: ("card_removed", "La tarjeta se retiró", "remount")})
    prepared("the card cannot be closed again: the save is written and not confirmed", lambda scene, folder: None,
             refuse={False: ("sync_failed", "No se pudo cerrar la tarjeta", "remount ro")})
    prepared("the card cannot be closed again, for another reason", lambda scene, folder: None,
             refuse={False: ("card_removed", "La tarjeta se retiró", "remount ro")})

    scene, card = _written(service, info, 1)
    card.mount = None
    records["write: the card has no mount any more"] = scene.record(_write(scene, card, info, saves[1]))
    scene, card = _written(service, info, 0)
    records["write: an identifier that cannot be a path"] = scene.record(
        _write(scene, card, {**info, "id": "../outside"}, saves[0]), {"writable afterwards": card.writable})
    scene, card = _written(service, info, 0)
    records["write: a saves location that leaves the card"] = scene.record(
        _write(scene, card, {**info, "saves": "saves/../../outside"}, saves[0]), {"writable afterwards": card.writable})

    # The laboratory's pause, where it falls among the calls.
    scene, card = _written(service, info, 1)
    home = _home_of(service, "_write_save")
    kept, home.SAVE_DELAY = home.SAVE_DELAY, 0.25
    try:
        records["write: the laboratory's pause, after the temporary file is safe and before anything is replaced"] = \
            scene.record(_write(scene, card, info, saves[1]))
    finally:
        home.SAVE_DELAY = kept

    # Every call of a second write refused in turn, three ways: what is
    # answered, what stays on the card and whether it is closed again.
    scene, card = _written(service, info, 1)
    _write(scene, card, info, saves[1])
    steps = [entry[0] for entry in scene.calls]
    shutil.rmtree(scene.root, ignore_errors=True)
    # A write that fails with a card that cannot be closed again either:
    # the failure is the one answered, and the journal says the rest.
    scene, card = _written(service, info, 1)
    scene.fail_at = steps.index("fsync")
    records["write: refused, and the card cannot be closed again either"] = scene.record(
        _write(scene, card, info, saves[1], refuse={False: ("sync_failed", "No se pudo cerrar la tarjeta", "remount ro")}),
        {"writable afterwards": card.writable})
    for number, step in enumerate(steps):
        if step in ("close", "remount", "sleep"):
            continue
        for code in (errno.ENOSPC, errno.EIO, errno.EROFS):
            scene, card = _written(service, info, 1)
            scene.fail_at, scene.fail_with = number, code
            records[f"write refused at call {number:02d} ({step}) with {errno.errorcode[code]}"] = scene.record(
                _write(scene, card, info, saves[1]), {"writable afterwards": card.writable})


# ---------------------------------------------------------- what is given back
def _offer(scene: Scene, info: dict, target: Optional[Path] = None) -> dict:
    target = target or scene.root / "work" / "save.json"
    outcome = scene.outcome(lambda: as_the_manager_calls(scene.service, "_copy_save_out", scene.root / "card", info, target))
    return scene.record(outcome)


def _read_scenes(service, records: dict) -> None:
    def offered(told: str, info: dict, count: int, arrange: Callable[[Scene, Path], None] = lambda scene, folder: None,
                target: Optional[str] = None) -> None:
        scene, _ = _written(service, info, count)
        arrange(scene, scene.root / "card" / "saves" / info["id"])
        records[f"read back: {told}"] = _offer(scene, info, scene.root / target if target else None)

    def other_generation(scene: Scene, folder: Path) -> None:
        (folder / "save.json").write_bytes(_envelope(service, {**OBJECT_GAME, "naming": "earlier"}, {"level": 9}))

    def over_the_bound(scene: Scene, folder: Path) -> None:
        (folder / "save.json").write_bytes(b" " * (64 * 1024 * 4 // 3 + 64 * 1024 + 8 * 1024 + 2))

    def a_pipe(scene: Scene, folder: Path) -> None:
        (folder / "save.json").unlink()
        os.mkfifo(folder / "save.json")

    def a_link(scene: Scene, folder: Path) -> None:
        (scene.root / "content").write_bytes(_saves(service, OBJECT_GAME)[2])
        (folder / "save.json").unlink()
        (folder / "save.json").symlink_to(scene.root / "content")

    def saves_linked(scene: Scene, folder: Path) -> None:
        (scene.root / "card" / "saves").rename(scene.root / "elsewhere")
        (scene.root / "card" / "saves").symlink_to(scene.root / "elsewhere")

    def name_taken_by_a_link(scene: Scene, folder: Path) -> None:
        (scene.root / "precious").write_bytes(b"not to be written through")
        (scene.root / "work" / "save.json").symlink_to(scene.root / "precious")

    def work_is_a_link(scene: Scene, folder: Path) -> None:
        (scene.root / "real-work").mkdir()
        (scene.root / "linked-work").symlink_to(scene.root / "real-work")

    for info, game in ((OBJECT_GAME, "an object save"), (FILES_GAME, "a directory save")):
        offered(f"{game}: a card with no save", info, 0)
        offered(f"{game}: the only save", info, 1)
        offered(f"{game}: the newest of three", info, 3)
        offered(f"{game}: the current one missing, the previous handed out and marked", info, 2, _missing)
        offered(f"{game}: the current one missing and no previous", info, 1, _missing)
        offered(f"{game}: the current one not an envelope, with a previous copy", info, 2, _garbage)
        offered(f"{game}: the current one not an envelope, with none", info, 1, _garbage)
        offered(f"{game}: the current one a pipe", info, 2, a_pipe)
        offered(f"{game}: the current one a link", info, 2, a_link)
    offered("the current one of the other generation, with a previous copy", OBJECT_GAME, 2, other_generation)
    offered("the current one of the other generation, with none", OBJECT_GAME, 1, other_generation)
    offered("a directory save over the card's bound, with a previous copy", FILES_GAME, 2, over_the_bound)
    offered("the saves location is a link", OBJECT_GAME, 1, saves_linked)
    offered("the name in the session's directory is taken by a link", OBJECT_GAME, 1, name_taken_by_a_link)
    offered("the session's directory is a link", OBJECT_GAME, 1, work_is_a_link, target="linked-work/save.json")


# ------------------------------------------------------ the launcher's payload
def _payload_scenes(service, records: dict) -> None:
    payload = json.dumps(_files(UNITS[0])).encode()
    homes = {_home_of(service, name) for name in ("_read_payload_file", "_payload_home")} | {service}

    def asked(told: str, arrange: Callable[[Scene, Path, dict], None], limit: int = 1 << 20, owner: Optional[int] = None) -> None:
        scene = Scene(service)
        session = scene.root / "launch" / "s1" / "sync"
        session.mkdir(parents=True)
        (session / "payload-1.json").write_bytes(payload)
        request = {"payload_file": str(session / "payload-1.json"), "payload_size": len(payload),
                   "payload_sha256": hashlib.sha256(payload).hexdigest()}
        arrange(scene, session, request)
        kept = [(home, name, getattr(home, name)) for home in homes for name in ("LAUNCH_ROOT_PREFIX", "PAYLOAD_OWNER_UID")
                if hasattr(home, name)]
        for home, name, _ in kept:
            setattr(home, name, str(scene.root / "launch") + "/" if name == "LAUNCH_ROOT_PREFIX"
                    else os.getuid() if owner is None else owner)
        try:
            read = scene.outcome(lambda: as_the_manager_calls(service, "_read_payload_file", request, limit))
            if "returned" in read:
                read["returned"] = hashlib.sha256(json.dumps(read["returned"], sort_keys=True).encode()).hexdigest()[:16]
            held = scene.outcome(lambda: as_the_manager_calls(service, "_payload_home", request))
            told_home: dict = {"held": "a descriptor" if "returned" in held else held}
            if "returned" in held:
                def there() -> dict:
                    return scene.outcome(lambda: as_the_manager_calls(service, "_session_still_there", request, held["returned"]))
                told_home["still there"] = there()
                if os.path.lexists(session / "payload-1.json"):
                    (session / "payload-1.json").rename(session / "unanswered.json")
                    told_home["still there, its payload renamed"] = there()
                # Another directory under the name while the session's own
                # still exists: only which directory it is tells them apart
                # (one removed is known by its links too, where the system
                # counts none for it).
                aside = session.with_name("aside")
                session.rename(aside)
                session.mkdir()
                told_home["there with another in its place"] = there()
                session.rmdir()
                aside.rename(session)
                told_home["there once back in its place"] = there()
                shutil.rmtree(session)
                told_home["there once removed"] = there()
                session.mkdir()
                told_home["there once made again"] = there()
                os.close(held["returned"])
        finally:
            for home, name, value in kept:
                setattr(home, name, value)
        records[f"payload: {told}"] = scene.record({"read": read, "home": told_home})

    def nothing(scene: Scene, session: Path, request: dict) -> None:
        return None

    asked("as the launcher leaves it", nothing)
    asked("outside the launch root", lambda scene, session, request: request.update(payload_file=str(scene.root / "work" / "p.json")))
    asked("a hidden component in its path", lambda scene, session, request: request.update(
        payload_file=str(session) + "/./payload-1.json"))
    asked("no path at all", lambda scene, session, request: request.pop("payload_file"))
    asked("one byte more than it names", lambda scene, session, request: request.update(payload_size=request["payload_size"] - 1))
    asked("another digest than it names", lambda scene, session, request: request.update(payload_sha256="0" * 64))
    asked("no digest", lambda scene, session, request: request.pop("payload_sha256"))
    asked("a size that is not a number", lambda scene, session, request: request.update(payload_size=True))
    asked("over the bound", nothing, limit=64)
    asked("not the launcher's file", nothing, owner=os.getuid() + 1)
    asked("gone", lambda scene, session, request: (session / "payload-1.json").unlink())
    asked("a link", lambda scene, session, request: ((session / "payload-1.json").rename(session / "real.json"),
                                                     (session / "payload-1.json").symlink_to(session / "real.json")))
    asked("a directory", lambda scene, session, request: ((session / "payload-1.json").unlink(), (session / "payload-1.json").mkdir()))
    asked("not JSON", lambda scene, session, request: ((session / "payload-1.json").write_bytes(b"{ no"), request.update(
        payload_size=4, payload_sha256=hashlib.sha256(b"{ no").hexdigest())))
    asked("its directory is a link", lambda scene, session, request: (
        session.rename(session.parent / "real"), session.symlink_to(session.parent / "real")))


def _text_scenes(service, records: dict) -> None:
    def said(value, **options):
        try:
            return as_the_manager_calls(service, "_save_bytes", value, **options).hex()
        except service.CardError as exc:
            return ["refused", exc.code, exc.message, exc.detail]
    records["text: what a save is measured and stored as"] = {
        "plain": said({"name": "Ñu", "n": 1}), "compact": said({"name": "Ñu", "n": 1}, separators=(",", ":")),
        "a lone surrogate": said({"name": "\ud800"}), "one deep inside": said({"a": [{"b": "x\udfff"}]})}


def _environment(service) -> dict:
    """The laboratory's pause is read from the environment when the service
    starts: asked of an interpreter of its own, started with it set."""
    folder = Path(inspect.getfile(service)).resolve().parent
    asked = subprocess.run([sys.executable, "-I", "-B", "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); service = __import__(sys.argv[2]); "
                            "print(sys.modules[service._write_save.__module__].SAVE_DELAY)", str(folder), service.__name__],
                           capture_output=True, text=True, env={"MUN_CARDD_SAVE_DELAY": "0.125", "PATH": os.environ.get("PATH", "")})
    return {"status": asked.returncode, "pause": asked.stdout.strip(), "error": asked.stderr.strip().splitlines()[-1:]}


def observe_card_saves(service) -> dict:
    records: dict = {}
    kept, service.log = service.log, _JOURNAL.append
    try:
        _write_scenes(service, records)
        _read_scenes(service, records)
        _payload_scenes(service, records)
        _text_scenes(service, records)
        records["environment: the laboratory's pause"] = _environment(service)
    finally:
        service.log = kept
    return records
