"""What the front display shows, decided from requests and the clock.

Every method takes the time it acts at (CLOCK_MONOTONIC seconds). Requests
raise ValueError before touching the panel; output may raise
panel.DeviceError, which the caller hands to `Player.fail`.

A scene the system starts carries a scope and ends with `clear` and that
scope; `user_off` is the player's choice and only `enable` undoes it. A
trusted player action (`note_activity`, `enable`, the first `dashboard` of
a boot) restarts the idle clock; scenes do not. After dim_after the panel dims towards dim_contrast (never
above the player's level), and at off_after it goes dark, a deadline no
scene moves. The sleep sweep (sleep_sweep) ends at that deadline: over a
picture it wipes it to dark; a dark panel is lit for that sweep alone and
goes dark again, once an idle period, when nothing is played and the
player has not turned the display off.

A game's session (games.py) puts its newest frame up while it sends them,
under the same Off, sleep and care, without a hand on brightness. It takes
the panel from nothing, from a held scene (kept, to be put back when the
game's frame goes) or from its own saver; a scene the system plays ends
first. When its frame goes (the session ends, the game clears it, or the
frame's expiry passes without a newer one) the panel shows what the system
has then: the held scene's last frame, without playing it again, or
nothing.

The console's own moments, which the service plays without being asked
for each scene:

- Start-up (`start_up`, as the service starts): the first of BOOT_SCENES
  the console has is played over and over under BOOT_SCOPE, so it keeps
  moving however long the console takes. It is the first scene, so the
  idle clock starts with it and off_after bounds a boot that never reaches
  the dashboard.
- The dashboard (`dashboard`, from the shell when it is on the TV): the
  first call ends the boot scene. A game or another scene that has taken
  over keeps the panel and the idle clock in that case stays unchanged.
  Otherwise the idle clock starts
  again (the player has just turned the console on) and GREETING plays:
  the mark, then the welcome, which stays welcome_for seconds from its
  first frame; then the panel goes dark until the next scene, and sleeps at
  the idle deadline as any panel does. Later calls in the same boot change
  nothing. The boot's marker (a file in the runtime directory, gone at the
  next boot) keeps a restart of the service from showing the start-up
  again.
- Turning off (`goodbye`, from the service's own stop when systemd says
  the console is shutting down; control.py): GOODBYE once under
  GOODBYE_SCOPE, in the console's language, ending dark. Turning the
  console off is the player's own act, so it restarts the idle clock and
  is shown on a panel gone to sleep too; not when the player turned the
  display off.
- The console's language (`set_language`, from the shell at its start and
  whenever the player changes it): every scene asked for afterwards is
  taken in that language where the console has it (scenes.py), what is up
  stays as it is. It is kept in a file of the state directory, read as the
  service starts, so the next boot's start-up is already in it.
- Panel care's sweep (sweep_every): when nothing is played (no game
  played, no game's session, no scene playing; a held scene's last frame,
  the saver or a dark panel), the sweep crosses the panel once that often.
  Over a lit picture the picture comes back behind it; a dark panel is lit
  for the sweep alone and goes dark again, without touching the idle clock.
  One that is cut short (a scene, a game, the player's Off) still counts as
  due: it crosses whole once nothing is played, and once only.

A game is played from the moment the launcher accepts its launch until its
session ends, whether or not the game may draw on the panel: the launcher
says so for every session (`game`), and only the launcher may. While one
is, care's sweep waits; one that starts ends a sweep under way, and the
panel shows what it should without it (the launch's loading scene comes
next). The game being played is kept in a marker (a file in the runtime
directory, replaced whole, gone at the next boot), so a restart of the
service during a game still knows it. An end the service could not hear
(it was down) leaves the marker: care's sweep then waits until the
launcher's next game starts and ends, the safe side for the panel.

A scene whose file is not there shows nothing and is said once in the
journal (MissingScene): a console may carry some scenes, or none."""
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import journal
from panel import (CONTRAST_CEILING, FPS, FRAME, ORBIT, Care, DeviceError, Panel, check_contrast, dimmed,
                   shifted, sweep_done, sweep_length, swept)
from preferences import Remembered, keep_language, read_language
from scenes import MissingScene, check_language, load_scene

LOOPS_MAX = 100
SCOPE = re.compile(r"[A-Za-z0-9._:-]{1,64}\Z")
GAME_SCOPE = "game:"   # a session's frames (GameContent): no request names it
BOOT_SCOPE = "boot"
BOOT_SCENES = ("pleaseWait", "startingUp")             # the first one there repeats while the console starts
GREETING_SCOPE = "greeting"
GREETING = (("scene", "mark"), ("hold", "welcome"))    # (kind, scene): in turn; the held one stays welcome_for s
CARE_SCOPE = "care"                                    # panel care's sweep across a dark panel (CareSweep)
GOODBYE_SCOPE = "goodbye"
GOODBYE = "powerOff"                                   # played once as the console turns off; it ends dark
UNKNOWN_GAME = ""   # a game the marker says is played, whose session it does not say: no session is named so

# One step of a sequence of scenes: (kind, name, frames, seconds a held one stays up from its first frame, or None
# for until it is cleared).
Step = Tuple[str, str, bytes, Optional[float]]


def check_scope(scope: object) -> str:
    if not isinstance(scope, str) or not SCOPE.match(scope):
        raise ValueError("bad scope %r" % (scope,))
    if scope.startswith(GAME_SCOPE):
        # A game's frames are its session's: no scene takes their place under that name, and no clear ends them.
        raise ValueError("scope %r is a game session's" % (scope,))
    return scope


class Content:
    """What is up: a scene played `loops` times ("scene"), played over and over until cleared ("repeat", the
    start-up's wait), played once then held ("hold"), or the saver. A held
    scene with `until` ends then (CLOCK_MONOTONIC seconds, moved by nothing), as a played one ends.

    Seven fields, each a different fact of what is shown; grouping some of them
    would only hide them from the reader."""

    def __init__(self, kind: str, name: str, data: bytes, loops: int, now: float, scope: str,
                 until: Optional[float] = None):
        self.kind, self.name, self.data, self.loops, self.start, self.scope = kind, name, data, loops, now, scope
        self.until = until
        self.frames = len(data) // FRAME
        self.index, self.sent, self.dropped, self.first, self.worst = -1, 0, 0, 0.0, 0.0

    def at(self, now: float) -> Tuple[int, bool]:
        """(frame index due now, ended?)."""
        n = int((now - self.start) * FPS)
        if self.kind == "scene":
            return min(n, self.frames * self.loops - 1), n >= self.frames * self.loops
        if self.kind == "hold":
            return min(n, self.frames - 1), self.until is not None and now >= self.until
        return n, False   # "repeat" and the saver: until cleared, or the idle deadline

    def frame(self, n: int) -> bytes:
        n %= self.frames
        return self.data[n * FRAME:(n + 1) * FRAME]


class Session:
    """A game's session as the player knows it: its newest frame, when that frame stops counting, and when the
    panel may take its next picture.

    The rate the hello gives (FPS a second) is the session's, not a frame's: its first picture is up at once,
    each later one when its slot of 1 / FPS comes, the newest then. A clear, an expiry, a scene or the saver
    between two pictures takes the session's frame off the panel at once, and gives it no new first picture."""

    def __init__(self, sid: str):
        self.sid = sid
        self.frame: Optional[bytes] = None
        self.expires: Optional[float] = None
        self.received = self.dropped = 0
        self.next_at: Optional[float] = None   # when the panel may take its next picture; None: at once
        self.waiting = False   # its frame is not up and nothing keeps it away but next_at (Player.tick puts it up)

    def current(self, now: float) -> Optional[bytes]:
        if self.frame is None or (self.expires is not None and now >= self.expires):
            return None
        return self.frame

    def free(self, now: float) -> bool:
        return self.next_at is None or now >= self.next_at

    def presented(self, now: float) -> None:
        """The panel took a picture of the session at `now`. Taken within the slot it was allowed in, the next
        slot follows on from it, so a loop that wakes a little late does not slow the rate; otherwise (the
        first, after a pause, or a sweep's frame on its own clock) the slots start again from `now`."""
        slot = 1.0 / FPS
        last = self.next_at
        self.next_at = (last if last is not None and last <= now < last + slot else now) + slot


class GameContent(Content):
    """A session's newest frame, whatever it is when a frame is due."""

    def __init__(self, session: Session, now: float):
        super().__init__("game", session.sid, session.frame or bytes(FRAME), 1, now, GAME_SCOPE + session.sid)
        self.session = session

    def frame(self, n: int) -> bytes:
        return self.session.frame if self.session.frame is not None else self.data


class CareSweep(Content):
    """Panel care's sweep across a dark panel: a black frame under the sweep, until its rain has left."""

    def __init__(self, now: float):
        super().__init__("care", "sweep", bytes(FRAME), 1, now, CARE_SCOPE)


class Player:
    def __init__(self, panel: Panel, scenes: str, policy: Dict[str, Any], preferences: Any = None,
                 sleep: Callable[[float], None] = time.sleep, *, boot_marker: Optional[str] = None,
                 game_marker: Optional[str] = None, language_file: Optional[str] = None):
        self.panel, self.scenes, self.p, self.sleep = panel, os.path.realpath(scenes), policy, sleep
        self.preferences = preferences or Remembered(policy["contrast"])
        loaded = self.preferences.load()
        self.off, self.known, self.level = loaded["off"], loaded["known"], loaded["contrast"]
        self.kept: Optional[str] = None   # what the last preference change achieved
        self.content: Optional[Content] = None
        self.queue: List[Step] = []              # what follows the content, in its scope, when it ends
        self.session: Optional[Session] = None   # the game's, while it has one
        self.held: Optional[Content] = None      # the held scene a game's frame took the panel from
        self.sweep: Optional[float] = None  # when a decorative sweep began (the content waits under it)
        self.sleeping = False               # the sleep transition is under way
        self.sweep_due = 0.0
        self.started = False                # the first scene starts the idle clock
        self.activity = 0.0
        self.care = Care(policy)
        self.shown: Optional[bytes] = None  # the last frame the panel took, after care
        self.orbit, self.orbit_at, self.sample_at = 0, 0.0, 0.0
        self.sweep_at: Optional[float] = None    # when care's last whole sweep began, or when care began to count
        self.caring: Optional[float] = None      # when care's sweep under way began; none, or another's: None
        self.missing: Set[str] = set()           # scenes found missing, said once each
        # The boot reached the dashboard: kept in a file that lasts until the next boot, when there is one.
        self.boot_marker = boot_marker
        self.greeted = bool(boot_marker) and os.path.exists(boot_marker)
        # The session of the game being played, as the launcher said (`game`), also in a file of this boot.
        self.game_marker = game_marker
        self.playing: Optional[str] = self._game_before()
        # The console's language, as the shell last said it, kept in a file of the state directory when there is one.
        self.language_file = language_file
        self.language: Optional[str] = read_language(language_file)
        self.language_kept = self.language   # what the file holds
        self.slept: Optional[float] = None   # the idle period (its last trusted action) whose sleep sweep has begun

    @property
    def dark_by_choice(self) -> bool:
        """The player turned the display off, or their choice cannot be read."""
        return self.off or not self.known

    # -- Requests
    def play(self, name: object, scope: object, now: float, loops: object = 1) -> Dict[str, Any]:
        """SCENE `loops` times (1..LOOPS_MAX), then dark."""
        if isinstance(loops, bool) or not isinstance(loops, int) or not 1 <= loops <= LOOPS_MAX:
            raise ValueError("loops must be 1..%d" % LOOPS_MAX)
        return self._start("scene", name, scope, now, loops)

    def hold(self, name: object, scope: object, now: float) -> Dict[str, Any]:
        """SCENE once, then its last frame kept up under panel care."""
        return self._start("hold", name, scope, now, 1)

    def _start(self, kind: str, name: object, scope: object, now: float, loops: int) -> Dict[str, Any]:
        scope = check_scope(scope)
        data = self._scene(name)
        if data is None:
            return {"shown": False, "why": "missing"}
        return self._put([(kind, str(name), data, None)], scope, now, loops)

    def _scene(self, name: object) -> Optional[bytes]:
        """The scene's frames, or None when its file is not there (said once a scene); ValueError for a bad name
        or a file that is not whole frames."""
        try:
            return load_scene(self.scenes, name, self.language)
        except MissingScene as missing:
            if name not in self.missing:
                self.missing.add(str(name))
                journal.log("scene %s; nothing is shown for it" % missing)
            return None

    def _steps(self, wanted: Tuple[Tuple[str, str], ...], stands: Optional[float] = None) -> List[Step]:
        """The scenes of a sequence the console has, in order: a missing or unreadable one is left out. A held one
        stays `stands` seconds from its first frame (None: until it is cleared)."""
        steps = []
        for kind, name in wanted:
            try:
                data = self._scene(name)
            except ValueError as bad:
                journal.log("scene %s" % bad)
                continue
            if data is not None:
                steps.append((kind, name, data, stands if kind == "hold" else None))
        return steps

    def _put(self, steps: List[Step], scope: str, now: float, loops: int = 1) -> Dict[str, Any]:
        """The first step up now (`loops` times), the others queued after it in its scope; or why not."""
        why = self._refusal(now)
        if why is not None:
            return {"shown": False, "why": why}
        (kind, name, data, stands), rest = steps[0], steps[1:]
        content = Content(kind, name, data, loops, now, scope, until=None if stands is None else now + stands)
        self.show(content, now)
        self.queue = list(rest)
        journal.log("%s %s (%s%s): %d frames, first frame %.1f ms%s%s" % (
            {"scene": "play", "repeat": "repeat"}.get(kind, "hold"), name, scope, ", " + self.language if self.language else "",
            content.frames, content.first * 1000, "" if stands is None else ", up for %g s" % stands,
            "; then " + ", ".join(step[1] for step in rest) if rest else ""))
        return {"shown": True}

    def _follow(self, c: Content, now: float) -> bool:
        """`c` ended: the scene queued after it takes the panel, in its scope. False when none is, or none may."""
        if not self.queue or self._refusal(now) is not None:
            return False
        (kind, name, data, stands), rest = self.queue[0], self.queue[1:]
        journal.log("end %s (%s): %d frames sent, %d dropped; %s follows%s" % (
            c.name, c.scope, c.sent, c.dropped, name, "" if stands is None else ", up for %g s" % stands))
        self.show(Content(kind, name, data, 1, now, c.scope, until=None if stands is None else now + stands), now)
        self.queue = rest
        return True

    # -- The console's own moments
    def start_up(self, now: float) -> Dict[str, Any]:
        """The console is starting: the first of BOOT_SCENES it has, played over and over under BOOT_SCOPE until
        `dashboard`, so its animation keeps moving while the console starts (held, it would stop on its last
        frame), bounded by the idle deadline it starts. Nothing once this boot has reached the dashboard."""
        if self.greeted:
            return {"shown": False, "why": "done"}
        steps = self._steps(tuple(("repeat", name) for name in BOOT_SCENES))
        if not steps:
            return {"shown": False, "why": "missing"}
        return self._put(steps[:1], BOOT_SCOPE, now)

    def dashboard(self, now: float) -> Dict[str, Any]:
        """The dashboard is on the TV. The first time in a boot the start-up's scene goes, the idle clock starts
        again and GREETING plays unless another scene or game took over. Later calls do nothing."""
        if self.greeted:
            return {"shown": False, "why": "done"}
        self.greeted = True
        self._mark_greeted()
        # A retry can arrive after launch or during the farewell. Consume
        # it for this boot, without replacing newer content or waking it.
        if (self.playing is not None or self.session is not None
                or (self.content is not None and self.content.scope != BOOT_SCOPE)):
            self.clear(BOOT_SCOPE, now)
            return {"shown": False, "why": "done"}
        self.note_activity(now)
        replaces = self.content is not None and self.content.scope == BOOT_SCOPE
        steps = self._steps(GREETING, stands=self.p["welcome_for"])
        reply = self._put(steps, GREETING_SCOPE, now) if steps else {"shown": False, "why": "missing"}
        if not (reply["shown"] and replaces):
            self.clear(BOOT_SCOPE, now)   # it goes all the same; the greeting took its place without a dark frame
        return reply

    def goodbye(self, now: float) -> Dict[str, Any]:
        """The console is turning off: GOODBYE once under GOODBYE_SCOPE, in the console's language, in place of
        whatever is up; it ends dark. Not when the player turned the display off or their choice cannot be read."""
        if self.dark_by_choice:
            return {"shown": False, "why": "off" if self.off else "preferences_unknown"}
        steps = self._steps((("scene", GOODBYE),))
        if not steps:
            return {"shown": False, "why": "missing"}
        self.note_activity(now)   # the player's own act: shown also on a panel gone to sleep
        return self._put(steps, GOODBYE_SCOPE, now)

    def _mark_greeted(self) -> None:
        if not self.boot_marker:
            return
        try:
            os.close(os.open(self.boot_marker, os.O_WRONLY | os.O_CREAT | os.O_CLOEXEC, 0o644))
        except OSError as error:
            journal.log("dashboard: %s could not be written (%s): a restart of the service in this boot would hold "
                        "the start-up's scene again" % (self.boot_marker, error.strerror))

    def _refusal(self, now: float) -> Optional[str]:
        """Why a new scene is not shown now, or None."""
        if self.dark_by_choice:
            return "off" if self.off else "preferences_unknown"
        if self.started and now >= self.deadlines()[0]:
            return "asleep"
        if self.content is not None and self.content.kind == "saver":
            return "saver"
        return None

    def clear(self, scope: object, now: float) -> Dict[str, Any]:
        scope = check_scope(scope)
        if self.content is None or self.content.scope != scope:
            if self.held is not None and self.held.scope == scope:
                self.held = None
                return {"cleared": True}
            return {"cleared": False}
        self.end("clear")
        self._game_again(now)
        return {"cleared": True}

    def set_language(self, value: object, now: float) -> Dict[str, Any]:
        """The console's language, from the shell: the scenes asked for from now on are taken in it where the
        console has them; what is up stays as it is. Kept for the next start; written only when it changes."""
        language = check_language(value)
        if language != self.language:
            journal.log("language: %s; the scenes asked for from now on follow it" % language)
        self.language = language
        if language != self.language_kept:
            if keep_language(self.language_file, language) == "kept":
                self.language_kept = language
            else:
                journal.log("language: not kept; the next start shows the scenes in %s" % (self.language_kept or
                                                                                            "their own files"))
        return {"language": language, "kept": "kept" if language == self.language_kept else "not_kept"}

    def user_off(self, now: float) -> Dict[str, Any]:
        self.off, self.held = True, None
        try:
            if self.content is not None or self.panel.state != "off":
                self.end("off")
        finally:
            self.kept = self.preferences.save(True, self.level)
        return {"kept": self.kept}

    def enable(self, now: float) -> Dict[str, Any]:
        self.off, self.known = False, True
        self.kept = self.preferences.save(False, self.level)
        self.note_activity(now)
        self._game_again(now)
        return {"kept": self.kept}

    def note_activity(self, now: float) -> Dict[str, Any]:
        self.activity, self.sleeping, self.started = now, False, True
        if self.content is not None and self.content.kind == "saver":
            self.end("activity")
        return {}

    def player_acted(self, now: float) -> Dict[str, Any]:
        """The player acted (a key in Home, a press during a game). A game's standing frame stays until replaced
        (docs/front-display.md); sleep is care, not a replacement, so a panel that slept shows it again."""
        self.note_activity(now)
        self._game_again(now)
        return {}

    def set_level(self, value: object, now: float) -> Dict[str, Any]:
        level = check_contrast(value)
        self.level = level
        self.kept = self.preferences.save(self.off, level)
        if self.panel.state == "on":
            self.panel.set_contrast(self.target_contrast(now))
        return {"kept": self.kept}

    def request_sweep(self, now: float) -> Dict[str, Any]:
        """Decoration: it never wakes the panel, never moves the idle clock, and gives way to sleep."""
        sleep_from, _ = self.deadlines()
        if self.panel.state != "on" or self.content is None:
            return {"swept": False, "why": "dark"}
        if self.sweep is not None or self.content.kind == "care":
            return {"swept": False, "why": "busy"}
        if self.sleeping or now + sweep_length(self.p["sweep_time"]) > sleep_from:
            return {"swept": False, "why": "asleep"}
        self.sweep = now
        return {"swept": True}

    # -- A game played (from the launcher, whatever the game may draw)
    def game(self, sid: object, active: object, now: float) -> Dict[str, Any]:
        """The launcher's word on session `sid`: its game is played (`active`, from the launch's acceptance) or
        over (its session's end). A start ends care's sweep if one is under way; an end names its session, so a
        late one from an earlier launch leaves a later game played. {"game": the session played, or None}."""
        sid = check_scope(sid)
        if not isinstance(active, bool):
            raise ValueError("active must be true or false")
        if active:
            if self.playing != sid:
                journal.log("game: session %s is played; care's sweep waits until it ends" % sid)
            self.playing = sid
            self._keep_game()   # also when said again (a launcher that adopted the session): a marker it lacked
            self._stop_sweep(now)
        elif self.playing in (sid, UNKNOWN_GAME):
            self.playing = None
            journal.log("game: session %s is over" % sid)
            self._keep_game()
        return {"game": self.playing}

    def _stop_sweep(self, now: float) -> None:
        """A game starts: a sweep under way ends now. Across a dark panel the panel goes dark again; over a
        picture, the picture takes up where it waited (as when a sweep ends, `_advance`)."""
        c = self.content
        if c is not None and c.kind == "care":
            self.end("game")
        elif c is not None and self.sweep is not None:
            c.start += now - self.sweep
            self.sweep = self.caring = None

    def _game_before(self) -> Optional[str]:
        """The session an earlier run of the service in this boot was told is played, from the marker; None
        without one. A marker that cannot be read still stands for a game (UNKNOWN_GAME): the next start
        replaces it, and any end clears it."""
        if not self.game_marker:
            return None
        try:
            with open(self.game_marker, "rb") as f:
                return check_scope(f.read(128).decode("ascii").strip())
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            journal.log("game: %s cannot be read (%s); taken as a game played" % (self.game_marker, error))
            return UNKNOWN_GAME

    def _keep_game(self) -> None:
        """The game played, in its marker: written whole (a temporary file, then a rename) or removed. The
        runtime directory is memory and goes at the next boot, so nothing is synced. A marker that cannot be
        written is said: a restart of the service during that game would not know it."""
        if not self.game_marker:
            return
        try:
            if self.playing is None:
                try:
                    os.unlink(self.game_marker)
                except FileNotFoundError:
                    pass
                return
            part = self.game_marker + ".part"
            fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o644)
            try:
                body = (self.playing + "\n").encode("ascii")
                if os.write(fd, body) != len(body):
                    raise OSError("short write")
            finally:
                os.close(fd)
            os.rename(part, self.game_marker)
        except OSError as error:
            journal.log("game: %s could not be %s (%s): a restart of the service would %s" % (
                self.game_marker, "removed" if self.playing is None else "written", error,
                "still take a game as played" if self.playing is None else "not know this game"))

    # -- A game's session (games.py)
    def session_open(self, sid: str, now: float) -> None:
        """A new session; the one before, if any, ends first."""
        if self.session is not None:
            self.session_close(self.session.sid, now)
        self.session = Session(sid)

    def session_close(self, sid: str, now: float) -> bool:
        session = self.session
        if session is None or session.sid != sid:
            return False
        self.session = None
        journal.log("session %s: %d frames received, %d not shown" % (sid, session.received, session.dropped))
        if self.content is not None and self.content.kind == "game":
            self._game_gone("session end", now)
        return True

    def game_frame(self, sid: str, frame: bytes, expiry: float, now: float) -> bool:
        """The session's newest frame (FRAME bytes), standing for `expiry` seconds (0: until replaced).
        True when it is up or will be at the next step; it is never said whether it was seen."""
        session = self.session
        if session is None or session.sid != sid or len(frame) != FRAME:
            return False
        session.frame, session.expires = frame, (now + expiry if expiry > 0 else None)
        session.received += 1
        c = self.content
        if c is not None and c.kind == "game":
            return True   # tick draws the newest when its slot comes
        if c is not None and c.kind in ("scene", "saver") or self._refusal(now) is not None:
            # a scene the system plays ends first; the saver, sleep and the player's Off keep it away
            session.dropped += 1
            session.waiting = False
            return False
        self._game_up(now)
        return True

    def game_clear(self, sid: str, now: float) -> bool:
        """The game's frame goes at once, and a picture waiting for its slot with it; the slots stay the
        session's."""
        session = self.session
        if session is None or session.sid != sid:
            return False
        session.frame = session.expires = None
        session.waiting = False
        if self.content is not None and self.content.kind == "game":
            self._game_gone("game clear", now)
        return True

    def _game_up(self, now: float) -> None:
        """The session's frame takes the panel, from nothing or from a held scene (kept, to come back when the
        frame goes): now if its slot has come, else when it comes (`waiting`, tick). The caller has checked that
        nothing keeps it away."""
        s, c = self.session, self.content
        if s is None:
            return
        if not s.free(now):
            s.waiting = True
            return
        s.waiting = False
        if c is not None and c.kind == "hold":
            self.held = c
        self.show(GameContent(s, now), now)
        s.presented(now)
        journal.log("session %s: its frames are up" % s.sid)

    def _game_gone(self, why: str, now: float) -> None:
        """The game's frame goes: the held scene's last frame comes back, not played again, or nothing."""
        held, self.held = self.held, None
        # A held scene with an end (the welcome) comes back only before it.
        if held is not None and (held.until is None or now < held.until) and self._refusal(now) is None:
            back = Content("hold", held.name, held.data, 1, now - held.frames / FPS, held.scope, until=held.until)
            self.show(back, now)
            journal.log("%s: %s (%s) back on its last frame" % (why, held.name, held.scope))
            return
        self.end(why)

    def _game_again(self, now: float) -> None:
        """After a system scene ends, a session's standing frame takes the panel again (at its slot)."""
        s = self.session
        if s is not None and s.current(now) is not None and self.content is None and self._refusal(now) is None:
            self._game_up(now)

    def _game_waits(self, now: float) -> bool:
        """A session's frame waiting for its slot (`Session.waiting`) is put up when the slot comes; one that
        expired, or that something now keeps away (a scene, the saver, sleep, the player's Off), is no longer
        owed: what brings a standing frame back then is the end of that scene, enable or the player's action.
        True when the frame was put up."""
        s, c = self.session, self.content
        if s is None or not s.waiting:
            return False
        if s.current(now) is None or self._refusal(now) is not None or (c is not None and c.kind != "hold"):
            s.waiting = False
            return False
        if not s.free(now):
            return False
        self._game_up(now)
        return True

    def status(self, now: float) -> Dict[str, Any]:
        c = self.content
        return {
            "display": self.panel.state, "contrast": self.panel.contrast, "level": self.level,
            "off": self.off, "preferences": "known" if self.known else "unknown", "kept": self.kept,
            "content": None if c is None else {"kind": c.kind, "scene": c.name, "scope": c.scope,
                                                "frame": c.index + 1, "frames": c.frames},
            "idle": round(now - self.activity, 3) if self.started else None,
            "asleep": self.sleeping, "static_image": self.care.static_image(now),
            "region_pixels": self.care.count, "ceiling": CONTRAST_CEILING,
            "session": None if self.session is None else {"id": self.session.sid, "received": self.session.received,
                                                          "not_shown": self.session.dropped},
            "game": self.playing, "language": self.language,
        }

    def deadlines(self) -> Tuple[float, float]:
        """(start of the sleep transition, AEh), both fixed by the last trusted action and moved by nothing else."""
        off_at = self.activity + self.p["off_after"]
        return off_at - (sweep_length(self.p["sweep_time"]) if self.p["sleep_sweep"] else 0.0), off_at

    def target_contrast(self, now: float) -> int:
        """The player's level, dimmed after dim_after towards dim_contrast; never above the player's level."""
        p, idle = self.p, now - self.activity
        low = min(p["dim_contrast"], self.level)
        if idle < p["dim_after"]:
            return self.level
        k = min(1.0, (idle - p["dim_after"]) / p["dim_ramp"]) if p["dim_ramp"] > 0 else 1.0
        return max(low, round(self.level + (low - self.level) * k))

    # -- Output
    def show(self, content: Content, now: float) -> None:
        """Only the first scene starts the clock: scene traffic cannot renew it, and care's sweep never does.
        What was queued after the content before goes (the caller queues what follows this one)."""
        if not self.started and content.kind != "care":
            self.activity, self.started = now, True
        n = content.at(now)[0]   # 0 for what starts now; a held scene put back starts on its last frame
        first = content.frame(n)
        region = self.care.region()
        if region:
            first = dimmed(first, region, self.p["region_dim"])
        t0 = time.monotonic()
        if self.panel.state == "on":
            self.panel.set_contrast(self.target_contrast(now))
            self.panel.frame(first)
        else:
            self.panel.wake(first, self.target_contrast(now))
        content.first, content.index, content.sent = time.monotonic() - t0, n, 1
        self.content, self.sweep, self.caring, self.shown, self.orbit, self.queue = content, None, None, first, 0, []

    def end(self, why: str) -> None:
        """Stop what is up (first, so nothing more is sent), and what was queued after it; then turn the panel
        off."""
        c, self.content, self.sweep, self.shown, self.sleeping = self.content, None, None, None, False
        self.queue, self.caring = [], None
        self.care.reset(0.0)
        if c is not None:
            journal.log("%s %s (%s): %d frames sent, %d dropped, first %.1f ms, slowest after it %.1f ms"
                        % (why, c.name, c.scope, c.sent, c.dropped, c.first * 1000, c.worst * 1000))
        self.panel.off()

    def tick(self, now: float) -> None:
        """One step of what is up: the deadlines, the content's next frame, care, decoration; on a dark panel,
        care's sweep or the sleep sweep when one is due."""
        if self._game_waits(now):
            return
        c = self.content
        if c is None and self.panel.state == "off":
            if self._care_due(now):
                journal.log("care: the sweep across the dark panel (every %g s)" % self.p["sweep_every"])
                self.show(CareSweep(now), now)
                self.caring = now
            elif self._sleep_sweep_due(now):
                # On the sleep transition's clock, as over a picture: the sweep ends at the idle deadline.
                sleep_from = self.deadlines()[0]
                self.slept = self.activity
                journal.log("sleep: %.1f s without activity, the sweep across the dark panel" % (now - self.activity))
                self.show(CareSweep(sleep_from), now)
            return
        if self.panel.state != "on" or c is None:
            return
        if c.kind == "care":
            self._care_step(c, now)
            return
        sleep_from, off_at = self.deadlines()
        if now >= off_at:
            self.end("sleep")
            return
        if now >= sleep_from and not self.sleeping:
            self.sleeping, self.slept = True, self.activity
            journal.log("sleep: %.1f s without activity, sweeping to dark" % (now - self.activity))
        self.panel.set_contrast(self.target_contrast(now))
        s = self.session if c.kind == "game" else None
        if s is not None and s.current(now) is None:
            self._game_gone("expired", now)
            return
        if not self._advance(c, now):
            return
        if s is not None and not s.free(now):
            # A sweep over a game still carries its pixels. An incoming frame cannot advance either
            # picture before the session's next slot. Expiry and the idle deadline were checked above.
            return
        source = c.frame(c.index)
        if self._watch(c, source, now):
            return
        if self.send(self._decorated(c, self._cared(c, source, now), now, sleep_from)) and s is not None:
            s.presented(now)

    def _advance(self, c: Content, now: float) -> bool:
        """Move the content to the frame due now (it waits under a sweep). False when it ended."""
        if self.sweep is not None and (self.sleeping or sweep_done(now - self.sweep, self.p["sweep_time"])):
            c.start += now - self.sweep
            if not self.sleeping:
                self._care_crossed()
            self.sweep = self.caring = None
        if self.sweep is None:
            n, ended = c.at(now)
            if ended:
                if not self._follow(c, now):
                    self.end("end")
                    self._game_again(now)
                return False
            if n > c.index + 1 and c.kind != "game":   # a game's frame is drawn when a new one is there, not each slot
                c.dropped += n - c.index - 1
            c.index = n
        return True

    def _watch(self, c: Content, source: bytes, now: float) -> bool:
        """Sample the content's own frame for care, also under a sweep; a static image gives way to the
        saver. True when the content was replaced or ended."""
        if now < self.sample_at:
            return False
        self.care.sample(source, now)
        self.sample_at = now + self.p["sample_every"]
        if not (self.care.static_image(now) and c.kind != "saver" and self.p["saver"] and not self.sleeping):
            return False
        try:
            data = load_scene(self.scenes, self.p["saver"], self.language)
        except ValueError as error:
            journal.log("saver: %s, turning off" % error)
            self.end("missing saver")
            return True
        journal.log("static image for %.0f s: saver %s" % (self.p["static_after"], self.p["saver"]))
        self.show(Content("saver", self.p["saver"], data, 1, now, c.scope), now)
        return True

    def _cared(self, c: Content, frame: bytes, now: float) -> bytes:
        """The frame with its static region dimmed and, while something is static, moved round its orbit."""
        region = self.care.region()
        if region:
            frame = dimmed(frame, region, self.p["region_dim"])
        if self.p["shift_every"] > 0 and c.kind != "saver" and (region or self.care.static_image(now)):
            if now - self.orbit_at >= self.p["shift_every"]:
                self.orbit, self.orbit_at = (self.orbit + 1) % len(ORBIT), now
            moved = shifted(frame, *ORBIT[self.orbit])
            return moved if moved is not None else frame
        self.orbit = 0
        return frame

    def _decorated(self, c: Content, frame: bytes, now: float, sleep_from: float) -> bytes:
        """The frame under the sleep sweep or a decorative one, on their own clock."""
        p = self.p
        if (not self.sleeping and self.sweep is None and now + sweep_length(p["sweep_time"]) <= sleep_from
                and self._care_due(now)):
            self.sweep = self.caring = now
        if self.sleeping:
            # Sleep follows the moving scene; a held frame sweeps from the start of the transition.
            anchor = sleep_from if c.kind == "hold" else c.start
            self.sweep_due = anchor + (int((now - anchor) * FPS) + 1) / FPS
            return swept(frame, now - sleep_from, p["sweep_time"], restore=False)
        if self.sweep is not None:
            self.sweep_due = self.sweep + (int((now - self.sweep) * FPS) + 1) / FPS
            return swept(frame, now - self.sweep, p["sweep_time"], restore=True)
        return frame

    def _care_due(self, now: float) -> bool:
        """Panel care's sweep is due: sweep_every seconds since the last that crossed (or since care began to count), and
        nothing is played: no game played (`game`, whatever it may draw), no game's session, no scene playing (a
        held scene's last frame, the saver or nothing is up), and no Off of the player's."""
        every = self.p["sweep_every"]
        if not every:
            return False
        if self.sweep_at is None:
            self.sweep_at = now
            return False
        if now - self.sweep_at < every or self.dark_by_choice:
            return False
        if self.playing is not None or self.session is not None:
            return False
        c = self.content
        return c is None or c.kind == "saver" or (c.kind == "hold" and c.index >= c.frames - 1)

    def _care_crossed(self) -> None:
        """A sweep has crossed the whole panel. Only care's own counts, and only now: one that a scene, a game or
        Off cut short is still due, once, and the next is sweep_every after the start of the one that crossed."""
        if self.caring is not None:
            self.sweep_at = self.caring

    def _sleep_sweep_due(self, now: float) -> bool:
        """The sleep sweep across a dark panel is due: between the start of the sleep transition and the idle
        deadline (deadlines), once an idle period, and nothing is played: no game played (`game`, whatever it may
        draw), no game's session, and no Off of the player's. A deadline already past is not swept again."""
        if not self.p["sleep_sweep"] or not self.started or self.slept == self.activity:
            return False
        sleep_from, off_at = self.deadlines()
        return (sleep_from <= now < off_at and not self.dark_by_choice and self.playing is None
                and self.session is None)

    def _care_step(self, c: Content, now: float) -> None:
        """Care's sweep across the dark panel, on its own clock; dark again once its rain has left."""
        t = now - c.start
        if sweep_done(t, self.p["sweep_time"]):
            self._care_crossed()
            self.end("care")
            return
        self.sweep_due = c.start + (int(t * FPS) + 1) / FPS
        self.send(swept(c.data, t, self.p["sweep_time"], restore=True))

    def send(self, frame: bytes) -> bool:
        """The frame to the panel unless it is already what it shows; True when it was written."""
        if frame == self.shown:
            return False
        t0 = time.monotonic()
        self.panel.frame(frame)
        if self.content is not None:
            self.content.worst = max(self.content.worst, time.monotonic() - t0)
            self.content.sent += 1
        self.shown = frame
        return True

    def timeout(self, now: float) -> float:
        """Seconds until the loop has something to do: the next frame, a sweep's next step or a deadline."""
        c, s = self.content, self.session
        # A session's frame waiting for its slot, on a dark panel too (_game_waits).
        owed = s.next_at - now if s is not None and s.waiting and s.next_at is not None else None
        if self.panel.state != "on" or c is None:
            # A dark panel: woken in time for the sleep sweep's start (_sleep_sweep_due), else every half second.
            sleep_from = self.deadlines()[0]
            wait = 0.5
            if self.p["sleep_sweep"] and self.started and self.slept != self.activity and now < sleep_from:
                wait = min(0.5, sleep_from - now)
            return max(0.0, wait if owed is None else min(wait, owed))
        if c.kind == "care":
            return max(0.0, self.sweep_due - now)   # its own clock: the idle deadlines are past on a dark panel
        sweeping = self.sweep is not None or self.sleeping
        if s is not None and c.kind == "game":
            # Wait for the next slot even if a sweep was due sooner. Once free, follow the sweep's
            # clock or check for care and dimming. An expiry can always take the picture down sooner.
            if s.next_at is not None and s.next_at > now:
                wait = s.next_at - now
            else:
                wait = self.sweep_due - now if sweeping else 0.1
            if s.expires is not None:
                wait = min(wait, s.expires - now)
        elif sweeping:
            wait = self.sweep_due - now
        elif c.kind != "hold" or c.index < c.frames - 1:
            # A held scene is played like any other until its last frame, which then stays up.
            wait = min(c.start + (c.index + 1) / FPS - now, 0.1)
        else:
            wait = 0.1
        if c.until is not None:
            wait = min(wait, c.until - now)
        if owed is not None:
            wait = min(wait, owed)   # over a held scene
        sleep_from, off_at = self.deadlines()
        for deadline in (off_at,) if self.sleeping else (sleep_from, off_at):
            wait = min(wait, deadline - now)
        return max(0.0, wait)

    def fail(self, error: Exception) -> bool:
        """A device error: stop playback first, say the panel's state is unknown, then try a bounded number of
        times to bring it to a known dark state (unlock and AEh). True when that went through.

        This waits in the service's loop: 0.35 s in all with the defaults, at most
        policy.RETRY_TOTAL_MAX for any accepted policy; nothing is answered meanwhile."""
        self.content = self.sweep = self.shown = None
        self.panel.state = "unknown"
        journal.log("device error: %s; playback stopped, panel state unknown" % error)
        delay = self.p["retry_delay"]
        for attempt in range(1, self.p["retries"] + 1):
            self.sleep(delay)
            delay *= 2
            try:
                self.panel.off()
            except DeviceError as again:
                journal.log("recovery attempt %d failed: %s" % (attempt, again))
                continue
            journal.log("panel dark after %d attempt(s): recovered" % attempt)
            return True
        journal.log("panel state unknown after %d attempts" % self.p["retries"])
        return False
