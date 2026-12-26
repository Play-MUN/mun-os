#!/usr/bin/env python3
"""mun-launchd: start the selected game and return control to the shell.

Contract (docs/runtime.md): the shell asks; this service checks the card with
mun-cardd at that moment, has cardd stage a bounded copy of the entry
into a launcher-owned directory on an exec-capable tmpfs, stops the shell,
runs the copy as the unprivileged `mun-game` user in a transient systemd
unit (own cgroup, device allow-list, no network), and when the unit ends for
any reason it removes the copy and starts the shell again with a result the
shell shows. Removing the active medium ends the session. After a reader disconnect,
the same insertion must return within the grace period.

`SessionManager` holds the state machine with injected platform pieces so
host tests can drive it; `serve()` wires systemd, sockets and files.
"""

import argparse
import json
import os
import re
import selectors
import shutil
import signal
import socket
import subprocess
import threading
import time
import traceback
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from launch_frames import (JSON_MAX_DEPTH as JSON_MAX_DEPTH, MAX_FRAME_BYTES as MAX_FRAME_BYTES,
                           FrameTooLarge, LineReader, encode_line)
from card_link import (CARDD_SOCKET, PREPARE_TIMEOUT, SAVE_TIMEOUT, card_records, release_card, release_for,
                       stage_via_cardd)
from directory_saves import CARD_NOT_HELD, DIRECTORY_SAVE_SCHEMA, DirectorySync, SaveDirectory
from display_hold import DisplayHold
from first_image import FirstImage
from launch_record import LaunchRecord
from play_time import PlayTime
from lost_games import STOP_RETRY, LostGames
import game_cache
import game_end
import preflight
import runtime_profiles
from front_display import FrontDisplay
from gpu_fault import GpuFaults
from runtime_profiles import CLEANUP_UNIT, CONTENT_MOUNT, FRAMEBUFFER_PROFILE, GAME_LANGUAGES, STOP_TIMEOUT
from session_compositor import QUERY_TIMEOUT, CompositorUnit, DisplayLost, Leftovers
from session_display import SessionDisplay
from shell_control import ShellControl, ShellReturn
from system_button import SystemButton
from save_gate import SaveGate, SAVE_CLIENTS_MAX as SAVE_CLIENTS_MAX
from save_units import directory_saves_spec, launch_naming

PROTOCOL = 1
SOCKET_PATH = Path(os.environ.get("MUN_LAUNCHD_SOCKET", "/run/mun/launchd.sock"))
SOCKET_GROUP = "mun-shell"
LAUNCH_ROOT = Path(os.environ.get("MUN_LAUNCH_ROOT", "/run/mun/launch"))
RESULT_FILE = LAUNCH_ROOT / "last-result.json"
# The stages of every launch, on permanent storage (launch_record.py): what
# is under LAUNCH_ROOT does not survive a loss of power.
RECORD_FILE = Path(os.environ.get("MUN_LAUNCH_RECORD", "/var/lib/mun/launchd/launches.jsonl"))
# How long each game has been played (play_time.py).
PLAY_TIME_FILE = Path(os.environ.get("MUN_PLAY_TIME", "/var/lib/mun/launchd/play-time.json"))
GAME_USER = "mun-game"
FRONT_DISPLAY_API = "mun-display/1"
PERFORMANCE_UNIT = "mun-performance.service"
# Of the sessions' units alone: a launcher that starts ends what is left of
# them, and the cleanup gives the shell back once none is there. No unit of
# the image has a name like this.
UNIT_PREFIX = "mun-game-"
# How long the launcher keeps watching a session's cleanup after the session
# ended. The unit bounds its own run (TimeoutStartSec=10s, then it fails);
# this is the backstop for a cleanup that never started or never ends.
CLEANUP_TIMEOUT = 15.0
# A game's cache between its sessions (game_cache.py, docs/runtime.md: Cache), and
# the image's identity, whose OS build tells a cache made under another one.
GAME_CACHE_ROOT = Path(os.environ.get("MUN_GAME_CACHE", "/var/lib/mun/cache"))
RELEASE_FILE = Path(os.environ.get("MUN_RELEASE_FILE", "/usr/lib/mun/release"))
# How long a launch waits for its game's cache, with the dashboard still on
# screen, before it goes on without one. A choice: emptying the largest cache
# a game may leave (game_cache.PER_GAME) is what takes longest.
CACHE_TIMEOUT = 5.0
# What the kernel said of the GPU when it failed under a game (gpu_fault.py).
GPU_FAULTS_DIR = Path(os.environ.get("MUN_GPU_FAULTS", "/var/lib/mun/launchd/gpu-faults"))
# The same place under its name from before the MUN naming (docs/game-cards.md): a
# symbolic link to CONTENT_MOUNT that deploy/tmpfiles.conf creates, for games
# with /run/neptune/card compiled in. Resolved inside the game's namespace,
# where CONTENT_MOUNT is the mounted card.
LEGACY_CONTENT_MOUNT = Path("/run/neptune/card")
_DEVICE_NODE = re.compile(r"^/dev/[a-z][a-z0-9]*$")
_CONTENT_ROOT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$")


def content_grant(content) -> Optional[dict]:
    """Check a staging reply's content description: {"device": "/dev/vdX",
    "root": "content"}; returns it, or None when it is not acceptable."""
    if not isinstance(content, dict):
        return None
    device, root = content.get("device"), content.get("root")
    if not isinstance(device, str) or not _DEVICE_NODE.match(device):
        return None
    if not isinstance(root, str) or not _CONTENT_ROOT.match(root) or ".." in root.split("/"):
        return None
    return {"device": device, "root": root}

START_TIMEOUT = 10.0       # unit must become active within this
# cardd unreachable (or unable to confirm the session's card) for longer than
# this ends the session. The environment variable is a lab hook for timing
# experiments that would otherwise be decided by the clock instead of by the
# identity check; unset it is the 5 s policy.
READER_GRACE = float(os.environ.get("MUN_LAUNCHD_READER_GRACE", "5.0"))
POLL_INTERVAL = 0.5
# The same while the player looks at a screen that waits for the launcher: the
# compositor opening or closing, the dashboard on its way back.
HURRY_INTERVAL = 0.1
# At most this often, the player's presses during a game reach the front
# display as activity (front_display.py): well inside its idle clock's first
# step (dim_after, 30 s), and a line a few seconds whatever the player does.
ACTIVITY_EVERY = 5.0
# Largest line accepted from a client of the launcher's own socket (the shell):
# its requests are a few short fields.
CLIENT_LINE_MAX = 64 * 1024
# A game's save payload (docs/saves.md), measured as compact UTF-8. The request
# line may spell it less compactly: a character escaped as \uXXXX takes up to
# six times its bytes, so the line's limit leaves room for that and a little
# framing, and the payload's own size is what a save is refused for.
SAVE_MAX_BYTES = 64 * 1024
SAVE_LINE_MAX = 6 * SAVE_MAX_BYTES + 4096
# A game has this many seconds to send its first request line. Once it
# has, SAVE_TIMEOUT bounds the wait for the card service instead.
SAVE_REQUEST_TIMEOUT = 10.0
# Clients of the launcher's own socket held at once: the shell and, for a
# moment, the safe-removal command.
CLIENTS_MAX = 16


def log(message: str) -> None:
    print(message, flush=True)


def run_step(seen: set, what: str, step: Callable, *args) -> bool:
    """Run one step of the launcher's work (a request, a callback, a tick) so
    that an exception nobody expected stays that step's failure: False is
    returned and the traceback is written to the journal, once for each place
    it comes from, since a tick may fail the same way twice a second. The
    launcher supervises a running game and holds the way back to the shell;
    nothing that reaches one step may end it."""
    try:
        step(*args)
        return True
    except Exception as exc:  # noqa: BLE001 - the purpose is to outlive what was not foreseen
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        fault = (what, type(exc).__name__, frame.filename, frame.lineno)
        if fault not in seen:
            seen.add(fault)
            log(f"{what} failed, the launcher goes on; reported once:\n{traceback.format_exc().rstrip()}")
        return False


# ---------------------------------------------------------------- state machine

CardRequest = Callable[[dict, Callable[[dict], None]], None]


@dataclass(frozen=True)
class CardAccess:
    """A live view of insertions and the requests tied to them.

    Production uses the same card service socket for staging and saving.
    A separate save handler can model a delayed reply during removal.
    """
    view: "CardView"
    stage: CardRequest
    save: Optional[CardRequest] = None


@dataclass(frozen=True)
class SessionEvents:
    """Worker replies must return to the event loop before changing session state."""
    publish: Callable[[dict], None]
    schedule: Callable[[Callable[[], None]], None]
    clock: Callable[[], float] = time.monotonic


class SessionManager:
    """States: idle → preparing → starting → running → stopping → idle."""

    def __init__(self, cards: CardAccess, runner: "Runner", shell: "ShellControl",
                 events: SessionEvents, *, results: Optional["ResultStore"] = None,
                 record: Optional[LaunchRecord] = None):
        self.cards = cards.view
        self.stager = cards.stage
        self.saver = cards.save if cards.save is not None else cards.stage
        # Set by serve(): open/close the per-session save socket in the event loop.
        self.gate_open: Optional[Callable[[str], None]] = None
        self.gate_close: Optional[Callable[[], None]] = None
        self.runner = runner
        self.shell = shell
        # Set by serve(): keeps the console's display mode for a GL game.
        self.display: Optional["DisplayHold"] = None
        # Set by serve(): the console at its fastest while a game runs.
        self.performance: Optional["PerformanceHold"] = None
        # Set by serve(): the system button, read from Play until the
        # dashboard is back (system_button.py).
        self.button: Optional[SystemButton] = None
        # Set by serve(): what refuses a launch while the dashboard is still
        # on screen: what this console lacks for a profile
        # (runtime_profiles.missing()), and the error to answer with for
        # what it lacks now (preflight.py).
        self.unavailable: Optional[Callable[[Optional[str]], Optional[str]]] = None
        self.preflight: Optional[Callable[[], Optional[dict]]] = None
        # Set by serve(): the compositors of the sessions that have one, those
        # an earlier launcher left and that have not ended yet, the caches of
        # the games that keep one, and the GPU's faults.
        self.compositor: Optional[CompositorUnit] = None
        self.leftovers: Optional[Leftovers] = None
        # Set by reconcile_sessions(): the games an earlier launcher left that
        # could not be taken up, until systemd says that they are over.
        self.lost: Optional[LostGames] = None
        self.caches: Optional[game_cache.Preparer] = None
        self.gpu_faults: Optional[GpuFaults] = None
        # What needs no answer and may take a second is done beside the loop.
        self.aside: Callable[[Callable[[], object]], None] = lambda work: threading.Thread(target=work, daemon=True).start()
        # The session's display (session_display.py) from the shell's stop
        # until it is free again, and the wait for the game's first picture.
        self.screen: Optional[SessionDisplay] = None
        self.image: Optional[FirstImage] = None
        # When the player held the system button, while what it did, cancel
        # the launch or close the game, is still to be told (_stopped).
        self.pressed_at: Optional[float] = None
        # The session is over and its display is not free yet (_free_display).
        self.closing = False
        # The launch waits for its game's cache (_ask_cache).
        self.cache_awaited = False
        # The dashboard on its way back after a session.
        self.returning: Optional[ShellReturn] = None
        # Set by serve(): the loading scene on the front display, best effort
        # and never waited for (front_display.py).
        self.front: Optional[FrontDisplay] = None
        # The press last passed to the front display as activity, and when.
        self.activity_press: Optional[float] = None
        self.activity_sent = float("-inf")
        self.publish = events.publish
        self.schedule = events.schedule
        self.clock = events.clock
        self.results = results or ResultStore(None)
        # Each stage a launch reaches, kept where a loss of power leaves it.
        self.record = record or LaunchRecord(None)
        self.play_time = PlayTime(None)      # set by serve()
        self.state = "idle"
        self.session: Optional[dict] = None
        self.reader_lost_at: Optional[float] = None
        # The session's record could not be written with the identity it
        # holds now (_keep_identity): tried again at every tick.
        self.identity_unkept = False
        # The session was adopted from a record of this launcher's format
        # that holds no edition (adopt()): the edition may have been learned
        # and the record not written, so nothing shows that a card on
        # another insertion is its edition (_continuity).
        self.edition_unproven = False
        self.deadline: Optional[float] = None
        # While the game is being stopped: when to ask for its end again
        # (_tick_stopping). Set with each request.
        self.stop_again_at = float("inf")
        # Directory saves (docs/saves.md): the session's save directory, and the
        # result held back until its last capture has been answered.
        self.sync: Optional[DirectorySync] = None
        self.pending_result: Optional[dict] = None
        self.saves_failure: Optional[dict] = None
        # What became of the saves the running game asked for over its
        # socket; None for a game whose saves the console copies (`sync`),
        # and until a game runs.
        self.asked: Optional[SocketSaves] = None
        # The same, for the last session that ended with a save unanswered.
        self.unsettled: Dict[str, SocketSaves] = {}
        self.sync_factory: Callable[..., DirectorySync] = DirectorySync
        # Cleanup units whose outcome is not known yet, by session id, with the
        # time after which the launcher stops waiting (docs/runtime.md). A
        # session may be over before its cleanup is; the id keeps any later
        # warning with that session's result.
        self.cleanups: Dict[str, float] = {}
        # Only completed sessions. A restart reconstructs this set from disk.
        self.pending_dirs: set[str] = set()

    # --- saves (docs/saves.md) --------------------------------------------------------
    def save_request(self, sid: str, request: dict, reply: Callable[[dict], None]) -> None:
        """A save asked by the game of session `sid` over its own socket.

        Accepted only while that session is running; forwarded to the card
        service bound to the session's insertion, so a card that replaced the
        original cannot receive it. One save at a time per session. The reply
        is delivered only if the session still exists when it comes back.
        """
        def fail(code: str, message: str) -> None:
            if self.asked is not None and self.session and self.session["id"] == sid and code != "save_busy":
                self.asked.refused(code)     # asked for and not written: part of the session's result
            reply({"type": "saved", "ok": False, "error": {"code": code, "message": message}})
        if not self.session or self.session["id"] != sid or self.state != "running":
            return reply({"type": "saved", "ok": False,
                          "error": {"code": "no_session", "message": "No hay una sesión de juego en curso"}})
        if self.session.get("saves"):
            return fail("save_invalid", "Las partidas de este juego las guarda la consola")
        if not self.cards.connected:
            return fail("reader_unavailable", "El lector de tarjetas no está disponible")
        if request.get("type") != "save" or not isinstance(request.get("data"), dict):
            return fail("save_invalid", "La petición de guardado no es válida")
        schema = request.get("schema")
        if not isinstance(schema, int) or isinstance(schema, bool) or schema < 1:
            return fail("save_invalid", "La versión del esquema de guardado no es válida")
        # Measured as the card service stores it (docs/saves.md): compact, in
        # UTF-8. Escaped, every character outside ASCII would count double
        # or more and a save well inside the bound be refused. Text that
        # UTF-8 cannot carry (half of a surrogate pair, which JSON can
        # spell) is no save the card could hold.
        try:
            size = len(json.dumps(request["data"], separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        except UnicodeEncodeError:
            return fail("save_invalid", "La partida contiene texto que no se puede guardar")
        if size > SAVE_MAX_BYTES:
            return fail("save_too_large", "La partida supera el tamaño permitido")
        if self.session.get("saving"):
            return fail("save_busy", "Ya hay un guardado en curso")
        self.session["saving"] = True
        number = self.asked.sent() if self.asked is not None else 0
        forwarded = dict(self._directory_save_names(self.session), type="save", schema=schema, payload=request["data"])
        log(f"session {sid}: save requested ({size} bytes, schema {schema})")
        try:
            self.saver(forwarded, lambda outcome: self.schedule(lambda: self._save_done(sid, number, outcome, reply)))
        except Exception as exc:
            # Nothing was forwarded and no answer will come back: the save is
            # over, so the session must not stay "saving" and refuse every
            # later save as busy, nor wait at its end for an answer. It was
            # counted when it was sent on: it is settled, not counted again.
            self.session["saving"] = False
            if self.asked is not None:
                self.asked.unsent(number, "save_failed")
            log(f"session {sid}: save could not be forwarded: {exc}")
            return reply({"type": "saved", "ok": False, "error": {
                "code": "save_failed", "message": "No se pudo enviar el guardado al lector de tarjetas"}})

    def _save_done(self, sid: str, number: int, outcome: dict, reply: Callable[[dict], None]) -> None:
        """The card service's answer to save `number` of session `sid`. The game
        hears it only while it is there to hear; the session's result says
        what the answer was whenever it comes: while the game runs, after
        it ended with the save still out (the session waits for it, state
        "saving"), or after the wait was given up (`unsettled`)."""
        if self.session and self.session["id"] == sid:
            self.session["saving"] = False
        if outcome.get("ok"):
            log(f"session {sid}: save completed ({outcome.get('bytes')} bytes)")
        else:
            log(f"session {sid}: save failed: {(outcome.get('error') or {}).get('code')}")
        asked = self.asked if self.session and self.session["id"] == sid else self.unsettled.get(sid)
        if asked is not None:
            asked.answered(number, outcome)
        if self.session and self.session["id"] == sid and self.state in ("running", "stopping"):
            reply({"type": "saved", "ok": bool(outcome.get("ok")), **({"bytes": outcome.get("bytes")} if outcome.get("ok") else {"error": outcome.get("error")})})
            return
        log(f"session {sid}: save reply after the game ended; not delivered to it")
        current = self.results.current()
        if asked is not None and current and current.get("session") == sid:
            self.results.store(dict(current, saves=asked.summary()))
            log(f"session {sid}: result now says the save " + {"saved": "was written", "failed": "was not written"}.get(asked.latest, "is unconfirmed"))
        self.unsettled.pop(sid, None)
        if self.session and self.session["id"] == sid and self.state == "saving":
            self._cleanup()

    def release_request(self, serial: str) -> Optional[dict]:
        """Safe removal asks the launcher first: a card with a live session
        stays, and so does the medium that holds the package of the game being
        played. Of a game that could not be taken up it is not known which card
        is its own: until it is over, none goes."""
        live = self.session and self.state in ("preparing", "starting", "running", "stopping", "saving") \
            and serial in (self.session.get("serial"), _medium_of(self.cards.active()))
        if live or self.lost is not None:
            return {"ok": False, "error": {"code": "in_use", "message": "La tarjeta tiene una sesión de juego en curso"}}
        return None

    # --- requests -------------------------------------------------------------
    def _requested_card(self, request: dict) -> Tuple[Optional[dict], dict]:
        """The active card a launch request may start, and {}; or None and why
        the request cannot be taken now, before anything is prepared. The card
        is read once: the one checked here is the one launch() stages."""
        if self.state != "idle":
            return None, {"code": "busy", "message": "Ya hay una sesión de juego en curso"}
        if self.leftovers is not None:
            return None, {"code": "busy", "message": "La pantalla del juego anterior todavía se está cerrando"}
        if not self.cards.connected:
            return None, {"code": "reader_unavailable", "message": "El lector de tarjetas no está disponible"}
        card = self.cards.active()
        if card is None or card.get("slot") != request.get("slot") or card.get("serial") != request.get("serial"):
            return None, {"code": "card_mismatch", "message": "La tarjeta solicitada ya no es la tarjeta activa"}
        info = card.get("info") or {}
        if card.get("state") != "valid" or info.get("kind") != "game" or not info.get("entry"):
            return None, {"code": "not_runnable", "message": "La tarjeta no contiene un juego ejecutable"}
        if info.get("version") != request.get("version"):
            return None, {"code": "card_mismatch", "message": "La versión del contenido cambió"}
        # An option of the game's menu (docs/game-cards.md#the-games-menu), or
        # Play: only what the card itself declares reaches the game.
        entry = request.get("entry") or ""
        if not isinstance(entry, str) or (entry and entry not in menu_ids(info)):
            return None, {"code": "entry_unknown", "message": "La opción elegida no está en el menú del juego"}
        return card, {}

    def _refusal(self, profile: Optional[str]) -> Optional[dict]:
        """Why this console cannot start a game of `profile` now, or None."""
        lacking = self.unavailable(profile) if self.unavailable is not None else None
        if lacking is not None:
            return {"code": "profile_unavailable", "message": "Esta consola todavía no puede arrancar este juego",
                    "detail": lacking}
        return self.preflight() if self.preflight is not None else None

    def launch(self, request: dict) -> dict:
        card, refusal = self._requested_card(request)
        if card is None:
            return {"accepted": False, "error": refusal}
        info = card.get("info") or {}
        entry = request.get("entry") or ""
        try:
            naming = launch_naming(info)
        except ValueError as exc:
            return {"accepted": False, "error": {"code": "not_runnable", "message": "La tarjeta no dice en qué formato guarda sus partidas", "detail": str(exc)}}
        try:
            saves = directory_saves_spec(info)
        except ValueError as exc:
            return {"accepted": False, "error": {"code": "not_runnable", "message": "La declaración de partidas de la tarjeta no es válida", "detail": str(exc)}}
        # Where this game's saves are kept (docs/library.md): on the console
        # for a game of the library, on its card otherwise. What the player
        # is told names that place.
        where = "console" if card.get("library") else "card"
        storage = _storage_of(card)
        refused = self._refusal(info.get("profile"))
        if refused is not None:
            # Nothing was prepared and the shell was never stopped.
            log(f"launch of {info.get('id')} refused: {refused['code']}" + (f" ({refused['detail']})" if refused.get("detail") else ""))
            # Kept as an attempt, never as a session: the next launcher would
            # close a session that has no last stage as one cut short, and
            # tell the player a game was interrupted that never started.
            self.record.refused({"card_id": info.get("id"), "title": info.get("title"), "version": info.get("version"),
                                 "profile": info.get("profile"), "where": where, "edition": _edition_of(card)},
                                refused["code"], refused.get("detail"))
            return {"accepted": False, "error": refused}
        # Retry only completed sessions, once per new launch request. Never
        # stage more data on a mount we could not reclaim.
        for old in sorted(self.pending_dirs):
            if not self.remove_ended(old, self.runner.remove_dir):
                return {"accepted": False, "error": {
                    "code": "cleanup_pending", "message": "No se pudo liberar el espacio temporal de la sesión anterior"}}
        self._shell_is_back()            # the one asking: only the dashboard launches games
        sid = "s" + uuid.uuid4().hex[:10]
        self.session = {"id": sid, "slot": card["slot"], "insertion": card.get("insertion"), "serial": card["serial"],
                        "card_id": info.get("id"), "title": info.get("title"), "version": info.get("version"),
                        # The edition of what is played, when the card service has
                        # read it (_learn_edition: it may come after the launch).
                        "edition": _edition_of(card),
                        "profile": info.get("profile"), "started_at": self.clock(), "saves": saves,
                        "naming": naming, "where": where, "storage": storage, "entry": entry, "language": requested_language(request),
                        "front_display": info.get("front_display")}
        try:
            dest = self.runner.prepare_dir(sid)
        except OSError as exc:
            self.session = None
            return {"accepted": False, "error": {"code": "prepare_failed", "message": "No se pudo preparar la sesión", "detail": str(exc)}}
        self.session["dest"] = str(dest)
        # The copy is authorised against this one insertion and nothing may move
        # it while the copy is in flight; _staged() refuses a reply otherwise.
        self.session["stage_insertion"] = card.get("insertion")
        self.record.stage(sid, "accepted", card_id=info.get("id"), title=info.get("title"),
                          version=info.get("version"), profile=info.get("profile"), where=self.session["where"],
                          storage=storage, edition=self.session["edition"])
        self._set_state("preparing")
        self.deadline = self.clock() + PREPARE_TIMEOUT
        if self.button is not None:
            self.button.watch()
        if self.front is not None:
            # Played from now until the session's end, whatever the game may draw: panel care waits meanwhile.
            self.front.game(sid, active=True)
            self.front.loading(sid, until_picture=runtime_profiles.sees_first_image(self.session.get("profile")))
        log(f"session {sid}: launch accepted for {info.get('id')} {info.get('version')} on {card['slot']} ({card['serial']})"
            + (f", menu option {entry}" if entry else "") + "; staging")
        self.stager({"type": "stage", "slot": card["slot"], "insertion": card.get("insertion"), "serial": card["serial"],
                     "version": info["version"], "session": sid, "dest": str(dest)},
                    lambda reply: self.schedule(lambda: self._staged(sid, reply)))
        return {"accepted": True, "session": sid}

    def acknowledge(self) -> None:
        self.results.acknowledge()
        self._emit()

    def snapshot(self) -> dict:
        return {"type": "snapshot", "protocol": PROTOCOL, "state": self.state,
                "session": self._public_session(), "last_result": self.results.current(), "played": self.play_time.told()}

    # --- card service events --------------------------------------------------
    def card_removed(self, slot: str, insertion: Optional[str] = None) -> None:
        if not self.session or self.state not in ("preparing", "starting", "running"):
            return
        same = (insertion == self.session.get("insertion")) if insertion and self.session.get("insertion") else (slot == self.session["slot"])
        if same:
            self._end("card_removed", "Se retiró la tarjeta durante la sesión")

    def reader_disconnected(self) -> None:
        if self.state in ("preparing", "starting", "running") and self.reader_lost_at is None:
            self.reader_lost_at = self.clock()

    def reader_reconnected(self) -> None:
        if not self.session or self.state not in ("preparing", "starting", "running"):
            self.reader_lost_at = None
            return
        # A snapshot can name the edition of the very insertion the session
        # runs from: learned before anything is decided of it.
        self._learn_edition()
        if self.reader_lost_at is None:
            self.reader_lost_at = self.clock()   # bound the verification even if the loss went unnoticed
        self._verify_card()

    def card_changed(self) -> None:
        """A card event arrived: the session learns its card's edition, and one
        that waits for its card to be verified is verified again."""
        self._learn_edition()
        if self.session and self.reader_lost_at is not None and self.cards.connected:
            self._verify_card()

    def _learn_edition(self) -> None:
        """The edition of the card the session runs from, once the card service
        has read it of that insertion: a card's edition may be published
        after the card, and after the launch. Never of another insertion."""
        if not self.session or self.session.get("edition"):
            return
        card = self.cards.active()
        if card is not None and card.get("insertion") == self.session.get("insertion") and _edition_of(card):
            self.session["edition"] = _edition_of(card)
            log(f"session {self.session['id']}: the card's edition is {self.session['edition'][:16]}")
            self._keep_identity()

    def _keep_identity(self) -> None:
        """Write the session's record anew (Runner.keep_session) with the
        identity it holds now: the insertion it runs from and its edition.
        It is what a launcher that adopts the session after a restart goes
        by, so it holds no less than this one knows.

        A record that cannot be written is removed instead: a launcher
        that comes after finds no record, and ends the game as interrupted
        (reconcile_sessions) rather than take it up under an identity it no
        longer holds. This launcher goes on with the session, and writes
        the record again at every tick until it can (tick()). Before the
        unit has started there is nothing to write over: its start writes
        the record with the session as it is then."""
        if not self.session or not self.session.get("unit_started"):
            return
        sid = self.session["id"]
        try:
            self.runner.keep_session(sid, self.session)
        except OSError as exc:
            if not self.identity_unkept:
                log(f"session {sid}: its record could not be written with the card's identity ({exc}); removed until it can be")
            self.identity_unkept = True
            try:
                self.runner.drop_session(sid)
            except OSError as gone:
                log(f"session {sid}: nor could its earlier record be removed ({gone})")
            return
        if self.identity_unkept:
            log(f"session {sid}: its record holds the card's identity again")
        self.identity_unkept = False

    def _verify_card(self) -> None:
        """Decide continuity once the reader speaks again; wait while it is still reading.

        A restarted reader announces a rescanned card as `reading` first, so an
        immediate verdict would end every session across a reader restart. The
        wait is bounded by the same READER_GRACE deadline (tick()). A session
        still `preparing` is cancelled instead of re-verified: see below.
        """
        if self.session is None:
            return
        card = self.cards.active()
        verdict = self._continuity(card)
        if verdict == "same":
            self.reader_lost_at = None
            return
        if self.state == "preparing":
            # A copy is in flight, authorised against one insertion. Re-verifying
            # by serial/id/version is right for a game already on screen, but here
            # it would let a late success start a copy the present card never
            # produced. Cancel instead: with no session, a reply finds nothing to
            # start. The shell was never stopped while preparing.
            log(f"session {self.session['id']}: card identity changed while preparing "
                f"(copy authorised against {self.session.get('stage_insertion')}, "
                f"now {card.get('insertion') if card else 'no card'}); cancelling")
            self._end("prepare_failed", "La tarjeta dejó de ser la misma mientras se preparaba el juego")
            return
        if verdict == "reverified" and card is not None:
            # The reader restarted and re-registered the card under a new
            # insertion; serial, card id and content version all match, and
            # the edition too when both are known.
            log(f"session {self.session['id']}: reader restarted; same card re-verified by serial/id/version"
                + (" and edition" if self.session.get("edition") else "")
                + f" (slot {card.get('slot')}, insertion {card.get('insertion')})")
            self.session["slot"], self.session["insertion"] = card.get("slot"), card.get("insertion")
            self.session["edition"] = self.session.get("edition") or _edition_of(card)
            self.reader_lost_at = None
            self._keep_identity()
            return
        if verdict == "unconfirmed":
            return   # its edition is still to be read: keep waiting, deadline stays armed (card_changed)
        if card is not None and card.get("state") == "reading" and card.get("serial") == self.session.get("serial"):
            return   # same serial still being validated: keep waiting, deadline stays armed
        if card is not None and card.get("state") == "valid" and self.edition_unproven and not self.session.get("edition"):
            log(f"session {self.session['id']}: adopted from a record with no edition; the card on insertion "
                f"{card.get('insertion')} cannot be shown to be its edition, and is not taken up")
            self._end("edition_unverified", "No se pudo comprobar que la tarjeta fuera la misma edición de la sesión")
            return
        self._end("card_removed", "La tarjeta de la sesión ya no estaba presente al reconectar con el lector")

    def _continuity(self, card: Optional[dict]) -> str:
        """Is `card` the card this session was started from?

        "same": the insertion token matches (issued by the card service for that
        one insertion). "reverified": a different insertion, as after a card
        service restart, but the same serial, card id and content version, and
        the same edition where the session knows its own: two editions of one
        version are not the same game, and a game of the library keeps its
        saves by edition. "unconfirmed": all that, but the new insertion's
        edition is still to be read, while the session knows its own; it is
        waited for. "other": anything else, including no valid active card.
        Neither a slot (restarts at c1) nor a serial alone (the card's own
        claim) is enough. A session that never learned its edition (a card
        service that reads none, or a card lost before it was read) is
        re-verified as before, by serial, card id and version; but not one
        adopted from a record of this format that holds no edition: the
        launcher before may have learned it and been unable to write it, so
        a new insertion cannot be shown to be its edition, and only its own
        insertion, or an edition learned of it, carries it on. A record an
        earlier launcher wrote, with no edition field, as before.
        """
        if not self.session or card is None or card.get("state") != "valid":
            return "other"
        if self.session.get("insertion") and card.get("insertion") == self.session.get("insertion"):
            return "same"
        info = card.get("info") or {}
        if (card.get("serial") == self.session.get("serial") and info.get("id") == self.session.get("card_id")
                and info.get("version") == self.session.get("version")):
            known, found = self.session.get("edition"), _edition_of(card)
            if known and found and found != known:
                return "other"
            if not known and self.edition_unproven:
                return "other"
            return "unconfirmed" if known and not found else "reverified"
        return "other"

    # --- periodic ---------------------------------------------------------------
    def _pass_activity(self, now: float) -> None:
        """The player's presses while a game has the console, to the front display: the dashboard, which tells
        it otherwise, is stopped, and a panel the game draws on would go dark under a player at play."""
        press = getattr(self.button, "last_press", None)
        if press is None or self.front is None or press == self.activity_press or now - self.activity_sent < ACTIVITY_EVERY:
            return
        self.front.activity()
        self.activity_press, self.activity_sent = press, now

    @property
    def hurried(self) -> bool:
        """Whether the player looks at a screen that waits for the next tick."""
        opening = self.state == "starting" and self.session is not None and not self.session.get("unit_started")
        return opening or self.closing or self.returning is not None or self.leftovers is not None

    def clear_display(self) -> None:
        """From a launcher's start: the games it could not take up are ended,
        then the compositors an earlier one left, and the dashboard, when no
        session was taken up, is asked for after them. In this order, for a
        game may still draw, on its compositor or on the display itself."""
        if self.lost is not None:
            if not self.lost.gone():
                return
            self.lost = None
            close_lost_launches(self.record, self)
            if self.session is None:
                if self.performance is not None:
                    self.performance.release()
                self._set_state("idle")
        if self.leftovers is not None and self.leftovers.gone():
            self.leftovers = None
            if self.session is None:
                self.shell.start()

    def tick(self) -> None:
        now = self.clock()
        self._watch_cleanups(now)
        self.clear_display()
        if self.returning is not None and self.returning.arrived():
            self._shell_is_back()
        self.play_time.follow(self.session if self.state == "running" else None, now)
        if self.session is None:
            return
        if self.closing:
            self._cleanup()              # over but for its display
            return
        if self.identity_unkept:
            self._keep_identity()
        if self.button is not None and self.state in ("preparing", "starting", "running"):
            held = self.button.held()
            if held is not None:
                self.system_button(held)
                return
        self._pass_activity(now)
        if self.reader_lost_at is not None and now - self.reader_lost_at > READER_GRACE and self.state in ("preparing", "starting", "running"):
            if self.cards.connected:
                self._end("card_removed", "No se pudo confirmar la tarjeta de la sesión tras reconectar con el lector")
            else:
                self._end("reader_lost", "Se perdió la comunicación con el lector de tarjetas")
            return
        step = {"preparing": self._tick_preparing, "starting": self._tick_starting, "running": self._tick_running,
                "stopping": self._tick_stopping, "saving": self._tick_saving}.get(self.state)
        if step is not None:
            step(self.session["id"], now)

    def _tick_preparing(self, sid: str, now: float) -> None:
        if not self.deadline or now <= self.deadline:
            return
        if self.cache_awaited:
            log(f"session {sid}: its cache was not ready in {CACHE_TIMEOUT:.0f} s; it starts without one")
            self._cached(sid, None)
        else:
            self._end("prepare_failed", "La preparación del juego tardó demasiado")

    def _tick_starting(self, sid: str, now: float) -> None:
        if self.session is None:
            return
        if not self.session.get("unit_started"):
            self._start_when_ready(sid)      # its display is still opening
            return
        status = self.runner.unit_status(sid)
        if status["active"]:
            self.record.stage(sid, "running", seconds=round(now - self.session.get("started_at", now), 3))
            self._set_state("running")
        elif status["finished"]:
            self._finished(status)
        elif self.deadline and now > self.deadline:
            self._end("start_failed", "El juego no llegó a arrancar")

    def _tick_running(self, sid: str, now: float) -> None:
        if self.sync is not None:
            self.sync.poll()
        # Asked before the game: one that ended by itself in between is not
        # taken for a game that runs on without its display.
        lost = self.screen is not None and self.screen.lost()
        status = self.runner.unit_status(sid)
        if self.image is not None and status.get("started_at"):
            self.image.since = status["started_at"] / 1e6      # systemd's own word for it
        if status["finished"] or not status["active"]:
            self._finished(status)
        elif lost:
            self._end("display_lost", "Se perdió la pantalla del juego", "compositor: ended while the game was running")
        elif self._look_for_image(now) == "absent":
            late = self.image.at if self.image is not None else None
            self._end("no_image", "El juego no mostró ninguna imagen",
                      f"first picture {late - self.image.since:.3f} s after its start" if late is not None and self.image else "")

    def _tick_stopping(self, sid: str, now: float) -> None:
        """Until systemd says that the game is over its session keeps all it has,
        however long that takes. The request to stop it may have been refused,
        or lost: it is made again while the game is there and nothing is under
        way for it."""
        status = self.runner.unit_status(sid)
        if status["over"]:
            self._stopped(status)
            self._after_stop()
        elif not status["changing"] and now >= self.stop_again_at:
            self._request_stop(sid)

    def _tick_saving(self, sid: str, now: float) -> None:
        if not self.deadline or now <= self.deadline:
            return
        log(f"session {sid}: the last save was not answered in time")
        if self.sync is not None:
            self.sync.abandon()
        self._cleanup()

    def _look_for_image(self, now: float) -> Optional[str]:
        """What is known of the running game's first picture (FirstImage), or
        None once that is settled. Settling it is noted once, here."""
        if self.session is None or self.image is None or not self.image.waiting:
            return None
        sid, image = self.session["id"], self.image
        state = image.check(now)
        if state == "untold":
            # Not a reason to end a game: what cannot be told is not bounded.
            log(f"session {sid}: the display does not say what it shows; the first picture is not waited for")
        elif state == "shown":
            facts = self._image_times(image)
            log(f"session {sid}: first picture"
                + (f" {facts['seconds']:.2f}s after the launch was accepted" if "seconds" in facts else ", at a time the compositor cannot tell"))
            self.record.stage(sid, "first_image", **facts)
        if state in ("untold", "shown"):
            if self.front is not None:
                self.front.done(sid)
            if image.reported:
                # For a launcher that adopts the session: it is not waited for again.
                self.session["first_image"] = state
                self._keep_identity()
        return state

    def _image_times(self, image: FirstImage) -> dict:
        """When the first picture was: seconds since the launch was accepted
        (`seconds`) and since the game's unit started (`game_seconds`), and,
        when the compositor reports it, the instants themselves on the
        console's monotonic clock: presented (within `error`), its report
        begun (`published`) and read here."""
        facts = {}
        if image.at is not None and self.session is not None:
            facts = {"seconds": round(image.at - self.session.get("started_at", image.at), 3),
                     "game_seconds": round(image.at - image.since, 3)}
        if image.told is not None:
            facts.update({"presented": image.told.at, "error": image.told.error,
                          "published": image.told.published, "read": image.told.read})
        return facts

    def system_button(self, instant: Optional[float] = None) -> None:
        """The player held the system button until `instant`: back to the
        dashboard. While the game is still being prepared or started, or its
        first picture is still waited for, this cancels the launch: the
        player has seen the loading and no game. After that it closes the
        game. Either way a unit that runs is stopped as at any other end
        (SIGTERM first) and its saves are taken as after an exit.

        With a compositor the picture has a time of its own, and one that was
        on the display at `instant` may be told a moment later: the game is
        stopped at once, and which of the two it was is said when it is gone
        (_stopped)."""
        if self.session is None or self.state not in ("preparing", "starting", "running"):
            return
        image, instant = self.image, self.clock() if instant is None else instant
        if image is not None and image.reported:
            if image.waiting:
                self.pressed_at = instant
                self._stop_game()
            else:
                self._end(*self._pressed(image.shown_by(instant)))
            return
        self._end(*self._pressed(self.state == "running" and (image is None or not image.waiting)))

    @staticmethod
    def _pressed(shown: bool) -> Tuple[str, str]:
        """The reason and the sentence of a session the player ended, by whether the game was on the display."""
        return ("closed_by_player", "El jugador cerró el juego con el botón de sistema") if shown \
            else ("cancelled", "El jugador canceló el arranque con el botón de sistema")

    # --- reconciliation after a restart -------------------------------------------
    def adopt(self, sid: str, session: dict) -> None:
        """Continue supervising a game unit that outlived a launcher restart.

        The card service is not connected yet at this point (or may be down for
        good), so the reader grace starts now: an adopted game never outlives an
        absent reader by more than READER_GRACE, exactly like a supervised one.
        reader_reconnected() clears the deadline once the card is verified.
        """
        self.session = dict(session, id=sid)
        self.record.stage(sid, "adopted")
        if self.front is not None:
            # Said again: a display service that missed the first word (it was down as the launch was accepted)
            # learns it here. If the adoption fails, reconcile_sessions says the game is over.
            self.front.game(sid, active=True)
        self.session["saving"] = False
        self.session["unit_started"] = True
        kind = runtime_profiles.display_of(self.session.get("profile"))
        if kind == "compositor":
            # Its compositor outlived the launcher too, and still tells when the first picture was.
            self.screen = SessionDisplay(kind, sid, self.display, self.compositor, self.clock)
            self.screen.resume()
            self.image = None if self.session.get("first_image") else self.screen.first_image(self.clock())
        # A record of this format always names an edition, known or not
        # (`None`); one an earlier launcher wrote has no such field and is
        # taken up as it always was.
        self.edition_unproven = "edition" in session and not _edition_of(session)
        if not self.session.get("saves"):
            # What the game asked before the restart, and whether it was
            # written, went with the launcher that was asked.
            self.asked = SocketSaves(where=self.session.get("where"), unknown=True)
        if self.session.get("saves"):
            # A capture may have been cut short between freeze and thaw.
            self.runner.thaw(sid)
            try:
                self.sync = self._new_sync(sid, self.session["saves"])
                self.sync.resume()
            except OSError as exc:
                log(f"session {sid}: the save directory could not be watched again: {exc}")
                if self.sync is not None:
                    self.sync.close()
                self.sync = None
                self.saves_failure = {"ok": False, "message": "La partida de esta sesión no se pudo guardar: el lanzador se reinició y no pudo volver a vigilarla",
                                      "notes": [{"code": "not_watched"}],
                                      "error": {"code": "save_failed", "detail": str(exc)}}
        if self.button is not None:
            self.button.watch()
        self._set_state("running")
        if self.gate_open:
            self.gate_open(sid)              # the previous launcher's socket died with it
        if not self.cards.connected:
            self.reader_lost_at = self.clock()
        log(f"adopted running session {sid}" + ("" if self.cards.connected else "; waiting for the card reader"))

    # --- internals -------------------------------------------------------------
    def _staged(self, sid: str, reply: dict) -> None:
        if not self.session or self.session["id"] != sid or self.state != "preparing":
            return  # stale: the session ended meanwhile
        if not reply.get("ok"):
            error = reply.get("error") or {"code": "prepare_failed", "message": "No se pudo preparar el juego"}
            self._end(error.get("code", "prepare_failed"), error.get("message", ""), error.get("detail", ""))
            return
        if self.session.get("insertion") != self.session.get("stage_insertion"):
            # Backstop: no path may move a preparing session onto another
            # insertion, so a reply for the old one cannot be accepted here.
            self._end("prepare_failed", "La tarjeta dejó de ser la misma mientras se preparaba el juego")
            return
        if not self.cards.connected or self._continuity(self.cards.active()) != "same":
            # Only the very insertion that was staged may start: a reader restart
            # or a replaced card between copy and start is not proven continuity.
            self._end("card_removed", "La tarjeta desapareció antes de arrancar")
            return
        self.session["binary_sha256"] = reply.get("sha256")
        self.session["binary_size"] = reply.get("size")
        content = reply.get("content")
        if content is not None:
            content = content_grant(content)
            if content is None:
                self._end("prepare_failed", "El acceso al contenido de la tarjeta no es válido", str(reply.get("content")))
                return
        self.session["content"] = content
        staged_save = reply.get("save") or {}
        if not self.session.get("saves") and (staged_save.get("error") or {}).get("code") == "save_other_generation":
            # The card service kept it from the game (docs/saves.md); say so with the result.
            detail = staged_save["error"].get("detail") or ""
            log(f"session {sid}: the card's save was not used: {detail}")
            self.saves_failure = {"ok": False, "message": "La partida de la tarjeta no se usó: no corresponde a este "
                                  "juego; se conserva en ella", "detail": detail,
                                  "notes": [{"code": "save_other_generation"}]}
        if self.session.get("saves"):
            try:
                self.sync = self._new_sync(sid, self.session["saves"])
                self.sync.prepare(Path(self.session["dest"]) / "work" / "save.json", reply.get("save"))
            except OSError as exc:
                log(f"session {sid}: save directory preparation failed: {exc}")
                self._end("prepare_failed", "No se pudo preparar la carpeta de partidas", str(exc))
                return
        log(f"session {sid}: staged {reply.get('size')} bytes in {self.clock() - self.session['started_at']:.2f}s")
        self.record.stage(sid, "staged", bytes=reply.get("size"),
                          seconds=round(self.clock() - self.session["started_at"], 3))
        self._ask_cache(sid)

    def _ask_cache(self, sid: str) -> None:
        """Have the game's cache made ready (game_cache.py), the dashboard
        still on screen, and start the game with it, or without one: a cache
        never stops a game. The files are looked at on a thread of their
        own; meanwhile the player can cancel and the card can leave."""
        if self.session is None:
            return
        key = game_cache.cache_key(self.session.get("card_id"), self.session.get("edition")) \
            if self.caches is not None and runtime_profiles.keeps_cache(self.session.get("profile")) else None
        if key is None or self.caches is None:
            self._start(sid)
            return
        self.cache_awaited = True
        self.deadline = self.clock() + CACHE_TIMEOUT
        self.caches.ask(key, lambda found: self.schedule(lambda: self._cached(sid, found)))

    def _cached(self, sid: str, found: Optional[Path]) -> None:
        """The cache's directory, or None for a session without one. Late, or for a session that ended, it is not used."""
        if not self.cache_awaited or not self.session or self.session["id"] != sid or self.state != "preparing":
            return
        self.cache_awaited = False
        self.session["cache"] = str(found) if found is not None else None
        self.record.stage(sid, "cache", kept=found is not None)
        if not self.cards.connected or self._continuity(self.cards.active()) != "same":
            self._end("card_removed", "La tarjeta desapareció antes de arrancar")     # as in _staged()
            return
        self._start(sid)

    def _start(self, sid: str) -> None:
        """From the dashboard to the session's display; the game follows as
        soon as that is ready, in this same step unless it is a compositor's."""
        if self.session is None:
            return
        log(f"session {sid}: stopping shell, starting the session")
        self._set_state("starting")
        self.deadline = self.clock() + START_TIMEOUT
        try:
            if self.gate_open:
                self.gate_open(sid)          # before the game exists: it may save at any time
            self.screen = SessionDisplay(runtime_profiles.display_of(self.session.get("profile")), sid,
                                         self.display, self.compositor, self.clock)
            self.screen.read()
            self.shell.stop()
            self.record.stage(sid, "shell_stopped")
            self.screen.take()
            if self.screen.composed:
                self.record.stage(sid, "compositor_started")
        except Exception as exc:  # noqa: BLE001 - must become a visible result
            self._not_started(sid, exc)
            return
        self._start_when_ready(sid)

    def _start_when_ready(self, sid: str) -> None:
        """Start the game's unit if its display is ready for it."""
        if self.session is None or self.screen is None:
            return
        try:
            if not self.screen.ready():
                return
            if self.screen.composed:
                self.record.stage(sid, "compositor_ready", seconds=round(self.clock() - self.session["started_at"], 3))
                self.deadline = self.clock() + START_TIMEOUT      # the game's own, from here
            if self.screen.mode:
                self.session["display"] = self.screen.mode
            if not self.session.get("saves"):
                self.asked = SocketSaves(where=self.session.get("where"), before=self.saves_failure)
            if self.performance is not None:
                self.performance.hold()
            if self.session.get("front_display") == FRONT_DISPLAY_API and self.front is not None:
                self.session["display_asked"] = True
                self.session["display_socket"] = self.front.open_session(sid, self.runner.uid)
            self.screen.check()
            self.runner.start_unit(sid, self.session)
            self.session["unit_started"] = True    # a cleanup unit will follow its end
            self.record.stage(sid, "unit_started")
            self.image = self.screen.first_image(self.clock())
            if self.image is None and self.front is not None \
                    and runtime_profiles.sees_first_image(self.session.get("profile")):
                # The loading scene was asked to wait for a picture no one
                # will see: nothing else would end it before the session.
                self.front.done(sid)
        except Exception as exc:  # noqa: BLE001 - must become a visible result
            self._not_started(sid, exc)

    def _not_started(self, sid: str, exc: Exception) -> None:
        """Nothing is running: no unit to stop, go straight to cleanup."""
        log(f"session {sid}: start failed: {exc}")
        if isinstance(exc, DisplayLost):
            self._record("display_lost", "No se pudo abrir la pantalla del juego", detail=str(exc))
        else:
            self._record("start_failed", "No se pudo arrancar el juego", detail=str(exc))
        self._cleanup()

    def _finished(self, status: dict) -> None:
        """The game ended by itself: say how (game_end.py)."""
        if self.session is None:
            return
        sid = self.session["id"]
        if self.image is not None and self.image.reported:
            self._look_for_image(self.clock())       # a picture shown just before the end was shown
        end = game_end.ending(status, self.screen.status() if self.screen is not None else None)
        look = self._gpu_look(status)
        if look is not None and end.reason == "exited":
            self.aside(look)                 # kept, if there was one; the game ended well and nobody waits for it
        elif look is not None:
            end = game_end.with_fault(end, look())
        if end.platform is not None:
            log(f"session {sid}: game exited 0 but the unit ended with result {end.platform['code']}")
            self.session["platform"] = end.platform
        self._record(end.reason, end.message, code=end.code, signal=end.signal, detail=end.detail)
        self._after_stop()

    def _gpu_look(self, status: dict) -> Optional[Callable[[], Optional[dict]]]:
        """The look for a fault of the GPU under this session's game, which
        also keeps it; None for a game that does not have one to itself."""
        if self.gpu_faults is None or self.session is None or self.screen is None or not self.screen.composed:
            return None
        faults, sid, since = self.gpu_faults, self.session["id"], (status.get("started_at") or 0) / 1e6
        program = Path(self.session["dest"]) / "game"
        facts = {"card_id": self.session.get("card_id"), "version": self.session.get("version"),
                 "code": status.get("exit_code"), "signal": status.get("signal")}
        return lambda: faults.under(sid, program, since, facts)

    def _stopped(self, status: dict) -> None:
        """How a game the launcher had to stop went down, for the journal and
        the launch record only: the session's result says why it ended, and a
        player who closed a game that hung closed it all the same. `forced`
        is systemd's `timeout`: the game was still there STOP_TIMEOUT after
        SIGTERM and was killed. A signal other than SIGTERM, or an exit code,
        is the game's own fault as it was closing."""
        if self.session is None:
            return
        sid = self.session["id"]
        code, signal, unit = status.get("exit_code"), status.get("signal"), status.get("result")
        forced = unit == "timeout"
        log(f"session {sid}: stopped (code={code}, signal={signal}, unit={unit})"
            + (f": it did not answer within {STOP_TIMEOUT:.0f}s and was killed" if forced else ""))
        self.record.stage(sid, "stopped", code=code, signal=signal, unit=unit, forced=forced)
        look = self._gpu_look(status)
        if look is not None:
            self.aside(look)                 # a game that hung on the GPU is ended by the player or by its time
        if self.pressed_at is not None and self.image is not None:
            # The game is gone, and with it any picture still to be told (system_button).
            self._look_for_image(self.clock())
            self._record(*self._pressed(self.image.shown_by(self.pressed_at)))

    def _after_stop(self) -> None:
        """The unit is gone. A directory-save session captures once more
        (docs/saves.md) and cleans up once the card has answered. A game
        that ended with a save of its own still out is waited for as long:
        its result says the save is unconfirmed until the answer comes."""
        if self.session is not None and self.sync is None and self.asked is not None and self.asked.pending \
                and self.state != "saving":
            log(f"session {self.session['id']}: the game ended with a save still out; waiting for its answer")
            self._set_state("saving")
            self.deadline = self.clock() + SAVE_TIMEOUT + 5
            return
        if self.sync is None or self.session is None or self.state == "saving":
            self._cleanup()
            return
        reason = (self.pending_result or {}).get("reason")
        sid = self.session["id"]
        self._set_state("saving")
        self.deadline = self.clock() + SAVE_TIMEOUT + 5
        self.sync.final(lambda: self.schedule(lambda: self._saves_done(sid)),
                        write=reason not in CARD_NOT_HELD)

    def _saves_done(self, sid: str) -> None:
        if self.session and self.session["id"] == sid and self.state == "saving":
            self._cleanup()

    def _new_sync(self, sid: str, spec: dict) -> "DirectorySync":
        directory = SaveDirectory(sid=sid, dest=self.runner.root / sid, uid=self.runner.uid, gid=self.runner.gid)
        return self.sync_factory(directory, spec, self.runner,
                                 lambda path, size, digest, base, done:
                                     self._send_directory_save(sid, path, size, digest, base, done),
                                 asker=lambda done: self._ask_directory_save(sid, done), log=log)

    def _send_directory_save(self, sid: str, path: Path, size: int, digest: str, base: Dict[str, str],
                             done: Callable[[dict], None]) -> None:
        session = self.session
        if not session or session["id"] != sid:
            done({"ok": False, "error": {"code": "no_session", "message": "La sesión ya terminó"}})
            return
        forwarded = dict(self._directory_save_names(session), type="save", schema=DIRECTORY_SAVE_SCHEMA,
                         payload_kind="files", payload_file=str(path), payload_size=size, payload_sha256=digest, base=base)
        self.saver(forwarded, lambda outcome: self.schedule(lambda: done(outcome)))

    def _ask_directory_save(self, sid: str, done: Callable[[dict], None]) -> None:
        """Ask the card service what the card holds of this session's save
        (docs/saves.md, `save_state`), on the same socket as its saves."""
        session = self.session
        if not session or session["id"] != sid:
            done({"ok": False, "error": {"code": "no_session", "message": "La sesión ya terminó"}})
            return
        forwarded = dict(self._directory_save_names(session), type="save_state")
        self.saver(forwarded, lambda outcome: self.schedule(lambda: done(outcome)))

    @staticmethod
    def _directory_save_names(session: dict) -> dict:
        """What names a session's save to the card service: its slot, the
        insertion it runs from, the card's serial, content version and game,
        and the edition when the session knows it."""
        names = {"slot": session["slot"], "insertion": session.get("insertion"), "serial": session["serial"],
                 "version": session.get("version"), "game": session.get("card_id"), "session": session["id"]}
        if session.get("edition"):
            names["edition"] = session["edition"]
        return names

    def _end(self, reason: str, message: str, detail: str = "") -> None:
        """Terminate whatever is running and finish with the given reason."""
        self._record(reason, message, detail=detail)
        if self.state in ("starting", "running") and self.session and self.session.get("unit_started"):
            self._stop_game()
            return
        self._cleanup()

    def _stop_game(self) -> None:
        """Ask the game's unit to stop; tick() completes the session once it is gone."""
        if self.session is not None:
            self._set_state("stopping")
            self._request_stop(self.session["id"])

    def _request_stop(self, sid: str) -> None:
        self.runner.stop_unit(sid)
        self.stop_again_at = self.clock() + STOP_RETRY

    def _record(self, reason: str, message: str, code: Optional[int] = None, signal: Optional[int] = None, detail: str = "") -> None:
        if self.session is None:
            return
        elapsed = self.clock() - self.session.get("started_at", self.clock())
        self.session["ended_as"] = reason   # the front display's farewell (_cleanup)
        log(f"session {self.session['id']}: result {reason} (code={code}, signal={signal}) after {elapsed:.2f}s"
            + (f": {detail}" if detail else ""))
        self.record.stage(self.session["id"], "result", reason=reason, code=code, signal=signal,
                          detail=detail or None, seconds=round(elapsed, 3))
        result = {"session": self.session["id"], "reason": reason, "message": message, "code": code,
                  "signal": signal, "detail": detail, "card_id": self.session.get("card_id"),
                  "title": self.session.get("title"), "version": self.session.get("version"),
                  "ended_at": self.clock(), "acknowledged": False, **_played(self.session), **self.play_time.of(self.session)}
        if self.asked is not None:
            result["saves"] = self.asked.summary()
        elif self.saves_failure is not None:
            result["saves"] = saves_place(self.saves_failure, self.session.get("where"))
        if self.session.get("platform"):
            result["platform"] = self.session["platform"]
        if self.sync is not None:
            # Stored by _cleanup() with the outcome of the last capture.
            self.pending_result = self.pending_result or result
            return
        self.results.store(result)

    def _free_display(self) -> bool:
        """After the game, its compositor: True once the display is free. The
        dashboard is never started over one that is still there, nor over
        one whose end systemd has not confirmed; tick() asks again, and the
        session keeps its identity meanwhile. Nor over one that an earlier
        launcher left (clear_display)."""
        if self.session is None:
            return True
        sid = self.session["id"]
        if (self.screen is None or self.screen.close()) and self.leftovers is None:
            if self.screen is not None and self.screen.composed:
                self.record.stage(sid, "compositor_closed")
            return True
        if not self.closing:
            self.closing = True
            self._set_state("stopping")
        if self.screen is not None and self.screen.stuck and not self.session.get("display_stuck"):
            self.session["display_stuck"] = True
            log(f"session {sid}: its compositor does not end; the shell waits for the display")
            self.record.stage(sid, "display_stuck")
            notice = {"ok": False, "code": "display_stuck", "message": "La pantalla del juego tardó demasiado en cerrarse"}
            current = self.results.current()
            if self.pending_result is not None:
                self.pending_result.setdefault("platform", notice)
            elif current and current.get("session") == sid and not current.get("platform"):
                self.results.store(dict(current, platform=notice))
        return False

    def _shell_is_back(self) -> None:
        """The dashboard is on its way no more: the last session owes nothing."""
        if self.returning is not None:
            self.record.stage(self.returning.sid, "shell_restored")
            self.returning = None

    def _cleanup(self) -> None:
        if self.gate_close and not self.closing:
            self.gate_close()
        if not self._free_display():
            return
        # Given back below whenever one was asked for: a reply too late for
        # the launcher left no path here, but the service made the endpoint
        # all the same, and a session it does not hold is closed as nothing.
        endpoint = bool(self.session and self.session.get("display_asked"))
        failed_cleanup = self._check_cleanup(self.session["id"], bool(self.session.get("unit_started"))) \
            if self.session else None
        if self.sync is not None:
            if self.pending_result is not None:
                saves = saves_place(self.sync.summary(self.pending_result["reason"]),
                                    (self.session or {}).get("where"))
                log(f"session {self.session['id'] if self.session else '?'}: saves "
                    + ("ok" if saves["ok"] else "NOT ok") + (": " + saves["message"].replace("\n", " / ") if saves["message"] else ""))
                result = dict(self.pending_result, saves=saves)
                if failed_cleanup and not result.get("platform"):
                    result["platform"] = failed_cleanup
                self.results.store(result)
            self.sync.close()
            self.sync = None
        elif failed_cleanup:
            current = self.results.current()
            if current and self.session and current.get("session") == self.session["id"] and not current.get("platform"):
                self.results.store(dict(current, platform=failed_cleanup))
        self.pending_result = None
        self.saves_failure = None
        if self.asked is not None and self.asked.pending and self.session:
            # Given up waiting: the result says unconfirmed, and an answer
            # that still comes is written into it (_save_done). One session
            # is kept: a later one's result replaces this one's.
            self.unsettled = {self.session["id"]: self.asked}
        self.asked = None
        ended = self.session["id"] if self.session else None
        ended_as = self.session.get("ended_as") if self.session else None
        if self.session:
            if self.remove_ended(self.session["id"], self.runner.remove_dir):
                log(f"session {self.session['id']}: cleaned up, restoring shell")
            self.runner.forget_unit(self.session["id"])
        self.session = None
        self.deadline = None
        self.reader_lost_at = None
        self.identity_unkept = self.edition_unproven = self.closing = self.cache_awaited = False
        self.screen = self.image = self.pressed_at = None
        if self.display:
            self.display.release()
        if self.performance is not None:
            self.performance.release()
        if self.button is not None:
            self.button.unwatch()
        if ended:
            self._leave_front(ended, ended_as, endpoint)
        self._set_state("idle")
        if ended:
            self.returning = ShellReturn(self.shell, ended, self.clock, log)
            if self.returning.arrived():
                self._shell_is_back()
        else:
            self.shell.start()

    def _leave_front(self, sid: str, ended_as: Optional[str], endpoint: bool) -> None:
        """The front display's part of an end; `endpoint`: one was asked for."""
        if self.front is None:
            return
        self.front.done(sid)
        if endpoint:
            self.front.close_session(sid)
        self.front.game(sid, active=False)
        self.front.farewell(sid, ended_as)    # whatever the result, said by it; not at a shutdown

    def game_over(self, sid: str) -> None:
        """Session `sid`, found ended at the launcher's start, is over for the front display too: a display
        service that still takes its game as played lets panel care sweep again (front_display.py)."""
        if self.front is not None:
            self.front.game(sid, active=False)

    def remove_ended(self, sid: str, remove_dir: Callable[[str], None]) -> bool:
        """Release a finished session after its final save has been accounted for."""
        try:
            remove_dir(sid)
        except (OSError, RecursionError) as error:
            # A game may leave a deeper tree than rmtree can descend into.
            log(f"session {sid}: temporary directory cleanup failed ({type(error).__name__})")
            if sid not in self.pending_dirs:
                self.pending_dirs.add(sid)
                self.attach_notice(sid, {
                    "ok": False, "code": "cleanup_pending",
                    "message": "No se pudo liberar el espacio temporal de la sesión"})
            return False
        self.pending_dirs.discard(sid)
        return True

    def _check_cleanup(self, sid: str, expected: bool) -> Optional[dict]:
        """One look at the session's cleanup unit when the session ends: the
        notice to report with the result now (failed, missing), or None. A
        cleanup not finished yet is watched from tick() until it is, or until
        CLEANUP_TIMEOUT; one that has not even started is only watched when
        the session's unit did run, so a session that never started a unit
        does not wait for a cleanup that will never come."""
        status = self.runner.cleanup_status(sid)
        outcome = cleanup_outcome(status)
        if outcome == "pending":
            if expected or status.get("state") not in (None, "inactive"):
                self.cleanups.setdefault(sid, self.clock() + CLEANUP_TIMEOUT)
                log(f"session {sid}: cleanup unit still {status.get('state')}; watching it")
            return None
        self.cleanups.pop(sid, None)
        self.runner.release_cleanup(sid, outcome)
        notice = cleanup_notice(outcome, status)
        if notice:
            log(f"session {sid}: cleanup unit {outcome} ({status.get('result')}); the launcher cleans up instead")
        return notice

    def _watch_cleanups(self, now: float) -> None:
        for sid, deadline in list(self.cleanups.items()):
            if self.session and self.session["id"] == sid:
                continue                     # its own _cleanup() looks first
            status = self.runner.cleanup_status(sid)
            outcome = cleanup_outcome(status)
            if outcome == "pending":
                if now <= deadline:
                    continue
                outcome = "timeout"
            del self.cleanups[sid]
            self.runner.release_cleanup(sid, outcome)
            log(f"session {sid}: cleanup unit {outcome}" + (f" ({status.get('result')})" if outcome == "failed" else "")
                + " after the session ended")
            notice = cleanup_notice(outcome, status)
            if notice:
                self.attach_notice(sid, notice)

    def attach_notice(self, sid: str, notice: dict) -> None:
        """Add a platform notice that came after session `sid` ended to that
        session's stored result, and show it again. Never to another session's
        result: if a later one replaced it, the notice stays in the journal."""
        current = self.results.current()
        if not current or current.get("session") != sid:
            log(f"session {sid}: {notice['message']}; a later result replaced this session's, not shown")
            return
        platform = current.get("platform")
        if platform and notice["message"] not in platform.get("message", ""):
            # The shell can explain pending cleanup even when another platform
            # warning came first. Keep both diagnostics in the stored result.
            primary = notice if notice["code"] == "cleanup_pending" else platform
            notice = dict(primary, message=platform["message"] + "\n" + notice["message"])
        elif platform:
            return
        self.results.store(dict(current, platform=notice, acknowledged=False))
        self._emit()

    def _set_state(self, state: str) -> None:
        self.state = state
        self._emit()

    def _emit(self) -> None:
        self.publish({"type": "session", "state": self.state, "session": self._public_session(),
                      "last_result": self.results.current()})

    def _public_session(self) -> Optional[dict]:
        if not self.session:
            return None
        return {k: self.session.get(k) for k in ("id", "slot", "serial", "card_id", "title", "version")}


class ResultStore:
    """Last session result, persisted so the shell can read it at startup."""

    def __init__(self, path: Optional[Path]):
        self.path = path
        self.stored: Callable[[dict], None] = lambda result: None      # told of every result
        self._current: Optional[dict] = None
        if path and path.exists():
            try:
                self._current = json.loads(path.read_text())
            except ValueError:
                self._current = None

    def store(self, result: dict) -> None:
        self._current = result
        self._write()
        self.stored(result)

    def acknowledge(self) -> None:
        if self._current:
            self._current["acknowledged"] = True
            self._write()

    def current(self) -> Optional[dict]:
        return self._current

    def _write(self) -> None:
        if not self.path:
            return
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self._current))
            os.chmod(tmp, 0o640)
            try:
                import grp
                os.chown(tmp, 0, grp.getgrnam(SOCKET_GROUP).gr_gid)
            except (KeyError, PermissionError, ImportError):
                pass
            tmp.replace(self.path)
        except OSError as exc:
            # The file shares its file system with the game's writable
            # directory, which the game can fill. The shell is told the result
            # over the socket either way; only a launcher restart would lose it.
            log(f"warning: the session result could not be written to {self.path}: {exc}")


# ---------------------------------------------------------------- platform pieces

def _edition_of(card: dict) -> Optional[str]:
    """A card record's edition, or None while it is not known."""
    edition = card.get("edition")
    return edition if isinstance(edition, str) and edition else None


def _storage_of(card: dict) -> Optional[str]:
    """What holds the package of a game of the library: "console", or
    "removable" for any medium (the library names a medium by its slot, which
    does not say what kind it is). None for a whole card, and when it is not
    said."""
    library = card.get("library")
    location = library.get("location") if isinstance(library, dict) else None
    if not isinstance(location, str) or not location:
        return None
    return "console" if location == "console" else "removable"


def _medium_of(card: Optional[dict]) -> Optional[str]:
    """The serial of the medium in the reader that holds the package of a game
    of the library, or None: a whole card, a package of the console's, or a
    card service that does not say."""
    library = card.get("library") if card else None
    medium = library.get("medium") if isinstance(library, dict) else None
    return medium if isinstance(medium, str) and medium else None


def _played(session: dict) -> dict:
    """What a result says of the game that was played besides its id, title
    and version: where its saves are kept (`where`, "console" or "card", and
    which card by its `serial`), what holds its package when it is one of the
    library (`storage`, _storage_of()) and its edition, each only when the
    session knew it. The shell remembers the game by these (Home), never by
    what the console holds when the result is read: by then the medium may be
    another copy, or another edition."""
    told = {}
    if session.get("where") in ("console", "card"):
        told["where"] = session["where"]
        if session["where"] == "card" and session.get("serial"):
            told["serial"] = session["serial"]
    if session.get("storage") in ("console", "removable"):
        told["storage"] = session["storage"]
    if _edition_of(session):
        told["edition"] = session["edition"]
    return told


class CardView:
    """What launchd knows from mun-cardd's event stream."""

    def __init__(self):
        self.connected = False
        self.cards: Dict[str, dict] = {}

    def apply(self, message: dict) -> Optional[str]:
        kind = message.get("type")
        if kind == "snapshot":
            self.cards = {c["slot"]: c for c in message.get("cards", [])}
            self.connected = True
        elif kind == "card":
            card = message["card"]
            self.cards[card["slot"]] = card
        elif kind == "edition":
            # A card's edition, read by the card service after it published
            # the card; only for that insertion.
            card = self.cards.get(str(message.get("slot")))
            if card is not None and card.get("insertion") == message.get("insertion") \
                    and isinstance(message.get("edition"), str):
                card["edition"] = message["edition"]
        elif kind == "removed":
            slot = message.get("slot")
            if not isinstance(slot, str):
                return None
            # The session may still belong to the old insertion even when
            # the reader has already shown us its replacement in this slot.
            removed = message.get("insertion")
            current = self.cards.get(slot, {}).get("insertion")
            if not removed or not current or current == removed:
                self.cards.pop(slot, None)
            return slot
        return None

    def active(self) -> Optional[dict]:
        for card in self.cards.values():
            if card.get("active"):
                return card
        return None


def requested_language(request: dict) -> Optional[str]:
    """The console's language of a launch request, or None: absent (an earlier shell) or not one the console has.
    It is a hint to the game, so an unknown value is not told rather than refused."""
    language = request.get("language")
    return language if isinstance(language, str) and language in GAME_LANGUAGES else None


def menu_ids(info: dict) -> List[str]:
    """The ids of the options a card's game declares in its menu (the card service's validated info)."""
    menu = info.get("menu")
    return [entry["id"] for entry in menu if isinstance(entry, dict) and isinstance(entry.get("id"), str)] \
        if isinstance(menu, list) else []


def parse_unit_status(show: str) -> dict:
    """Interpret `systemctl show` output for a game unit.

    A transient unit exists before its start job has run; then it is
    `inactive` with `Result=success` and no main-process start timestamp. That
    is "not started yet", never "finished with exit code 0": mistaking the two
    made the launcher clean the session up under a unit about to start."""
    props = dict(line.split("=", 1) for line in show.splitlines() if "=" in line)
    active_state = props.get("ActiveState", "inactive")
    job = props.get("Job", "") not in ("", "0")
    active = active_state in ("active", "activating", "deactivating") or props.get("SubState") == "running"
    never_ran = props.get("ExecMainStartTimestampMonotonic", "0") in ("", "0") and props.get("Result", "success") == "success"
    finished = props.get("LoadState") == "not-found" or (active_state in ("inactive", "failed") and not never_ran)
    code = int(props.get("ExecMainStatus", "0") or 0)
    main_code = props.get("ExecMainCode", "")
    # ExecMainCode (a CLD_* value): 1 = exited, 2 = killed, 3 = dumped core;
    # for 2 and 3 the status is the signal number.
    signal_number = code if main_code in ("2", "3") else None
    # Whether the game's own process was ever started: False when the unit
    # failed before that (its namespace, for one), None when systemd no longer
    # knows the unit. A unit that never ran did not end with the game's code.
    started = None if props.get("LoadState") == "not-found" \
        else props.get("ExecMainStartTimestampMonotonic", "0") not in ("", "0")

    def moment(name: str) -> Optional[int]:
        """A time systemd took, in microseconds of the monotonic clock, or None."""
        value = props.get(name, "")
        return int(value) or None if value.isdigit() else None
    return {"started_at": moment("ExecMainStartTimestampMonotonic"), "exited_at": moment("ExecMainExitTimestampMonotonic"),
            "active": active and not finished, "finished": finished, "result": props.get("Result"),
            # Nothing of it is left, nor asked for: a unit that is stopping is
            # still there, and an inactive one with a job is about to be.
            "over": active_state in ("inactive", "failed") and not job,
            # It is stopping, or systemd has something to do with it: a
            # request to stop it now would be one more of the same.
            "changing": active_state == "deactivating" or job,
            "exit_code": None if signal_number else code, "signal": signal_number, "started": started,
            "raw": props}


def remove_session_tree(path: Path) -> None:
    """A simultaneous cleanup may already have removed the staged executable."""
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        # A missing child does not prove that the whole directory was removed.
        try:
            path.lstat()
        except FileNotFoundError:
            return
        raise


class Runner:
    """Transient systemd units for game sessions and the launcher-owned directories."""

    def __init__(self, root: Path = LAUNCH_ROOT):
        self.root = root
        import grp
        import pwd
        self.uid = pwd.getpwnam(GAME_USER).pw_uid
        self.gid = grp.getgrnam(GAME_USER).gr_gid

    def prepare_dir(self, sid: str) -> Path:
        dest = self.root / sid
        dest.mkdir(mode=0o750)
        os.chown(dest, 0, self.gid)            # game may traverse and execute, not write
        work = dest / "work"
        work.mkdir(mode=0o700)
        os.chown(work, self.uid, self.gid)      # the only writable place for the game
        cache = dest / "cache"
        cache.mkdir(mode=0o750)                 # where the game's cache is bound, when it has one
        os.chown(cache, 0, self.gid)
        return dest

    def remove_dir(self, sid: str) -> None:
        remove_session_tree(self.root / sid)

    def open_save_socket(self, sid: str) -> socket.socket:
        """A listening socket only this session's game can reach (root:mun-game 0660)."""
        path = self.root / sid / "save.sock"
        if path.exists():
            path.unlink()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(path))
        os.chown(path, 0, self.gid)
        os.chmod(path, 0o660)
        listener.listen(2)
        listener.setblocking(False)
        return listener

    def unit_name(self, sid: str) -> str:
        return f"{UNIT_PREFIX}{sid}.service"

    def forget_unit(self, sid: str) -> None:
        """Drop a finished (possibly failed) transient unit once its result was read."""
        subprocess.run(["systemctl", "reset-failed", self.unit_name(sid)], capture_output=True, check=False)

    def keep_session(self, sid: str, session: dict) -> None:
        """Write the session's record, whole or not at all: what a launcher
        that adopts the session after a restart reads (reconcile_sessions).
        Raises OSError when it cannot be written; the record before stays."""
        dest = self.root / sid
        part = dest / "session.json.tmp"
        try:
            part.write_text(json.dumps(session))
            os.replace(part, dest / "session.json")
        except OSError:
            try:
                part.unlink()
            except OSError:
                pass
            raise

    def drop_session(self, sid: str) -> None:
        """Remove the session's record: the game is then not adopted by a
        launcher after this one, which ends it as interrupted."""
        try:
            (self.root / sid / "session.json").unlink()
        except FileNotFoundError:
            pass

    def start_unit(self, sid: str, session: dict) -> None:
        dest = self.root / sid
        self.keep_session(sid, session)
        # Cards validated before this increment carry no profile in the
        # session; they were all framebuffer games.
        profile = session.get("profile") or FRAMEBUFFER_PROFILE
        # Blocking on the start job (no --no-block): it completes as soon as the
        # main process is forked, so the wait is milliseconds, and a unit that
        # cannot even be set up (a namespace or mount failure) makes systemd-run
        # return non-zero here, becoming start_failed with systemd's message
        # instead of a unit that is polled before it exists. Not --collect: a
        # crashed unit must stay around, with its Result and exit code, until
        # unit_status() has read them; forget_unit() removes it then.
        cmd = ["systemd-run", "--unit", self.unit_name(sid)[:-8], "--description", f"Game session {sid}",
               "--uid", str(self.uid), "--gid", str(self.gid), "--quiet"]
        cache = Path(session["cache"]) if session.get("cache") else None
        for prop in runtime_profiles.unit_properties(profile, sid, dest, session.get("content"),
                                                     session.get("display_socket"), cache):
            cmd += ["--property", prop]
        for name, value in runtime_profiles.unit_environment(profile, sid, session, dest, cache=cache is not None).items():
            cmd.append(f"--setenv={name}={value}")
        cmd += ["--", str(dest / "game")]
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout).strip() or "systemd-run failed")

    def _told(self, *arguments: str) -> str:
        """What systemd answers about a game. Raises when it does not, for an unanswered question is neither "it runs" nor
        "it is over": a tick then ends nothing and the next one asks again (run_step); at a launcher's start it ends
        the launcher, and systemd starts another (reconcile_sessions)."""
        told = subprocess.run(["systemctl", *arguments], capture_output=True, text=True, check=True, timeout=QUERY_TIMEOUT)
        return told.stdout

    def unit_status(self, sid: str) -> dict:
        show = self._told("show", self.unit_name(sid), "-p", "ActiveState,SubState,Job,Result,ExecMainStatus,ExecMainCode,LoadState,"
                          "ExecMainStartTimestampMonotonic,ExecMainExitTimestampMonotonic")
        if "ActiveState=" not in show:
            raise RuntimeError(f"systemd did not say how {self.unit_name(sid)} is")
        return parse_unit_status(show)

    def cleanup_status(self, sid: str) -> dict:
        """State of the session's cleanup unit: {"load", "state", "substate", "result"}."""
        props = dict(line.split("=", 1) for line in subprocess.run(
            ["systemctl", "show", CLEANUP_UNIT.format(sid=sid), "-p", "LoadState,ActiveState,SubState,Result"],
            capture_output=True, text=True, check=False).stdout.splitlines() if "=" in line)
        return {"load": props.get("LoadState"), "state": props.get("ActiveState"),
                "substate": props.get("SubState"), "result": props.get("Result")}

    def release_cleanup(self, sid: str, outcome: str) -> None:
        """Let systemd forget a cleanup unit once its outcome is recorded: a
        succeeded one stays active (RemainAfterExit) until stopped, a failed one
        until reset; one still running past every bound is stopped."""
        unit = CLEANUP_UNIT.format(sid=sid)
        if outcome in ("succeeded", "timeout"):
            subprocess.run(["systemctl", "stop", "--no-block", unit], capture_output=True, check=False)
        elif outcome == "failed":
            subprocess.run(["systemctl", "reset-failed", unit], capture_output=True, check=False)

    def list_cleanup_units(self) -> List[str]:
        """Session ids of the cleanup units systemd lists, in any state."""
        out = subprocess.run(["systemctl", "list-units", "--plain", "--no-legend", "--all", "mun-launch-cleanup@*"],
                             capture_output=True, text=True, check=False).stdout
        prefix, suffix = "mun-launch-cleanup@", ".service"
        return [name[len(prefix):-len(suffix)] for name in (line.split()[0] for line in out.splitlines() if line.strip())
                if name.startswith(prefix) and name.endswith(suffix)]

    def stop_unit(self, sid: str) -> None:
        """Ask for the game's end. When it has ended is unit_status()'s to say."""
        try:
            done = subprocess.run(["systemctl", "stop", "--no-block", self.unit_name(sid)], capture_output=True, text=True,
                                  check=False, timeout=QUERY_TIMEOUT)
            refused = (done.stderr.strip() or f"exit status {done.returncode}") if done.returncode else ""
        except (OSError, subprocess.SubprocessError) as exc:
            refused = str(exc)
        if refused:
            log(f"session {sid}: systemd did not take the request to stop its game: {refused}")

    def freeze(self, sid: str) -> bool:
        """Freeze the unit's cgroup (docs/saves.md); True only once systemd reports it frozen."""
        unit = self.unit_name(sid)
        try:
            subprocess.run(["systemctl", "freeze", unit], capture_output=True, check=False, timeout=10)
            state = subprocess.run(["systemctl", "show", "-p", "FreezerState", "--value", unit],
                                   capture_output=True, text=True, check=False, timeout=10).stdout.strip()
        except subprocess.SubprocessError as exc:
            log(f"session {sid}: freeze failed: {exc}")
            return False
        return state == "frozen"

    def thaw(self, sid: str) -> None:
        try:
            subprocess.run(["systemctl", "thaw", self.unit_name(sid)], capture_output=True, check=False, timeout=10)
        except subprocess.SubprocessError as exc:
            log(f"session {sid}: thaw failed: {exc}")

    def list_game_units(self) -> List[str]:
        out = self._told("list-units", "--plain", "--no-legend", "--all", f"{UNIT_PREFIX}*")
        return [line.split()[0] for line in out.splitlines() if line.strip()]


class PerformanceHold:
    """The console at its fastest while a game runs (mun-performance.service,
    performance.py): CPU and GPU governors at performance from just
    before the game's unit starts until its session is cleaned up. Waited for
    in both directions; it takes milliseconds. A failure is logged and never
    keeps a game from starting."""

    def hold(self) -> None:
        self._run("start")

    def release(self) -> None:
        self._run("stop")

    @staticmethod
    def _run(verb: str) -> None:
        try:
            done = subprocess.run(["systemctl", verb, PERFORMANCE_UNIT], capture_output=True,
                                  text=True, check=False, timeout=5)
        except (OSError, subprocess.TimeoutExpired) as error:
            # A late start still has a matching stop on cleanup or reconciliation.
            log(f"{PERFORMANCE_UNIT}: {verb} unavailable: {error}")
            return
        if done.returncode != 0:
            log(f"{PERFORMANCE_UNIT}: {verb} failed: {(done.stderr or done.stdout).strip()}")


@dataclass
class SocketSaves:
    """What became of the saves a game asked for over its socket in one
    session (docs/saves.md), for the session's result. A game is told that
    its progress is saved only when the card service confirmed the last
    write it asked for; an earlier confirmed write is said as earlier,
    with its time, and never stands for what was asked after it."""
    where: Optional[str] = None           # "console" or "card": where this game's saves are kept
    before: Optional[dict] = None         # said of the save the game was given, when it was not the card's
    unknown: bool = False                 # the launcher restarted: what was asked before is not known
    count: int = 0                        # requests the game made and the console considered, save_busy apart
    out: Optional[int] = None             # which of them is with the card service, unanswered
    latest: str = "none"                  # of the last one: none, pending, saved, failed or unanswered
    failed: Optional[str] = None          # why the last one was not written, when `latest` is failed
    saved_at: Optional[float] = None      # when the last confirmed one was

    @property
    def pending(self) -> bool:
        """An answer of the card service is still awaited."""
        return self.out is not None

    def refused(self, code: str) -> None:
        """A request that was not sent on: nothing of it was written. It is
        the last one asked, whatever an earlier one still out comes to."""
        self.count, self.latest, self.failed = self.count + 1, "failed", code

    def sent(self) -> int:
        """A request goes to the card service; its number is given back
        with the answer, so that an answer is only ever that request's."""
        self.count, self.latest, self.failed = self.count + 1, "pending", None
        self.out = self.count
        return self.count

    def unsent(self, number: int, code: str) -> None:
        """Request `number` never left: no answer will come for it."""
        if self.out == number:
            self.out = None
        if number == self.count:
            self.latest, self.failed = "failed", code

    def answered(self, number: int, outcome: dict) -> None:
        """The card service's answer to request `number`. One that is not
        the last asked adds to what was confirmed earlier and changes
        nothing of the last."""
        if self.out == number:
            self.out = None
        last = number == self.count
        if outcome.get("ok"):
            if last or self.latest != "saved":
                self.saved_at = time.time()
            if last:
                self.latest, self.failed = "saved", None
        elif last and (outcome.get("error") or {}).get("code") == "save_timeout":
            self.latest = "unanswered"
        elif last:
            self.latest, self.failed = "failed", str((outcome.get("error") or {}).get("code") or "save_failed")

    def summary(self) -> dict:
        """`notes` are the stable codes the shell words (docs/runtime.md);
        `message` says the same for the journal."""
        at = time.strftime("%H:%M", time.localtime(self.saved_at)) if self.saved_at else None
        earlier_notes: List[dict] = [{"code": "saved_earlier", "saved_at": self.saved_at}] if self.saved_at else []
        notes: List[dict]
        earlier = [f"Antes se confirmó una partida guardada en la tarjeta ({at})"] if self.saved_at else []
        if self.latest in ("pending", "unanswered"):
            notes, lines = [{"code": "save_unconfirmed"}, *earlier_notes], ["No se pudo confirmar el último guardado", *earlier]
        elif self.latest == "failed":
            notes, lines = [{"code": "not_saved", "error": self.failed}, *earlier_notes], ["La última partida no se guardó", *earlier]
        elif self.latest == "saved":
            notes, lines = [{"code": "saved", "saved_at": self.saved_at}], [f"Partida guardada en la tarjeta ({at})"]
        elif self.unknown:
            notes, lines = [{"code": "unchecked"}], ["No se pudo comprobar si la última partida llegó a la tarjeta"]
        else:
            notes, lines = [{"code": "no_save_asked"}], []
        ok = notes[0]["code"] in ("saved", "no_save_asked")
        if self.before is not None:
            notes, lines, ok = [*self.before.get("notes", []), *notes], [self.before.get("message", ""), *lines], False
        return saves_place({"ok": ok, "message": "\n".join(line for line in lines if line), "notes": notes,
                            "asked": self.count}, self.where)


def saves_place(saves: dict, where: Optional[str]) -> dict:
    """What the player is told about a session's saves, naming where they
    are kept: `where` is "console" for a game of the library, whose saves
    never reach its package, and "card" otherwise. The sentences are written
    for a card; for the console the place alone changes. What a game
    declares (a size "declarado por el juego") names no place."""
    where = where if where in ("console", "card") else "card"
    told = dict(saves, where=where)
    if where == "console" and isinstance(told.get("message"), str):
        told["message"] = re.sub(r"\b(en|a|de) la tarjeta\b", lambda found: found.group(1) + " la consola",
                                 told["message"])
    return told


# ---------------------------------------------------------------- shell-facing socket

class Server:
    def __init__(self, path: Path, manager: SessionManager):
        self.path = path
        self.manager = manager
        self.clients: Dict[socket.socket, LineReader] = {}
        self.listener: Optional[socket.socket] = None
        self.selector: Optional[selectors.BaseSelector] = None
        self.faults: set = set()             # run_step()'s record of what was reported

    def drop(self, conn: socket.socket) -> None:
        """Forget a client everywhere: a closed fd number is reused by the next accept."""
        self.clients.pop(conn, None)
        if self.selector is not None:
            try:
                self.selector.unregister(conn)
            except (KeyError, ValueError):
                pass
        conn.close()

    def close(self) -> None:
        for client in list(self.clients):
            self.drop(client)
        if self.listener is not None:
            self.drop(self.listener)
            self.listener = None
            try:
                self.path.unlink()
            except OSError:
                pass

    def start(self) -> socket.socket:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            self.path.unlink()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(str(self.path))
        except OSError:
            listener.close()
            raise
        self.listener = listener
        os.chmod(self.path, 0o660)
        try:
            import grp
            os.chown(self.path, 0, grp.getgrnam(SOCKET_GROUP).gr_gid)
        except (KeyError, PermissionError, ImportError):
            log(f"warning: could not chown socket to group {SOCKET_GROUP}")
        listener.listen(4)
        listener.setblocking(False)
        return listener

    def accept(self) -> Optional[socket.socket]:
        if self.listener is None:
            return None
        conn, _ = self.listener.accept()
        if len(self.clients) >= CLIENTS_MAX:
            conn.close()         # the ones already served stay
            return None
        conn.setblocking(False)
        self.clients[conn] = LineReader(limit=CLIENT_LINE_MAX)
        self._send(conn, self.manager.snapshot())
        return conn if conn in self.clients else None

    def handle(self, conn: socket.socket) -> bool:
        broken = False
        try:
            data = conn.recv(65536)
            requests = self.clients[conn].feed(data) if data else []
        except FrameTooLarge as too_long:
            # A line with no end is not the shell's protocol. What it asked
            # before that line is still answered, once; then it is dropped.
            data, requests, broken = b"", too_long.messages, True
        except OSError:
            data, requests = b"", []
        if not data and not requests:
            self.drop(conn)
            return False
        for request in requests:
            if conn not in self.clients:
                return False     # dropped while an earlier request was answered
            if not run_step(self.faults, "shell request", self._request, conn, request):
                # Every request that expects a reply must also get one on failure.
                error = {"code": "launcher_error", "message": "El lanzador no pudo atender la petición"}
                if request.get("type") == "launch":
                    self._send(conn, {"type": "launch_result", "accepted": False, "error": error})
                elif request.get("type") == "release":
                    self._send(conn, {"type": "released", "ok": False, "error": error})
                elif request.get("type") == "select":
                    self._send(conn, {"type": "selected", "ok": False, "error": error})
        if broken:
            self.drop(conn)
        return conn in self.clients

    def _request(self, conn: socket.socket, request: dict) -> None:
        if request.get("type") == "launch":
            result = self.manager.launch(request)
            if not result.get("accepted"):
                log(f"launch rejected: {result.get('error', {}).get('code')} (state {self.manager.state})")
            self._send(conn, {"type": "launch_result", **result})
            if result.get("accepted"):
                self.manager._emit()
        elif request.get("type") == "ack":
            self.manager.acknowledge()
        elif request.get("type") == "status":
            self._send(conn, self.manager.snapshot())
        elif request.get("type") == "release":
            refusal = self.manager.release_request(str(request.get("serial", "")))
            if refusal is not None:
                self._send(conn, {"type": "released", **refusal})
            else:
                stage_via_cardd(release_for(request),
                                lambda outcome: self.manager.schedule(lambda: self._send(conn, {"type": "released", **outcome})))
        elif request.get("type") == "select":
            # A game of the library (docs/library.md): the card service makes
            # it the active card. Only between sessions: the game that runs
            # keeps its card.
            if self.manager.state != "idle":
                self._send(conn, {"type": "selected", "ok": False,
                                  "error": {"code": "busy", "message": "Ya hay una sesión de juego en curso"}})
            else:
                stage_via_cardd({"type": "select", "key": str(request.get("key", ""))[:256],
                                 # The edition the player confirmed, when the file had changed.
                                 "edition": str(request.get("edition") or "")[:64]},
                                lambda outcome: self.manager.schedule(lambda: self._send(conn, {**outcome, "type": "selected"})))
        elif request.get("type") == "world" and self.manager.state == "idle":
            # The world of a game of the library, to be shown without opening
            # it (docs/library.md). Nobody waits for an answer: the game's row
            # says what became of it. With a game in session it would only
            # take memory from it.
            stage_via_cardd({"type": "world", "key": str(request.get("key", ""))[:256]},
                            lambda outcome: None if outcome.get("ok") else log(f"no world to show: {outcome.get('error')}"))

    def broadcast(self, message: dict) -> None:
        for conn in list(self.clients):
            self._send(conn, message)

    def _send(self, conn: socket.socket, message: dict) -> None:
        try:
            line = encode_line(message)
        except ValueError as exc:
            # The client keeps what it was told last; it is not dropped
            # into a reconnection that would be answered the same.
            log(f"not told to a client: {exc}")
            return
        try:
            conn.sendall(line)
        except OSError:
            self.drop(conn)


# ---------------------------------------------------------------- main loop

def read_session(path: Path) -> dict:
    """The session that a launcher, this one or an earlier one, wrote in `path`
    (session.json). Raises OSError or ValueError when it cannot be read or does
    not say which game it is of; an earlier launcher's may say so by its
    `card_id` alone."""
    session = json.loads(path.read_text())
    if not isinstance(session, dict) or not any(isinstance(session.get(key), str) and session[key] for key in ("serial", "card_id")):
        raise ValueError(f"{path.name} does not say which game it is of")
    return session


def record_interrupted(results: "ResultStore", sid: str, dest: Path, status: Optional[dict] = None,
                       platform: Optional[dict] = None) -> None:
    """Store the result of a session that ended while no launcher supervised it.

    Called before anything of `dest` is removed: the session file is the only
    record of which game ran and whether its saves were the console's to
    take. A game with directory saves gets no final capture on this path
    (docs/saves.md); the player is told the last save may not have reached the
    card, which still holds its last written envelope."""
    session: dict = {}
    try:
        session = read_session(dest / "session.json")
    except (OSError, ValueError):
        pass
    detail = ""
    if status and status.get("signal"):
        detail = f"el juego terminó con la señal {status['signal']}"
    elif status and status.get("finished") and status.get("exit_code") not in (None, 0):
        detail = f"el juego terminó con código {status['exit_code']}"
    result = {"session": sid, "reason": "interrupted", "message": "El lanzador se reinició durante la sesión",
              "code": None, "signal": None, "detail": detail, "card_id": session.get("card_id"),
              "title": session.get("title"), "version": session.get("version"), "ended_at": time.monotonic(),
              "acknowledged": False, **_played(session)}
    if session.get("saves"):
        result["saves"] = {"ok": False, "message": "No se pudo comprobar si la última partida llegó a la tarjeta",
                           "notes": [{"code": "unchecked"}]}
    if platform:
        result["platform"] = platform
    results.store(result)
    log(f"session {sid}: ended while no launcher supervised it; recorded as interrupted"
        + (" (directory saves unconfirmed)" if session.get("saves") else ""))


def close_unwatched(manager: SessionManager, dest: Path, remove_dir: Callable[[str], None], notices: Dict[str, dict],
                    status: Optional[dict] = None) -> None:
    """Close the session of directory `dest`, which is over and which no
    launcher supervised to its end: its result, then its files. A session can
    also leave its directory after its result was stored; that result, with its
    save confirmation, is kept."""
    sid = dest.name
    manager.game_over(sid)
    if dest.is_dir() and (manager.results.current() or {}).get("session") != sid:
        record_interrupted(manager.results, sid, dest, status, notices.pop(sid, None))
    manager.remove_ended(sid, remove_dir)


def reconcile_sessions(runner: "Runner", manager: SessionManager, root: Path,
                       cleanup_notices: Optional[Dict[str, dict]] = None) -> bool:
    """At launcher start: adopt the one active game unit that has a session
    file, and end everything else. A unit that is listed and over (a failed
    one kept for its result) and a session directory with no unit at all both
    mean a session ended unsupervised: its result is recorded before its
    directory is removed. A game that is still there and was not adopted is
    only asked to stop, and is `manager.lost` until systemd says that it is
    over (lost_games.py): its session is closed then, by clear_display(). True
    if a session was adopted. `cleanup_notices` (from sweep_cleanups) go with
    the result of their own session: recorded here, or added to the stored
    result when that session's result was already stored. Raises, with nothing
    ended that may still run, when systemd does not say which games there are."""
    notices = dict(cleanup_notices or {})
    adopted: Optional[str] = None

    def finish(sid: str, status: dict) -> None:
        # Its cleanup unit, if the game ever ran, comes only now: sweep_cleanups() did not see it. How the game went
        # down is not told, for it was made to.
        failed_cleanup = manager._check_cleanup(sid, status.get("started") is not False)
        if failed_cleanup:
            notices[sid] = failed_cleanup
        close_unwatched(manager, root / sid, runner.remove_dir, notices)
        runner.forget_unit(sid)
        if sid in notices:
            manager.attach_notice(sid, notices.pop(sid))

    lost = LostGames(runner, finish, manager.clock, log)
    for unit in runner.list_game_units():
        sid = unit[len(UNIT_PREFIX):-len(".service")]
        session_file = root / sid / "session.json"
        status = runner.unit_status(sid)
        if status["active"] and adopted is None and session_file.exists():
            try:
                manager.adopt(sid, read_session(session_file))
                adopted = sid
                continue
            except Exception:  # noqa: BLE001 - whatever keeps it from being supervised, it is ended
                log(f"session {sid}: could not be adopted; ending it\n{traceback.format_exc().rstrip()}")
                if manager.sync is not None:
                    manager.sync.close()
                manager.session, manager.sync, manager.reader_lost_at, manager.state = None, None, None, "idle"
                manager.screen = manager.image = None
        if status["over"]:
            close_unwatched(manager, root / sid, runner.remove_dir, notices, status)
            runner.forget_unit(sid)
        else:
            lost.add(sid)
    if not lost.gone():
        manager.lost = lost
        if adopted is None:
            manager.state = "stopping"       # a game has the console, though no session is supervised
    for leftover in sorted(root.iterdir()):
        if leftover.is_dir() and leftover.name != adopted and leftover.name not in lost.sessions | manager.pending_dirs:
            close_unwatched(manager, leftover, lambda name: remove_session_tree(root / name), notices)
    for sid in sorted(notices.keys() - lost.sessions):
        manager.attach_notice(sid, notices.pop(sid))
    # A crash between hold and start_unit leaves no game unit to trigger cleanup.
    if adopted is None and manager.lost is None and manager.performance is not None:
        manager.performance.release()
    return adopted is not None


def close_lost_launches(record: LaunchRecord, manager: SessionManager) -> None:
    """At launcher start, after reconcile_sessions(), and again once the games
    it left ending are over: close in the launch record every session that
    never came back to the shell, and tell the player about the one the
    console itself cut short.

    A launcher restart leaves the session's files under LAUNCH_ROOT, and
    reconcile_sessions() has already stored that result. A restart of the
    console (power lost, a hang ended by hand) leaves nothing there: the
    record is then the only witness, and the result is made from it."""
    accepted = {entry["session"]: entry for entry in record.entries() if entry["stage"] == "accepted"}
    keep = {manager.session["id"]} if manager.session else set()
    if manager.lost is not None:
        keep |= manager.lost.sessions
    for sid, last in record.close_unfinished(keep).items():
        same_boot = bool(record.boot) and last.get("boot") == record.boot
        log(f"session {sid}: its launch stopped at stage {last['stage']} "
            + ("when the launcher restarted" if same_boot else "when the console restarted"))
        if same_boot:
            # Also a session whose files were already gone (a launcher stopped in its cleanup, before it told the
            # front display): reconcile_sessions did not see it. A console restart left no display service to tell.
            manager.game_over(sid)
        if same_boot or manager.results.current() is not None:
            continue
        game = accepted.get(sid, {})
        manager.results.store({
            "session": sid, "reason": "interrupted", "message": "La consola se apagó o se reinició durante la sesión",
            "code": None, "signal": None, "detail": f"última etapa registrada: {last['stage']}",
            "card_id": game.get("card_id"), "title": game.get("title"), "version": game.get("version"),
            "ended_at": manager.clock(), "acknowledged": False, **_played(game)})


def cleanup_outcome(status: dict) -> str:
    """What a cleanup unit's state says (docs/runtime.md): "succeeded" (the
    oneshot is RemainAfterExit=yes, so success stays visible as active/exited
    until the launcher releases it), "failed", "missing" (its template is not
    installed) or "pending" (not started yet, or running). An unfinished
    cleanup is never taken for a successful one."""
    if status.get("load") == "not-found":
        return "missing"
    if status.get("state") == "failed":
        return "failed"
    if status.get("state") == "active" and status.get("substate") == "exited":
        return "succeeded"
    return "pending"


def cleanup_notice(outcome: str, status: dict) -> Optional[dict]:
    """The result's platform entry for a cleanup outcome, or None when it succeeded."""
    if outcome == "failed":
        message = f"La limpieza de la sesión falló (systemd: {status.get('result')}); la consola la completó"
    elif outcome == "missing":
        message = "La limpieza de la sesión no se pudo comprobar: su unidad no está instalada"
    elif outcome == "timeout":
        message = f"La limpieza de la sesión no terminó en {int(CLEANUP_TIMEOUT)} s; la consola la completó"
    else:
        return None
    return {"ok": False, "code": f"cleanup_{outcome}", "message": message}


def sweep_cleanups(runner: "Runner", manager: SessionManager) -> Dict[str, dict]:
    """At launcher start: cleanup units left by sessions that ended while no
    launcher watched. A finished one is released and a failure returned by
    session id, to go with that session's result; one still running is
    watched as if this launcher had started it. An inactive one belongs to a
    game unit that is still there (it loads its trigger) and is left alone."""
    notices: Dict[str, dict] = {}
    for sid in runner.list_cleanup_units():
        status = runner.cleanup_status(sid)
        outcome = cleanup_outcome(status)
        if outcome == "pending":
            if status.get("state") not in (None, "inactive"):
                manager.cleanups[sid] = manager.clock() + CLEANUP_TIMEOUT
            continue
        runner.release_cleanup(sid, outcome)
        notice = cleanup_notice(outcome, status)
        if notice:
            log(f"session {sid}: its cleanup ended {outcome} while no launcher watched")
            notices[sid] = notice
    return notices


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--socket", default=str(SOCKET_PATH))
    parser.add_argument("action", nargs="?", choices=["serve", "release", "cards"], default="serve")
    parser.add_argument("serial", nargs="?", help="with `release`: the card serial to release safely")
    parser.add_argument("--insertion", help="with `release`: only if the card is still this insertion (as `cards` "
                                            "prints it); without it, whatever card of that serial is in the reader")
    args = parser.parse_args(argv)
    if args.action == "release":
        if not args.serial:
            parser.error("release needs a card serial")
        return release_card(args.serial, Path(args.socket), args.insertion)
    if args.action == "cards":
        return card_records(CARDD_SOCKET)

    with ExitStack() as resources:
        return serve(Path(args.socket), resources)


def serve(socket_path: Path, resources: ExitStack) -> int:
    LAUNCH_ROOT.mkdir(parents=True, exist_ok=True)
    CONTENT_MOUNT.mkdir(parents=True, exist_ok=True)   # mount point for mount-access games
    if os.path.realpath(LEGACY_CONTENT_MOUNT) != str(CONTENT_MOUNT):
        log(f"warning: {LEGACY_CONTENT_MOUNT} does not lead to {CONTENT_MOUNT}; games built with the "
            "earlier content path will not find their data (deploy/tmpfiles.conf)")
    mount_opts = subprocess.run(["findmnt", "-no", "OPTIONS", str(LAUNCH_ROOT)], capture_output=True, text=True, check=False).stdout
    if not mount_opts.strip() or "noexec" in mount_opts:
        log(f"warning: {LAUNCH_ROOT} is not an exec-capable mount ({mount_opts.strip() or 'not a mount point'}); launches will fail")

    queue: List[Callable[[], None]] = []
    lock = threading.Lock()
    wake_r, wake_w = socket.socketpair()
    resources.callback(wake_r.close)
    resources.callback(wake_w.close)
    selector = resources.enter_context(selectors.DefaultSelector())

    def schedule(fn: Callable[[], None]) -> None:
        with lock:
            queue.append(fn)
        try:
            wake_w.send(b"x")
        except OSError:
            pass

    cards = CardView()
    runner = Runner(LAUNCH_ROOT)
    events = SessionEvents(publish=lambda message: server.broadcast(message), schedule=schedule)
    manager = SessionManager(CardAccess(cards, stage_via_cardd), runner, ShellControl(), events,
                             results=ResultStore(RESULT_FILE), record=LaunchRecord(RECORD_FILE, log=log))
    manager.play_time = PlayTime(PLAY_TIME_FILE, log=log)
    manager.results.stored = manager.play_time.ended
    resources.callback(lambda: manager.play_time.follow(None, manager.clock()))
    manager.display = DisplayHold(log=log)
    manager.performance = PerformanceHold()
    manager.button = SystemButton()
    manager.unavailable = runtime_profiles.missing
    manager.preflight = preflight.refusal
    manager.compositor = CompositorUnit(log=log)
    manager.caches = game_cache.Preparer(lambda key: game_cache.prepare(
        GAME_CACHE_ROOT, key, game_cache.build_id(RELEASE_FILE), runner.uid, runner.gid, log=log))
    manager.gpu_faults = GpuFaults(GPU_FAULTS_DIR, log)
    manager.front = FrontDisplay(log=log)
    resources.callback(manager.button.unwatch)
    server = Server(socket_path, manager)
    resources.callback(server.close)
    listener = server.start()
    log(f"mun-launchd ready: socket {socket_path}, launch root {LAUNCH_ROOT}, game user {GAME_USER}, "
        f"launch record {RECORD_FILE}")

    # Card service feed: a client connection with reconnection.
    cardd_sock: Optional[socket.socket] = None
    cardd_reader = LineReader()
    last_cardd_attempt = 0.0

    @resources.callback
    def close_feed() -> None:
        if cardd_sock is not None:
            cardd_sock.close()

    def connect_cardd() -> Optional[socket.socket]:
        try:
            stream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        except OSError:
            return None
        try:
            stream.connect(str(CARDD_SOCKET))
            stream.setblocking(False)
        except OSError:
            stream.close()
            return None
        return stream

    stop = {"flag": False}
    # A read lease (directory saves) is broken with SIGIO if someone opens the
    # file for writing while it is held; the default action would end the
    # launcher. The game is frozen then, and the lease lasts one read.
    signal.signal(signal.SIGIO, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__("flag", True))
    signal.signal(signal.SIGINT, lambda *_: stop.__setitem__("flag", True))

    server.selector = selector
    selector.register(listener, selectors.EVENT_READ, "accept")
    selector.register(wake_r, selectors.EVENT_READ, "wake")

    faults: set = server.faults

    def dispatch_save(sid: str, request: dict, reply: Callable[[dict], None]) -> bool:
        return run_step(faults, "save request", manager.save_request, sid, request, reply)

    gate = SaveGate(selector, runner.open_save_socket, dispatch_save,
                    line_limit=SAVE_LINE_MAX, request_timeout=SAVE_REQUEST_TIMEOUT)
    resources.callback(gate.close)
    manager.gate_open, manager.gate_close = gate.open, gate.close

    # Reconcile: adopt a surviving game unit, or make sure the shell is back.
    # Only now that the save socket can be opened: the one the adopted game
    # holds the name of died with the previous launcher, and a game adopted
    # before this point could not save for the rest of its session.
    reconcile_sessions(runner, manager, LAUNCH_ROOT, sweep_cleanups(runner, manager))
    close_lost_launches(manager.record, manager)
    manager.leftovers = Leftovers(manager.compositor, manager.session["id"] if manager.session else None, manager.clock, log)
    manager.clear_display()

    def card_feed() -> None:
        nonlocal cardd_sock
        if cardd_sock is None:
            return
        try:
            data = cardd_sock.recv(1 << 20)
            messages = cardd_reader.feed(data) if data else []
        except FrameTooLarge as exc:
            log(f"card service feed: {exc}; reconnecting for a fresh snapshot")
            # What the service said before that line was said: it is acted
            # on, once, as if it had come in a read of its own.
            data, messages = b"", exc.messages
        except OSError:
            data, messages = b"", []
        for message in messages:
            run_step(faults, "card service message", card_message, message)
        if not data:
            selector.unregister(cardd_sock)
            cardd_sock.close()
            cardd_sock = None
            cards.connected = False
            manager.reader_disconnected()

    def card_message(message: dict) -> None:
        was_connected = cards.connected
        removed = cards.apply(message)
        if message.get("type") == "snapshot" and not was_connected:
            manager.reader_reconnected()
        elif message.get("type") in ("card", "edition"):
            manager.card_changed()
        if removed:
            manager.card_removed(removed, message.get("insertion"))

    def event(key: selectors.SelectorKey) -> None:
        # The selector also accepts bare descriptors. All registrations here
        # own socket objects, including the wake-up pair.
        if not isinstance(key.fileobj, socket.socket):
            raise TypeError("launcher events require a socket")
        if key.data == "accept":
            conn = server.accept()
            if conn is not None:
                selector.register(conn, selectors.EVENT_READ, "client")
        elif key.data == "client":
            server.handle(key.fileobj)   # drop() unregisters on close
        elif key.data == "save-accept":
            gate.accept()
        elif key.data == "save-client":
            gate.read(key.fileobj)
        elif key.data == "wake":
            wake_r.recv(4096)
            with lock:
                pending, queue[:] = queue[:], []
            for fn in pending:
                run_step(faults, "scheduled step", fn)
        elif key.data == "cardd":
            card_feed()

    # Every step runs through run_step(): what a game, a card or a client
    # makes one of them raise is that step's failure. The wait itself does
    # not: a selector that cannot wait is a launcher that cannot work, and
    # ending is then what lets systemd start one that adopts the session.
    last_tick = time.monotonic()
    while not stop["flag"]:
        interval = HURRY_INTERVAL if manager.hurried else POLL_INTERVAL
        if cardd_sock is None and time.monotonic() - last_cardd_attempt > 1.0:
            last_cardd_attempt = time.monotonic()
            cardd_sock = connect_cardd()
            if cardd_sock is not None:
                selector.register(cardd_sock, selectors.EVENT_READ, "cardd")
                cardd_reader = LineReader()
        for key, _ in selector.select(timeout=interval):
            if not run_step(faults, f"event {key.data}", event, key):
                # What failed may still be waiting (a connection that could
                # not be accepted): the loop must not spin on it.
                time.sleep(0.05)
        if time.monotonic() - last_tick >= interval:
            run_step(faults, "tick", manager.tick)
            gate.expire()
            last_tick = time.monotonic()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
