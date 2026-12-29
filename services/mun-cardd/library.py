"""The console's library: package files, where they are and what they are.

A package is a game's image kept as a file, `NAME.mun` (and `NAME.mundisk`,
its earlier name, still read): the bytes of a whole medium
(docs/game-cards.md), unchanged. Its file name follows mun_card.package, the
rule the card tool and the developer kit share. This module finds them in
the library's locations, reads each one once to know what it holds, and
decides where a package's saves live. It mounts nothing itself and holds no
state of the card service: `cardd.py` gives it the means to read an image
(`read`) and publishes what it reports.

Four things are kept apart (docs/library.md):

- the **title**, `card.id`: what the package says it is;
- the **edition** (mun_card.edition): the content itself, whatever holds it;
- the **location**: where this copy is ("console", or a medium's slot);
- the **trust**: "official" when the edition is in the console's catalogue,
  "local" otherwise. A package's own claims never raise its trust.

Off unless the unit names locations (MUN_CARDD_LIBRARY): a console without
them behaves as before.
"""

import base64
import hashlib
import json
import os
import re
import stat
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Protocol, Set, Tuple

from mun_card import package as game_package

SUFFIXES = game_package.SUFFIXES
MEDIUM_DIRECTORY = "MUN"          # on a medium of files, the packages are in this folder
# A location is untrusted input: bounded in what is looked at.
MAX_PACKAGES = 256                # per location; the rest are ignored and said so
PACKAGE_MAX_BYTES = 64 * 1024 * 1024 * 1024
# In every location together. With the bound on a row (its fields are the
# validator's, its error's detail is cut: published_error) it bounds what the
# library costs each client of the card service; the rest are ignored and
# said so, the console's own location being looked at first.
MAX_LIBRARY_PACKAGES = 1024
# The library is told in parts, each with as many rows as fit in this many
# bytes: a line of the card service's socket has a limit (cardd.py,
# MAX_FRAME_BYTES), which the first part shares with the cards' own records
# and a cover in the snapshot. However many packages there are, no part
# comes near it, and a part is never the reason a reader loses the service.
LIBRARY_PART_MAX_BYTES = 256 * 1024
# What a published record says of an error's detail, in bytes of UTF-8. A
# detail may quote what a card says of itself, which only its manifest's
# size bounds; the journal has it whole.
ERROR_DETAIL_MAX_BYTES = 1024
CATALOGUE_MAX_BYTES = 4 * 1024 * 1024


def published_error(error: Optional[dict]) -> Optional[dict]:
    """An error as a card's record or a library row carries it: its code
    and message as they are, its detail within ERROR_DETAIL_MAX_BYTES (cut
    between characters, and marked as cut). Never an identifier: the edition
    a changed package now has, which `detail` names, fits whole."""
    if not isinstance(error, dict):
        return error
    detail = error.get("detail")
    if not isinstance(detail, str) or len(detail.encode("utf-8", "replace")) <= ERROR_DETAIL_MAX_BYTES:
        return error
    kept = detail.encode("utf-8", "replace")[:ERROR_DETAIL_MAX_BYTES].decode("utf-8", "ignore")
    return {**error, "detail": kept + "…"}


def parse_locations(text: str) -> Dict[str, Path]:
    """`console=/var/lib/mun/library:other=/path`: named directories."""
    found: Dict[str, Path] = {}
    for part in text.split(":"):
        name, _, path = part.partition("=")
        if re.fullmatch(r"[a-z][a-z0-9-]{0,31}", name) and path.startswith("/"):
            found[name] = Path(path)
    return found


def load_catalogue(path: Path) -> Dict[str, dict]:
    """The editions this console knows as official: {"editions": {<edition>:
    {"id": ..., "version": ...}}}. A missing or unreadable catalogue is an
    empty one: nothing is official, everything still plays."""
    try:
        if path.stat().st_size > CATALOGUE_MAX_BYTES:
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    editions = data.get("editions") if isinstance(data, dict) else None
    if not isinstance(editions, dict):
        return {}
    return {key: value for key, value in editions.items()
            if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{64}", key) and isinstance(value, dict)}


def trust_of(catalogue: Dict[str, dict], info: dict, edition: str) -> str:
    entry = catalogue.get(edition)
    if entry and entry.get("id") == info.get("id") and entry.get("version") == info.get("version"):
        return "official"
    return "local"


def save_namespace(trust: str, title: str, edition: str) -> str:
    """Where a package's saves live under the console's save store.

    Official editions of one title share their saves: an update keeps the
    player's progress, under the save schema's own rules (docs/saves.md).
    A local package's saves are its edition's alone: two different packages
    that declare the same title never read or replace each other's saves,
    and neither reaches an official title's.
    """
    if trust == "official":
        return f"official/{title}"
    return f"local/{title}/{edition[:32]}"


class WorldCopy(Protocol):
    """The copy of one package's MUN Shape (cardd.PackageShape), made by a
    thread of its own from `start` on, which ends by calling what it was
    given with `{"record", "notes", "seconds"}`; `cancel` ends it sooner."""

    cancel: threading.Event
    done: threading.Event
    published: Optional[Path]

    def start(self, on_done: Callable[[dict], None]) -> None: ...


class Package:
    def __init__(self, location: str, path: Path, size: int, mtime_ns: int):
        self.location = location
        self.path = path
        self.size = size
        self.mtime_ns = mtime_ns
        self.state = "reading"          # reading | valid | invalid
        self.info: Optional[dict] = None
        self.edition = ""
        self.trust = "local"
        self.error: Optional[dict] = None
        self.cover = ""                  # the exported cover's path, for the shell
        # Its MUN Shape (docs/shape.md): None when it has none, or a record
        # with `state`: "available", or that of its copy (Library.show).
        self.shape: Optional[dict] = None

    @property
    def key(self) -> str:
        # Names this copy for a selection: a location and a file name, both
        # checked against a pattern; never a path from a client.
        return f"{self.location}/{self.path.name}"

    def stamp(self) -> tuple:
        return (self.size, self.mtime_ns)

    def to_dict(self) -> dict:
        info = self.info or {}
        return {"key": self.key, "location": self.location, "file": self.path.name, "state": self.state,
                "id": info.get("id"), "title": info.get("title"), "version": info.get("version"),
                "kind": info.get("kind"), "runnable": bool(info.get("runnable")),
                "edition": self.edition, "trust": self.trust, "cover": self.cover,
                "shape": self.shape, "error": published_error(self.error)}


class Library:
    """Every package the console can see. Single-threaded like the card
    manager: call from the service's thread; reading runs in one worker."""

    def __init__(self, locations: Dict[str, Path], catalogue: Dict[str, dict], export_root: Path,
                 read: Callable[[Path], dict], schedule: Callable[[Callable[[], None]], None],
                 changed: Callable[[], None], log: Callable[[str], None], group: Optional[int] = None,
                 world: Optional[Callable[[Package], WorldCopy]] = None,
                 remove: Callable[[Path], None] = lambda path: None):
        self.locations = dict(locations)          # name → directory; media come and go (add/remove)
        self.catalogue = catalogue
        self.export_root = export_root
        # In every exported cover's name: a path names one export of one
        # run of the service. The shell shows a path it has already drawn
        # without reading it again, so the covers written after a restart,
        # the old ones gone, must not answer to the old names.
        self._run = os.urandom(4).hex()
        self.read = read                          # (image path) → {"info", "edition", "shape"}; raises CardError
        self.schedule = schedule
        self.changed = changed
        self.log = log
        self.group = group
        self.packages: Dict[str, Package] = {}
        self._queue: List[Package] = []
        self._working = False
        self._said: set = set()
        self._told = 0                            # how many times the library has been told (parts)
        # The one game shown without being opened (show): its package, and
        # the copy of its MUN Shape once that has begun.
        self.world = world                        # (package) → its copy, not started; None: no game is shown
        self.remove = remove                      # deletes a copy's folder
        self.shown: Optional[Package] = None
        self._copy: Optional[WorldCopy] = None
        # The copy being made, also one nobody waits for any more, and its
        # package, whose file is open until it ends; then `closed` is told.
        self._making: Optional[Tuple[Package, WorldCopy]] = None
        self.closed: Callable[[], None] = lambda: None

    # --- locations -----------------------------------------------------------
    def add_location(self, name: str, directory: Path) -> None:
        self.locations[name] = directory
        self.scan()

    def remove_location(self, name: str) -> List[Package]:
        """Forget a location that left; returns the packages that went with it."""
        self.locations.pop(name, None)
        gone = [p for p in self.packages.values() if p.location == name]
        for package in gone:
            self._forget(package)
        if gone:
            self.changed()
        return gone

    # --- scanning ------------------------------------------------------------
    def _candidates(self, name: str, directory: Path) -> Dict[str, tuple]:
        found: Dict[str, tuple] = {}
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            return found
        for entry in names:
            problem = game_package.problem(entry)
            if problem is not None:
                # A package by its ending, in any case, that is not looked at is
                # said, once: a file left out in silence is a game that "does
                # not appear".
                if game_package.ending(entry) and not entry.startswith(".") and (name, entry) not in self._said:
                    self._said.add((name, entry))
                    self.log(f"library: {name}/{entry!r} is not looked at: {problem}")
                continue
            if len(found) >= MAX_PACKAGES:
                if name not in self._said:
                    self._said.add(name)
                    self.log(f"library: {name} holds more than {MAX_PACKAGES} packages; the rest are ignored")
                break
            try:
                info = os.lstat(directory / entry)
            except OSError:
                continue
            # A regular file, never a link: a link could name any file the
            # service can read.
            if stat.S_ISREG(info.st_mode) and 0 < info.st_size <= PACKAGE_MAX_BYTES:
                found[entry] = (info.st_size, info.st_mtime_ns)
        return found

    def scan(self) -> List[Package]:
        """Look at every location again. Returns the packages that are gone or
        changed since the last look (the caller ends what used them)."""
        gone: List[Package] = []
        seen: Set[str] = set()
        for name, directory in self.locations.items():
            for entry, (size, mtime_ns) in self._candidates(name, directory).items():
                key = f"{name}/{entry}"
                if len(seen) >= MAX_LIBRARY_PACKAGES:
                    if "all" not in self._said:
                        self._said.add("all")
                        self.log(f"library: more than {MAX_LIBRARY_PACKAGES} packages in all; "
                                 f"{key} and the rest are ignored")
                    break
                seen.add(key)
                known = self.packages.get(key)
                if known is not None and known.stamp() == (size, mtime_ns):
                    continue
                if known is not None:
                    gone.append(known)
                    self._forget(known)
                package = Package(name, directory / entry, size, mtime_ns)
                self.packages[key] = package
                self._queue.append(package)
        for key in [key for key in self.packages if key not in seen]:
            gone.append(self.packages[key])
            self._forget(self.packages[key])
        self._work()
        if gone:
            self.changed()
        return gone

    def reread(self, package: Package) -> None:
        """Read a file again although its size and date are the same: what
        was opened from it is not what was listed."""
        if self.packages.get(package.key) is not package:
            return
        self._forget(package)
        fresh = Package(package.location, package.path, package.size, package.mtime_ns)
        self.packages[fresh.key] = fresh
        self._queue.append(fresh)
        self.changed()
        self._work()

    def _forget(self, package: Package) -> None:
        self.packages.pop(package.key, None)
        if package in self._queue:
            self._queue.remove(package)
        if package is self.shown:
            self.hide()
        if package.cover:
            try:
                os.unlink(package.cover)
            except OSError:
                pass

    # --- the game shown ------------------------------------------------------
    def show(self, package: Package) -> bool:
        """Copy out a listed package's MUN Shape, for the shell to draw the
        game's world without the game being opened: Home does, for the game
        played last. One game at a time: the one shown before goes. False
        when there is nothing to show; already shown, nothing is done again."""
        if self.world is None or package.shape is None or self.packages.get(package.key) is not package:
            return False
        if package is self.shown:
            return True
        self.hide()
        self.shown = package
        package.shape = {"state": "preparing"}
        self.changed()
        self._work()
        return True

    def hide(self) -> None:
        """Nothing is shown any more: the copy is ended, or deleted."""
        package, self.shown = self.shown, None
        copy, self._copy = self._copy, None
        if copy is not None:
            copy.cancel.set()
            # One still being made is deleted when it ends (_show_done).
            if self._making is None and copy.published is not None:
                self.remove(copy.published)
        if package is not None and self.packages.get(package.key) is package:
            package.shape = {"state": "available"}
            self.changed()

    def copying(self, location: str) -> bool:
        """Whether a file of `location` is open for the copy of its world."""
        return self._making is not None and self._making[0].location == location

    def stop(self, wait: float) -> None:
        """At service stop: end the copy being made and wait for it, bounded."""
        making = self._making
        self.hide()
        if making is not None:
            making[1].done.wait(wait)

    def _show_done(self, package: Package, copy: WorldCopy, outcome: dict) -> None:
        self._working, self._making = False, None
        if self._copy is copy:
            record = outcome["record"]
            package.shape = record
            self.log(f"library: {package.key}: its world, {record['state']}"
                     + (f", {record['files']} files, {record['bytes']} bytes" if record.get("path") else "")
                     + f" in {outcome['seconds']:.2f}s"
                     + "".join(f"; {note['code']}" for note in outcome["notes"]))
            self.changed()
        elif copy.published is not None:
            self.remove(copy.published)
        self.closed()
        self._work()

    # --- reading -------------------------------------------------------------
    def _work(self) -> None:
        """One file at a time is open, whatever it is for."""
        if self._working:
            return
        if self.world is not None and self.shown is not None and self._copy is None:
            package, copy = self.shown, self.world(self.shown)
            self._copy, self._working, self._making = copy, True, (package, copy)
            try:
                copy.start(lambda outcome: self.schedule(lambda: self._show_done(package, copy, outcome)))
            except RuntimeError as exc:           # no thread to be had
                self._show_done(package, copy, {"record": {"state": "unused"}, "seconds": 0.0,
                                                "notes": [{"code": "shape_export_failed", "detail": str(exc)}]})
            return
        if not self._queue:
            return
        package = self._queue.pop(0)
        self._working = True

        def run() -> None:
            outcome: dict
            try:
                outcome = self.read(package.path)
            except Exception as exc:  # noqa: BLE001 - one package's failure, shown on that package
                to_dict = getattr(exc, "to_dict", None)
                outcome = {"error": to_dict() if to_dict else
                           {"code": "internal_error", "message": "Fallo interno al leer el paquete", "detail": repr(exc)}}
            self.schedule(lambda: self._read_done(package, outcome))
        try:
            threading.Thread(target=run, name="library-read", daemon=True).start()
        except RuntimeError as exc:
            self._read_done(package, {"error": {"code": "internal_error", "message": "Fallo interno al leer el paquete",
                                                "detail": str(exc)}})

    def _read_done(self, package: Package, outcome: dict) -> None:
        self._working = False
        if self.packages.get(package.key) is package:
            if outcome.get("error"):
                package.state, package.error = "invalid", outcome["error"]
                # Whole here: the row carries the detail cut (published_error).
                self.log(f"library: {package.key} refused: {package.error.get('code')}: {package.error.get('message')}"
                         + (f" ({package.error['detail']})" if package.error.get("detail") else ""))
            else:
                info = dict(outcome["info"])
                cover = info.pop("cover_data", None)
                package.info, package.edition = info, outcome["edition"]
                package.trust = trust_of(self.catalogue, info, package.edition)
                package.cover = self._export_cover(package, cover)
                package.shape = {"state": "available"} if outcome.get("shape") and self.world is not None else None
                package.state = "valid"
                self.log(f"library: {package.key}: {info.get('id')} {info.get('version')}, edition "
                         f"{package.edition[:16]}, {package.trust}")
            self.changed()
        self._work()

    def _export_cover(self, package: Package, cover: Optional[str]) -> str:
        """The cover, already checked by the validator, as a file the shell
        reads: a library's covers do not fit in the card feed's lines."""
        if not cover:
            return ""
        # One file for each copy, named by its place: two copies of an edition
        # never share one, so taking a copy away takes its own cover and
        # leaves the other's.
        place = hashlib.sha256(package.key.encode("utf-8", "surrogateescape")).hexdigest()[:16]
        target = self.export_root / f"{place}.{package.edition[:32]}.{self._run}.png"
        try:
            self.export_root.mkdir(parents=True, exist_ok=True)
            part = target.with_suffix(".part")
            fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o440)
            with os.fdopen(fd, "wb") as handle:
                handle.write(base64.b64decode(cover))
            if self.group is not None:
                os.chown(part, 0, self.group)
            os.replace(part, target)
        except (OSError, ValueError) as exc:
            self.log(f"library: the cover of {package.key} could not be exported: {exc}")
            return ""
        return str(target)

    # --- what is published ---------------------------------------------------
    def to_dict(self) -> dict:
        return {"locations": sorted(self.locations),
                "packages": [p.to_dict() for p in sorted(self.packages.values(), key=lambda p: p.key)]}

    def parts(self) -> List[dict]:
        """The library as it is told on the socket: one part or more, each
        `{locations, packages, generation, part, parts}`. The rows are those
        of to_dict() in its order, cut where a part would pass
        LIBRARY_PART_MAX_BYTES; every row is in exactly one part and none is
        shortened. `generation` is the same in all the parts of one telling
        and in no other, so a reader puts together only parts that belong
        together and shows the library when it has them all."""
        whole = self.to_dict()
        groups: List[List[dict]] = [[]]
        used = 0
        for row in whole["packages"]:
            size = len(json.dumps(row, ensure_ascii=False).encode("utf-8", "replace")) + 2
            if groups[-1] and used + size > LIBRARY_PART_MAX_BYTES:
                groups.append([])
                used = 0
            groups[-1].append(row)
            used += size
        self._told += 1
        return [{"locations": whole["locations"], "packages": rows, "generation": self._told,
                 "part": index, "parts": len(groups)} for index, rows in enumerate(groups)]

    def find(self, key: object) -> Optional[Package]:
        return self.packages.get(key) if isinstance(key, str) else None
