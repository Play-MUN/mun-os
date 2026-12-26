#!/usr/bin/env python3
"""mun-cardd: manage physical media and games selected from the library.

Check eligible devices before mounting them. A whole Game Card carries its
own saves. An exFAT volume holds read-only packages under MUN/ and their
saves live on the console (docs/library.md). Only this service writes
saves to a card. The launcher gets a staged executable and the shell gets
validated presentation data. This process never runs game code.

The core state machine lives in `CardManager`, which takes its platform pieces
(device events, mounting, validation) as injectable callables so host tests can
drive it without udev or root. `main()` wires the real ones.
"""

import argparse
import base64
import errno
import hashlib
from functools import partial
import os
import re
import secrets
import selectors
import shutil
import signal
import socket
import stat as statmod
import subprocess
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional

from exfat import ExfatVolume, probe_exfat

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "mun-card"))

from mun_card import edition as card_edition, ext4, shape  # noqa: E402
from mun_card.errors import CardError  # noqa: E402
from mun_card.source import DirectorySource  # noqa: E402
from mun_card.validate import COVER_MAX_BYTES, save_format, validate_card  # noqa: E402
# The integrity rule of a directory save's payload, shared with the card tool's converter.
from mun_card.saves import (FILES_PAYLOAD_MAX_FILES, SAVE_FILE_MAX_BYTES, SAVE_MAX_BYTES,  # noqa: E402,F401
                           envelope_problem, files_payload_problem, parse_envelope, save_bounds)

import library as package_library  # noqa: E402 - beside this file
from card_saves import (LAUNCH_ROOT_PREFIX, KeptPayload, _check_base, _copy_save_out, _offered_units,  # noqa: E402 - beside this file
                        _payload_home, _read_payload_file, _request_base, _save_bytes, _session_still_there, _write_save)
from card_wire import ControlServer, Server  # noqa: E402 - needs the card library on the path

PROTOCOL = 1


def _session_card(request: dict, card: "Card") -> bool:
    """Whether `card` is the one a session's save or question names: the
    insertion, serial, content version and game, and the edition where the
    request names one and the card's is known (two editions of one version
    are not the same game, and a game of the library keeps its saves by
    edition)."""
    info = card.info or {}
    if request.get("insertion") != card.insertion or request.get("serial") != card.serial \
            or request.get("version") != info.get("version") or request.get("game") != info.get("id"):
        return False
    edition = request.get("edition")
    return not (edition is not None and card.edition and edition != card.edition)
SERIAL_PREFIX = "NPT-"
# A board's card readers, for a laboratory image that has one (a profile sets
# it; none by default): sysfs paths of the reader's controller, without /sys,
# separated by ':' (q6a-dev: /devices/platform/soc@0/8804000.mmc, the Dragon
# Q6A's microSD slot). Only a whole disk under one of them is a card, named by
# the card's own identity (its CID), so the console's other disks, the system's
# among them, never are, whatever the device policy lets this service open.
SLOTS = tuple(path.strip("/") for path in os.environ.get("MUN_CARDD_SLOTS", "").split(":") if path.strip("/"))
SYS_ROOT = Path("/sys")
MOUNT_ROOT = Path(os.environ.get("MUN_CARDD_MOUNT_ROOT", "/run/mun/cards"))
SOCKET_PATH = Path(os.environ.get("MUN_CARDD_SOCKET", "/run/mun/cardd.sock"))
SOCKET_GROUP = os.environ.get("MUN_CARDD_SOCKET_GROUP", "mun-shell")
# Root-only control socket: the launcher asks here for an executable to be
# staged out of the private mount. The shell never sees this socket.
CONTROL_SOCKET_PATH = Path(os.environ.get("MUN_CARDD_CONTROL_SOCKET", "/run/mun/cardd-control.sock"))
STAGE_MAX_BYTES = 192 * 1024 * 1024
# Read-only with the journal loaded (docs/saves.md): a ro mount writes nothing, and
# a card that needs recovery is rejected before mounting, so nothing is ever
# replayed implicitly. For one save the card is remounted rw and back; a mount
# with `noload` cannot do that with journaling, which is why it is gone.
#
# The error policy is the console's, never the card's: without `errors=` ext4
# takes it from the card's superblock, where `panic` stops the kernel at the
# first damaged inode it reads, read-only mounts included. `remount-ro` and
# not `continue`: read-only, the two act alike (the read fails and the card is
# reported invalid); in a save's read-write window `remount-ro` stops every
# write at the first inconsistency, so the save fails and says so, where
# `continue` would go on writing to, and could confirm a save on, a filesystem
# the kernel has just found damaged. Every mount and remount names it, so what
# holds never depends on which options a remount keeps.
MOUNT_FLAGS = "nosuid,nodev,noexec,errors=remount-ro"
MOUNT_OPTIONS = "ro," + MOUNT_FLAGS
# Lab hook: seconds a copy for the launcher is held before it reads the
# card, so that a removal can be placed inside a game's preparation.
STAGE_DELAY = float(os.environ.get("MUN_CARDD_STAGE_DELAY", "0") or 0)
# Test hook: slows validation so removal-during-validation can be exercised. Off by default.
VALIDATION_DELAY = float(os.environ.get("MUN_CARDD_VALIDATION_DELAY", "0") or 0)
# MUN Shape (docs/shape.md): each valid card's package is copied here, one
# directory per insertion, for the shell to read. RAM, owned by this service.
SHAPE_ROOT = Path(os.environ.get("MUN_CARDD_SHAPE_ROOT", "/run/mun/shape"))
# The library (docs/library.md), off unless the unit names its locations:
# `console=/var/lib/mun/library`, more separated by ':'. Package files found
# there, and on a medium of packages in a reader, can be selected as cards.
LIBRARY = os.environ.get("MUN_CARDD_LIBRARY", "")
# Where the saves of a package selected from the library are kept.
SAVE_STORE = Path(os.environ.get("MUN_CARDD_SAVE_STORE", "/var/lib/mun/saves"))
# The editions this console knows as official.
CATALOGUE = Path(os.environ.get("MUN_CARDD_CATALOGUE", "/usr/lib/mun/catalogue.json"))
# Each package's cover, for the shell: RAM, owned by this service.
LIBRARY_EXPORT = Path(os.environ.get("MUN_CARDD_LIBRARY_EXPORT", "/run/mun/library"))
SHAPE_CHUNK = 256 * 1024          # read from the card in chunks; cancellation is checked between them
# How long a safe release waits for the copy to close its files before it
# answers "still in use"; the release then stays pending (docs/shape.md).
SHAPE_RELEASE_WAIT = float(os.environ.get("MUN_CARDD_SHAPE_RELEASE_WAIT", "3") or 3)
SHAPE_STOP_WAIT = 2.0             # at service stop, for a copy to notice it is cancelled
# Requests told what becomes of one card's release. The control socket's
# clients are the launcher's, one request each; a release does not wait for
# them nor end with them, so past this a request is answered at once.
RELEASE_WAITERS_MAX = 8
SHAPE_NOTES_MAX = 32              # notes carried in the card record; all are in the log
# Lab hook: seconds of pause before each chunk, so removal and release during
# a copy can be exercised. The pause ends at once if the copy is cancelled.
SHAPE_DELAY = float(os.environ.get("MUN_CARDD_SHAPE_DELAY", "0") or 0)
# Seconds between attempts to return to read-only a card that a save had to
# leave writable (CardManager._close_card). One `mount` call each, for as
# long as the card is in and writable.
READ_ONLY_RETRY = 5.0


def log(message: str) -> None:
    # A line may quote a card or a request, and JSON can spell a code point
    # that UTF-8 cannot carry (a lone surrogate): it is written as "?", so
    # that saying what happened never raises.
    print(message.encode("utf-8", "replace").decode("utf-8"), flush=True)


def guarded(what: str, work: Callable[[], object]) -> bool:
    """Run one piece of the event loop's work: a scheduled callback, one
    connection's event, a rescan.

    Cards, requests and the platform are not under the service's control,
    and the service holds what a running game needs: its card's insertion
    and its saves. Whatever one piece of work raises is therefore that
    piece's failure, logged once with its traceback, and never the loop's:
    a restarted service would give the card a new insertion and the session
    in course could no longer save. Returns False if the work raised."""
    try:
        work()
        return True
    except Exception:  # noqa: BLE001 - the point: nothing unforeseen ends the service
        log(f"internal error in {what}; the service goes on\n{traceback.format_exc().rstrip()}")
        return False


# ------------------------------------------------------------------ state model

def in_use(card: "Card", cause: str, pending: bool) -> dict:
    """The refusal of a release for what the console still has open. Only
    a medium in a reader can be taken out, so only of one is the player
    warned not to: a package of the library is a file of the console.

    `cause` says why, so that the interface can tell the player what to do
    without reading the sentence, and `pending` whether the release goes
    on: "reading", the console has not closed the files it reads on the
    card, and the release, pending, ends by itself once it has (the card
    is then published as released); "close_failed", the card could not be
    returned to read-only to be let go of, and the release is called off:
    it may be asked again. A refusal without a `cause` is one this service
    gives no reason for."""
    if card.package is not None:
        return {"code": "game_busy", "message": "El juego sigue en uso", "cause": cause, "pending": pending}
    return {"code": "card_busy", "message": "La tarjeta sigue en uso; no la retires", "cause": cause, "pending": pending}


@dataclass
class Card:
    slot: str            # service-generated identifier, safe for paths
    device: str          # kernel name, e.g. vdc
    serial: str
    # Identity of this one insertion. Slots restart at c1 with the service and
    # serials belong to the card, so neither proves that the card a consumer
    # saw earlier is the card present now; this random token does (within one
    # service lifetime; a restarted service issues new ones for rescanned cards).
    insertion: str = field(default_factory=lambda: secrets.token_hex(8))
    state: str = "reading"       # reading | valid | invalid | waiting
    active: bool = False
    info: Optional[dict] = None
    error: Optional[dict] = None
    mount: Optional[str] = None
    generation: int = 0          # bumps on removal and on release; stale worker results are dropped
    saving: bool = False         # one write at a time per card
    saving_session: Optional[str] = None   # the session whose save is being written
    # One later save of that same session, kept until the write under way
    # ends (CardManager.save): `(request, reply, kept)`, examined again
    # then. `kept` is what a directory save was read from when it was
    # accepted (KeptPayload), None for a save that carries its own payload.
    next_save: Optional[tuple] = None
    # A launcher's question about what the card holds of its session
    # (CardManager.save_state), asked while a write was under way or
    # waiting: `(request, reply)`, answered once neither is. One at most:
    # a later question takes its place, and the earlier is answered busy.
    asked: Optional[tuple] = None
    staging: int = 0             # copies of its entry, or reads of its save, in flight for the launcher
    edition_reading: bool = False  # its edition is being read off the manager's thread
    releasing: bool = False      # safe removal requested: no new writes, unmount when idle
    # The release under way is the console's, to open a game of the library
    # in this card's place (CardManager.select): unmounted, the card waits
    # in the reader as a second card does, and is read again when that game
    # is given back. A release the player asks for is never this.
    aside: bool = False
    # Whoever asked for the safe release under way and has not been answered:
    # each request is answered once, with what became of that one release.
    release_replies: List[Callable[[dict], None]] = field(default_factory=list)
    release_timer: int = 0       # bumps per release; a deadline for an earlier one does nothing
    release_armed: bool = False  # this release's deadline for the Shape copy is set
    # A release whose requests had all been answered that it went on by
    # itself (`pending`, _release_overdue) and that then ended without
    # releasing the card: `{"attempt": release_timer, "error": ...}`. No
    # request is left to answer, so it is published with the card. Ending
    # in a release needs no such field: the card is then `released`.
    release_failed: Optional[dict] = None
    # Refused only because its mount could not start a process (Unstarted):
    # it holds nothing, and each rescan tries the mount again, silently,
    # until a mount starts (CardManager.retry_refused).
    retry: bool = False
    # Mounted read-write: set by a save for its write and cleared by the
    # remount to read-only that ends it. Still set once the save is over, that
    # remount was refused and is owed (CardManager._close_card).
    writable: bool = False
    closing: bool = False        # a retry of that remount is scheduled
    # MUN Shape: the record published with the card, and this insertion's copy.
    shape: Optional[dict] = None
    export: Optional["ShapeExport"] = None
    # The library (docs/library.md). `edition`: the content's own name, once
    # read. `package`: the library's package this card is, when it is a file
    # selected from the library and not a medium in a reader; `loop` is then
    # the loop device that presents the file, and `store` the directory of
    # the console's save store its saves are written to, in place of the
    # medium. `carrier`: the serial of the medium in the reader that holds
    # that file, or none when it is the console's. `medium`: a medium of
    # package files, not a game: never active.
    edition: str = ""
    trust: str = ""
    package: Optional["package_library.Package"] = None
    chosen: str = ""             # the edition the player chose it as
    carrier: str = ""
    # The file system mounted: "ext4", a card's; or "exfat", an ordinary
    # removable medium, which can only be a medium of packages.
    filesystem: str = "ext4"
    loop: Optional[str] = None
    store: Optional[str] = None
    medium: bool = False

    @property
    def holds(self) -> bool:
        """Whether this is the card the console is using: the one a second
        card waits for and a game of the library cannot be opened over. A
        card released safely is still shown as the reader's card until it is
        taken out, and holds nothing."""
        return self.active and self.state != "released"

    def to_dict(self) -> dict:
        # Mounts live in the service's private mount namespace; the shell never
        # sees them. The cover therefore travels inside the message.
        return {"slot": self.slot, "insertion": self.insertion, "device": self.device, "serial": self.serial,
                "state": self.state, "active": self.active, "info": self.info,
                "error": package_library.published_error(self.error),
                "shape": self.shape, "edition": self.edition, "trust": self.trust,
                "library": None if self.package is None else
                {"key": self.package.key, "location": self.package.location, "medium": self.carrier or None,
                 "saves": "console"},
                "release_failed": None if self.release_failed is None else
                {**self.release_failed, "error": package_library.published_error(self.release_failed["error"])}}


class CardManager:
    """Single-threaded state machine; call methods from one thread (the event loop)."""

    def __init__(self, mounter: "Mounter", validator: Callable[[Path], dict],
                 publish: Callable[[dict], None], schedule: Callable[[Callable[[], None]], None],
                 shape_root: Optional[Path] = None,
                 later: Optional[Callable[[float, Callable[[], None]], None]] = None,
                 remove_export: Optional[Callable[[Path], None]] = None):
        self.mounter = mounter
        self.validator = validator
        self.publish = publish
        self.schedule = schedule      # runs a callable on the manager thread later
        self.cards: Dict[str, Card] = {}   # keyed by device name
        # Cards refused or gone whose unmount could not even start, by slot
        # (_unmount_or_owe); a gone card is kept here alone. They are tried
        # again by the service's loop (retry_unmounts), which needs no
        # thread: what stopped the unmount stops new threads too.
        self.unmounts_owed: Dict[str, Card] = {}
        self._next_unmount_try = 0.0
        # Timers that could not start a thread (_timer), for the loop.
        self._due: List["tuple[float, Callable[[], None]]"] = []
        self._slot_counter = 0
        # MUN Shape export, off unless a root is given (main() gives SHAPE_ROOT).
        # `later(seconds, fn)` runs fn on the manager thread after a delay;
        # `remove_export(path)` deletes an export off this thread.
        self.shape_root = shape_root
        self.later = later or self._timer
        self.remove_export = remove_export or _remove_in_background
        self._shape_running: Optional["ShapeExport"] = None   # at most one copy reads a card at a time
        self._shape_attempts = 0      # each copy's own names, so a late cleanup never meets a later copy
        self._shape_deferred: Optional[Card] = None           # a valid card waiting for that copy to end
        # The library of package files, when the unit names locations (main()).
        self.library: Optional["package_library.Library"] = None
        self.save_store: Optional[Path] = None

    def _timer(self, seconds: float, fn: Callable[[], None]) -> None:
        timer = threading.Timer(seconds, lambda: self.schedule(fn))
        timer.daemon = True
        try:
            timer.start()
        except RuntimeError as exc:
            # No thread to be had (the service's task limit): the service's
            # loop, which wakes at least twice a second, runs it when due.
            log(f"a timer could not start its thread ({exc}); the service's loop runs it when due")
            self._due.append((time.monotonic() + seconds, fn))

    def run_due(self, now: Optional[float] = None) -> None:
        """Run the timers that could not have a thread of their own and are due
        (_timer); called by the service's loop on every wake."""
        now = time.monotonic() if now is None else now
        due = [entry for entry in self._due if entry[0] <= now]
        self._due = [entry for entry in self._due if entry[0] > now]
        for _, fn in due:
            # Each on its own: one that fails must not cost the others theirs.
            guarded("a timer run by the loop", fn)

    # --- events from the platform ---------------------------------------------
    def device_added(self, device: str, serial: str, path: str) -> None:
        if not serial.startswith(SERIAL_PREFIX):
            return
        if device in self.cards:
            return
        self._slot_counter += 1
        card = Card(slot=f"c{self._slot_counter}", device=device, serial=serial)
        self.cards[device] = card
        if self._held_by_another(card):
            # Policy: first card stays active; a second one waits unmounted.
            self._wait(card)
            return
        self._activate(card, path)

    def _held_by_another(self, card: Card) -> bool:
        """Whether another card holds the console. A card refused only for
        want of a process (Card.retry) holds nothing: it never mounted."""
        return any(other.holds and not other.retry for other in self.cards.values() if other is not card)

    def _wait(self, card: Card) -> None:
        card.state, card.active, card.retry = "waiting", False, False
        card.error = {"code": "another_card_active", "message": "Hay otra tarjeta activa",
                      "detail": "Se evaluará cuando se retire la tarjeta actual"}
        self._emit(card)

    def retry_refused(self) -> None:
        """Mount again a card refused only because its mount could not start
        a process (Card.retry), if no other card holds the console. Asked at
        each rescan. Silent until a mount starts: while processes are still
        lacking, neither the shell nor the journal hears the same refusal
        again; any other outcome is told as a first reading would be."""
        for card in list(self.cards.values()):
            if not card.retry or card.state != "invalid" or self._held_by_another(card):
                continue
            path = self.mounter.device_path(card.device)
            try:
                mounted = self.mounter.mount(card, path)
            except Unstarted:
                continue
            except CardError as exc:
                card.retry = False
                self._finish(card, card.generation, None, exc.to_dict())
                continue
            except OSError as exc:
                card.retry = False
                self._finish(card, card.generation, None, {"code": "source_unreadable",
                                                           "message": "No se pudo leer la tarjeta", "detail": str(exc)})
                continue
            self._activate(card, path, mounted)
            return

    def device_removed(self, device: str) -> None:
        card = self.cards.pop(device, None)
        if card is None:
            return
        card.generation += 1
        # Said before the cleanup, which may lack a process or a thread, and
        # before anyone waiting for its release is answered: an answer may
        # give the console to another title (a selection the card was being
        # set aside for), and no client is told of two at once.
        self.publish({"type": "removed", "slot": card.slot, "insertion": card.insertion, "device": device, "serial": card.serial})
        if card.release_replies:
            # A safe release that was waiting (for a save or the Shape copy):
            # the card went before it could finish, so this was not a safe
            # removal. The waits that end later find the card gone and stop.
            card.release_timer += 1
            self._answer_release(card, {"ok": False, "error": {
                "code": "card_removed", "message": "Se retiró la tarjeta antes de terminar la expulsión segura"}})
        self._drop_shape(card)
        if card.medium and self.library is not None:
            # A medium of packages left: what was selected from it goes first,
            # as a card pulled from a reader goes.
            self._packages_gone(self.library.remove_location(self._medium_name(card)))
        self._unmount_or_owe(card)
        if card.loop:
            loop_detach(card.loop)
        if card.active:
            self._promote_waiting()
        card.aside = False
        self._chosen_ended(card, None)

    # --- the library (docs/library.md) ------------------------------------------
    @staticmethod
    def _medium_name(card: Card) -> str:
        # Named by the medium itself, not by the slot it took this time: put
        # in again, its games have the names they had (a slot's number grows
        # with every insertion).
        return "medium-" + hashlib.sha256(card.serial.encode("utf-8", "surrogateescape")).hexdigest()[:8]

    def _packages_gone(self, gone: list) -> None:
        """Packages that left or changed under the library: a card that was
        one of them is removed, as a medium pulled from a reader is."""
        for package in gone:
            for device, card in list(self.cards.items()):
                if card.package is package:
                    log(f"{card.slot}: its package {package.key} is gone")
                    self.device_removed(device)

    def library_scan(self) -> None:
        if self.library is not None:
            self._packages_gone(self.library.scan())

    def publish_library(self) -> None:
        if self.library is not None:
            for part in self.library.parts():
                self.publish({"type": "library", "library": part})

    def select(self, request: dict, reply: Callable[[dict], None]) -> None:
        """Make a package of the library the active card, as putting its
        medium in a reader would: from here on it is a card like any other,
        except that its saves are the console's to keep (Card.store)."""
        def fail(code: str, message: str, detail: str = "") -> None:
            reply({"type": "selected", "ok": False, "error": {"code": code, "message": message, "detail": detail}})
        package = self.library.find(request.get("key")) if self.library is not None else None
        if package is None or package.state != "valid" or not package.info:
            return fail("package_unavailable", "El juego ya no está en la biblioteca")
        current = next((c for c in self.cards.values() if c.package is package), None)
        if current is not None:
            return reply({"type": "selected", "ok": True, "slot": current.slot, "serial": current.serial})
        # A package refused a moment ago (it had changed, or cannot be
        # opened) gives way to the choice made now.
        for device, card in list(self.cards.items()):
            if card.package is not None and card.state == "invalid":
                self.device_removed(device)
        holder = next((card for card in self.cards.values() if card.holds), None)
        if holder is not None:
            if holder.package is not None:
                return fail("another_card_active", "Hay otro juego activo")
            # A card in the reader does not close the library: it is set
            # aside, safely, and the choice is taken up again when it is.
            return self._set_aside(holder, request, reply, fail)
        try:
            loop = loop_attach(package.path)
        except CardError as exc:
            return fail(exc.code, exc.message, exc.detail)
        device = loop.rsplit("/", 1)[-1]
        self._slot_counter += 1
        # Its edition, its trust and where its saves live are decided from
        # what is opened now (_opened), not from what the library read when
        # it listed the file: until then the card has none of the three.
        name = hashlib.sha256(package.key.encode("utf-8", "surrogateescape")).hexdigest()[:16]
        # The edition the player chose: the one listed, or, after being told
        # the file changed, the one the request names (`edition`).
        wanted = request.get("edition")
        carrier = next((c.serial for c in self.cards.values()
                        if c.medium and self._medium_name(c) == package.location), "")
        card = Card(slot=f"c{self._slot_counter}", device=device, serial=f"{SERIAL_PREFIX}lib-{name}",
                    package=package, loop=loop, carrier=carrier,
                    chosen=wanted if isinstance(wanted, str) and wanted else package.edition)
        self.cards[device] = card
        log(f"{card.slot}: {package.key} selected")
        reply({"type": "selected", "ok": True, "slot": card.slot, "serial": card.serial})
        self._activate(card, loop)

    def world(self, request: dict, reply: Callable[[dict], None]) -> None:
        """Copy out the MUN Shape of a package of the library, for the shell
        to draw that game's world without the game being opened (Home does).
        The package becomes no card: its row says what became of the copy
        (`shape`), and the next one asked for takes its place."""
        package = self.library.find(request.get("key")) if self.library is not None else None
        leaving = package is not None and any(c.medium and c.releasing and self._medium_name(c) == package.location
                                              for c in self.cards.values())
        if package is None or leaving or not self._library().show(package):
            return reply({"type": "world", "ok": False,
                          "error": {"code": "world_unavailable", "message": "No hay un mundo que mostrar de ese juego"}})
        reply({"type": "world", "ok": True})

    def world_closed(self) -> None:
        """The copy of a package's world closed its file: a release of the
        medium it is on may have been waiting for that."""
        for card in list(self.cards.values()):
            if card.medium and card.releasing:
                self._advance_release(card)

    def _set_aside(self, card: Card, request: dict, reply: Callable[[dict], None],
                   fail: Callable[..., None]) -> None:
        """Let go of the card in the reader so that a game of the library
        can be opened, by the way a safe release goes (_advance_release): no
        write in flight, the console's own reading of it ended, read-only,
        unmounted strictly. Only then is the game selected. The card stays
        in the reader, `waiting`, and is read again when the game is given
        back: the player was never told it could be taken out.

        Nothing of a game is interrupted. The launcher asks for a selection
        only between sessions; a save or a copy still in flight here, a
        release already asked for, or an unmount that fails, and the
        selection is refused with the card as it was.

        Setting a card aside is undone when the game does not come to hold
        the console: the card is read again, the same insertion with the
        saves it had (_promote_waiting), or was never unmounted
        (_aside_given_up). A card the player released, or one taken out, is
        not: neither is `waiting`."""
        if card.saving:
            return fail("save_pending", "La última partida aún se está guardando")
        if card.staging:
            return fail("stage_pending", "Aún se está preparando un juego")
        if card.releasing:
            return fail("release_pending", "La tarjeta ya se está retirando")

        def then(outcome: dict) -> None:
            error = outcome.get("error") or {}
            if outcome.get("ok") or error.get("code") == "card_removed":
                self.select(request, reply)      # nothing holds the console now
            else:
                self._aside_given_up(card)
                fail(error.get("code", "card_busy"), error.get("message", "La tarjeta del lector está en uso"),
                     error.get("detail", ""))
            # The game did not take the console (its file went meanwhile, or
            # could not be attached): the card has it back.
            self._promote_waiting()
        log(f"{card.slot} ({card.serial}) is set aside for {request.get('key')}")
        card.aside = True
        self._begin_release(card, then)

    def _aside_given_up(self, card: Card) -> None:
        """The selection a card was being set aside for was refused before
        the card was let go of (the console had not closed the files it
        reads by the deadline): nothing is pending for it any more, and the
        card stays as it is, in use. A release the player asked for
        meanwhile is not the console's (`aside` is then false) and goes on."""
        if not card.aside or self.cards.get(card.device) is not card:
            return
        card.aside, card.releasing, card.release_armed = False, False, False
        card.release_timer += 1
        log(f"{card.slot} ({card.serial}) is not set aside after all; still the console's card")
        self._in_use_again(card)

    def _in_use_again(self, card: Card) -> None:
        """What a release had stopped, for a card that is not released."""
        if card.export is None and card.state == "valid":
            self._start_shape(card)     # the release had cancelled its copy
        if card.state == "valid":
            self._start_edition(card)   # and the reading of its edition, if it had not ended

    def _opened(self, card: Card, generation: int, info: dict, opened: str) -> bool:
        """A chosen package's edition, read from the mount it will be played
        from, before it is valid. Its saves are bound to this edition: the
        file may have been replaced since the library listed it, and a save
        must never be handed to, or written for, content other than the
        content that is open."""
        if card.generation != generation or self.cards.get(card.device) is not card or card.package is None:
            return False
        if opened != card.chosen:
            # Not what the player chose: nothing is opened under another
            # game's name. The card is refused with what it is now, the
            # library reads the file again so its row is the truth, and the
            # player is asked (the shell) before it is chosen as that.
            log(f"{card.slot}: {card.package.key} is not the edition chosen ({card.chosen[:16]}): "
                f"it is now {opened[:16]}; refused until the player confirms it")
            self._library().reread(card.package)
            self._finish(card, generation, None, {
                "code": "edition_changed", "message": "El juego ha cambiado desde que se eligió",
                "detail": opened, "title": info.get("title"), "version": info.get("version")})
            return False
        card.edition = opened
        card.trust = package_library.trust_of(self._library().catalogue, info, opened)
        namespace = package_library.save_namespace(card.trust, info["id"], opened)
        card.store = str(self.save_store / namespace) if self.save_store is not None else None
        log(f"{card.slot}: {info['id']} {info.get('version')}, edition {opened[:16]}, {card.trust}; "
            f"saves under {namespace}")
        return True

    def _library(self) -> "package_library.Library":
        """The library, where a package or a medium of packages is handled:
        neither exists on a console without one."""
        if self.library is None:
            raise RuntimeError("a package is being handled without a library")
        return self.library

    def _medium(self, card: Card, generation: int) -> None:
        """The card in the reader holds package files, not a game: it becomes
        a location of the library and is never the active card."""
        if card.generation != generation or self.cards.get(card.device) is not card or card.mount is None:
            return
        card.state, card.active, card.medium, card.error, card.info = "library", False, True, None, None
        self._emit(card)
        log(f"{card.slot} ({card.device}, {card.serial}) is a medium of packages")
        self._library().add_location(self._medium_name(card), Path(card.mount) / package_library.MEDIUM_DIRECTORY)
        self._promote_waiting()

    def _start_edition(self, card: Card) -> None:
        """Read a medium's edition off this thread, once it is valid: it
        names the same game as a package of the library does."""
        if self.library is None or card.edition or card.edition_reading or card.releasing \
                or not card.mount or not card.info:
            return
        mount, info, generation = Path(card.mount), card.info, card.generation

        def check() -> None:
            # Between files: a card pulled, or one being released, is let go
            # of at once. The reading holds files open on the card, and a
            # card with a file open is not unmounted.
            if card.generation != generation or card.releasing:
                raise CardError("card_removed", "La tarjeta se retiró")

        def work() -> None:
            value: Optional[str] = None
            try:
                value = card_edition.of_mount(mount, manifest_name(mount), info["root"], info.get("entry"), info.get("cover"), check)
            except Exception as exc:  # noqa: BLE001 - the card plays without it; said, never silent
                log(f"{card.slot}: its edition could not be read: {exc}")
            # Always: a release may be waiting for these files to be closed.
            self.schedule(lambda: self._edition_ended(card, generation, value))
        card.edition_reading = True
        try:
            threading.Thread(target=work, name=f"edition-{card.slot}", daemon=True).start()
        except RuntimeError as exc:
            card.edition_reading = False
            log(f"{card.slot}: its edition is not read: {exc}")

    def _edition_ended(self, card: Card, generation: int, value: Optional[str]) -> None:
        card.edition_reading = False
        if value is not None:
            self._edition_read(card, generation, value)
        if card.releasing:
            self._advance_release(card)

    def _edition_read(self, card: Card, generation: int, value: str) -> None:
        if card.generation != generation or self.cards.get(card.device) is not card or not card.info or card.releasing:
            return
        card.edition = value
        card.trust = package_library.trust_of(self._library().catalogue, card.info, value)
        log(f"{card.slot} ({card.serial}): edition {value[:16]}, {card.trust}")
        self.publish({"type": "edition", "slot": card.slot, "insertion": card.insertion,
                      "edition": value, "trust": card.trust})

    def stage(self, request: dict, reply: Callable[[dict], None]) -> None:
        """Copy the active card's entry into a launcher-owned directory, on request only.

        The copy is bound to one insertion (slot) and content version; it is
        written as `game.part`, made read-only and renamed to `game` only when
        complete, and abandoned if the card disappears meanwhile.
        """
        slot, dest = request.get("slot"), request.get("dest")
        card = next((c for c in self.cards.values() if c.slot == slot), None)
        def fail(code: str, message: str, detail: str = "") -> None:
            reply({"type": "staged", "session": request.get("session"), "ok": False,
                   "error": {"code": code, "message": message, "detail": detail}})
        if card is None or not card.active or card.state != "valid" or not card.info or not card.mount:
            return fail("card_unavailable", "La tarjeta ya no está disponible")
        info = card.info
        if info.get("kind") != "game" or not info.get("entry"):
            return fail("not_runnable", "La tarjeta no contiene un juego ejecutable")
        if request.get("serial") != card.serial or request.get("version") != info.get("version"):
            return fail("card_mismatch", "La tarjeta o su versión no coinciden con la solicitud")
        if request.get("insertion") is not None and request.get("insertion") != card.insertion:
            return fail("card_mismatch", "La tarjeta activa no es la inserción solicitada")
        if not isinstance(dest, str) or not dest.startswith(LAUNCH_ROOT_PREFIX) or "/." in dest:
            return fail("bad_destination", "Destino de copia no permitido", str(dest))
        if card.releasing:
            return fail("card_unavailable", "La tarjeta se está retirando")
        if card.saving:
            # The save of a session that has ended (its game died while it
            # was being written) has not landed yet: a session prepared now
            # would be given the save before it, and what it then saved
            # would replace the one about to land.
            return fail("save_pending", "La última partida aún se está guardando")
        source = Path(card.mount) / info["entry"]
        mount_path = Path(card.mount)
        if card.package is not None and not card.store:
            # Never the package's own save directory: what an image carries
            # there is not this console's save of it.
            return fail("card_unavailable", "El juego no tiene dónde guardar su partida")
        save_root = Path(card.store) if card.store else mount_path
        device_node = self.mounter.device_path(card.device)
        generation = card.generation
        # The game's own world is on screen by now, from its card: the copy
        # Home had is given back before this one takes its memory.
        if self.library is not None:
            self.library.hide()
        # Counted until it has answered: the copy reads the card, and a
        # release waits for it as it waits for a save (_advance_release).
        card.staging += 1

        def done(message: dict) -> None:
            card.staging -= 1
            reply(message)
            self._advance_release(card)

        def work() -> None:
            outcome: dict
            try:
                if STAGE_DELAY:
                    time.sleep(STAGE_DELAY)   # lab hook: the card is counted as read, nothing copied yet
                outcome = _copy_bounded(source, Path(dest), generation, lambda: card.generation)
                # The game reads its progress from work/save.json; a missing file is
                # a new game, an oversized or unreadable one is copied as far as the
                # bound so the game reports it as damaged instead of starting over.
                outcome["save"] = _copy_save_out(save_root, info, Path(dest) / "work" / "save.json", log=log)
                if outcome.get("ok") and info.get("access") == "mount":
                    # Mount access (docs/runtime.md): the launcher has systemd mount
                    # this device read-only inside the game unit. Our own mount
                    # lives in this service's private namespace and cannot be
                    # shared; the block device can, and it is the same
                    # superblock, so the content the game reads is the one
                    # validated here. The launcher checks the shape of both
                    # fields again before they reach a unit property.
                    outcome["content"] = {"device": device_node, "root": info["root"]}
            except CardError as exc:
                outcome = {"ok": False, "error": exc.to_dict()}
            except OSError as exc:
                outcome = {"ok": False, "error": {"code": "stage_failed", "message": "No se pudo copiar el ejecutable", "detail": str(exc)}}
            except Exception as exc:  # noqa: BLE001 - a thread that dies answers nobody: the launcher would wait out its timeout
                log(f"internal error staging from {slot}; the request fails and the service goes on\n"
                    f"{traceback.format_exc().rstrip()}")
                outcome = {"ok": False, "error": {"code": "stage_failed", "message": "No se pudo copiar el ejecutable",
                                                  "detail": f"fallo interno ({type(exc).__name__})"}}
            self.schedule(lambda: done({"type": "staged", "session": request.get("session"), **outcome}))
        try:
            threading.Thread(target=work, name=f"stage-{slot}", daemon=True).start()
        except RuntimeError as exc:
            # Answered now: otherwise the launcher would wait out its timeout.
            log(f"staging from {slot} could not start its worker: {exc}")
            done({"type": "staged", "session": request.get("session"), "ok": False,
                  "error": {"code": "stage_failed", "message": "No se pudo copiar el ejecutable", "detail": str(exc)}})

    def save(self, request: dict, reply: Callable[[dict], None], *, waited: bool = False,
             kept: Optional["KeptPayload"] = None) -> None:
        """Write a game's save to the active card, on the launcher's authority (docs/saves.md).

        The request names the session and the insertion it was started from;
        the payload is the game's own object, stored verbatim inside the
        console's envelope. The write is atomic (tmp → fsync → rename → fsync
        dir), keeps the previous envelope as save.json.prev, moves a file that
        is not an envelope aside instead of deleting it, and reports success
        only after the card is read-only again.

        `waited` and `kept` are this method's own, for the save that waited
        behind another (_saved): everything is examined again as for a new
        request, except that a directory save's payload is the one read when
        it was accepted.
        """
        def fail(code: str, message: str, detail: str = "") -> None:
            if waited:
                # The launcher may have stopped waiting for this answer: the
                # journal is then the only place that says it was not written.
                log(f"save for session {request.get('session')} that waited is not written: {code}")
            reply({"type": "saved", "session": request.get("session"), "ok": False,
                   "error": {"code": code, "message": message, "detail": detail}})
        card = next((c for c in self.cards.values() if c.slot == request.get("slot")), None)
        if card is None or not card.active or card.state != "valid" or not card.info or not card.mount:
            return fail("card_unavailable", "La tarjeta ya no está disponible")
        if card.releasing:
            return fail("card_unavailable", "La tarjeta se está retirando")
        if card.package is not None and not card.store:
            return fail("card_unavailable", "El juego no tiene dónde guardar su partida")
        info = card.info
        if not _session_card(request, card):
            return fail("card_mismatch", "La tarjeta activa no es la de la sesión")
        payload_max, file_max = save_bounds(info)
        kind = request.get("payload_kind")
        base: Optional[Dict[str, str]] = None
        if kind == "files":
            # Directory saves (docs/saves.md): the payload arrives as a root-owned file
            # in the session directory, named with its size and hash.
            if not info.get("saves_directory"):
                return fail("save_invalid", "Esta tarjeta no declara partidas de directorio")
            if kept is None:
                try:
                    payload_obj = _read_payload_file(request, payload_max)
                except CardError as exc:
                    return fail(exc.code, exc.message, exc.detail)
            else:
                # Read when it was accepted. Its file may have a new name
                # or be gone since, with the session still there: the
                # launcher keeps a payload it had no answer for under
                # another name, and one that adopts the session does the
                # same. Whether the session is over is asked of its
                # directory, not of that file.
                if not _session_still_there(request, kept.home):
                    return fail("save_invalid", "La sesión de la partida ya terminó")
                payload_obj = kept.payload
            problem = files_payload_problem(payload_obj, int(info["saves_max_bytes"]))
            if problem:
                return fail("save_invalid", "La partida no es íntegra", problem)
            # The units the launcher prepared this save over: it is written
            # only over those (_check_base, in the write's turn).
            base = _request_base(request)
            if base is None:
                return fail("save_invalid", "La partida no dice sobre qué guardado se preparó")
        elif kind is None:
            if info.get("saves_directory"):
                # Only the console writes this card's saves, as whole snapshots;
                # a single-object save would replace them.
                return fail("save_invalid", "Las partidas de este juego las guarda la consola")
            if not isinstance(request.get("payload"), dict):
                return fail("save_invalid", "La partida no es un objeto JSON")
            payload_obj = request["payload"]
            try:
                size = len(_save_bytes(payload_obj, separators=(",", ":")))
            except CardError as exc:
                return fail(exc.code, exc.message, exc.detail)
            if size > payload_max:
                return fail("save_too_large", "La partida supera el tamaño permitido", f"máximo {payload_max} bytes")
        else:
            return fail("save_invalid", "Tipo de partida desconocido", str(kind)[:40])
        schema = request.get("schema")
        if not isinstance(schema, int) or isinstance(schema, bool) or schema < 1:
            return fail("save_invalid", "La versión del esquema de guardado no es válida")
        if card.saving:
            # One write at a time. A session's later save while its earlier
            # one is still being written (the launcher gave up waiting for
            # that answer, and the game has saved again or stopped) is not
            # dropped: it is the session's newest progress. It waits, one
            # at most, and is examined again from the start when the write
            # ends (_saved): the card, its insertion, the release asked for
            # meanwhile and a session that may be over by then. A directory
            # save waits with the payload read here (`kept`): one payload
            # within the card's own bound, for one card, until its turn.
            # Anything else is refused as before.
            session = request.get("session")
            if card.next_save is None and isinstance(session, str) and session == card.saving_session:
                if kind == "files" and kept is None:
                    try:
                        kept = KeptPayload(payload_obj, _payload_home(request))
                    except CardError as exc:
                        return fail(exc.code, exc.message, exc.detail)
                card.next_save = (request, reply, kept)
                log(f"save on {card.slot} ({card.serial}) for session {session} waits for the write under way")
                return None
            return fail("save_busy", "Ya hay un guardado en curso")
        # The card's own generation (docs/game-cards.md): an earlier card keeps neptune-save/1.
        envelope = {"format": save_format(info), "game": info["id"], "content_version": info.get("version"),
                    "schema": schema, "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "session": request.get("session"), "insertion": card.insertion, "payload": payload_obj}
        if kind == "files":
            envelope["payload_kind"] = "files"
        try:
            data = _save_bytes(envelope) + b"\n"
        except CardError as exc:       # a directory save's payload, or the session's name
            return fail(exc.code, exc.message, exc.detail)
        if len(data) > file_max:
            # The bound the next launch reads with (_copy_save_out), on the
            # bytes as they would be written: what is confirmed is read back
            # whole. Sized so that no payload within its own limit meets it
            # (mun_card.saves); refused here, before anything is written.
            return fail("save_too_large", "La partida supera el tamaño permitido",
                        f"ocuparía {len(data)} bytes en la tarjeta; máximo {file_max}")
        generation = card.generation
        card.saving, card.saving_session = True, request.get("session")

        def work() -> None:
            outcome: dict
            try:
                intact = _check_base(card, info, base) if base is not None else None
                outcome = _write_save(self.mounter, card, info, data, generation, lambda: card.generation, intact,
                                      log=log)
            except CardError as exc:
                outcome = {"ok": False, "error": exc.to_dict()}
            except OSError as exc:
                outcome = {"ok": False, "error": {"code": "write_failed", "message": "No se pudo escribir la partida", "detail": str(exc)}}
            except Exception as exc:  # noqa: BLE001 - a thread that dies would leave the card "saving" for good:
                # no further save, and a safe release that waits for ever.
                log(f"internal error saving to {card.slot}; the save fails and the service goes on\n"
                    f"{traceback.format_exc().rstrip()}")
                outcome = {"ok": False, "error": {"code": "write_failed", "message": "No se pudo escribir la partida",
                                                  "detail": f"fallo interno ({type(exc).__name__})"}}
            self.schedule(lambda: self._saved(card, request, outcome, reply))
        try:
            threading.Thread(target=work, name=f"save-{card.slot}", daemon=True).start()
        except RuntimeError as exc:
            # The system refused a new thread: the save fails here, as one
            # that fails in its worker would, and the card is not left saving.
            log(f"the save on {card.slot} could not start its worker: {exc}")
            self._saved(card, request, {"ok": False, "error": {"code": "write_failed",
                                                               "message": "No se pudo escribir la partida",
                                                               "detail": str(exc)}}, reply)

    def _saved(self, card: Card, request: dict, outcome: dict, reply: Callable[[dict], None]) -> None:
        card.saving, card.saving_session = False, None
        waiting, card.next_save = card.next_save, None
        log(f"save on {card.slot} ({card.serial}) for session {request.get('session')}: "
            + ("ok, " + str(outcome.get("bytes")) + " bytes" if outcome.get("ok")
               else "failed: " + outcome["error"]["code"] + (" (" + outcome["error"].get("detail", "") + ")" if outcome["error"].get("detail") else "")))
        reply({"type": "saved", "session": request.get("session"), **outcome})
        if card.writable and self.cards.get(card.device) is card:
            log(f"{card.slot} ({card.serial}) may still be writable after the save: returning it to read-only "
                f"is tried again every {READ_ONLY_RETRY:g} s and before any release")
            self._close_later(card)
        self._advance_release(card)
        if waiting is not None:
            # After the release: one asked for meanwhile goes first, and the
            # save that waited is then refused with the card on its way out.
            again, answer, kept = waiting
            try:
                self.save(again, answer, waited=True, kept=kept)
            finally:
                # The session's directory was held for this turn only.
                if kept is not None and not (card.next_save is not None and card.next_save[2] is kept):
                    os.close(kept.home)
        if card.asked is not None and not card.saving and card.next_save is None:
            # The card is at rest: the question that waited is answered now,
            # examined again from the start as a new one would be.
            asked, card.asked = card.asked, None
            self.save_state(*asked)

    def save_state(self, request: dict, reply: Callable[[dict], None]) -> None:
        """Tell a launcher what the save of its session holds on the card, unit
        by unit (docs/saves.md): the units the next launch would be given,
        each by its SHA-256 (`_offered_units`). Asked of a directory-save
        game, with the session's slot, insertion, serial, edition and game,
        examined as a save of it is.

        Answered at rest: while a write of the card is under way or waiting,
        the question waits for both (`Card.asked`, answered by _saved), so
        that a write a launcher had no answer for is either in the answer or
        refused afterwards. What happens after the answer is the save's
        concern: a directory save names the units it was prepared over
        (`base`), and is refused when the card holds others by its turn."""
        def fail(code: str, message: str, detail: str = "") -> None:
            reply({"type": "save_state", "session": request.get("session"), "ok": False,
                   "error": {"code": code, "message": message, "detail": detail}})
        card = next((c for c in self.cards.values() if c.slot == request.get("slot")), None)
        if card is None or not card.active or card.state != "valid" or not card.info or not card.mount:
            return fail("card_unavailable", "La tarjeta ya no está disponible")
        if card.releasing:
            return fail("card_unavailable", "La tarjeta se está retirando")
        if card.package is not None and not card.store:
            return fail("card_unavailable", "El juego no tiene dónde guardar su partida")
        info = card.info
        if not _session_card(request, card):
            return fail("card_mismatch", "La tarjeta activa no es la de la sesión")
        if not info.get("saves_directory"):
            return fail("save_invalid", "Esta tarjeta no declara partidas de directorio")
        if card.saving or card.next_save is not None:
            earlier, card.asked = card.asked, (request, reply)
            if earlier is not None:
                earlier[1]({"type": "save_state", "session": earlier[0].get("session"), "ok": False,
                            "error": {"code": "save_busy", "message": "Otra consulta ocupó su lugar"}})
            log(f"what {card.slot} ({card.serial}) holds for session {request.get('session')} is told once its write ends")
            return None
        root = Path(card.store) if card.store else Path(card.mount)
        generation = card.generation
        # Counted as a read of the card until answered: a release waits for
        # it as for a staging (_advance_release).
        card.staging += 1

        def done(message: dict) -> None:
            card.staging -= 1
            reply(message)
            self._advance_release(card)

        def work() -> None:
            answer: dict
            try:
                units = _offered_units(root, info)
                answer = {"ok": True, "units": units} if card.generation == generation else \
                    {"ok": False, "error": {"code": "card_unavailable", "message": "La tarjeta ya no está disponible"}}
            except CardError as exc:
                answer = {"ok": False, "error": exc.to_dict()}
            except OSError as exc:
                answer = {"ok": False, "error": {"code": "read_failed", "message": "No se pudo leer la partida de la tarjeta",
                                                 "detail": str(exc)}}
            except Exception as exc:  # noqa: BLE001 - a thread that dies answers nobody: the launcher would wait out its timeout
                log(f"internal error reading the save on {card.slot}; the question fails and the service goes on\n"
                    f"{traceback.format_exc().rstrip()}")
                answer = {"ok": False, "error": {"code": "read_failed", "message": "No se pudo leer la partida de la tarjeta",
                                                 "detail": f"fallo interno ({type(exc).__name__})"}}
            self.schedule(lambda: done({"type": "save_state", "session": request.get("session"), **answer}))
        try:
            threading.Thread(target=work, name=f"save-state-{card.slot}", daemon=True).start()
        except RuntimeError as exc:
            log(f"the question about {card.slot}'s save could not start its worker: {exc}")
            done({"type": "save_state", "session": request.get("session"), "ok": False,
                  "error": {"code": "read_failed", "message": "No se pudo leer la partida de la tarjeta", "detail": str(exc)}})

    def _close_card(self, card: Card) -> bool:
        """Return to read-only a card that a save had to leave writable.
        True when the card is read-only.

        The kernel refuses that remount (EBUSY) while a file removed from the
        card is still open, and a save removes one: the previous copy it
        replaces. A game with mount access reads the card through its own
        mount of the same device and can hold that file open. Until it closes
        it the filesystem stays writable and is not marked clean: pulled
        then, the card would need a recovery the console never performs. So
        the remount is owed, and tried again here: by a timer, and before a
        release. Never under a save in flight, which needs the card writable
        and ends with this same remount.

        A remount that did not end in time may still take effect: a late
        remount to read-write leaves the card writable although its save
        failed, a late remount to read-only leaves it closed although its
        save reported otherwise. So nothing is decided while one still runs
        on the card, and then the kernel's table says which it is."""
        if not card.writable or not card.mount:
            return True
        if card.saving or not self.mounter.settled(card.mount):
            return False
        if self.mounter.read_only(card.mount) is not True:
            try:
                self.mounter.remount(card, rw=False)
            except CardError:
                return False
        card.writable = False
        log(f"{card.slot} ({card.serial}) is read-only again")
        return True

    def _close_later(self, card: Card) -> None:
        if not card.closing:
            card.closing = True
            self.later(READ_ONLY_RETRY, lambda: self._close_due(card))

    def _close_due(self, card: Card) -> None:
        card.closing = False
        if self.cards.get(card.device) is not card or card.saving:
            return      # gone; or a save is writing, which closes the card itself or asks again
        if not self._close_card(card):
            self._close_later(card)

    def release(self, request: dict, reply: Callable[[dict], None]) -> None:
        """Safe removal: no new writes, finish the one in flight, stop the
        Shape copy, unmount, then say so.

        A Shape copy is cancelled and checks for that between chunks, but a
        read already blocked on a failing card cannot be interrupted. The
        release therefore waits for the copy asynchronously, never on this
        thread, for SHAPE_RELEASE_WAIT: past it the caller hears "still in
        use" and must not unplug, and the release stays pending (no new
        writes, no new copy) until the copy has closed its files, when the
        card is unmounted strictly and published as released.

        `insertion` names the insertion the request was made for. With it,
        only that insertion is released: the same serial put in again is
        another card. Without it (the operator's `mun-launchd release
        SERIAL`), the request means the card of that serial that is in the
        reader when it is handled. Every answer about a card names the
        insertion it is about."""
        card = next((c for c in self.cards.values() if c.serial == request.get("serial")), None)
        asked = request.get("insertion")
        if card is not None and asked is not None and asked != card.insertion:
            # A serial is the card's and comes back with it; the request was
            # made for an insertion that has gone since. What is in the reader
            # now was never asked for: it keeps its mount, its state and its
            # place in a release of its own that may be waiting.
            log(f"release of {card.serial} asked for an insertion that is gone; {card.slot} is left as it is")
            return reply({"type": "released", "ok": False, "serial": card.serial,
                          "error": {"code": "card_mismatch", "message": "La tarjeta ya no es la que se pidió retirar"}})
        if card is None:
            gone = next((c for c in self.unmounts_owed.values() if c.serial == request.get("serial")), None)
            if gone is not None:
                return reply({"type": "released", "ok": False, "slot": gone.slot, "serial": gone.serial,
                              "error": {"code": "unmount_failed", "message": "No se pudo desmontar la tarjeta de forma segura",
                                        "detail": "la tarjeta ya no está y su desmontaje sigue pendiente"}})
            return reply({"type": "released", "ok": True, "detail": "no such card"})
        if len(card.release_replies) >= RELEASE_WAITERS_MAX:
            # The release goes on whoever waits for it; one more to tell is
            # refused, and hears what became of the card from its record.
            return reply({"type": "released", "ok": False, "slot": card.slot, "serial": card.serial,
                          "insertion": card.insertion,
                          "error": {"code": "release_pending", "message": "La expulsión de la tarjeta ya está en curso"}})
        # What the player asks for is a release, whatever the console had
        # begun for itself: the card ends released, not waiting.
        card.aside = False
        self._begin_release(card, reply)

    def _begin_release(self, card: Card, reply: Callable[[dict], None]) -> None:
        card.releasing = True
        if not card.release_replies:
            # A new wait. A request that joins one keeps its deadline: the
            # first to ask is not made to wait for the last.
            card.release_timer += 1
            card.release_armed = False
        card.release_replies.append(reply)
        self._cancel_shape(card)
        if card.medium and self.library is not None and self.library.shown is not None \
                and self.library.shown.location == self._medium_name(card):
            self.library.hide()
        self._advance_release(card)

    def release_abandoned(self, reply: Callable[[dict], None]) -> None:
        """Whoever asked for a release with `reply` has gone (its connection
        closed): it is not kept to be told. The release itself goes on, to
        the same deadline: it never depended on who waits for it."""
        for card in self.cards.values():
            card.release_replies = [waiting for waiting in card.release_replies if waiting is not reply]

    def _advance_release(self, card: Card) -> None:
        """The one way a release proceeds, called by `release`, at the end of
        a save, of a copy for the launcher, of a Shape copy and of the
        reading of its edition: the card is unmounted only when none of them
        is in flight, in whichever order they end. Waiting for a save or for
        the launcher's copy needs no deadline (each ends and reports);
        waiting for the console's own reading arms one, once per release,
        so the caller is answered within SHAPE_RELEASE_WAIT. Nothing here
        blocks: each end calls back."""
        if not card.releasing or self.cards.get(card.device) is not card:
            return
        if card.saving or card.staging:
            log(f"release of {card.slot} waits for the {'save' if card.saving else 'copy'} in flight")
            return
        chosen = next((c for c in self.cards.values() if card.medium and c.carrier == card.serial), None)
        if chosen is not None:
            # A game chosen from this medium is mounted from a file on it: it
            # is given back first, the same safe way, and the medium goes on
            # from where that ends (_chosen_ended). The launcher refuses this
            # release while that game is being played.
            log(f"release of {card.slot} waits for {chosen.slot}, chosen from it, to be given back")
            self._begin_release(chosen, partial(self._chosen_answered, card))
            return
        if self._being_read(card):
            if not card.release_armed:
                card.release_armed = True
                log(f"release of {card.slot} waits for the console to close the files it reads")
                token = card.release_timer
                self.later(SHAPE_RELEASE_WAIT, lambda: self._release_overdue(card, token))
            return
        self._release_now(card)

    def _chosen_answered(self, medium: Card, outcome: dict) -> None:
        """What the release of the game chosen from `medium` answered. Only
        one that goes on past its deadline is told from here, to whoever
        waits for the medium: how it ends is _chosen_ended's."""
        error = outcome.get("error") or {}
        if error.get("pending"):
            self._answer_release(medium, {"ok": False, "error": {
                **in_use(medium, "reading", True), "detail": error.get("detail", "")}})

    def _chosen_ended(self, chosen: Card, refused: Optional[dict]) -> None:
        """`chosen` is no longer a card, or its release was `refused`: the
        medium its file is on, if its own release waits for that, goes on or
        is refused too."""
        if not chosen.carrier:
            return
        medium = next((c for c in self.cards.values()
                       if c.medium and c.releasing and c.serial == chosen.carrier), None)
        if medium is None:
            return
        if refused is None:
            self._advance_release(medium)
        else:
            self._release_refused(medium, refused)

    def _release_overdue(self, card: Card, token: int) -> None:
        if token != card.release_timer or not card.releasing or not card.release_replies \
                or card.saving or card.staging or not self._being_read(card):
            return
        what = "la lectura de la edición" if card.edition_reading else "la copia de MUN Shape"
        log(f"release of {card.slot} ({card.serial}): the console has not closed the files it reads after "
            f"{SHAPE_RELEASE_WAIT:g} s; still in use, release pending")
        # The release goes on, unless it is the console's own, to set the
        # card aside: whoever waits for that one gives it up on hearing
        # this (_set_aside), and no request of the player's waits with it
        # (`release` makes any release the player's).
        self._answer_release(card, {"ok": False, "error": {
            **in_use(card, "reading", not card.aside),
            "detail": f"{what} no ha cerrado sus archivos; la expulsión sigue pendiente"}})

    def _being_read(self, card: Card) -> bool:
        """Whether the console itself still holds files open on the card."""
        return self._shape_reading(card) or card.edition_reading \
            or bool(card.medium and self.library is not None and self.library.copying(self._medium_name(card)))

    @staticmethod
    def _answer_release(card: Card, outcome: dict) -> None:
        """Tell everyone waiting for this card's release what became of it.
        Each on its own: one that cannot be told does not cost the others
        their answer, nor the release what follows it."""
        waiting, card.release_replies = card.release_replies, []
        for reply in waiting:
            guarded("an answer to a release", partial(reply, {
                "type": "released", "slot": card.slot, "serial": card.serial, "insertion": card.insertion,
                "attempt": card.release_timer, **outcome}))

    def _release_now(self, card: Card) -> None:
        refused: Optional[dict] = None
        try:
            if self._close_card(card):
                self.mounter.unmount(card, strict=True)
            else:
                # Unmounting here would detach this service's mount and leave
                # the filesystem writable under whoever holds it: not a card
                # that is safe to pull.
                refused = {**in_use(card, "close_failed", False),
                           "detail": "sigue montada para escritura: un programa mantiene abierta una partida anterior"}
        except CardError as exc:
            refused = exc.to_dict()
        if refused is not None:
            self._release_refused(card, refused)
            self._chosen_ended(card, refused)
            return
        if card.package is not None:
            # A package has nothing to take out: released, it is simply no
            # longer a card, and its file stays in the library.
            self._answer_release(card, {"ok": True})
            card.releasing = False
            self.device_removed(card.device)
            return
        self._drop_shape(card)
        # Unmounted: what was still being read of it no longer speaks for
        # the card. A verdict or an edition that arrives now is stale.
        card.generation += 1
        # The release is over: the flag that refuses writes "while it is
        # being released" does not outlive it.
        card.releasing, card.release_armed = False, False
        if card.medium and self.library is not None:
            # Its packages leave the library with it, before anyone is told
            # it is safe to take out: nothing listed is on an unmounted
            # medium, and nothing chosen from it stays a card.
            self._packages_gone(self.library.remove_location(self._medium_name(card)))
        if card.aside:
            # Set aside for a game of the library: in the reader, unmounted,
            # as a second card waits. Read again when that game is given back.
            card.aside = False
            card.state, card.active, card.info = "waiting", False, None
            card.error = {"code": "another_card_active", "message": "Hay otro juego abierto",
                          "detail": "Se leerá de nuevo cuando ese juego se cierre"}
            self._emit(card)
            log(f"{card.slot} ({card.serial}) waits in the reader, unmounted")
            self._answer_release(card, {"ok": True})
            return
        card.state, card.info, card.error = "released", None, None
        self._emit(card)
        log(f"released {card.slot} ({card.serial}); safe to unplug")
        self._answer_release(card, {"ok": True})
        # It holds nothing now: a card that waited for it has its turn.
        self._promote_waiting()

    def _release_refused(self, card: Card, refused: dict) -> None:
        """Not released: the card keeps its state and mount, writes are
        allowed again, and the caller must not unplug. It may retry."""
        card.releasing, card.release_armed, card.aside = False, False, False
        log(f"release of {card.slot} ({card.serial}) failed: {refused.get('detail') or refused.get('message')}; "
            "card still in use")
        if card.release_replies:
            self._answer_release(card, {"ok": False, "error": refused})
        else:
            # Whoever asked was told at the deadline that the release goes on
            # by itself, or has gone: what it came to is told with the card,
            # for the attempt it ends, never left to be guessed from time or
            # from the card being taken out.
            card.release_failed = {"attempt": card.release_timer, "error": refused}
            self._emit(card)
        self._in_use_again(card)

    def greeting(self) -> List[dict]:
        """What a client is sent when it connects: the snapshot, and after
        it the parts of the library that do not travel in it. The snapshot
        carries the library's first part (all of it, on most consoles); a
        library of more parts goes on in `library` messages, as a change of
        the library is told (package_library.Library.parts)."""
        snapshot = {"type": "snapshot", "protocol": PROTOCOL, "reader": "ready",
                    "cards": [card.to_dict() for card in self.cards.values()]}
        if self.library is None:
            return [snapshot]
        first, *rest = self.library.parts()
        # Additive: a consumer that does not know the library ignores it.
        snapshot["library"] = first
        return [snapshot, *({"type": "library", "library": part} for part in rest)]

    def snapshot(self) -> dict:
        return self.greeting()[0]

    # --- internals -------------------------------------------------------------
    def _activate(self, card: Card, path: str, mounted: Optional[str] = None) -> None:
        """Make `card` the console's card and read it; `mounted` is its mount
        when the caller has already made it (retry_refused)."""
        for other in self.cards.values():
            if other is card:
                continue
            if other.retry:
                # Refused for want of a process and never mounted: it waits
                # as a second card does, and is read when this one goes.
                self._wait(other)
            elif other.active and not other.holds:
                # Released and still in the reader: no longer the card shown,
                # now that another is. One card is active at a time.
                other.active = False
                self._emit(other)
        card.active = True
        card.state = "reading"
        card.error = None
        card.info = None
        card.retry = False
        self._emit(card)
        generation = card.generation
        try:
            card.mount = mounted if mounted is not None else self.mounter.mount(card, path)
        except CardError as exc:
            card.retry = isinstance(exc, Unstarted)
            self._finish(card, generation, None, exc.to_dict())
            return
        except OSError as exc:
            # The device can vanish between the udev event and our open(); that
            # is an invalid card, not a service crash.
            self._finish(card, generation, None, {"code": "source_unreadable",
                                                  "message": "No se pudo leer la tarjeta", "detail": str(exc)})
            return

        mount_path = Path(card.mount)   # bound now: removal clears card.mount underneath the worker

        def work() -> None:
            info: Optional[dict] = None
            error: Optional[dict] = None
            try:
                if VALIDATION_DELAY:
                    time.sleep(VALIDATION_DELAY)
                if self.library is not None and card.package is None and is_package_medium(mount_path):
                    self.schedule(lambda: self._medium(card, generation))
                    return
                if card.filesystem != "ext4":
                    # An ordinary removable medium is never a game itself.
                    raise CardError("medium_without_games", "El medio no tiene una carpeta MUN con juegos",
                                    f"sistema de archivos {card.filesystem}")
                info = self.validator(mount_path)
                if card.package is not None:
                    def still_here() -> None:
                        if card.generation != generation:
                            raise CardError("card_removed", "El paquete ya no está")
                    opened = card_edition.of_mount(mount_path, manifest_name(mount_path), info["root"],
                                                   info.get("entry"), info.get("cover"), still_here)
                    checked = info
                    # One step on the manager's thread: the edition decides
                    # whether the card becomes valid at all.
                    def admit() -> None:
                        if self._opened(card, generation, checked, opened):
                            self._finish(card, generation, checked, None)
                    self.schedule(admit)
                    return
            except CardError as exc:
                error = exc.to_dict()
            except Exception as exc:  # noqa: BLE001 - a crash must become a visible card error
                error = {"code": "internal_error", "message": "Fallo interno al leer la tarjeta", "detail": repr(exc)}
            # Bind results now; `exc` does not survive past its except block.
            self.schedule(lambda: self._finish(card, generation, info, error))
        try:
            threading.Thread(target=work, name=f"validate-{card.slot}", daemon=True).start()
        except RuntimeError as exc:
            # The system refused a new thread: the card is refused now, as a
            # validation that fails would refuse it, and not left reading.
            log(f"the validation of {card.slot} could not start its worker: {exc}")
            self._finish(card, generation, None, {"code": "internal_error",
                                                  "message": "Fallo interno al leer la tarjeta", "detail": str(exc)})

    def _finish(self, card: Card, generation: int, info: Optional[dict], error: Optional[dict]) -> None:
        if card.generation != generation or self.cards.get(card.device) is not card:
            log(f"discarding stale result for {card.slot} ({card.device})")
            return
        if error is not None:
            card.state, card.error, card.info = "invalid", error, None
            # Once per insertion: the shell shows the card as invalid, and
            # whoever reads the journal must find which device and why.
            log(f"{card.slot} ({card.device}, {card.serial}) refused: {error.get('code')}: {error.get('message')}"
                + (f" ({error['detail']})" if error.get("detail") else ""))
            # Said before the unmount, which may not even start: the shell
            # hears the refusal whatever becomes of it.
            self._emit(card)
            self._unmount_or_owe(card)
            return
        card.state, card.info, card.error = "valid", info, None
        self._emit(card)
        # Only now, with the card's state published: nothing about Shape
        # delays `valid`, Play or Eject safely.
        self._start_shape(card)
        self._start_edition(card)

    def _unmount_or_owe(self, card: Card) -> None:
        """Unmount a card nobody may use: refused, or gone. If not even a
        command can be started, the mount is still there and card.mount
        still names it: the unmount is owed and the service's loop tries it
        again every READ_ONLY_RETRY seconds (retry_unmounts), whether the
        card is still in or not. A safe release meanwhile is refused, not
        reported as done."""
        if self.mounter.unmount(card) is not False:
            self.unmounts_owed.pop(card.slot, None)
            return
        if card.slot not in self.unmounts_owed:
            if not self.unmounts_owed:
                self._next_unmount_try = time.monotonic() + READ_ONLY_RETRY
            self.unmounts_owed[card.slot] = card
            log(f"{card.slot} ({card.serial}) is still mounted; its unmount is tried again every {READ_ONLY_RETRY:g} s")

    def retry_unmounts(self, now: Optional[float] = None) -> None:
        """The owed unmounts, again, once every READ_ONLY_RETRY seconds;
        called by the service's loop on every wake."""
        now = time.monotonic() if now is None else now
        if not self.unmounts_owed or now < self._next_unmount_try:
            return
        self._next_unmount_try = now + READ_ONLY_RETRY
        for slot, card in list(self.unmounts_owed.items()):
            if card.mount and self.mounter.unmount(card) is False:
                continue
            self.unmounts_owed.pop(slot, None)
            log(f"{card.slot} ({card.serial}) unmounted at last")

    def _promote_waiting(self) -> None:
        """Give the console to the first card that waits in a reader, if
        nothing holds it. Asked wherever a holder may have gone; whether
        one has is decided here, at the moment of promoting, because an
        answer given on the way (a selection taken up when a release ends
        or its card is pulled) may already have given the console to
        another title. One title holds the console at a time."""
        if any(card.holds and not card.retry for card in self.cards.values()):
            return
        for card in self.cards.values():
            if card.state == "waiting":
                path = self.mounter.device_path(card.device)
                self._activate(card, path)
                return

    def _emit(self, card: Card) -> None:
        self.publish({"type": "card", "card": card.to_dict()})

    # --- MUN Shape export --------------------------------------------------------
    def _publish_shape(self, card: Card) -> None:
        # Its own message, so a change of Shape state does not resend the cover.
        self.publish({"type": "shape", "slot": card.slot, "insertion": card.insertion, "shape": card.shape})

    def _start_shape(self, card: Card) -> None:
        """Start this insertion's copy, or defer it while an earlier copy has
        not closed its files: one copy reads a card at a time, so a copy stuck
        on a failing card never accumulates with the next insertions'."""
        if self.shape_root is None or not card.active or card.state != "valid" or not card.info \
                or not card.mount or card.releasing or card.export is not None:
            return
        card.shape = {"state": "preparing", "insertion": card.insertion, "version": card.info.get("version")}
        running = self._shape_running
        if running is not None and not running.finished:
            self._shape_deferred = card
            self._publish_shape(card)
            log(f"shape for {card.slot} waits for the copy of insertion {running.insertion} to close its files")
            return
        self._shape_attempts += 1
        export = ShapeExport(self.shape_root, Path(card.mount), card.info["root"], card.insertion,
                             card.info.get("version"), card.generation, lambda: card.generation,
                             attempt=self._shape_attempts)
        card.export, self._shape_running = export, export
        self._publish_shape(card)
        export.start(lambda outcome: self.schedule(lambda: self._shape_finished(card, export, outcome)))

    def _shape_reading(self, card: Card) -> bool:
        return card.export is not None and not card.export.finished

    def _cancel_shape(self, card: Card) -> None:
        if card.export is not None and not card.export.finished:
            card.export.cancel.set()
        if self._shape_deferred is card:
            self._shape_deferred = None

    def _drop_shape(self, card: Card) -> None:
        """The insertion is over (removed or released): cancel its copy and
        delete its export. A copy still running deletes what it made when it
        ends; its completion is stale."""
        self._cancel_shape(card)
        export, card.export, card.shape = card.export, None, None
        if export is not None and export.finished and export.published is not None:
            self.remove_export(export.published)

    def _shape_finished(self, card: Card, export: "ShapeExport", outcome: dict) -> None:
        """A copy ended (its files are closed). Accept its result only for
        the same, still current insertion; otherwise delete what it made."""
        export.finished = True
        if self._shape_running is export:
            self._shape_running = None
        current = (self.cards.get(card.device) is card and card.export is export
                   and card.generation == export.generation and card.insertion == export.insertion
                   and not export.cancel.is_set())
        if current:
            card.shape = outcome["record"]
            self._publish_shape(card)
            record = outcome["record"]
            log(f"shape for {card.slot} (insertion {card.insertion}): {record['state']}"
                + (f", {record['files']} files, {record['bytes']} bytes" if record.get("path") else "")
                + f" in {outcome['seconds']:.2f}s"
                + "".join(f"; {n['code']}" + (f" ({n['block']})" if n.get("block") else "") for n in outcome["notes"]))
        else:
            if export.published is not None:
                self.remove_export(export.published)
            if card.export is export:
                card.export = None
            log(f"discarding the Shape copy of insertion {export.insertion}"
                + (" (cancelled)" if export.cancel.is_set() else " (stale)"))
        if card.releasing:
            self._advance_release(card)     # a release may have been waiting for this copy
        elif not current and card.export is None and self.cards.get(card.device) is card:
            self._start_shape(card)         # cancelled, yet the card is still in use: copy again
        deferred, self._shape_deferred = self._shape_deferred, None
        if deferred is not None and self.cards.get(deferred.device) is deferred:
            self._start_shape(deferred)

    def stop_shape(self, wait: float = SHAPE_STOP_WAIT) -> None:
        """At service stop: cancel the copy and wait for it, bounded."""
        running = self._shape_running
        if running is not None:
            running.cancel.set()
            running.done.wait(wait)
        if self.library is not None:
            self.library.stop(wait)


def _write_all(fd: int, data: bytes) -> None:
    """Write all of `data`: a write may take only part of it (a full or limited file system), and what it did not
    take is written again; one that takes nothing is an error. A failing write raises as it does."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError(errno.EIO, "a write took nothing")
        view = view[written:]


def _check_copy(path: Path, size: int, sha256: str) -> None:
    """The copy at `path` is exactly `size` bytes with digest `sha256`, read back, or OSError: only a copy that is
    the source's, byte for byte, is ever published as `game`."""
    digest = hashlib.sha256()
    read = 0
    with open(path, "rb") as copy:
        while chunk := copy.read(1 << 20):
            read += len(chunk)
            digest.update(chunk)
    if read != size or digest.hexdigest() != sha256:
        raise OSError(errno.EIO, f"the copy is not the entry: {read} of {size} bytes")


def _forget_read(fd: int, length: int) -> None:
    """Give back the page cache of the first `length` bytes read from `fd`.

    The kernel charges this service for the pages it reads as well as for the copy
    it makes in RAM: a large executable counted twice reaches MemoryHigh, and the
    service is slowed for memory nobody will read again. Advice only: the pages
    another program maps stay, and where there is no such call nothing happens.
    """
    advise = getattr(os, "posix_fadvise", None)
    if advise is not None:
        advise(fd, 0, length, os.POSIX_FADV_DONTNEED)


def _copy_bounded(source: Path, dest_dir: Path, generation: int, current_generation: Callable[[], int]) -> dict:
    """Copy one regular file (no symlinks, size-capped) and publish it atomically as `game`."""
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if not statmod.S_ISREG(st.st_mode):
            raise CardError("entry_not_file", "content.entry no es un archivo normal")
        if st.st_size == 0 or st.st_size > STAGE_MAX_BYTES:
            raise CardError("entry_too_large", "El ejecutable está vacío o supera el tamaño permitido",
                            f"{st.st_size} bytes; máximo {STAGE_MAX_BYTES}")
        if not dest_dir.is_dir():
            raise CardError("bad_destination", "El directorio de destino no existe", str(dest_dir))
        # The manifest only names the entry; the console checks here, before any
        # copy, that it is what the launcher can run: a little-endian 64-bit ELF
        # for AArch64. Anything else is reported instead of being executed.
        header = os.pread(fd, 20, 0)
        if len(header) < 20 or header[:4] != b"\x7fELF" or header[4] != 2 or header[5] != 1 \
                or int.from_bytes(header[18:20], "little") != 183:
            raise CardError("entry_not_executable", "content.entry no es un ejecutable ARM64 (ELF)")
        part = dest_dir / "game.part"
        final = dest_dir / "game"
        digest = hashlib.sha256()
        copied = 0
        out = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o500)
        try:
            while True:
                if current_generation() != generation:
                    raise CardError("card_removed", "La tarjeta se retiró durante la preparación")
                chunk = os.read(fd, 1 << 20)
                if not chunk:
                    break
                copied += len(chunk)
                if copied > STAGE_MAX_BYTES:
                    raise CardError("entry_too_large", "El ejecutable supera el tamaño permitido")
                digest.update(chunk)
                _write_all(out, chunk)
                _forget_read(fd, copied)
            os.fsync(out)
        finally:
            os.close(out)
        if current_generation() != generation:
            raise CardError("card_removed", "La tarjeta se retiró durante la preparación")
        _check_copy(part, copied, digest.hexdigest())
        os.chmod(part, 0o555)
        os.replace(part, final)   # published only now, complete and read-only
        return {"ok": True, "path": str(final), "size": copied, "sha256": digest.hexdigest()}
    except Exception:
        try:
            (dest_dir / "game.part").unlink()
        except OSError:
            pass
        raise
    finally:
        os.close(fd)


# ------------------------------------------------------------------ MUN Shape export

class _ShapeCancelled(Exception):
    """The copy was cancelled or its card changed; raised between chunks."""


def _shape_group() -> Optional[int]:
    """The shell's group, which may read exports; None where it does not exist."""
    try:
        import grp
        return grp.getgrnam(SOCKET_GROUP).gr_gid
    except (KeyError, ImportError):
        return None


def _open_package_file(mount: Path, relative: str) -> int:
    """A descriptor for a regular file of the card, reached one component at
    a time without following links and opened non-blocking, so that neither
    a link nor a FIFO left under a package name can redirect or stall the
    copy. Raises CardError."""
    parts = relative.split("/")
    fd = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in parts[:-1]:
            try:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise CardError("path_symlink", "Una ruta del paquete atraviesa un enlace o no es una carpeta", relative)
                raise
            os.close(fd)
            fd = nxt
        st = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        if not statmod.S_ISREG(st.st_mode):
            raise CardError("path_type", "Una ruta del paquete no es un archivo normal", relative)
        try:
            file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC,
                              dir_fd=fd)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENXIO):
                raise CardError("path_type", "Una ruta del paquete no es un archivo normal", relative)
            raise
        if not statmod.S_ISREG(os.fstat(file_fd).st_mode):
            os.close(file_fd)
            raise CardError("path_type", "Una ruta del paquete no es un archivo normal", relative)
        return file_fd
    finally:
        os.close(fd)


class _StagingSource:
    """The card as the Shape checker sees it, copying as it reads: every
    file the checker reads is read once from the card, in chunks, into the
    staging directory, and the checker validates exactly those bytes. Entries
    are looked at without following links (DirectorySource)."""

    def __init__(self, mount: Path, base: str, staging: Path, check: Callable[[], None]):
        self.mount, self.base, self.staging, self.check = mount, base.strip("/"), staging, check
        self.cards = DirectorySource(mount)
        self.created = False

    def stat(self, relative: str):
        self.check()
        return self.cards.stat(relative)

    def read(self, relative: str, limit: int) -> bytes:
        self.check()
        if not relative.startswith(self.base + "/"):
            raise CardError("path_unsafe", "Ruta fuera del paquete", relative)
        inner = relative[len(self.base) + 1:]     # validated by the checker's path rules
        target = self.staging / inner
        if target.is_file():
            return target.read_bytes()[:limit + 1]   # already copied: never read the card twice
        # A failure to read the card is the card's (a CardError: the block that
        # names the file is dropped); a failure to write the copy in RAM is the
        # service's and propagates, ending the export.
        try:
            source = _open_package_file(self.mount, relative)
        except OSError as exc:
            raise CardError("source_unreadable", "No se pudo leer la tarjeta", f"{inner}: {exc.strerror}")
        try:
            if not self.created:
                os.mkdir(self.staging, 0o700)
                self.created = True
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            out = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            data = bytearray()
            try:
                while len(data) <= limit:
                    self.check()
                    try:
                        chunk = os.read(source, min(SHAPE_CHUNK, limit + 1 - len(data)))
                    except OSError as exc:
                        raise CardError("source_unreadable", "No se pudo leer la tarjeta", f"{inner}: {exc.strerror}")
                    if not chunk:
                        break
                    data += chunk
                    view = memoryview(chunk)
                    while view:
                        view = view[os.write(out, view):]
            finally:
                os.close(out)
        finally:
            os.close(source)
        return bytes(data)


class ShapeExport:
    """One insertion's copy of its card's Shape package (docs/shape.md).

    A worker thread reads the package through the shared checker, bounded
    and in chunks, into `.<insertion>.<attempt>.part/` (0700) under the
    root; keeps only the files the checker accepted and adds the normalised
    `shape.json`; seals files 0440, folders 0550 and its own folder 0750
    (group: the shell's); and, as its last step, publishes
    `<insertion>.<attempt>/` with one
    rename. Anything that fails, including cancellation, ends with this
    attempt's staging copy and result deleted and nothing published.
    `finished` is set on the manager thread when it receives the outcome;
    `done` by the worker as its very last step."""

    def __init__(self, root: Path, mount: Path, content_root: str, insertion: str, version: Optional[str],
                 generation: int, current_generation: Callable[[], int], attempt: int = 1):
        self.root, self.mount, self.content_root = root, mount, content_root
        self.insertion, self.version, self.generation = insertion, version, generation
        self.current_generation = current_generation
        self.cancel = threading.Event()
        self.done = threading.Event()
        self.finished = False
        # Names of this attempt alone: a copy started again for the same
        # insertion (after a failed release) never meets the one before it,
        # nor that one's cleanup, which may still be running.
        name = f"{insertion}.{attempt}"
        self.staging = root / f".{name}.part"
        self.final = root / name
        self.published: Optional[Path] = None

    def start(self, on_done: Callable[[dict], None]) -> None:
        threading.Thread(target=self._run, args=(on_done,), name=f"shape-{self.insertion}", daemon=True).start()

    def check(self) -> None:
        if SHAPE_DELAY:
            self.cancel.wait(SHAPE_DELAY)
        if self.cancel.is_set() or self.current_generation() != self.generation:
            raise _ShapeCancelled()

    def _run(self, on_done: Callable[[dict], None]) -> None:
        started = time.monotonic()
        notes: List[dict] = []
        try:
            record, notes = self._copy()
        except _ShapeCancelled:
            record = {"state": "unused", "insertion": self.insertion, "version": self.version}
            self.cancel.set()
        except Exception as exc:  # noqa: BLE001 - any failure is a note, never a service crash
            notes = [{"code": "shape_export_failed", "level": "unused", "block": None, "where": "",
                      "detail": f"{type(exc).__name__}: {exc}"}]
            record = {"state": "unused", "insertion": self.insertion, "version": self.version, "notes": notes}
        finally:
            _remove_tree(self.staging)
        if record.get("path") is None and self.published is not None:
            # Published, then failed: remove this attempt's own result, which
            # no other attempt shares a name with.
            _remove_tree(self.published)
            self.published = None
        try:
            on_done({"record": record, "notes": notes, "seconds": time.monotonic() - started})
        finally:
            self.done.set()

    def _copy(self):
        self.check()
        self.root.mkdir(mode=0o755, parents=True, exist_ok=True)
        source = _StagingSource(self.mount, f"{self.content_root.strip('/')}/{shape.PACKAGE_DIR}", self.staging, self.check)
        # Measured with this card's version: the document written below is
        # the one the checker measured (shape.export_bytes).
        result = shape.check_card(source, self.content_root, version=self.version)
        self.check()
        notes = [{"code": n.code, "level": n.level, "block": n.block, "where": n.where, "detail": n.detail[:200]}
                 for n in result.notes]
        record: Dict[str, object] = {"state": result.state, "insertion": self.insertion, "version": self.version,
                                     "notes": notes[:SHAPE_NOTES_MAX]}
        if len(notes) > SHAPE_NOTES_MAX:
            record["notes_omitted"] = len(notes) - SHAPE_NOTES_MAX
        if result.shape is None:
            return record, notes
        # The export holds what the shell may use and nothing else: the
        # accepted files and the normalised document, bound to this insertion.
        _prune(self.staging, set(result.files))
        data = shape.export_bytes(result.shape, self.insertion, self.version)
        if len(data) > shape.EXPORT_MAX_BYTES:
            # The checker measured it with a 16-character insertion; an
            # insertion of another length could still take it over. Then
            # nothing is published: the shell would read none of it.
            notes.append({"code": "shape_export_size", "level": "unused", "block": None, "where": "",
                          "detail": f"{len(data)} bytes; el shell lee hasta {shape.EXPORT_MAX_BYTES}"})
            return {"state": "unused", "insertion": self.insertion, "version": self.version,
                    "notes": notes[:SHAPE_NOTES_MAX]}, notes
        out = os.open(self.staging / shape.MANIFEST, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                      0o600)
        with os.fdopen(out, "wb") as handle:
            handle.write(data)
        _seal(self.staging, _shape_group())
        self.check()
        # Publication is the last step: nothing that can fail comes after it.
        os.rename(self.staging, self.final)       # complete and immutable, or nothing
        self.published = self.final
        record.update(path=str(self.final), files=len(result.files),
                      bytes=sum(details["bytes"] for details in result.files.values()))
        return record, notes


class PackageShape(ShapeExport):
    """The copy of the MUN Shape of a package of the library that is no
    card: its file is mounted for the copy alone and let go. Its name is
    its own, as an insertion's is: the shell reads both alike."""

    def __init__(self, root: Path, package: "package_library.Package", scratch: Path):
        info = package.info or {}
        super().__init__(root, scratch, str(info.get("root")), secrets.token_hex(8), info.get("version"), 0, lambda: 0)
        self.package = package.path

    def _copy(self):
        self.check()
        with mounted_package(self.package, self.mount):
            return super()._copy()


def _prune(staging: Path, keep: set) -> None:
    """Delete from the staging copy every file the checker did not accept
    (a dropped block's, the card's own shape.json), then empty folders."""
    for directory, folders, files in os.walk(staging, topdown=False):
        for name in files:
            path = Path(directory) / name
            if path.relative_to(staging).as_posix() not in keep:
                path.unlink()
        for name in folders:
            try:
                (Path(directory) / name).rmdir()
            except OSError:
                pass      # not empty: it holds accepted files


def _seal(staging: Path, group: Optional[int]) -> None:
    """Files 0440 and folders 0550, group the shell's, all before the rename
    that publishes the copy. The top folder is 0750: the shell's group reads
    it as any other and never writes it, and its owner keeps the write
    permission some systems ask for to rename a folder (macOS refuses to
    rename one its owner cannot write; Linux does not ask). Its owner is
    this service, which on the console runs as root and writes it anyway."""
    for directory, folders, files in os.walk(staging, topdown=False):
        for name in files:
            path = os.path.join(directory, name)
            os.chmod(path, 0o440)
            if group is not None:
                os.chown(path, -1, group)
        os.chmod(directory, 0o750 if Path(directory) == staging else 0o550)
        if group is not None:
            os.chown(directory, -1, group)


def _remove_tree(path: Path) -> None:
    """Delete an export or a staging copy, sealed or not, never following a link."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if not statmod.S_ISDIR(info.st_mode):
        os.unlink(path)
        return
    for directory, folders, _ in os.walk(path):
        os.chmod(directory, 0o700)       # a sealed folder: this service's own, made removable
    shutil.rmtree(path, ignore_errors=False, onerror=lambda func, name, exc: log(f"could not remove {name}: {exc[1]}"))


def _remove_in_background(path: Path) -> None:
    try:
        threading.Thread(target=_remove_tree, args=(path,), name="shape-remove", daemon=True).start()
    except RuntimeError:
        # No thread to be had: the export is in RAM and is removed here. If
        # even that fails it stays until the service's next start, which
        # clears every export (clear_shape_root); the caller goes on.
        try:
            _remove_tree(path)
        except OSError as exc:
            log(f"could not remove the export {path.name} ({exc}); the service's next start clears it")


def clear_shape_root(root: Path) -> None:
    """At service start and stop: no export outlives the service that made
    it, `.part` copies included."""
    root.mkdir(mode=0o755, parents=True, exist_ok=True)
    for entry in os.listdir(root):
        _remove_tree(root / entry)


# ------------------------------------------------------------------ platform bits

# How long one mount, remount or umount may take. A healthy card answers in
# well under a second; one that stops answering leaves the command waiting in
# the kernel, where no signal reaches it. Past this bound the operation is
# reported as failed and the process is kept (Mounter.stalled, reaped from the
# loop), never abandoned; nothing more is started on that mount point until it
# has ended, and a card whose unmount has not ended is never safe to remove.
MOUNT_TIMEOUT = 10.0


class Unstarted(CardError):
    """A mount-family command that could not start: no process to be had
    (the service's task limit, memory). Nothing changed on the card, and
    the same command may succeed once processes are free again."""


class Mounter:
    """Real mounts under MOUNT_ROOT. Slot names come from the manager, never from the card."""

    def __init__(self, root: Path = MOUNT_ROOT):
        self.root = root
        # Mount point -> (what was asked: mount, remount or umount; its process).
        # Saves remount from their worker thread while the loop reaps: one lock.
        self.stalled: Dict[str, "tuple[str, subprocess.Popen]"] = {}
        self.stalled_lock = threading.Lock()

    def device_path(self, device: str) -> str:
        return f"/dev/{device}"

    @staticmethod
    def mounted(target: str) -> bool:
        """Whether `target` is a mount point in this service's namespace,
        from the kernel's table: a stat of it could wait on the card itself."""
        try:
            with open("/proc/self/mountinfo", "rb") as table:
                return any(line.split(b" ")[4].decode("unicode_escape", "replace") == target
                           for line in table if line.count(b" ") >= 5)
        except OSError:
            return True

    @staticmethod
    def read_only(target: str) -> Optional[bool]:
        """Whether the filesystem mounted at `target` is read-only: its
        superblock's options in the kernel's table (after the " - "), which
        every mount of the device shares. None when the table cannot be read
        or does not hold `target`."""
        state = None
        try:
            with open("/proc/self/mountinfo", "rb") as table:
                for line in table:
                    fields = line.rstrip(b"\n").split(b" ")
                    if len(fields) < 10 or fields[4].decode("unicode_escape", "replace") != target:
                        continue
                    try:
                        separator = fields.index(b"-", 6)
                    except ValueError:
                        continue
                    if len(fields) > separator + 3:
                        # The last line wins: a later mount on the same point covers the earlier.
                        state = fields[separator + 3].split(b",")[0] == b"ro"
        except OSError:
            return None
        return state

    def settled(self, target: str) -> bool:
        """No command started on `target` is still running."""
        self.reap()
        with self.stalled_lock:
            return target not in self.stalled

    def reap(self) -> None:
        """Forget stalled commands that have ended. A mount that succeeded
        after it was reported failed has no card using it: detached."""
        detaching = []
        with self.stalled_lock:
            ended = [(target, command, proc) for target, (command, proc) in self.stalled.items()
                     if proc.poll() is not None]
            for target, command, proc in ended:
                del self.stalled[target]
                # Only a first mount has no card behind it; a late remount or
                # umount concerns the card that is still tracked. The detach
                # starts under the lock and stays this mount point's command
                # until it ends: a card mounted here in between would be the
                # one it detaches.
                if command == "mount" and proc.returncode == 0:
                    detach = self._start_detach(target)
                    if detach is not None:
                        self.stalled[target] = ("detach", detach)
                        detaching.append((target, detach))
        for target, command, proc in ended:
            # A timed-out communicate() leaves both pipes open. The command
            # has exited, but a descendant may still hold a writer. Do not
            # wait for EOF on the card service loop.
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    pipe.close()
            log(f"{command} on {target} ended at last (exit {proc.returncode})")
        for target, detach in detaching:
            self._finish_detach(target, detach)

    @staticmethod
    def _start_detach(target: str) -> "Optional[subprocess.Popen]":
        try:
            return subprocess.Popen(["umount", "-l", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            log(f"umount -l on {target} could not start: {exc}")
            return None

    def _finish_detach(self, target: str, detach: "subprocess.Popen") -> None:
        """Wait for a lazy detach within MOUNT_TIMEOUT. It does not wait on
        the device and is expected to end at once; one that does not is
        kept as the mount point's command, like any other, and never waited
        on again from here."""
        try:
            detach.wait(timeout=MOUNT_TIMEOUT)
        except subprocess.TimeoutExpired:
            with self.stalled_lock:
                self.stalled.setdefault(target, ("detach", detach))
            log(f"umount -l on {target} still running after {MOUNT_TIMEOUT:.0f} s; kept until it ends")
            return
        with self.stalled_lock:
            if self.stalled.get(target, (None, None))[1] is detach:
                del self.stalled[target]

    def _run(self, kind: str, argv: List[str], target: str, code: str, message: str) -> "tuple[int, str]":
        """Run a mount-family command (`kind`: mount, remount or umount) on
        `target` within MOUNT_TIMEOUT."""
        self.reap()
        with self.stalled_lock:
            if target in self.stalled:
                raise CardError(code, message, f"{self.stalled[target][0]} sigue en curso en {target}")
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except OSError as exc:
            # No process to be had (the service's task limit, memory): the
            # operation fails as itself, and nothing changed on the card.
            raise Unstarted(code, message, f"{kind} no pudo empezar: {exc}") from exc
        try:
            out, err = proc.communicate(timeout=MOUNT_TIMEOUT)
        except subprocess.TimeoutExpired:
            with self.stalled_lock:
                self.stalled[target] = (kind, proc)
            log(f"{kind} on {target} still running after {MOUNT_TIMEOUT:.0f} s; kept until it ends")
            raise CardError(code, message, f"{kind} no terminó en {MOUNT_TIMEOUT:.0f} s")
        return proc.returncode, (err or out or "").strip()

    # A console with a library also reads an ordinary removable medium
    # (exFAT) as a medium of packages; set by main() with the library.
    media = False

    def mount(self, card: Card, path: str) -> str:
        found = probe_exfat(Path(path), SYS_ROOT / "class" / "block") if self.media else None
        if found is not None:
            return self._mount_exfat(card, found)
        ext4.check_mountable(Path(path))
        target = self.root / card.slot
        target.mkdir(parents=True, exist_ok=True)
        code, detail = self._run("mount", ["mount", "-t", "ext4", "-o", MOUNT_OPTIONS, path, str(target)], str(target),
                                 "mount_failed", "No se pudo montar la tarjeta en solo lectura")
        if code != 0:
            raise CardError("mount_failed", "No se pudo montar la tarjeta en solo lectura", detail)
        return str(target)

    def _mount_exfat(self, card: Card, found: "ExfatVolume") -> str:
        """An exFAT volume, read-only and for good: the console never writes
        to a medium of packages, so there is no write window and nothing to
        repair. A volume left marked as in use by whatever wrote it last is
        mounted all the same, read-only, and the journal says so; its files
        are checked one by one as any package is."""
        target = self.root / card.slot
        target.mkdir(parents=True, exist_ok=True)
        if found.dirty:
            log(f"{card.slot}: the exFAT volume on {found.node} was not closed by whatever wrote it last; "
                "it is read as it is, read-only")
        code, detail = self._run("mount", ["mount", "-t", "exfat", "-o", EXFAT_OPTIONS, found.node, str(target)],
                                 str(target), "mount_failed", "No se pudo montar el medio en solo lectura")
        if code != 0:
            raise CardError("mount_failed", "No se pudo montar el medio en solo lectura", detail)
        card.filesystem = "exfat"
        return str(target)

    def remount(self, card: Card, rw: bool) -> None:
        # Called from a save's thread; the manager's clears the mount when
        # the card is pulled. Read once, so the command never names nothing.
        target = card.mount
        if not target:
            raise CardError("card_removed", "La tarjeta ya no está montada")
        code, detail = self._run("remount", ["mount", "-o", f"remount,{'rw' if rw else 'ro'},{MOUNT_FLAGS}", target],
                                 target, "sync_failed" if not rw else "write_failed",
                                 "No se pudo cambiar el modo de la tarjeta")
        if code != 0:
            raise CardError("sync_failed" if not rw else "write_failed",
                            "No se pudo cambiar el modo de la tarjeta", detail)

    def unmount(self, card: Card, strict: bool = False) -> bool:
        """Unmount the card.

        `strict` is the safe-removal path: a plain umount must succeed, or a
        CardError("unmount_failed") is raised and the mount stays tracked so the
        caller can report and retry. Without `strict` (a card refused, or
        already gone) a failed umount falls back to a lazy detach, and the
        mount is forgotten once one of them ran. True then. False when
        neither could even start (no process to be had): the mount is still
        there, card.mount still names it, and the caller tries again later.
        """
        if not card.mount:
            return True
        target = card.mount
        self.reap()
        # An earlier umount that ran past its bound may have finished since.
        with self.stalled_lock:
            pending = target in self.stalled
        if not pending and not self.mounted(target):
            card.mount = None
            return True
        try:
            code, detail = self._run("umount", ["umount", target], target, "unmount_failed",
                                     "No se pudo desmontar la tarjeta de forma segura")
        except CardError as exc:
            if strict:
                raise
            code, detail = 1, exc.detail
        if code != 0:
            if strict:
                raise CardError("unmount_failed", "No se pudo desmontar la tarjeta de forma segura",
                                detail or f"umount exit {code}")
            # A lazy detach does not wait on the device.
            detach = self._start_detach(target)
            if detach is None:
                log(f"{target} stays mounted: neither umount nor a lazy detach could start ({detail})")
                return False
            self._finish_detach(target, detach)
        card.mount = None
        try:
            Path(target).rmdir()
        except OSError:
            pass
        return True


# An exFAT medium of packages: read-only, nothing on it runs or is a device,
# every file root's and not executable, whatever the medium says.
EXFAT_OPTIONS = "ro,nosuid,nodev,noexec,uid=0,gid=0,fmask=0133,dmask=0022,errors=remount-ro"


def manifest_name(mount: Path) -> str:
    """The manifest a mounted card carries, of either naming generation."""
    for name in ("mun.toml", "neptune.toml"):
        try:
            if statmod.S_ISREG(os.lstat(mount / name).st_mode):
                return name
        except OSError:
            pass
    return "mun.toml"


def is_package_medium(mount: Path) -> bool:
    """A medium of package files (docs/library.md): no manifest of its own,
    and a real directory named MUN. A card with a manifest is a game, whatever
    else it holds."""
    try:
        for name in ("mun.toml", "neptune.toml"):
            try:
                os.lstat(mount / name)
                return False
            except FileNotFoundError:
                pass
        return statmod.S_ISDIR(os.lstat(mount / package_library.MEDIUM_DIRECTORY).st_mode)
    except OSError:
        return False


def _command(argv: List[str], code: str, message: str, timeout: float = 15.0) -> str:
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)  # nosec B603
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CardError(code, message, str(exc))
    if result.returncode != 0:
        raise CardError(code, message, result.stderr.strip()[:200])
    return result.stdout.strip()


def loop_attach(path: Path) -> str:
    """A read-only loop device over a package file; its node's path."""
    node = _command(["losetup", "--find", "--show", "--read-only", str(path)],
                    "package_unreadable", "No se pudo abrir el paquete")
    if not re.fullmatch(r"/dev/loop\d+", node):
        raise CardError("package_unreadable", "No se pudo abrir el paquete", node[:80])
    return node


def loop_detach(node: str) -> None:
    try:
        _command(["losetup", "--detach", node], "package_unreadable", "No se pudo cerrar el paquete")
    except CardError as exc:
        log(f"{node} could not be detached: {exc.detail or exc.message}")


@contextmanager
def mounted_package(path: Path, scratch: Path) -> Iterator[None]:
    """A package file mounted read-only on `scratch`, in this service's
    namespace, while the block runs, and let go."""
    node = loop_attach(path)
    try:
        ext4.check_mountable(Path(node))
        scratch.mkdir(parents=True, exist_ok=True)
        _command(["mount", "-t", "ext4", "-o", MOUNT_OPTIONS, node, str(scratch)],
                 "mount_failed", "No se pudo montar el paquete en solo lectura")
        try:
            yield
        finally:
            try:
                _command(["umount", str(scratch)], "unmount_failed", "No se pudo desmontar el paquete")
            except CardError:
                subprocess.run(["umount", "-l", str(scratch)], capture_output=True, check=False)  # nosec B603 B607
    finally:
        loop_detach(node)


def read_package(path: Path, scratch: Path) -> dict:
    """What a package file holds, read as a card is: validated, and its
    edition taken. `shape`: whether it has a MUN Shape, not whether that is
    any good, which its copy finds out (PackageShape)."""
    with mounted_package(path, scratch):
        info = validate_mount(scratch)
        value = card_edition.of_mount(scratch, manifest_name(scratch), info["root"], info.get("entry"), info.get("cover"))
        return {"info": info, "edition": value,
                "shape": (scratch / info["root"].strip("/") / shape.PACKAGE_DIR / shape.MANIFEST).is_file()}


def validate_mount(mount: Path) -> dict:
    """Validate a mounted card, hold its content to the bounds every edition is read within, and attach the cover
    bytes (already size-checked). A whole medium plays before its edition is read (_start_edition): content the
    console would never name an edition of (edition_too_large) is refused here, before it can be chosen, as a
    package of the library is when its edition is read."""
    source = DirectorySource(mount)
    info = validate_card(source).to_dict()
    card_edition.check_tree(mount, info["root"])
    if info.get("cover"):
        data = source.read(info["cover"], COVER_MAX_BYTES)
        info["cover_data"] = base64.b64encode(data[:COVER_MAX_BYTES]).decode("ascii")
    return info


def block_serial(device: str) -> str:
    try:
        return (SYS_ROOT / "block" / device / "serial").read_text().strip()
    except OSError:
        return ""


def slot_serial(device: str) -> str:
    """The identity of the card a board's reader holds as `device`: `NPT-sd-`
    and the card's CID (32 hex digits, the card's own, as a virtio card's
    serial is), or "" for any disk not in one of SLOTS or without a CID."""
    if not SLOTS:
        return ""
    try:
        where = (SYS_ROOT / "block" / device).resolve().relative_to(SYS_ROOT.resolve()).parts
        cid = (SYS_ROOT / "block" / device / "device" / "cid").read_text().strip().lower()
    except (OSError, ValueError):
        return ""
    if not any(where[:len(slot.split("/"))] == tuple(slot.split("/")) for slot in SLOTS):
        return ""
    return f"{SERIAL_PREFIX}sd-{cid}" if re.fullmatch(r"[0-9a-f]{32}", cid) else ""


def card_serial(device: str) -> str:
    """A block device's card identity: a virtio disk's serial, or a board's
    reader's card (slot_serial); device_added admits only what begins with
    SERIAL_PREFIX."""
    return block_serial(device) if device.startswith("vd") else slot_serial(device)


def enumerate_devices() -> List[tuple]:
    found = []
    for entry in sorted((SYS_ROOT / "block").iterdir()):
        name = entry.name
        if not name.startswith("vd") and not SLOTS:
            continue
        serial = card_serial(name)
        if serial.startswith(SERIAL_PREFIX):
            found.append((name, serial, f"/dev/{name}"))
    return found


# ------------------------------------------------------------------ udev monitor

def start_udev_monitor(callback: Callable[[str, str, str, str], None]) -> Optional[threading.Thread]:
    """Feed add/remove block events to `callback(action, device, serial, path)`.

    The monitor listens before this returns. A netlink monitor receives no
    event before it is started, and poll() would start it only once the
    thread first runs: an insertion or removal in between, after the first
    scan, would wait for the next rescan. Started here, before the first
    scan, every later event is queued for the thread."""
    try:
        import pyudev
    except ImportError:
        log("pyudev not available; relying on periodic rescans only")
        return None
    try:
        context = pyudev.Context()
        monitor = pyudev.Monitor.from_netlink(context)
        monitor.filter_by("block", "disk")
        monitor.start()
    except OSError as exc:
        # The first scan must still run, as it does on a system without pyudev.
        log(f"udev monitor unavailable ({exc}); relying on device scans")
        return None

    def loop() -> None:
        for device in iter(monitor.poll, None):
            name = device.sys_name
            if device.action == "add":
                callback("add", name, card_serial(name), device.device_node or f"/dev/{name}")
            elif device.action == "remove":
                callback("remove", name, "", "")
    thread = threading.Thread(target=loop, name="udev", daemon=True)
    thread.start()
    return thread


# ------------------------------------------------------------------ main loop

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--socket", default=str(SOCKET_PATH))
    parser.add_argument("--mount-root", default=str(MOUNT_ROOT))
    parser.add_argument("--rescan", type=float, default=5.0, help="seconds between sysfs rescans (safety net)")
    args = parser.parse_args(argv)

    queue: List[Callable[[], None]] = []
    queue_lock = threading.Lock()
    wake_r, wake_w = socket.socketpair()

    def schedule(fn: Callable[[], None]) -> None:
        with queue_lock:
            queue.append(fn)
        try:
            wake_w.send(b"x")
        except OSError:
            pass

    server = Server(Path(args.socket), SOCKET_GROUP, log=log)
    clear_shape_root(SHAPE_ROOT)
    manager = CardManager(Mounter(Path(args.mount_root)), validate_mount, server.broadcast, schedule,
                          shape_root=SHAPE_ROOT)
    server.manager = manager
    locations = package_library.parse_locations(LIBRARY)
    if locations:
        clear_shape_root(LIBRARY_EXPORT)
        scratch = Path(args.mount_root) / "package"
        manager.save_store = SAVE_STORE
        manager.mounter.media = True
        manager.library = package_library.Library(
            locations, package_library.load_catalogue(CATALOGUE), LIBRARY_EXPORT,
            lambda path: read_package(path, scratch), schedule, manager.publish_library, log, _shape_group(),
            world=lambda package: PackageShape(SHAPE_ROOT, package, scratch), remove=_remove_in_background)
        manager.library.closed = manager.world_closed
    listener = server.start()
    control = ControlServer(CONTROL_SOCKET_PATH, manager, log=log)
    control_listener = control.start()
    log(f"mun-cardd ready: socket {args.socket}, mounts under {args.mount_root}, "
        f"serial prefix {SERIAL_PREFIX}, validation delay {VALIDATION_DELAY}s, "
        f"readers: {', '.join('/' + slot for slot in SLOTS) or 'none (virtio cards only)'}; "
        f"library: {', '.join(f'{name}={path}' for name, path in locations.items()) or 'off'}")

    def on_udev(action: str, device: str, serial: str, path: str) -> None:
        if action == "add":
            schedule(lambda: manager.device_added(device, serial, path))
        else:
            schedule(lambda: manager.device_removed(device))
    start_udev_monitor(on_udev)

    def rescan() -> None:
        present = {name: (serial, path) for name, serial, path in enumerate_devices()}
        for name, (serial, path) in present.items():
            manager.device_added(name, serial, path)
        for name in list(manager.cards):
            # A selected package is a card with no device of its own to find.
            if name not in present and manager.cards[name].package is None:
                manager.device_removed(name)
        manager.library_scan()
        manager.retry_refused()
    guarded("the first device scan", rescan)  # cards already inserted when the service starts

    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__("flag", True))
    signal.signal(signal.SIGINT, lambda *_: stop.__setitem__("flag", True))

    selector = selectors.DefaultSelector()
    server.selector = selector
    control.selector = selector
    selector.register(listener, selectors.EVENT_READ, "accept")
    selector.register(control_listener, selectors.EVENT_READ, "control-accept")
    selector.register(wake_r, selectors.EVENT_READ, "wake")
    last_rescan = time.monotonic()
    while not stop["flag"]:
        for key, mask in selector.select(timeout=0.5):
            # The selector also takes bare descriptors; everything registered
            # here is a socket, the wake-up pair included. Anything else is
            # taken out rather than handed back at every turn; this loop
            # does not end on a fault.
            if not isinstance(key.fileobj, socket.socket):
                log(f"an event for something that is not a socket ({key.data}); no longer watched")
                selector.unregister(key.fileobj)
                continue
            if key.data == "accept":
                conn = server.accept()
                if conn is not None:
                    selector.register(conn, server.interest(conn), "client")
            elif key.data == "control-accept":
                selector.register(control.accept(), selectors.EVENT_READ, "control")
            elif key.data == "control":
                # drop() unregisters on close. A connection whose event could
                # not be handled is closed: left registered, the selector
                # would hand the same event back at once, without end.
                if not guarded("a control connection", partial(control.on_event, key.fileobj, mask)):
                    control.drop(key.fileobj)
            elif key.data == "wake":
                wake_r.recv(4096)
                with queue_lock:
                    pending, queue[:] = queue[:], []
                for fn in pending:
                    # Results of worker threads, timers and device events:
                    # one that raises does not take the others with it.
                    guarded("a scheduled callback", fn)
            elif not guarded("a client connection", partial(server.on_event, key.fileobj, mask)):
                server.drop(key.fileobj)
        if args.rescan and time.monotonic() - last_rescan >= args.rescan:
            guarded("a device rescan", rescan)
            last_rescan = time.monotonic()
        if manager.mounter.__dict__.get("stalled"):
            guarded("ending stalled mount commands", manager.mounter.reap)
        if manager._due:
            guarded("timers due", manager.run_due)
        if manager.unmounts_owed:
            guarded("owed unmounts", manager.retry_unmounts)

    manager.stop_shape()
    for card in [*manager.cards.values(), *manager.unmounts_owed.values()]:
        manager.mounter.unmount(card)
        if card.loop:
            loop_detach(card.loop)
    clear_shape_root(SHAPE_ROOT)
    if manager.library is not None:
        clear_shape_root(LIBRARY_EXPORT)
    selector.close()
    for sock in (listener, control_listener, wake_r, wake_w, *server.clients, *control.buffers):
        sock.close()
    for path in (Path(args.socket), CONTROL_SOCKET_PATH):
        try:
            path.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
