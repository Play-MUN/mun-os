#!/usr/bin/env python3
"""Behaviour regressions of MUN Shell's MUN Shape code, on the real binary.

    python3 tests/behaviour.py BUILD_DIR/mun-shell [--work DIR] [--only NAME] [--platform eglfs] [--timing record]

Every case runs the compiled shell with one of tests/scenes/ in place of its
Main.qml (MUN_SHELL_QML_DIR), offscreen with the software renderer: the
scene uses the shell's own QML module, its Shape controller and loader, its
CardClient, its arc and panel. The card service's exports are made here as
the service makes them (the card tool's checker, the accepted files and the
normalised document bound to the insertion), and a stand-in for the card
service speaks its socket protocol where a case needs the card's record to
come from CardClient. The cases:

- card: a card window that does not decode (a well-formed PNG whose image
  data ends early, which the checker accepts) leaves MUN's object whole, no
  outline and no light, keeps the palette and the sounds, and its light
  reaches no ambient; likewise a cover that stands in for the window; a
  good window is the control. A result that comes after a newer card is
  dropped.
- cue: the insertion cue is due only for a card that arrived while the shell
  was watching, however long its copy takes: not for a card found at start
  whose copy ends later, nor after a restart, nor twice for one insertion
  (the runtime directory's marker), nor after a reconnection; a card taking
  over from another is greeted.
- frames: a message from the card service whose line, newline included, is
  exactly the most the protocol allows (src/lineframes.h) is taken, two-byte
  characters and all; one byte more and the shell drops the connection and
  asks again, taking nothing from that line.
- surfaces: the dressed arc and panel with the two samples and a palette at
  the contrast rule's limit, over a white and a black world, on Home, with
  the panel's options focused and back on Home: text on every dressed plate
  keeps 4.5:1, the focused option's frame 3:1 and its text 4.5:1, measured
  on the grabbed frames; the arc then shows no chosen bar, so the panel's
  option is the only focus. Also mid-transition, at points of every plan.
- presence: Shape's phases and the reasons it leaves, a result held while
  it leaves, lent colours (controller.qml).
- world: ShapeWorld alone (world.qml): its detail within the budget, its
  frames in motion, still and at rest, a still world set whole at once
  (shown, not the empty frame before it), every option the samples do not
  use (a swaying layer, an orbit, a pulsing light added, a still one), its
  steps down, a layer that does not decode.
- memory: what a world takes at its peak, the shell's own resident memory
  measured (wait4) against the engine's estimate at 1080p and 1440p, for
  worlds that keep every limit but scale large or decode larger, and a
  sample stepped down to still; how the extreme ones look.
- boot: the start-up as the first start of a boot plays it (boot.qml), the
  shell's own Main.qml against stand-ins for the card service and the
  launcher: with both answering at once, "A Skip" shows and A ends it while
  another key does nothing; with them answering late, nothing skips it, the
  LED waits for them once the picture has faded and Home follows them; with
  neither, Home comes after its 20 s; with the interface sounds off its
  clock runs from the start; with a sound device expected
  (MUN_SHELL_SOUND_WAIT) that never comes, the LED breathes until the
  wait is over, then the picture runs on its own and the journal says so;
  a sound device that is not there is said once, however often it is tried;
  every time, standby from the first frame (the LED lit at once, as the
  system's standby picture has it) until the start-up begins.
- home: the shell's own Main.qml (home.qml) against stand-ins for the card
  service and the launcher: an arrival, dialogs, a return, removal, Eject
  safely confirmed and refused, another card, the player's choices, a
  defective world, Settings; and, with the options focused, a package that
  arrives late, Eject safely, a changed choice and another card, frame by
  frame (a dressed entry whole on every frame); an arrival after Settings
  or a dialog only once Home is wholly on screen; the card object, for
  packages with only their card block (an organic outline and a card's),
  with a world, and with a window that does not decode, each window found
  on screen by its own colour; idle dimming and the key that wakes it.
  Three ways, each required: the previous design on the software renderer
  (the reference), the orbital design on the software renderer (marked
  orbital-sw/, as the virtual console draws it) and through OpenGL
  (orbital-gl/: Xvfb, or a board's GPU with --platform eglfs; without Xvfb
  it fails). Every case first requires the design and renderer it asked
  for, its ten menu entries and its card object to be found. Steps and the
  stand-ins' events follow the shell's states (a step waits for its state,
  a service for the scene's line), each within a limit that fails the
  case; durations are judged or recorded (--timing).
- motion: the MUN Shape motion player alone (motion.qml; format
  mun-shape/1.1, draft), with each of its two ways of drawing (cpu: one
  image composed off the GUI thread; graph: a scene graph node per thing):
  as what it draws grows while it is on screen (particles appearing), it
  keeps drawing and the shell keeps running; a still frame of the same
  package matches between the two within measured bounds; a plant bends
  from its foot in its bands, alike both ways; a reaction to Play in focus
  takes the character along its path to the path's end.
- paths: the two drawing paths (paths.qml), the software renderer and
  OpenGL (an X server from Xvfb, Mesa's llvmpipe): each says in the journal
  which renderer and which clock it took, and the same still screen (Home's
  network, objects loaded after a change, the panel's surface and shadow, a
  chosen entry's bar, glow and knob) matches between them within measured
  bounds. With --platform eglfs, OpenGL is the board's own GPU; without
  Xvfb elsewhere it fails.
- settings: the player's settings file (settings.qml): a damaged file reads
  as the defaults and the next choice writes a valid one; a value outside
  the allowed set reads as its default; a change replaces the file whole (a
  new file renamed over the old one) and a temporary file left by an
  interrupted write is ignored; Reset settings keeps the language alone.
  And what the shell tells the front display's service (frontdisplay.qml,
  against a stand-in): the console's language at the start, ahead of a
  dashboard told at once, and again at each change of the language alone.

Linux, with the shell's run-time libraries (the image's). The image build
runs this after compiling the shell (os/mkosi/mkosi.build.chroot); exit
status 1 if any expectation fails. --work keeps the scenes, logs, grabs and
the measurements (report.json) there.
"""
import argparse
import base64
import contextlib
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tools" / "mun-card"))
sys.path.insert(0, str(HERE))

import home_games  # noqa: E402
from mun_card import shape, shapetools  # noqa: E402
from mun_card.source import DirectorySource  # noqa: E402

SAMPLES = REPO / "examples" / "shape"
TEXT_RATIO, FOCUS_RATIO = shape.TEXT_RATIO, shape.FOCUS_RATIO

# A palette at the contrast rule's limit: over the worst world its entries
# (paper) keep 4.50:1 and 3.01:1, its bands (glass at 0.961) 4.51:1 and
# 3.02:1 (tests/test_shape.py checks it with the checker).
EDGE = {
    "format": "mun-shape/1",
    "palette": {"light": "#EEF3E6", "mid": "#8FA07A", "deep": "#26301C",
                "plate": "#858D79", "text": "#1F1C19", "accent": "#6F1C12"},
    "surfaces": {"entries": {"material": "paper"}, "panel": {"material": "solid"}},
}


# ---------------------------------------------------------------- fixtures

def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def short_png() -> bytes:
    """A 1x1 PNG, every chunk and CRC right, whose zlib stream ends after its
    header: the checker's structural reading accepts it; decoding fails."""
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", b"\x78\x9c") + _chunk(b"IEND", b"")


def png(width: int, height: int, rows: list, depth: int = 8, colour: int = 2, palette: list = None) -> bytes:
    """A PNG of any depth and colour type the checker takes: `rows` are each
    row's bytes (unfiltered), `palette` the colours of type 3."""
    header = struct.pack(">IIBBBBB", width, height, depth, colour, 0, 0, 0)
    body = _chunk(b"IHDR", header)
    if palette:
        body += _chunk(b"PLTE", b"".join(bytes(c) for c in palette))
    data = zlib.compress(b"".join(b"\x00" + row for row in rows), 9)
    return b"\x89PNG\r\n\x1a\n" + body + _chunk(b"IDAT", data) + _chunk(b"IEND", b"")


def tone(seconds: float) -> bytes:
    frames = []
    for i in range(int(48000 * seconds)):
        value = 6000 if (i // 60) % 2 else -6000
        frames.append((value, value))
    return shapetools.encode_wav(frames)


def write_package(folder: Path, document: dict, files: dict) -> Path:
    folder.mkdir(parents=True)
    (folder / "shape.json").write_text(json.dumps(document), encoding="utf-8")
    for relative, data in files.items():
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_bytes(data)
    return folder


def export(root: Path, insertion: str, package: Path) -> dict:
    """The card service's export of `package` for `insertion`, and its record."""
    result = shape.check_package(DirectorySource(package))
    assert result.shape is not None, (package, result.to_dict())
    target = root / f"{insertion}.1"
    target.mkdir(parents=True)
    for relative in result.files:
        (target / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(package / relative, target / relative)
    document = dict(result.shape, insertion=insertion, version="1.0.0")
    (target / shape.MANIFEST).write_text(json.dumps(document, allow_nan=False) + "\n", encoding="utf-8")
    return {"state": result.state, "insertion": insertion, "version": "1.0.0", "path": str(target)}


def record(insertion: str, shape_record, slot: str = "c1", active: bool = True, cover: bytes = b"") -> dict:
    """A card service record of a valid card."""
    info = {"title": "Test", "id": "mun.test", "version": "1.0.0"}
    if cover:
        info["cover_data"] = base64.b64encode(cover).decode("ascii")
    return {"slot": slot, "insertion": insertion, "device": "vdb", "serial": "MUN-TEST",
            "state": "valid" if active else "waiting", "active": active, "info": info if active else None,
            "error": None, "shape": shape_record}


def insertion(number: int) -> str:
    return f"{number:016x}"


# ------------------------------------------------------------------ running

class Shell:
    def __init__(self, binary: Path, work: Path, platform: str = "offscreen"):
        self.binary, self.work, self.platform = binary, work, platform
        self.peak_kib = {}   # each run's peak resident memory (the kernel's ru_maxrss), by name

    def run(self, name: str, scene: str, config: dict, runtime: Path = None, socket_path: Path = None,
            exports: Path = None, timeout: float = 90, launcher: Path = None, settings: str = "",
            scale: float = 1, display: str = None, software: bool = False, design: str = None,
            watch=None, env: dict = None, kill_when=None) -> str:
        """Runs the shell with `scene` and returns its output. `env` adds
        to (or replaces in) its environment. `kill_when`, asked every 2 ms
        while the shell runs: once true, the shell is killed (SIGKILL, as a
        crash: nothing of its own runs) and the output ends "(killed)". `scale` is the
        display's device pixels per canvas pixel (4/3: 2560x1440). With an X
        `display` it draws there through OpenGL (xcb) instead of offscreen
        with the software renderer; `software` keeps that renderer on a
        board's display too. `design` ("orbital" or "previous") chooses
        Home's design (MUN_SHELL_DESIGN); none: the shell's own. `watch` is
        called with each line of the output as it is written, while the
        shell runs (the stand-in services follow the scene by it)."""
        case = self.work / name
        qml = case / "qml"
        qml.mkdir(parents=True, exist_ok=True)
        text = (HERE / "scenes" / scene).read_text(encoding="utf-8")
        (qml / "Main.qml").write_text(text.replace("CONFIG", json.dumps(config)), encoding="utf-8")
        runtime = runtime or case / "runtime"
        runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        state = case / "state"
        state.mkdir(parents=True, exist_ok=True)
        # None: the caller wrote the file itself.
        if isinstance(settings, bytes):
            (state / "settings.ini").write_bytes(settings)
        elif settings is not None:
            (state / "settings.ini").write_text(settings, encoding="utf-8")
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                           QT_SCALE_FACTOR=repr(scale),
                           QT_FORCE_STDERR_LOGGING="1", LANG="C.UTF-8", HOME=str(case / "home"),
                           XDG_CONFIG_HOME=str(case / "config"), XDG_RUNTIME_DIR=str(runtime),
                           MUN_SHELL_QML_DIR=str(qml), MUN_SHAPE_ROOT=str(exports or self.work / "exports"),
                           MUN_CARDD_SOCKET=str(socket_path or case / "no-service.sock"),
                           MUN_LAUNCHD_SOCKET=str(launcher or case / "no-launcher.sock"), STATE_DIRECTORY=str(state))
        for key in ("QT_QPA_KMS_CONFIG", "QT_QPA_EGLFS_KMS_CONFIG", "WAYLAND_DISPLAY", "DISPLAY", "MUN_SHELL_TIMING",
                    "MUN_SHELL_DESIGN", "MUN_SHELL_MOTION_BACKEND", "MUN_SHELL_MOTION_TRACE"):
            environment.pop(key, None)
        if design:
            environment["MUN_SHELL_DESIGN"] = design
        if display:
            environment.pop("QT_QUICK_BACKEND")
            environment.update(QT_QPA_PLATFORM="xcb", DISPLAY=display)
        elif self.platform == "eglfs" and not software:
            # A board's own display and GPU (the console's service stopped).
            environment.pop("QT_QUICK_BACKEND")
            environment.update(QT_QPA_PLATFORM="eglfs", QT_QPA_EGLFS_INTEGRATION="eglfs_kms")
        environment.update(env or {})
        # Reaped with wait4, which also gives this process's own peak memory.
        log = case / "output.log"
        with open(log, "wb") as sink, open(log, "rb") as source:
            process = subprocess.Popen([str(self.binary)], env=environment, stdout=sink, stderr=subprocess.STDOUT, cwd=case)
            deadline, timed_out, killed = time.monotonic() + timeout, False, False
            pending = b""

            def follow():
                nonlocal pending
                pending += source.read()
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    watch(line.decode("utf-8", "replace"))
            while True:
                pid, status, usage = os.wait4(process.pid, os.WNOHANG)
                if watch:
                    follow()
                if pid:
                    break
                if kill_when is not None and not killed and kill_when():
                    process.kill()
                    killed = True
                if time.monotonic() > deadline:
                    process.kill()
                    pid, status, usage = os.wait4(process.pid, 0)
                    timed_out = True
                    break
                time.sleep(0.002 if kill_when is not None else 0.05)
            process.returncode = os.waitstatus_to_exitcode(status)
        self.peak_kib[name] = usage.ru_maxrss
        output = log.read_text(encoding="utf-8", errors="replace")
        if timed_out:
            output += "\n(timed out)"
        elif killed:
            output += "\n(killed)"
        elif process.returncode:
            output += f"\n(exit status {process.returncode})"
        log.write_text(output, encoding="utf-8")
        return output


def lines(output: str, tag: str) -> list:
    return [json.loads(m.group(1)) for m in re.finditer(rf"{tag} (\{{.*\}})\s*$", output, re.M)]


def silent_startup(shell: "Shell") -> Path:
    """A start-up sound of the intro's length, silent: the image carries the
    real one (src/systemsounds.h); the scenes need only one to be there."""
    sound = shell.work / "startup.wav"
    if not sound.exists():
        with wave.open(str(sound), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(48000)
            out.writeframes(bytes(4 * 48000 * 5))
    return sound


def welcomed(settings: str = "") -> str:
    """A settings file's text with the welcome taken through
    (interface/welcomed), its own lines kept."""
    if "[interface]" in settings:
        return settings.replace("[interface]\n", "[interface]\nwelcomed=on\n", 1)
    return "[interface]\nwelcomed=on\n" + settings


def surface_colours(card: dict) -> dict:
    """The surface colours of a record's exported identity."""
    document = json.loads((Path(card["shape"]["path"]) / shape.MANIFEST).read_text(encoding="utf-8"))
    return document["surfaces"]["colours"]


def words_hold(checks: "Checks", name: str, world: dict, colours: dict, shown: list) -> None:
    """The words that stand on a game's world itself (`words` of a stage
    probe): exactly `shown` are there, in the game's own colours, each within
    its glass and no two glasses touching, and each legible over any world
    by the checker's own proof (docs/shape.md, "Contrast")."""
    words = [w for w in world["words"] if w["shown"]]
    checks.expect(name, f"over the world stand {', '.join(shown)}, each on its glass, in the game's colours",
                  [w["key"] for w in words] == shown
                  and [w["key"] for w in world["words"] if w["glassShown"]] == shown
                  and all("#" + w["colour"].lower() == colours["text"].lower() for w in words)
                  and all("#" + w["plate"].lower() == colours["plate"].lower() for w in words), (world["words"], colours))
    checks.expect(name, "each reads at 4.5:1 over any world, from black to white",
                  all(shape.proven([("#" + w["colour"], shape.TEXT_RATIO)], w["opacity"],
                                   shape.plate_vertices("#" + w["plate"], "plain")) for w in words), words)
    plates = world["rowPlates"]
    checks.expect(name, "every unfocused action keeps its plain plate and text contrast",
                  len(plates) == len(world["actions"]) - 1 and bool(plates)
                  and all(p["plain"] and "#" + p["plate"].lower() == colours["plate"].lower()
                          and shape.proven([(colours["text"], shape.TEXT_RATIO)], p["opacity"],
                                           shape.plate_vertices("#" + p["plate"], "plain")) for p in plates), plates)
    apart = all(a["glass"][2] <= b["glass"][0] or b["glass"][2] <= a["glass"][0]
                or a["glass"][3] <= b["glass"][1] or b["glass"][3] <= a["glass"][1]
                for i, a in enumerate(words) for b in words[i + 1:])
    checks.expect(name, "each lies within its glass, on the screen, and no two glasses meet",
                  apart and all(w["glass"][0] < w["box"][0] and w["glass"][1] < w["box"][1]
                                and w["glass"][2] > w["box"][2] and w["glass"][3] > w["box"][3]
                                and w["glass"][0] >= 0 and w["glass"][1] >= 0 and w["glass"][2] <= 1920
                                and w["glass"][3] <= 1080 for w in words), words)


def run_stage(shell: "Shell", name: str, config: dict, welcome_done: bool = True, **options) -> str:
    """Runs the stage's scene (stage.qml) as the shell starts after a game:
    the runtime directory holds the start-up's marker, so the stage comes up
    at once, without the start-up (the case stage-start-up has it), and,
    unless `welcome_done` is false, the welcome taken through (stage-welcome
    has it)."""
    runtime = shell.work / name / "runtime"
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    (runtime / "started").write_text("")
    if welcome_done:
        options["settings"] = welcomed(options.get("settings") or "")
    return shell.run(name, "stage.qml", config, runtime=runtime, **options)


def probed(service: "Service"):
    """For run_stage's `watch`: each probe of the scene is an event that
    `service` may wait for, by its label."""
    def watch(line):
        for probe in lines(line, "PROBE"):
            service.signal(probe["label"])
    return watch


def bluetooth_fake(directory: Path, found: list, paired=None) -> Path:
    """A stand-in for sudo that answers as services/mun-bluetooth's helper
    does for the stage's pairing (the controllers `paired`, none by default;
    a scan finds `found`; a pairing and a forgetting succeed) and records
    each request, its standard input with it, in `directory`/asked.jsonl.
    A paired controller kept away (`blocked`) is on and waiting: let back
    (`release`), it is connected at once; disconnected, it is kept away
    again."""
    directory.mkdir(parents=True, exist_ok=True)
    asked = directory / "asked.jsonl"
    asked.unlink(missing_ok=True)
    devices = directory / "devices.json"
    devices.write_text(json.dumps(paired or []))
    (directory / "sudo").write_text(f"""#!/usr/bin/env python3
import json, sys
words = sys.argv[3:]
data = sys.stdin.read() if words in (["pair"], ["forget"], ["disconnect"], ["connect"]) else ""
with open({str(asked)!r}, "a") as log:
    log.write(json.dumps({{"words": words, "stdin": data}}) + "\\n")
devices = json.load(open({str(devices)!r}))
def keep():
    json.dump(devices, open({str(devices)!r}, "w"))
if words == ["state"]:
    print(json.dumps({{"adapter": True, "powered": True, "devices": devices}}))
elif words == ["scan"]:
    print(json.dumps({json.dumps(found)}))
elif words == ["pair"]:
    print(json.dumps({{"address": json.loads(data)["address"], "name": "Wireless Controller", "paired": True,
                      "connected": True}}))
elif words == ["forget"]:
    print(json.dumps({{"address": json.loads(data)["address"], "forgotten": True}}))
elif words == ["release"]:
    released = [d["address"] for d in devices if d.get("blocked")]
    for d in devices:
        if d.get("blocked"):
            d.update(blocked=False, connected=True)
    keep()
    print(json.dumps({{"released": released}}))
elif words == ["disconnect"]:
    for d in devices:
        if d["address"] == json.loads(data)["address"]:
            d.update(blocked=True, connected=False)
    keep()
    print(json.dumps({{"address": json.loads(data)["address"], "connected": False, "blocked": True}}))
else:
    sys.exit(64)
""")
    (directory / "sudo").chmod(0o755)
    return asked


def internet_fake(directory: Path, slow: float = 0, refused: dict = None, undone: tuple = (), mute: bool = False,
                  allowed_before: bool = False, state_slow: float = 0) -> Path:
    """A stand-in for sudo that answers as services/mun-network's helper does
    for the welcome (no Wi-Fi adapter; the internet not allowed until it is
    asked for, or from before with `allowed_before`), refuses any other
    helper, and records each request to services/mun-network in
    `directory`/asked.jsonl. An answer is applied, then takes `slow` seconds
    to come back; `refused` says how many of the first requests of a word
    ("on", "off") fail, as late, with nothing applied, `undone` the words
    that are applied and fail all the same, and `mute` that nothing works,
    not even the state. The state is read, then takes `state_slow` seconds
    to come back."""
    directory.mkdir(parents=True, exist_ok=True)
    asked = directory / "asked.jsonl"
    asked.unlink(missing_ok=True)
    allowed = directory / "allowed"
    allowed.unlink(missing_ok=True)
    if allowed_before:
        allowed.write_text("")
    (directory / "sudo").write_text(f"""#!/usr/bin/env python3
import json, os, sys, time
helper, words = sys.argv[2], sys.argv[3:]
if helper != "/usr/local/libexec/mun-network":
    sys.exit(64)
with open({str(asked)!r}, "a") as log:
    log.write(json.dumps({{"words": words}}) + "\\n")
allowed = {str(allowed)!r}
before = sum(json.loads(line)["words"] == words for line in open({str(asked)!r})) - 1
if {mute!r}:
    sys.exit(1)
if words[0] == "internet" and before < {refused or {}!r}.get(words[1], 0):
    time.sleep({slow!r})
    sys.exit(1)
if words == ["state"]:
    holds = os.path.exists(allowed)
    time.sleep({state_slow!r})
    print(json.dumps({{"radio": False, "internet": holds, "on": False, "running": False,
                      "ssid": "", "name": "", "saved": []}}))
elif words in (["internet", "on"], ["internet", "off"]):
    if words[1] == "on":
        open(allowed, "w").close()
    elif os.path.exists(allowed):
        os.unlink(allowed)
    sys.stdout.flush()
    time.sleep({slow!r})
    if words[1] in {tuple(undone)!r}:
        sys.exit(1)
    print(json.dumps({{"internet": words[1] == "on"}}))
else:
    sys.exit(64)
""")
    (directory / "sudo").chmod(0o755)
    return asked


class Service:
    """A stand-in for the card service (or the launcher) on its socket: one
    script per connection, each a list of (seconds after the connection,
    message); a message "close" ends that connection. `answer(service,
    message)` sees every line the shell sends; push() sends a message on the
    connection that is open.

    A script's time is seconds after the connection; or {"on": EVENT,
    "after": s}: s seconds after the scene showed EVENT (signal(): a PHASE
    line's label, or "phase:" and its phase; on the stage a PROBE line's
    label, probed()), awaited at most "within" seconds (60 by default); or {"wait": s}: s seconds after the message
    before. A functional step then follows what the shell did, not a second
    clock. An answer() waits for an event with expect(). An event that does
    not come within its limit, or before the stand-in is closed, is kept in
    `errors`, naming it, and nothing that should have followed it is sent:
    that script, and those after it, stop there. Once close() returns,
    `errors` holds every wait it ended, and home_cases fails the case with
    them."""

    def __init__(self, path: Path, scripts: list, answer=None):
        self.path, self.scripts, self.answer = path, scripts, answer
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(4)
        self.stopping = False
        self.held = []
        self.current = None
        self.lock = threading.Lock()
        self.received = []
        self.events = {}
        self.awaiting = {}     # a wait in progress: its token, the event's name
        self.errors = []
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def event(self, name):
        with self.lock:
            return self.events.setdefault(name, threading.Event())

    def signal(self, name):
        self.event(name).set()

    def expect(self, name, within):
        """Wait at most `within` seconds for the scene to show `name`: True
        once it has. False when it did not come in time, or the stand-in was
        closed first: the failure is then in `errors` and the caller sends
        nothing of what should have followed. Already closed: False, as
        nothing more is sent."""
        event, token = self.event(name), object()
        with self.lock:
            if self.stopping:
                return False
            self.awaiting[token] = name
        deadline = time.monotonic() + within
        while True:
            came = event.wait(max(0.0, min(0.05, deadline - time.monotonic())))
            with self.lock:
                if token not in self.awaiting:     # close() ended it, and said so
                    return False
                if came:
                    del self.awaiting[token]
                    return True
                if time.monotonic() >= deadline:
                    del self.awaiting[token]
                    self.errors.append(f"{self.path.name}: {name!r} did not come within {within:g} s; "
                                       "nothing after it was sent")
                    return False

    def push(self, message):
        with self.lock:
            if self.current is not None:
                try:
                    # Bytes go out as they are: a line of a size the case chose.
                    self.current.sendall(message if isinstance(message, bytes)
                                         else (json.dumps(message) + "\n").encode("utf-8"))
                except OSError:
                    pass

    def _read(self, conn):
        buffer = b""
        while not self.stopping:
            try:
                data = conn.recv(65536)
            except OSError:
                return
            if not data:
                return
            buffer += data
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                self.received.append(message)
                if self.answer:
                    self.answer(self, message)

    def _serve(self):
        for script in self.scripts:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with self.lock:
                self.current = conn
            threading.Thread(target=self._read, args=(conn,), daemon=True).start()
            start = last = time.monotonic()
            for at, message in script:
                if isinstance(at, dict) and "on" in at:
                    if not self.expect(at["on"], at.get("within", 60)):
                        self._hold(conn)
                        return
                    time.sleep(at.get("after", 0))
                elif isinstance(at, dict):
                    time.sleep(max(0.0, last + at["wait"] - time.monotonic()))
                else:
                    time.sleep(max(0.0, start + at - time.monotonic()))
                last = time.monotonic()
                if self.stopping:
                    return
                if message == "close":
                    with self.lock:
                        self.current = None
                    conn.close()
                    break
                self.push(message)
            else:
                self._hold(conn)

    def _hold(self, conn):
        # Kept open until close(), so the shell does not see a disconnection
        # the script did not ask for.
        with self.lock:
            if not self.stopping:
                self.held.append(conn)
                return
        conn.close()

    def close(self):
        with self.lock:
            self.stopping = True
            for name in self.awaiting.values():
                self.errors.append(f"{self.path.name}: {name!r} had not come when the scene ended; "
                                   "nothing after it was sent")
            self.awaiting.clear()
            held, self.held = self.held, []
        self.server.close()
        for conn in held:
            try:
                conn.close()
            except OSError:
                pass


def snapshot(*cards) -> dict:
    return {"type": "snapshot", "protocol": 1, "reader": "ready", "cards": list(cards)}


# --------------------------------------------------------------- measuring

def read_ppm(path: Path):
    data = path.read_bytes()
    match = re.match(rb"P6\s+(\d+)\s+(\d+)\s+(\d+)\s", data)
    if not match or match.group(3) != b"255":
        raise ValueError(f"{path} is not an 8-bit binary PPM")
    width, height = int(match.group(1)), int(match.group(2))
    return width, height, data[match.end():match.end() + width * height * 3]


_LINEAR = [c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in range(256)]


def luminance(pixel) -> float:
    return 0.2126 * _LINEAR[pixel[0]] + 0.7152 * _LINEAR[pixel[1]] + 0.0722 * _LINEAR[pixel[2]]


def ratio(a: float, b: float) -> float:
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def pixels(image, box):
    width, height, data = image
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(width, box[2]), min(height, box[3])
    for y in range(y0, y1):
        row = y * width * 3
        for x in range(x0, x1):
            yield data[row + 3 * x:row + 3 * x + 3]


def text_contrast(image, box) -> dict:
    """The laboratory's measure: the plate is the region's median luminance,
    the text the mean of the 1.5 % of pixels farthest from it on the side
    the text lies (antialiased edges fall between)."""
    values = sorted(luminance(p) for p in pixels(image, box))
    if len(values) < 200:
        raise ValueError(f"region {box} holds {len(values)} pixels")
    plate = values[len(values) // 2]
    k = max(1, int(len(values) * 0.015))
    light, dark = sum(values[-k:]) / k, sum(values[:k]) / k
    text = light if light - plate > plate - dark else dark
    return {"plate": round(plate, 4), "text": round(text, 4), "ratio": round(ratio(text, plate), 2)}


def label_contrast(image, box) -> dict:
    """text_contrast over the label's own extent inside `box`: the pixels
    farther from the plate than half the farthest one bound it, with 3 px
    around. A short label in a wide row is otherwise too few pixels for the
    1.5 % the measure takes as its text."""
    width = image[0]
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(width, box[2]), min(image[1], box[3])
    lums = [(x, y, luminance(image[2][(y * width + x) * 3:(y * width + x) * 3 + 3]))
            for y in range(y0, y1) for x in range(x0, x1)]
    plate = sorted(value for _, _, value in lums)[len(lums) // 2]
    far = max(abs(value - plate) for _, _, value in lums)
    ink = [(x, y) for x, y, value in lums if abs(value - plate) >= far / 2]
    xs, ys = [x for x, _ in ink], [y for _, y in ink]
    fitted = [max(x0, min(xs) - 3), max(y0, min(ys) - 3), min(x1, max(xs) + 4), min(y1, max(ys) + 4)]
    return dict(text_contrast(image, fitted), label=fitted)


def colour(hex_colour: str):
    return tuple(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))


def focus_frame(image, box, focus: str, near: int = 30):
    """The pixels of `box` within `near` of the focus colour: their bounds
    and median luminance, or None if there are fewer than 40."""
    width = image[0]
    target = colour(focus)
    found, lums = [], []
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(width, box[2]), min(image[1], box[3])
    for y in range(y0, y1):
        for x in range(x0, x1):
            i = (y * width + x) * 3
            p = image[2][i:i + 3]
            if sum((p[c] - target[c]) ** 2 for c in range(3)) <= near * near:
                found.append((x, y))
                lums.append(luminance(p))
    if len(found) < 40:
        return None
    xs, ys = [x for x, _ in found], [y for _, y in found]
    lums.sort()
    return {"box": [min(xs), min(ys), max(xs) + 1, max(ys) + 1], "count": len(found),
            "luminance": round(lums[len(lums) // 2], 4)}


# ------------------------------------------------------------------- checks

class Checks:
    def __init__(self):
        self.failed = 0
        self.passed = 0
        self.skipped = 0
        self.failing = []   # the cases' folders, for their logs
        # Put before every case's name: a second run of cases in a folder of
        # the work directory ("orbital-sw/").
        self.tag = ""
        # Durations (how long a transition took, a key to its frame): judged
        # like any check ("check", where the machine is steady), or measured
        # and recorded without judging ("record": a busy builder, where a
        # slow frame is the machine's, not the shell's). What happens, and in
        # what order, is always judged.
        self.timing = "check"
        self.timings = []

    def skip(self, case: str, why: str):
        self.skipped += 1
        print(f"  skip  {self.tag}{case}: {why}", flush=True)

    def expect(self, case: str, what: str, ok: bool, detail=""):
        case = self.tag + case
        if ok:
            self.passed += 1
            print(f"  ok    {case}: {what}", flush=True)
        else:
            self.failed += 1
            print(f"  FAIL  {case}: {what} {detail}", flush=True)
            folder = case.split(" ")[0]
            if folder not in self.failing:
                self.failing.append(folder)


    def duration(self, case: str, what: str, ok: bool, detail=""):
        if self.timing == "check":
            self.expect(case, what, ok, detail)
            return
        self.timings.append({"case": self.tag + case, "what": what, "within": ok, "detail": str(detail)})
        print(f"  time  {self.tag}{case}: {what}: {'within' if ok else 'OUTSIDE'} (recorded, not judged here) {detail}",
              flush=True)


def last_probe(output: str, label: str):
    found = [p for p in lines(output, "PROBE") if p["label"] == label]
    return found[-1] if found else None


def card_cases(shell: Shell, checks: Checks, exports: Path, packages: Path):
    sea = json.loads((SAMPLES / "sea" / "shape.json").read_text(encoding="utf-8"))
    palette = sea["palette"]
    sounds = {f"sfx/{name}.wav": tone(0.2 if name != "insert" else 0.5) for name in ("move", "enter", "back", "insert")}
    base = {key: sea[key] for key in ("format", "palette", "card", "surfaces", "sounds")}
    window = shapetools.encode_png(8, 8, [bytes((20, 90, 120)) * 8] * 8, alpha=False)
    good = write_package(packages / "good", base, dict(sounds, **{"card/window.png": window}))
    bad = write_package(packages / "bad", base, dict(sounds, **{"card/window.png": short_png()}))
    coverless = dict(base, card={k: v for k, v in sea["card"].items() if k != "window"})
    by_cover = write_package(packages / "by-cover", coverless, sounds)

    records = {"good": record(insertion(1), export(exports, insertion(1), good)),
               "bad": record(insertion(2), export(exports, insertion(2), bad)),
               "by-cover": record(insertion(3), export(exports, insertion(3), by_cover), cover=short_png())}
    light, mid, glow = palette["light"].lower(), palette["mid"].lower(), sea["card"]["glow"].lower()
    menu = ["back", "enter", "insert", "move"]

    def one(name, which, mode):
        output = shell.run(name, "controller.qml", {"steps": [
            {"at": 0, "mode": mode, "cards": [records[which]]},
            {"at": 1500, "probe": "final"}, {"at": 1600, "quit": True}]}, exports=exports)
        return output, last_probe(output, "final")

    output, p = one("card-bad-window", "bad", "full")
    checks.expect("card-bad-window", "the package's identity is applied", p and p["source"] == "shape" and p["dressed"], p)
    checks.expect("card-bad-window", "MUN's object: no window, MUN's outline, no light",
                  p and not p["window"] and p["cardShape"] == "card" and p["morph"] == 0 and p["glow"] == "", p)
    checks.expect("card-bad-window", "the ambient is the palette's light, the tint its mid",
                  p and p["ambient"] == light and p["tint"] == mid, p)
    checks.expect("card-bad-window", "the sounds are kept", p and p["sounds"] == menu, p)
    checks.expect("card-bad-window", "the journal says the object is MUN's", "card object MUN's" in output)

    output, p = one("card-bad-window-colours", "bad", "colours")
    checks.expect("card-bad-window-colours", "colours only: MUN's object, the palette's light, no sounds",
                  p and p["dressed"] and not p["window"] and p["cardShape"] == "card" and p["glow"] == ""
                  and p["ambient"] == light and p["sounds"] == [], p)

    output, p = one("card-bad-cover", "by-cover", "full")
    checks.expect("card-bad-cover", "a cover that does not decode leaves MUN's object whole",
                  p and p["source"] == "shape" and not p["window"] and p["cardShape"] == "card" and p["morph"] == 0
                  and p["glow"] == "" and p["ambient"] == light and p["sounds"] == menu, p)

    output, p = one("card-good-window", "good", "full")
    checks.expect("card-good-window", "control: the window, the organic outline, the card's light as ambient",
                  p and p["window"] and p["cardShape"] == "organic" and abs(p["morph"] - 0.6) < 1e-6
                  and p["glow"] == glow and p["ambient"] == glow and p["sounds"] == menu, p)

    output, p = one("card-good-window-colours", "good", "colours")
    checks.expect("card-good-window-colours", "colours only: no object of the game's, the palette's light",
                  p and not p["window"] and p["cardShape"] == "card" and p["glow"] == "" and p["ambient"] == light, p)

    # A late result: two records in one turn; the first's load is stale.
    output = shell.run("card-late-result", "controller.qml", {"steps": [
        {"at": 0, "cards": [records["good"], records["bad"]]},
        {"at": 1500, "probe": "final"}, {"at": 1600, "quit": True}]}, exports=exports)
    applied = [p["insertion"] for p in lines(output, "PROBE") if p["label"] == "changed" and p["source"] == "shape"]
    p = last_probe(output, "final")
    checks.expect("card-late-result", "only the newer card's identity is applied",
                  applied == [insertion(2)] and p and p["insertion"] == insertion(2), applied)


def cue_cases(shell: Shell, checks: Checks, exports: Path, packages: Path):
    sea = write_package(packages / "cue", {k: v for k, v in json.loads(
        (SAMPLES / "sea" / "shape.json").read_text(encoding="utf-8")).items() if k in ("format", "palette", "surfaces")}, {})
    ids = {name: insertion(0x100 + n) for n, name in enumerate(("found", "quick", "slow", "take-a", "take-b", "again"))}
    ready = {name: export(exports, number, sea) for name, number in ids.items()}

    def preparing(name):
        return {"state": "preparing", "insertion": ids[name], "version": "1.0.0"}

    def shape_message(name, slot="c1"):
        return {"type": "shape", "slot": slot, "insertion": ids[name], "shape": ready[name]}

    def card_message(name, shape_record, slot="c1"):
        return {"type": "card", "card": record(ids[name], shape_record, slot=slot)}

    def run(name, scripts, end, runtime=None):
        path = shell.work / f"{name}.sock"
        service = Service(path, scripts)
        try:
            output = shell.run(name, "arrival.qml", {"end": end}, runtime=runtime, socket_path=path, exports=exports)
        finally:
            service.close()
        return [(a["insertion"], a["live"]) for a in lines(output, "ADOPTED")]

    got = run("cue-found-slow-copy", [[(0, snapshot(record(ids["found"], preparing("found")))),
                                       (5.6, shape_message("found"))]], 7500)
    checks.expect("cue-found-slow-copy", "a card found at start whose copy ends 5.6 s later: no cue",
                  got == [(ids["found"], False)], got)

    shared = shell.work / "cue-runtime"
    got = run("cue-arrives-quickly", [[(0, snapshot()), (0.3, card_message("quick", ready["quick"]))]], 2000,
              runtime=shared)
    checks.expect("cue-arrives-quickly", "a card inserted 0.3 s after start: the cue", got == [(ids["quick"], True)], got)
    marker = (shared / "shape-cue").read_text(encoding="ascii").strip() if (shared / "shape-cue").exists() else ""
    checks.expect("cue-arrives-quickly", "the runtime directory marks its cue spent", marker == ids["quick"], marker)

    got = run("cue-after-restart", [[(0, snapshot(record(ids["quick"], ready["quick"])))]], 2000, runtime=shared)
    checks.expect("cue-after-restart", "the same card after a restart: no cue", got == [(ids["quick"], False)], got)

    got = run("cue-spent", [[(0, snapshot()), (0.3, card_message("quick", ready["quick"]))]], 2000, runtime=shared)
    checks.expect("cue-spent", "the same insertion announced as new after a restart: no cue (the marker)",
                  got == [(ids["quick"], False)], got)

    got = run("cue-arrives-slow-copy", [[(0, snapshot()), (0.3, card_message("slow", preparing("slow"))),
                                         (5.6, shape_message("slow"))]], 7500)
    checks.expect("cue-arrives-slow-copy", "a card inserted whose copy ends 5.3 s later: the cue",
                  got == [(ids["slow"], True)], got)

    got = run("cue-takeover", [[(0, snapshot(record(ids["take-a"], ready["take-a"]),
                                            record(ids["take-b"], None, slot="c2", active=False))),
                                (0.8, {"type": "removed", "slot": "c1", "insertion": ids["take-a"]}),
                                (0.9, card_message("take-b", ready["take-b"], slot="c2"))]], 2500)
    checks.expect("cue-takeover", "found card no cue; the waiting card taking over: the cue",
                  got == [(ids["take-a"], False), (ids["take-b"], True)], got)

    got = run("cue-reconnection", [[(0, snapshot()), (0.3, card_message("again", ready["again"])), (1.0, "close")],
                                   [(0, snapshot(record(ids["again"], ready["again"])))]], 4500)
    checks.expect("cue-reconnection", "a reconnection finds the card again: one cue in all",
                  got == [(ids["again"], True)], got)


def frame_limit() -> int:
    """The longest line the shell takes, as its source says it."""
    text = (HERE.parent / "src" / "lineframes.h").read_text(encoding="utf-8")
    factors = re.search(r"kServiceFrameMaxBytes\s*=\s*([0-9* ]+);", text).group(1)
    return math.prod(int(factor) for factor in factors.split("*"))


def sized_line(message: dict, size: int) -> bytes:
    """`message` as one line of `size` bytes, its newline included: filled
    out with a field the shell does not read, of two-byte characters so that
    bytes and characters differ."""
    fill = size - len(json.dumps(dict(message, filler=""), ensure_ascii=False).encode("utf-8")) - 1
    line = json.dumps(dict(message, filler="é" * (fill // 2) + "x" * (fill % 2)), ensure_ascii=False).encode("utf-8") + b"\n"
    assert len(line) == size, (len(line), size)
    return line


def frame_cases(shell: Shell, checks: Checks, exports: Path, packages: Path):
    sea = write_package(packages / "frames", {k: v for k, v in json.loads(
        (SAMPLES / "sea" / "shape.json").read_text(encoding="utf-8")).items() if k in ("format", "palette", "surfaces")}, {})
    long_one, after = insertion(0x180), insertion(0x181)
    limit = frame_limit()
    message = {"type": "card", "card": record(long_one, export(exports, long_one, sea))}
    found_after = snapshot(record(after, export(exports, after, sea)))

    def run(name, size):
        # The second connection, should the shell ask for one, finds another card.
        path = shell.work / f"{name}.sock"
        service = Service(path, [[(0, snapshot()), (0.3, sized_line(message, size))],
                                 [(0, found_after)]])
        try:
            output = shell.run(name, "arrival.qml", {"end": 5000}, socket_path=path, exports=exports)
        finally:
            service.close()
        return [a["insertion"] for a in lines(output, "ADOPTED")], output

    got, output = run("frame-at-limit", limit)
    checks.expect("frame-at-limit", f"a line of exactly {limit} bytes is taken, and the connection kept",
                  got == [long_one] and "reconnecting" not in output, got)
    got, output = run("frame-over-limit", limit + 1)
    checks.expect("frame-over-limit", f"a line of {limit + 1} bytes is refused: nothing of it is taken, the shell asks again",
                  got == [after] and "a line over" in output, got)

    # A whole line and one over the limit in a single write: the whole line
    # was the service's word and is taken, once; asking again does not take
    # it a second time.
    before = insertion(0x182)
    whole = json.dumps({"type": "card", "card": record(before, export(exports, before, sea))}).encode("utf-8") + b"\n"
    name = "frame-before-over-limit"
    path = shell.work / f"{name}.sock"
    service = Service(path, [[(0, snapshot()), (0.3, whole + sized_line(message, limit + 1))], [(0, found_after)]])
    try:
        output = shell.run(name, "arrival.qml", {"end": 5000}, socket_path=path, exports=exports)
    finally:
        service.close()
    got = [a["insertion"] for a in lines(output, "ADOPTED")]
    checks.expect(name, "a whole line before one over the limit is taken exactly once, the long one never",
                  got == [before, after] and "a line over" in output, got)


def library_part_cases(shell: Shell, checks: Checks):
    """The library told in parts (the card service's library.py): the parts
    of one generation, in order, are one whole, shown when the last has
    come; a telling with a part missing shows nothing of itself."""
    def row(title):
        slug = title.lower()
        return {"key": f"console/{slug}.mun", "location": "console", "file": f"{slug}.mun", "state": "valid",
                "kind": "game", "title": title, "version": "1.0.0", "edition": f"ed-{slug}", "trust": "official",
                "cover": "", "error": None}

    def part(generation, index, count, *titles):
        return {"locations": ["console"], "packages": [row(title) for title in titles],
                "generation": generation, "part": index, "parts": count}

    name = "library-parts"
    # Seconds after the shell connected; the scene asks what is shown
    # (steps, below) between each of these and the next.
    script = [(0, dict(snapshot(), library=part(7, 0, 3, "Alder", "Birch"))),
              (0, {"type": "library", "library": part(7, 1, 3, "Cedar")}),
              # The last part late: what is shown meanwhile is asked for.
              (4.0, {"type": "library", "library": part(7, 2, 3, "Dogwood", "Elm")}),
              # A telling whose middle part never comes, and one whose
              # parts are of two generations.
              (7.0, {"type": "library", "library": part(8, 0, 3, "Lone")}),
              (7.05, {"type": "library", "library": part(8, 2, 3, "Late")}),
              (7.1, {"type": "library", "library": part(9, 0, 2, "Mixed")}),
              (7.15, {"type": "library", "library": part(8, 1, 2, "Other")}),
              # Told whole, with no parts named, as a library of one part may be.
              (10.0, {"type": "library", "library": {"locations": ["console"], "packages": [row("Fir"), row("Gum")]}})]
    cardd = Service(shell.work / f"{name}.sock", [script])
    launchd = Service(shell.work / f"{name}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]])
    steps = [{"wait": 1500, "key": "left"}, {"wait": 60, "key": "left"}, {"wait": 500, "probe": "partial"},
             {"wait": 3000, "probe": "whole"}, {"wait": 3000, "probe": "kept"}, {"wait": 3000, "probe": "replaced"}]
    out = shell.work / name / "grabs"
    out.mkdir(parents=True, exist_ok=True)
    try:
        output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(out)},
                           socket_path=cardd.path, launcher=launchd.path, timeout=60)
    finally:
        cardd.close()
        launchd.close()
    probes = {p["label"]: p["games"]["titles"] for p in lines(output, "PROBE")}
    checks.expect(name, "every step answered and every part sent", len(probes) == 4 and not cardd.errors,
                  (sorted(probes), cardd.errors, output[-600:]))
    checks.expect(name, "with a part still to come, nothing of the telling is shown",
                  probes.get("partial") == [], probes.get("partial"))
    checks.expect(name, "the last part come, every row of every part is shown, once",
                  probes.get("whole") == ["Alder", "Birch", "Cedar", "Dogwood", "Elm"], probes.get("whole"))
    checks.expect(name, "a telling with a part missing, or with parts of two generations, leaves the list as it was",
                  probes.get("kept") == ["Alder", "Birch", "Cedar", "Dogwood", "Elm"], probes.get("kept"))
    checks.expect(name, "a library told whole replaces it", probes.get("replaced") == ["Fir", "Gum"], probes.get("replaced"))


def surface_cases(shell: Shell, checks: Checks, exports: Path, packages: Path, report: dict):
    edge = write_package(packages / "edge", EDGE, {})
    cards = [("sea", SAMPLES / "sea"), ("paper", SAMPLES / "paper"), ("edge", edge)]
    entries = [{"label": "Card", "detail": "Ready"}, {"label": "My games"}, {"label": "Settings"},
               {"label": "Turn off"}]
    panel = {"kicker": "CARD", "title": "Tide Keeper", "text": "The card is ready.",
             "options": [{"kind": "action", "label": "Play"}, {"kind": "action", "label": "Eject safely"}]}
    for number, (name, package) in enumerate(cards):
        shape_record = export(exports, insertion(0x200 + number), package)
        document = json.loads((Path(shape_record["path"]) / shape.MANIFEST).read_text(encoding="utf-8"))
        colours = document["surfaces"]["colours"]
        if colours.get("source") != "shape":
            checks.expect(f"surfaces-{name}", "the package's surfaces hold", False, colours)
            continue
        out = shell.work / f"surfaces-{name}" / "grabs"
        out.mkdir(parents=True, exist_ok=True)
        shots = [{"name": f"{world}-{state}", "world": hex_colour, "state": state.split("-")[0]}
                 for world, hex_colour in (("white", "#FFFFFF"), ("black", "#000000"))
                 for state in ("home", "options", "home-again")]
        output = shell.run(f"surfaces-{name}", "surfaces.qml", {
            "card": record(insertion(0x200 + number), shape_record), "entries": entries, "panel": panel,
            "shots": shots, "out": str(out), "settle": 900, "timeout": 60000}, exports=exports)
        taken = {s["name"]: s for s in lines(output, "SHOT")}
        checks.expect(f"surfaces-{name}", "every shot was grabbed", len(taken) == len(shots) and "SHOT-FAILED" not in output,
                      sorted(taken))
        bar = luminance(colour(colours["bar"]))
        results = report.setdefault(name, {})
        for shot in shots:
            if shot["name"] not in taken:
                continue
            case = f"surfaces-{name} {shot['name']}"
            where = taken[shot["name"]]["regions"]
            image = read_ppm(Path(taken[shot["name"]]["path"]))
            measured = {"entries": {e["label"]: dict(text_contrast(image, e["box"]), chosen=e["chosen"])
                                    for e in where["entries"]},
                        "panel": text_contrast(image, where["panelText"])}
            frame = focus_frame(image, where["panel"], colours["focus"])
            if frame:
                inner = [frame["box"][0] + 8, frame["box"][1] + 8, frame["box"][2] - 8, frame["box"][3] - 8]
                row = label_contrast(image, inner)
                measured["focused option"] = dict(row, frame=round(ratio(frame["luminance"], row["plate"]), 2),
                                                  box=frame["box"])
            results[shot["name"]] = measured
            low = {label: m["ratio"] for label, m in measured["entries"].items() if m["ratio"] < TEXT_RATIO}
            checks.expect(case, "every entry's text keeps 4.5:1", not low, low or "")
            checks.expect(case, "the panel's text keeps 4.5:1", measured["panel"]["ratio"] >= TEXT_RATIO,
                          measured["panel"])
            chosen = next(m for m in measured["entries"].values() if m["chosen"])
            others = [m["plate"] for m in measured["entries"].values() if not m["chosen"]]
            if shot["state"] == "home":
                checks.expect(case, "the chosen entry is its bar; the panel shows no focus",
                              abs(chosen["plate"] - bar) < 0.02 and frame is None, (chosen, frame))
            else:
                checks.expect(case, "the arc shows no chosen bar: the chosen entry is a plate like the others",
                              abs(chosen["plate"] - bar) > 0.05 and all(abs(chosen["plate"] - o) < 0.02 for o in others),
                              (chosen, others))
                ok = frame is not None and frame["box"][3] - frame["box"][1] < 90
                checks.expect(case, "one option framed in the focus colour", ok, frame)
                if ok:
                    option = measured["focused option"]
                    checks.expect(case, "the focused option's frame keeps 3:1 and its text 4.5:1",
                                  option["frame"] >= FOCUS_RATIO and option["ratio"] >= TEXT_RATIO, option)
        # The same over the worst worlds, mid-transition (a tide): every
        # surface the front has reached is on a blending plate, and its text
        # holds at every point of its plan; the rest is MUN's, over MUN's world.
        tide_shots = [{"name": f"{world}-tide-{int(p * 100)}", "world": hex_colour, "state": "home", "progress": p}
                      for world, hex_colour in (("white", "#FFFFFF"), ("black", "#000000"))
                      for p in (0.31, 0.33, 0.35, 0.37, 0.39, 0.41, 0.43, 0.5, 0.6, 0.7)]
        output = shell.run(f"surfaces-{name}-tide", "surfaces.qml", {
            "card": record(insertion(0x280 + number), export(exports, insertion(0x280 + number), package)), "entries": entries,
            "panel": panel, "shots": tide_shots, "out": str(out), "settle": 700, "timeout": 60000, "kind": "tide"},
            exports=exports)
        taken = {s["name"]: s for s in lines(output, "SHOT")}
        checks.expect(f"surfaces-{name} tide", "every mid-transition shot was grabbed", len(taken) == len(tide_shots), sorted(taken))
        for shot in tide_shots:
            if shot["name"] not in taken:
                continue
            where = taken[shot["name"]]["regions"]
            image = read_ppm(Path(taken[shot["name"]]["path"]))
            reached = {e["label"]: e["reached"] for e in where["entries"] if e["reached"] > 0}
            if where.get("panelReached", 0) > 0:
                reached["panel"] = where["panelReached"]
            low = {}
            for e in where["entries"]:
                if e["reached"] > 0:
                    m = text_contrast(image, e["box"])
                    if m["ratio"] < TEXT_RATIO:
                        low[e["label"]] = (m["ratio"], round(e["reached"], 2))
            if where.get("panelReached", 0) > 0:
                m = text_contrast(image, where["panelText"])
                if m["ratio"] < TEXT_RATIO:
                    low["panel"] = (m["ratio"], round(where["panelReached"], 2))
            results[shot["name"]] = {"reached": reached, "low": low}
            checks.expect(f"surfaces-{name} {shot['name']}", "each reached surface's text keeps 4.5:1 mid-blend", not low, low)
        for world in ("white", "black"):
            before, after = results.get(f"{world}-home"), results.get(f"{world}-home-again")
            if before and after:
                same = all(abs(before["entries"][k]["ratio"] - after["entries"][k]["ratio"]) < 0.05
                           for k in before["entries"])
                checks.expect(f"surfaces-{name} {world}", "leaving the options restores Home as it was", same,
                              (before["entries"], after["entries"]))


def first_layer(sample: str) -> str:
    """The first layer a sample's world names (read, not assumed)."""
    document = json.loads((SAMPLES / sample / "shape.json").read_text(encoding="utf-8"))
    return document["world"]["layers"][0]["image"]


def sample_copy(packages: Path, name: str, sample: str, change=None, replace=None) -> Path:
    """A copy of a sample package, its document changed by `change`, files
    replaced by `replace` (relative path: bytes)."""
    target = packages / name
    shutil.copytree(SAMPLES / sample, target)
    if change:
        document = json.loads((target / "shape.json").read_text(encoding="utf-8"))
        change(document)
        (target / "shape.json").write_text(json.dumps(document), encoding="utf-8")
    for relative, data in (replace or {}).items():
        (target / relative).write_bytes(data)
    return target


def presence_cases(shell: Shell, checks: Checks, exports: Path, packages: Path):
    ids = {n: insertion(0x300 + i) for i, n in enumerate(("a", "b", "c", "d", "e", "f", "g", "h", "i", "j"))}
    sea = {k: export(exports, v, SAMPLES / "sea") for k, v in ids.items() if k in "abcdefg"}
    paper = {k: export(exports, v, SAMPLES / "paper") for k, v in ids.items() if k in "hij"}
    rec = lambda k, shape_record: record(ids[k], shape_record)
    released = lambda r: dict(r, state="released", info=None)

    def run(name, steps):
        output = shell.run(name, "controller.qml", {"steps": steps}, exports=exports)
        return output, {p["label"]: p for p in lines(output, "PROBE")}, [p for p in lines(output, "PROBE") if p["label"] == "phase"]

    out, probes, phases = run("presence-arrival", [
        {"at": 0, "arrival": ids["a"], "cards": [rec("a", sea["a"])]}, {"at": 800, "probe": "applied"},
        {"at": 900, "begin": "tide"}, {"at": 950, "progress": 0.5}, {"at": 1000, "probe": "mid"},
        {"at": 1100, "progress": 1, "arrived": True}, {"at": 1200, "probe": "present"}, {"at": 1300, "quit": True}])
    a = probes.get("applied", {})
    checks.expect("presence-arrival", "applied, not shown: ready, an arrival, with its world and plates",
                  a.get("phase") == "ready" and a.get("entry") == "arrival" and a.get("world") and a.get("plated")
                  and a.get("transition") == ["tide", "tide", 3.2], a)
    checks.expect("presence-arrival", "begun: entering the tide; arrived: present",
                  probes.get("mid", {}).get("phase") == "entering" and probes.get("mid", {}).get("kind") == "tide"
                  and probes.get("present", {}).get("phase") == "present", (probes.get("mid"), probes.get("present")))

    out, probes, _ = run("presence-release", [
        {"at": 0, "cards": [rec("b", sea["b"])]}, {"at": 800, "begin": "fade", "progress": 1, "arrived": True},
        {"at": 900, "cards": [released(rec("b", sea["b"]))]}, {"at": 1000, "probe": "leaving"},
        {"at": 1100, "leaveWith": "tide"}, {"at": 1150, "progress": 0}, {"at": 1200, "left": True},
        {"at": 1300, "probe": "after"}, {"at": 1400, "quit": True}])
    l, after = probes.get("leaving", {}), probes.get("after", {})
    checks.expect("presence-release", "released: it leaves (release), still showing its identity",
                  l.get("phase") == "leaving" and l.get("exit") == "release" and l.get("insertion") == ids["b"]
                  and l.get("source") == "shape" and l.get("dressed"), l)
    checks.expect("presence-release", "left: MUN's", after.get("phase") == "none" and after.get("source") == "none", after)

    out, probes, _ = run("presence-removal-entering", [
        {"at": 0, "arrival": ids["c"], "cards": [rec("c", sea["c"])]}, {"at": 800, "begin": "tide"},
        {"at": 850, "progress": 0.4}, {"at": 900, "cards": [{}]}, {"at": 1000, "probe": "leaving"},
        {"at": 1100, "progress": 0, "left": True}, {"at": 1200, "probe": "after"}, {"at": 1300, "quit": True}])
    l = probes.get("leaving", {})
    checks.expect("presence-removal-entering", "removed while it came in: it leaves (removal) from where it was",
                  l.get("phase") == "leaving" and l.get("exit") == "removal" and l.get("kind") == "tide"
                  and abs(l.get("progress", 0) - 0.4) < 1e-6, l)
    checks.expect("presence-removal-entering", "left: MUN's", probes.get("after", {}).get("source") == "none", probes.get("after"))

    out, probes, _ = run("presence-change", [
        {"at": 0, "cards": [rec("d", sea["d"])]}, {"at": 800, "begin": "fade", "progress": 1, "arrived": True},
        {"at": 900, "cards": [rec("h", paper["h"])]}, {"at": 1000, "probe": "leaving"},
        {"at": 1800, "probe": "held"}, {"at": 1900, "progress": 0, "left": True}, {"at": 2000, "probe": "after"},
        {"at": 2100, "quit": True}])
    l, held, after = probes.get("leaving", {}), probes.get("held", {}), probes.get("after", {})
    checks.expect("presence-change", "another card: the first leaves (change) and keeps its identity meanwhile",
                  l.get("exit") == "change" and held.get("phase") == "leaving" and held.get("insertion") == ids["d"], (l, held))
    checks.expect("presence-change", "once it has left, the new card's identity is applied, ready",
                  after.get("phase") == "ready" and after.get("insertion") == ids["h"]
                  and after.get("transition") == ["sweep", "fade", 1.6], after)

    out, probes, _ = run("presence-stale-held", [
        {"at": 0, "cards": [rec("e", sea["e"])]}, {"at": 800, "begin": "fade", "progress": 1, "arrived": True},
        {"at": 900, "cards": [rec("i", paper["i"])]}, {"at": 1500, "cards": [rec("f", sea["f"])]},
        {"at": 2300, "progress": 0, "left": True}, {"at": 2400, "probe": "after"}, {"at": 2500, "quit": True}])
    after = probes.get("after", {})
    checks.expect("presence-stale-held", "two cards while one leaves: only the last is applied",
                  after.get("phase") == "ready" and after.get("insertion") == ids["f"], after)

    out, probes, _ = run("presence-mode", [
        {"at": 0, "cards": [rec("g", sea["g"])]}, {"at": 800, "begin": "fade", "progress": 1, "arrived": True},
        {"at": 900, "mode": "colours"}, {"at": 1000, "probe": "leaving"}, {"at": 1700, "progress": 0, "left": True},
        {"at": 1800, "probe": "after"}, {"at": 1900, "quit": True}])
    l, after = probes.get("leaving", {}), probes.get("after", {})
    checks.expect("presence-mode", "colours only chosen: it leaves (mode), then comes back without its world",
                  l.get("exit") == "mode" and after.get("phase") == "ready" and not after.get("world")
                  and after.get("plated") and after.get("entry") == "return", (l, after))

    lent = {"slot": "c1", "insertion": ids["j"], "state": "valid", "active": True,
            "info": {"title": "Lent", "id": "mun.lent", "accent": "#2E7EC5", "background": "#BFD9F2"}, "shape": {"state": "none"}}
    out, probes, _ = run("presence-lent", [{"at": 0, "cards": [lent]}, {"at": 800, "probe": "applied"}, {"at": 900, "quit": True}])
    a = probes.get("applied", {})
    checks.expect("presence-lent", "lent colours tint MUN at once: no transition, no plates",
                  a.get("source") == "lent" and a.get("phase") == "none" and not a.get("plated"), a)


def world_cases(shell: Shell, checks: Checks, exports: Path, packages: Path):
    def world_of(shape_record):
        document = json.loads((Path(shape_record["path"]) / shape.MANIFEST).read_text(encoding="utf-8"))
        return dict(document["world"], bytes=0), shape_record["path"]

    sea_world, sea_root = world_of(export(exports, insertion(0x400), SAMPLES / "sea"))
    broken = sample_copy(packages, "world-broken", "sea", replace={first_layer("sea"): short_png()})
    broken_world, broken_root = world_of(export(exports, insertion(0x401), broken))
    out_dir = shell.work / "world-grabs"
    out_dir.mkdir(exist_ok=True)

    def run(name, steps, under="#000000"):
        output = shell.run(name, "world.qml", {"steps": steps, "out": str(out_dir), "under": under}, exports=exports)
        return output, {w["label"]: w for w in lines(output, "WORLD")}, {g["name"]: g for g in lines(output, "GRAB")}

    base = [{"at": 0, "root": sea_root, "world": sea_world, "transition": "tide"}]
    out, probes, grabs = run("world-sea", base + [
        {"at": 1200, "probe": "ready"}, {"at": 1300, "progress": 0.45}, {"at": 1800, "grab": "world-tide"},
        {"at": 2000, "progress": 1}, {"at": 2600, "probe": "whole"}, {"at": 2700, "grab": "world-whole"},
        {"at": 3000, "probe": "moving-1"}, {"at": 4500, "probe": "moving-2"}, {"at": 4600, "still": True},
        {"at": 5200, "probe": "still-1"}, {"at": 6700, "probe": "still-2"}, {"at": 6800, "still": False, "running": False},
        {"at": 9600, "probe": "rest-1"}, {"at": 11100, "probe": "rest-2"}, {"at": 11200, "quit": True}])
    r = probes.get("ready", {})
    checks.expect("world-sea", "prepared at full detail within the 1080p budget",
                  r.get("ready") and r.get("drawn") and r.get("detail") == 0 and 0 < r.get("estimate", 0) <= r.get("budget", 0), r)
    checks.expect("world-sea", "at progress 1 it covers the canvas", probes.get("whole", {}).get("covering"), probes.get("whole"))
    moving = probes.get("moving-2", {}).get("frames", 0) - probes.get("moving-1", {}).get("frames", 0)
    checks.expect("world-sea", "a world in motion shows new frames (20 per second: 1.5 s)", moving >= 12, moving)
    still = probes.get("still-2", {}).get("frames", 0) - probes.get("still-1", {}).get("frames", 0)
    checks.expect("world-sea", "a still world shows nothing new (Reduce motion)", still <= 1, still)
    rest = probes.get("rest-2", {}).get("frames", 0) - probes.get("rest-1", {}).get("frames", 0)
    checks.expect("world-sea", "at rest the world eases to a stop and shows nothing new", rest <= 1, rest)
    tide = grabs.get("world-tide", {})
    if tide.get("path"):
        image = read_ppm(Path(tide["path"]))
        width = image[0]
        def at(x, y):
            i = (y * width + x) * 3
            return image[2][i:i + 3]
        inside, outside = at(470, 570 - 100), at(1900, 20)
        checks.expect("world-sea", "mid-tide: the world inside the front, the canvas beneath outside it",
                      sum(inside) > 60 and tuple(outside) == (0, 0, 0), (tuple(inside), tuple(outside)))
    else:
        checks.expect("world-sea", "mid-tide frame grabbed", False, tide)

    # Whole and still from the start (Reduce motion, no transition): if the
    # world is prepared while an empty frame waits to be shown, its own frame
    # still comes once that one is taken (three times: a race when it fails).
    for attempt in range(3):
        case = f"world-still-at-once-{attempt}"
        out, probes, grabs = run(case, [{"at": 0, "root": sea_root, "world": sea_world, "progress": 1, "still": True},
                                        {"at": 1500, "grab": case}, {"at": 1600, "probe": "end"}, {"at": 1700, "quit": True}])
        grab = grabs.get(case, {})
        shown = None
        if grab.get("path"):
            image = read_ppm(Path(grab["path"]))
            i = (540 * image[0] + 1500) * 3
            shown = tuple(image[2][i:i + 3])
        checks.expect(case, "a still world set whole at once is shown, not the empty frame before it",
                      shown is not None and sum(shown) > 60, (shown, probes.get("end")))

    # Every option no sample uses, drawn: a swaying layer, an orbiting
    # emitter, a light that pulses and is added, a still one screened. Two
    # grabs 2.5 s of world time apart: the bars moved, within their sway; the
    # sprites keep to their orbit around the card object and moved; the light
    # brightens the backdrop and breathes.
    W, H = 1920, 1080
    bars = [bytes(4 * W)] * (H - 160) + [b"".join(bytes([240, 240, 240, 255]) if (x // 60) % 2 == 0 else bytes(4)
                                                  for x in range(W))] * 160
    dot = [b"".join(bytes([230, 40, 40, 255]) if (x - 16) ** 2 + (y - 16) ** 2 < 196 else bytes(4) for x in range(32))
           for y in range(32)]
    options = write_package(packages / "world-options", {"format": "mun-shape/1", "world": {
        "backdrop": {"gradient": ["#101418", "#101418"]}, "rate": 20,
        "layers": [{"image": "bars.png", "motion": "sway", "speed": 90}],
        "emitters": [{"sprite": "dot.png", "count": 12, "path": "orbit", "speed": 160, "band": [0.3, 0.7]}],
        "light": [{"texture": "glow.png", "motion": "pulse", "blend": "add", "opacity": 0.25},
                  {"texture": "haze.png", "motion": "still", "blend": "screen", "opacity": 0.4}]}}, {
        "bars.png": png(W, H, bars, colour=6), "dot.png": png(32, 32, dot, colour=6),
        "glow.png": png(64, 36, [bytes([255, 255, 255, 255]) * 64] * 36, colour=6),
        "haze.png": png(64, 36, [bytes([40, 80, 120, 255]) * 64] * 36, colour=6)})
    options_world, options_root = world_of(export(exports, insertion(0x402), options))
    out, probes, grabs = run("world-options", [{"at": 0, "root": options_root, "world": options_world, "progress": 1},
                                               {"at": 1500, "grab": "options-a"}, {"at": 1600, "probe": "a"},
                                               {"at": 4000, "grab": "options-b"}, {"at": 4100, "probe": "b"},
                                               {"at": 4300, "quit": True}])
    a, b = probes.get("a", {}), probes.get("b", {})
    checks.expect("world-options", "every option accepted and drawn at full detail, in motion",
                  a.get("drawn") and a.get("detail") == 0 and b.get("frames", 0) - a.get("frames", 0) >= 30, (a, b))
    shots = [read_ppm(Path(grabs[name]["path"])) for name in ("options-a", "options-b") if grabs.get(name, {}).get("path")]
    if len(shots) == 2:
        def at(image, x, y):
            i = (y * image[0] + x) * 3
            return image[2][i:i + 3]

        def sprites(image):   # red over everything else, however the light brightens it
            return {(x, y) for y in range(0, H, 4) for x in range(0, W, 4)
                    if (lambda p: p[0] - p[1] > 90 and p[0] - p[2] > 90)(at(image, x, y))}

        def bar_edge(image):
            row = [at(image, x, H - 80)[0] > 150 for x in range(W)]
            return next((x for x in range(1, W) if row[x] and not row[x - 1]), None)

        found = [sprites(image) for image in shots]
        # The orbit: 280 to 280 + 0.6 of the band (432) canvas px around (470, 570), flattened to 0.32.
        outside = [p for group in found for p in group if abs(p[0] - 470) > 560 or abs(p[1] - 570) > 560 * 0.32 + 20]
        checks.expect("world-options", "orbit: the sprites circle the card object, and move",
                      all(found) and not outside and found[0] != found[1],
                      ([len(group) for group in found], outside[:3]))
        edges = [bar_edge(image) for image in shots]
        checks.expect("world-options", "sway: the layer moved, within its 90 px either way",
                      None not in edges and 0 < abs(edges[0] - edges[1]) <= 180, edges)
        clear = [tuple(at(image, 1700, 120)) for image in shots]
        checks.expect("world-options", "lights: added and screened over the backdrop, the added one breathing",
                      all(p[2] > 24 + 40 for p in clear) and clear[0] != clear[1], clear)
    else:
        checks.expect("world-options", "both frames grabbed", False, grabs)

    out, probes, _ = run("world-steps", base + [
        {"at": 1200, "probe": "d0"}, {"at": 1300, "stepDown": "test"}, {"at": 1600, "probe": "d1"},
        {"at": 1700, "stepDown": "test"}, {"at": 2000, "probe": "d2"}, {"at": 2100, "stepDown": "test"},
        {"at": 2600, "probe": "d3"}, {"at": 2700, "stepDown": "test"}, {"at": 3000, "probe": "d4"}, {"at": 3100, "quit": True}])
    details = [probes.get(f"d{i}", {}).get("detail") for i in range(5)]
    checks.expect("world-steps", "each step down lowers the detail by one, to none", details == [0, 1, 2, 3, 4], details)
    checks.expect("world-steps", "at none the world is not drawn", probes.get("d4", {}).get("drawn") is False, probes.get("d4"))

    out, probes, _ = run("world-broken", [{"at": 0, "root": broken_root, "world": broken_world},
                                           {"at": 1500, "probe": "after"}, {"at": 1600, "quit": True}])
    b = probes.get("after", {})
    checks.expect("world-broken", "a layer that does not decode drops the whole world: failed, not drawn",
                  b.get("ready") and b.get("failed") and not b.get("drawn"), b)
    checks.expect("world-broken", "the journal says why", "layer 1 could not be decoded" in out)


def memory_cases(shell: Shell, checks: Checks, exports: Path, packages: Path, report: dict):
    """What a world takes at its peak, the shell's own memory measured, at
    1080p and 1440p: worlds whose images keep every limit but scale large (a
    layer 512x16 and one 2048x1, a backdrop 512x16), decode to 16 bits or to a
    palette (converted on a copy), and a sample stepped down to still. Each
    world's rise over the shell without one stays within the engine's
    estimate, and the estimate within the display's budget; stepping down
    makes nothing more (the still world composed onto the backdrop in place).
    The extreme worlds are also grabbed: the canvas covered, no empty edge,
    the backdrop's middle where it should be."""
    counter = iter(range(0x700, 0x800))
    out_dir = shell.work / "memory-grabs"
    out_dir.mkdir(exist_ok=True)
    mib = 1024 * 1024

    def world_of(folder):
        shape_record = export(exports, insertion(next(counter)), folder)
        document = json.loads((Path(shape_record["path"]) / shape.MANIFEST).read_text(encoding="utf-8"))
        assert "world" in document, (folder, shape_record)
        return dict(document["world"], bytes=0), shape_record["path"]

    def package(name, world, files):
        return world_of(write_package(packages / name, {"format": "mun-shape/1", "world": world}, files))

    def solid(width, height, rgb):
        return png(width, height, [bytes(rgb) * width] * height)

    gradient = {"gradient": ["#001020", "#203040"]}
    # Red rising and green falling across its 512 columns: where the canvas
    # is cut from it shows.
    ramp = png(512, 16, [bytes(v for c in range(512) for v in (c // 2, 255 - c // 2, 128))] * 16)
    worlds = {
        "wide-layer": (3, package("memory-wide-layer", {"backdrop": gradient, "layers": [
            {"image": "wide.png", "motion": "drift", "speed": 30}]}, {"wide.png": solid(512, 16, (50, 100, 130))})),
        "thin-layer": (3, package("memory-thin-layer", {"backdrop": gradient, "layers": [{"image": "thin.png"}]},
                                  {"thin.png": solid(2048, 1, (50, 100, 130))})),
        "wide-backdrop": (0, package("memory-wide-backdrop", {"backdrop": {"image": "ramp.png"}}, {"ramp.png": ramp})),
        "deep-lights": (0, package("memory-deep-lights", {"backdrop": gradient, "light": [
            {"texture": "deep.png", "motion": "sway"}, {"texture": "stripes.png", "motion": "ripple"}]}, {
            "deep.png": png(1024, 1024, [bytes([255, 255, 255, 255, 255, 255, 64, 0]) * 1024] * 1024, depth=16, colour=6),
            "stripes.png": png(2048, 1, [bytes(i % 2 for i in range(2048))], colour=3, palette=[(0, 0, 0), (255, 255, 255)])})),
        "palette-layers": (0, package("memory-palette-layers", {"backdrop": gradient, "layers": [
            {"image": "indexed.png", "motion": "drift", "speed": 20}, {"image": "grey16.png", "motion": "parallax"}]}, {
            "indexed.png": png(2048, 512, [bytes([r % 2]) * 2048 for r in range(512)], colour=3,
                               palette=[(20, 40, 60), (200, 210, 220)]),
            "grey16.png": png(1024, 256, [bytes([0x80, 0x00]) * 1024] * 256, depth=16, colour=0)})),
        "sea": (0, world_of(SAMPLES / "sea")),
    }

    def run(name, steps, scale, end=3000):
        output = shell.run(name, "world.qml", {"steps": steps + [{"at": end, "quit": True}], "out": str(out_dir)},
                           exports=exports, scale=scale)
        return output, {w["label"]: w for w in lines(output, "WORLD")}, {g["name"]: g for g in lines(output, "GRAB")}

    # The shell's own variation between two runs (its allocator, Qt's caches).
    slack = 6 * mib
    for size, scale in (("1080p", 1), ("1440p", 4 / 3)):
        run(f"memory-none-{size}", [{"at": 2500, "probe": "end"}], scale)
        none = shell.peak_kib[f"memory-none-{size}"] * 1024
        for key, (detail, (world, root)) in worlds.items():
            case = f"memory-{key}-{size}"
            # Brought in by a transition, so the transition's content is made too.
            out, probes, _ = run(case, [{"at": 0, "root": root, "world": world, "transition": "fade"},
                                        {"at": 400, "progress": 0.5}, {"at": 900, "progress": 1},
                                        {"at": 2500, "probe": "end"}], scale)
            end = probes.get("end", {})
            rise = shell.peak_kib[case] * 1024 - none
            report.setdefault("memory", {})[case] = {
                "detail": end.get("detail"), "estimate_mib": round(end.get("estimate", 0) / mib, 1),
                "budget_mib": round(end.get("budget", 0) / mib, 1), "rise_mib": round(rise / mib, 1)}
            checks.expect(case, f"drawn at detail {detail}", end.get("drawn") and end.get("detail") == detail, end)
            checks.expect(case, "its estimate within the display's budget",
                          0 < end.get("estimate", 0) <= end.get("budget", 0), end)
            checks.expect(case, "the memory it adds, at its peak, within its estimate",
                          rise <= end.get("estimate", 0) + slack,
                          (round(rise / mib, 1), round(end.get("estimate", 0) / mib, 1)))
        world, root = worlds["sea"][1]
        case = f"memory-sea-steps-{size}"
        out, probes, _ = run(case, [{"at": 0, "root": root, "world": world, "transition": "fade"},
                                    {"at": 400, "progress": 0.5}, {"at": 900, "progress": 1},
                                    {"at": 1300, "stepDown": "test"}, {"at": 1600, "stepDown": "test"},
                                    {"at": 1900, "stepDown": "test"}, {"at": 2500, "probe": "end"}], scale)
        stepped = shell.peak_kib[case] * 1024 - shell.peak_kib[f"memory-sea-{size}"] * 1024
        report["memory"][case] = {"detail": probes.get("end", {}).get("detail"), "over_unstepped_mib": round(stepped / mib, 1)}
        checks.expect(case, "stepped down to still", probes.get("end", {}).get("detail") == 3, probes.get("end"))
        checks.expect(case, "the still world composed onto the backdrop in place (no copy of it)",
                      "still world composed in place" in out, "")
        checks.expect(case, "stepping down raises no peak", stepped <= 3 * mib, round(stepped / mib, 1))

    # How the extreme worlds look (at 1080p): the canvas covered to its
    # edges, the backdrop cut from its middle.
    def pixel(image, x, y):
        i = (y * image[0] + x) * 3
        return tuple(image[2][i:i + 3])

    for key in ("wide-layer", "thin-layer", "wide-backdrop"):
        world, root = worlds[key][1]
        out, _, grabs = run(f"look-{key}", [{"at": 0, "root": root, "world": world, "transition": "fade", "progress": 0.999,
                                             "still": True}, {"at": 1300, "progress": 1}, {"at": 1800, "grab": key}],
                            1, end=2300)
        grab = grabs.get(key, {})
        if not grab.get("path"):
            checks.expect(f"look-{key}", "grabbed", False, grab)
            continue
        image = read_ppm(Path(grab["path"]))
        points = [(x, y) for x in (0, 1, 480, 960, 1440, 1918, 1919) for y in (0, 1, 540, 1078, 1079)]
        if key != "wide-backdrop":
            off = [(p, pixel(image, *p)) for p in points if max(abs(a - b) for a, b in zip(pixel(image, *p), (50, 100, 130))) > 2]
            checks.expect(f"look-{key}", "the layer covers the canvas to its edges", not off, off[:4])
        else:
            # Cover: 512x16 to 34560x1080, its middle 1920 columns shown:
            # source columns 241.8 to 270.2, red (column / 2) 121 to 135.
            reds = {x: pixel(image, x, 540)[0] for x in (0, 960, 1919)}
            edges = [pixel(image, x, y) for x in (0, 1919) for y in (0, 540, 1079)]
            checks.expect("look-wide-backdrop", "its middle is shown: red 119-123 at the left, 126-129 in the "
                          "middle, 133-137 at the right", 119 <= reds[0] <= 123 and 126 <= reds[960] <= 129
                          and 133 <= reds[1919] <= 137, reds)
            checks.expect("look-wide-backdrop", "no empty edge", all(p[2] >= 120 for p in edges), edges)


def home_cases(shell: Shell, checks: Checks, exports: Path, packages: Path, report: dict, design: str = "previous",
               api: str = "software", display: str = None):
    """The shell's own Main.qml, against stand-ins for the card service and
    the launcher: the moments of docs/shape.md, "How the console uses a
    package". In Home's `design`, on `api`: "software", Qt Quick's software
    renderer (offscreen, or a board's display); "opengl", OpenGL on the X
    `display` (Xvfb) or a board's GPU.

    A player's steps and a card's events follow the shell's states, not two
    clocks: a step waits for the state it needs (the scene's `when`), and a
    stand-in service sends what follows a moment the scene has shown (its
    {"on": ...}), each within a limit whose passing fails the case. How long
    things take is Checks.duration."""
    slow = sample_copy(packages, "home-slow", "sea", change=lambda d: d["transition"].update(seconds=4.0))
    broken = sample_copy(packages, "home-broken", "sea", replace={first_layer("sea"): short_png()})
    counter = iter(range(0x500, 0x600))

    def card(package):
        number = insertion(next(counter))
        return number, record(number, export(exports, number, package))

    def serve(name, scripts, launcher=None, answer=None):
        return Service(shell.work / f"{name}.sock", scripts), \
               Service(shell.work / f"{name}-launch.sock", launcher or [[(0, {"type": "snapshot", "state": "idle"})]], answer)

    def run(name, cardd, launchd, steps, grabs=(), settings="", end=9000, trace=False, until=None, runtime=None,
            kill_when=None, env=None):
        # `until`: a state to wait for after the steps (at most 20 s); the
        # scene then ends 1.5 s later, and not before `end`. `runtime`:
        # another run's runtime directory, as a shell started again finds it
        # (its markers kept); `kill_when`: see Shell.run.
        out_dir = shell.work / name / "grabs"
        out_dir.mkdir(parents=True, exist_ok=True)
        runtime = runtime or shell.work / name / "runtime"
        runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        (runtime / "started").write_text("")   # after a game: no start-up

        # The stand-ins follow the scene: each PHASE line's label (a probe)
        # and its phase are events they may wait for.
        def watch(line):
            found = re.search(r"PHASE (\{.*\})\s*$", line)
            try:
                shown = json.loads(found.group(1)) if found else None
            except ValueError:
                shown = None
            if shown:
                for service in (cardd, launchd):
                    service.signal(shown["label"])
                    service.signal("phase:" + shown["phase"])
        tail = [{"when": until, "within": 20000, "probe": "until"}] if until else []
        try:
            output = shell.run(name, "home.qml", {"steps": list(steps) + tail + [{"at": end, "wait": 1500, "quit": True}],
                                                  "grabs": list(grabs), "out": str(out_dir), "trace": trace},
                               runtime=runtime, socket_path=cardd.path, launcher=launchd.path, exports=exports,
                               settings=settings, timeout=end / 1000 + 120, display=display, design=design,
                               software=api == "software", watch=watch, kill_when=kill_when, env=env)
        finally:
            cardd.close()
            launchd.close()
        phases = [p for p in lines(output, "PHASE")]
        # The scene measures what it finds: it must have found the design
        # asked for, its ten menu entries (four on Home, six in Settings) and
        # its card object, or a green result would say nothing.
        start = next((p for p in phases if p["label"] == "start"), None)
        drawn = re.search(r"mun-shell: renderer: (\w+)", output)
        checks.expect(name, f"the {design} design came up on {api}, its 11 menu entries (Home's 4, Settings' 7) and its card object found",
                      start is not None and start.get("design") == design and start.get("entriesFound") == 11
                      and start.get("cardsFound") == 1 and drawn is not None and drawn.group(1) == api,
                      (start and {k: start.get(k) for k in ("design", "entriesFound", "cardsFound")}, drawn and drawn.group(1)))
        late = lines(output, "TIMEOUT")
        checks.expect(name, "every state a step waited for came within its limit", not late,
                      [{k: t.get(k) for k in ("t", "step", "when", "within")} for t in late[:3]])
        missed = cardd.errors + launchd.errors
        checks.expect(name, "every moment a stand-in waited for came within its limit", not missed, missed[:3])
        return output, phases, {g["name"]: g for g in lines(output, "GRAB")}

    def first(phases, since=None, **match):
        # The first line matching, after `since` (a line) if given.
        for p in phases:
            if since is not None and p["t"] <= since["t"]:
                continue
            if all(p.get(k) == v for k, v in match.items()):
                return p
        return None

    # Home's first entry (docs/library.md): Games on a console with a
    # library, in MUN Disk's place, never beside it; the card's own entry on
    # a console without one, as before.
    for name, extra, entries, focused in (
            ("home-library", {"library": {"locations": ["console"], "packages": []}},
             ["library", "games", "settings", "power"], "Games"),
            ("home-no-library", {}, ["card", "games", "settings", "power"], None)):
        cardd, launchd = serve(name, [[(0, dict(snapshot(), **extra))]])
        output, phases, _ = run(name, cardd, launchd, [{"at": 1500, "probe": "entries"}], end=3000)
        seen = first(phases, label="entries") or first(phases, label="start")
        checks.expect(name, f"Home's entries are {', '.join(entries)}", seen is not None and seen.get("home") == entries,
                      seen and seen.get("home"))
        if focused:
            checks.expect(name, f"and the first, in focus, is {focused}", seen is not None and seen.get("focused") == focused,
                          seen and seen.get("focused"))
        slot = "No games" if extra else "Slot empty"
        checks.expect(name, f"the status line says {slot!r}", seen is not None and seen.get("slot") == slot,
                      seen and seen.get("slot"))

    # Choosing a game of the library (docs/library.md): its options come with
    # the focus on Play, and the next press of Accept starts it, once. The
    # focus used to fall back to Home while the game was being opened, so
    # that press entered the options instead of playing.
    name = "home-library-play"
    package = {"key": "console/probe.mundisk", "location": "console", "file": "probe.mundisk", "state": "valid",
               "id": "studio.probe", "title": "Probe", "version": "1.0.0", "kind": "game", "runnable": True,
               "edition": "e" * 64, "trust": "local", "cover": "", "error": None}
    chosen = {"slot": "c1", "insertion": insertion(next(counter)), "device": "loop0", "serial": "NPT-lib-probe",
              "state": "reading", "active": True, "info": None, "error": None, "shape": None, "edition": "", "trust": "",
              "library": {"key": package["key"], "location": "console", "saves": "console"}}
    ready = dict(chosen, state="valid", edition="e" * 64, trust="local",
                 info={"id": "studio.probe", "title": "Probe", "version": "1.0.0", "kind": "game",
                       "entry": "content/probe", "root": "content", "runnable": True})
    # Another game before it in the list: the focus stands on the second row
    # when the game is chosen, and must still land on Play, the first option.
    other = dict(package, key="console/alpha.mundisk", file="alpha.mundisk", id="studio.alpha", title="Alpha",
                 edition="a" * 64)
    cardd = Service(shell.work / f"{name}.sock",
                    [[(0, dict(snapshot(), library={"locations": ["console"], "packages": [other, package]}))]])

    def choose(service, message):
        if message.get("type") == "select":
            # Answered for the game asked for, by its key: a stand-in that
            # opened Probe whatever was asked would hide a wrong choice.
            asked_for = {p["key"]: p for p in (other, package)}.get(message.get("key"))
            if asked_for is None:
                service.push({"type": "selected", "ok": False,
                              "error": {"code": "package_unavailable", "message": "El juego ya no está en la biblioteca"}})
                return
            library = {"key": asked_for["key"], "location": "console", "saves": "console"}
            service.push({"type": "selected", "ok": True, "slot": "c1", "serial": chosen["serial"]})
            cardd.push({"type": "card", "card": dict(chosen, library=library)})
            time.sleep(0.4)          # the moment with nothing to choose: the game is being opened
            cardd.push({"type": "card", "card": dict(ready, library=library, edition=asked_for["edition"],
                                                     info=dict(ready["info"], id=asked_for["id"], title=asked_for["title"]))})
        elif message.get("type") == "launch":
            service.push({"type": "launch_result", "accepted": True, "session": "s1"})
            service.push({"type": "session", "state": "preparing"})
    launchd = Service(shell.work / f"{name}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]], choose)
    output, phases, _ = run(name, cardd, launchd, [
        {"at": 1500, "call": "enter"}, {"wait": 300, "call": "move", "args": [1]}, {"wait": 300, "probe": "list"},
        {"wait": 100, "call": "enter"},
        {"when": {"card": "valid"}, "within": 10000, "wait": 300, "probe": "chosen"},
        {"wait": 100, "call": "enter"}, {"wait": 700, "call": "enter"}, {"wait": 300, "call": "enter"},
        {"wait": 300, "probe": "after"}], end=6000)
    listed, opened = first(phases, label="list"), first(phases, label="chosen")
    asked = [m.get("type") for m in launchd.received]
    checks.expect(name, "Games lists the games, the second in focus", listed is not None and listed.get("level") == 2
                  and listed.get("option") == "Probe", listed and (listed.get("level"), listed.get("option")))
    checks.expect(name, "chosen once, it opens with the focus on Play", opened is not None and opened.get("level") == 2
                  and opened.get("option") == "Play" and asked.count("select") == 1,
                  (opened and (opened.get("level"), opened.get("option")), asked))
    selects = [m for m in launchd.received if m.get("type") == "select"]
    checks.expect(name, "the choice names the second game's key and the edition its row showed",
                  len(selects) == 1 and selects[0].get("key") == package["key"]
                  and selects[0].get("edition") == package["edition"],
                  [(m.get("key"), m.get("edition")) for m in selects])
    checks.expect(name, "and the game opened is that one", opened is not None and opened.get("title") == "Probe",
                  opened and opened.get("title"))
    checks.expect(name, "the next press of Accept starts it, and further presses do not start it again",
                  asked.count("launch") == 1, asked)

    # Back from a game to the list, the focus returns to its row once and
    # then moves freely. Restored at every redraw of the list (its cover
    # follows the focus), it stayed on the last game chosen for good: on a
    # console, with a card of two games, the other could not be reached.
    name = "home-library-back"
    cardd = Service(shell.work / f"{name}.sock",
                    [[(0, dict(snapshot(), library={"locations": ["console"], "packages": [other, package]}))]])

    def choose_and_leave(service, message):
        if message.get("type") == "select":
            choose(service, message)
        elif message.get("type") == "release":
            cardd.push({"type": "removed", "slot": "c1", "insertion": chosen["insertion"], "device": "loop0",
                        "serial": chosen["serial"]})
            service.push({"type": "released", "ok": True, "slot": "c1", "serial": chosen["serial"]})
    launchd = Service(shell.work / f"{name}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]], choose_and_leave)
    output, phases, _ = run(name, cardd, launchd, [
        {"at": 1500, "call": "enter"}, {"wait": 300, "call": "move", "args": [1]}, {"wait": 200, "call": "enter"},
        {"when": {"card": "valid"}, "within": 10000, "wait": 300, "call": "back"},
        {"when": {"card": "absent"}, "within": 10000, "wait": 400, "probe": "returned"},
        {"wait": 100, "call": "move", "args": [-1]}, {"wait": 500, "probe": "moved"},
        {"wait": 100, "call": "move", "args": [1]}, {"wait": 500, "probe": "moved-back"}], end=7000)
    returned, moved, moved_back = (first(phases, label=label) for label in ("returned", "moved", "moved-back"))
    checks.expect(name, "back from the game, the list has the focus on that game's row",
                  returned is not None and returned.get("level") == 2 and returned.get("option") == "Probe",
                  returned and (returned.get("level"), returned.get("option")))
    checks.expect(name, "and the focus then moves to the other game and stays there",
                  moved is not None and moved.get("option") == "Alpha", moved and moved.get("option"))
    checks.expect(name, "and back again", moved_back is not None and moved_back.get("option") == "Probe",
                  moved_back and moved_back.get("option"))
    # The list's cover followed the focus from inside the panel the rows come
    # from: Qt reported the loop and, at a change of game, the panel was read
    # with no rows, which sent the focus back to Home.
    checks.expect(name, "the list and its focus do not depend on each other (no binding loop)",
                  "Binding loop" not in output, [line for line in output.splitlines() if "Binding loop" in line][:2])
    sounded = [s["name"] for s in lines(output, "SYSSOUND")]
    checks.expect(name, "leaving a game for the list sounds as going back, not as a medium taken out",
                  "eject" not in sounded and sounded.count("back") == 1, sounded)

    def surfaces_hold(case, grab, name, dressed_only=False, sample=False):
        # dressed_only: MUN's entries, dimmed while the options have the
        # focus, are MUN's own look, not measured here. sample: a grab at a
        # point of a moving transition, which a slow machine may pass between
        # two frames (no frame at that point to grab): its absence is then a
        # duration, judged or recorded; a state that lasts (the first dressed
        # frame, present, Settings) must always be grabbed.
        if not grab or not grab.get("path"):
            if sample:
                checks.duration(case, f"{name}: a frame at that point of the transition grabbed", False,
                                "the transition passed that point between two frames")
            else:
                checks.expect(case, f"{name}: grabbed", False, grab)
            return
        image = read_ppm(Path(grab["path"]))
        where = grab["regions"]
        low = {}
        for e in where["entries"]:
            if dressed_only and not e["shaped"]:
                continue
            if e["shaped"] and e["effective"] < 0.999:
                low[e["label"]] = ("opacity", e["effective"])
                continue
            measured = text_contrast(image, e["box"])
            if measured["ratio"] < TEXT_RATIO:
                low[e["label"]] = (measured["ratio"], round(e["reached"], 2))
        if where.get("panel"):
            measured = text_contrast(image, where["panel"]["text"])
            if measured["ratio"] < TEXT_RATIO:
                low["panel"] = (measured["ratio"], round(where["panel"]["reached"], 2))
        # A point of the world clear of every surface: what the grab shows of it.
        i = (960 * image[0] + 1150) * 3
        report.setdefault("home", {})[f"{case} {name}"] = {"progress": round(grab["progress"], 3), "low": low,
                                                          "world_at_1150_960": tuple(image[2][i:i + 3])}
        checks.expect(case, f"{name} (progress {grab['progress']:.2f}): every entry's and the panel's text keeps 4.5:1",
                      not low, low)

    def whole_when_dressed(case, out):
        # On every frame an entry is dressed, its opacity on screen is 1.
        samples = lines(out, "TRACE")
        low = [(t["t"], e["label"], e["effective"]) for t in samples for e in t["entries"]
               if e["shaped"] and e["effective"] < 0.999]
        checks.expect(case, "a dressed entry is whole (opacity 1 on screen) on every frame it is dressed",
                      bool(samples) and any(e["shaped"] for t in samples for e in t["entries"]) and not low, low[:6])

    def eases_to_mun(case, out):
        # An entry turning back into MUN's eases into MUN's look: no step.
        # The samples come from the scene's 16 ms timer, so each step found
        # also says when the sample before it was taken and the gap between
        # them: a step across a long gap is the shell's loop stalled (a
        # starved machine), one across a frame's gap is the curve itself.
        # Either is a failure; the gap only says which it was.
        steps, last = [], {}
        for t in lines(out, "TRACE"):
            for e in t["entries"]:
                before = last.get(e["label"])
                if before and not e["shaped"] and abs(e["opacity"] - before["opacity"]) > 0.35:
                    steps.append((t["t"], e["label"], before["opacity"], e["opacity"],
                                  {"previous_ms": before["trace_ms"], "gap_ms": t["t"] - before["trace_ms"],
                                   "phase": (before["phase"], t.get("phase")),
                                   "shaped": (before["shaped"], e["shaped"]),
                                   "dimmed": (before.get("dimmed"), e.get("dimmed"))}))
                last[e["label"]] = dict(e, trace_ms=t["t"], phase=t.get("phase"))
        checks.expect(case, "MUN's entries change their opacity smoothly, never in one step", not steps, steps[:6])

    def first_dressed(out):
        for t in lines(out, "TRACE"):
            if any(e["shaped"] for e in t["entries"]):
                return t
        return None

    # An arrival: the tide, the cue, the surfaces as the front reaches them.
    x, rx = card(SAMPLES / "sea")
    cardd, launchd = serve("home-arrival", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, grabs = run("home-arrival", cardd, launchd, [], grabs=[
        {"name": "tide-20", "phase": "entering", "at": 0.2}, {"name": "tide-45", "phase": "entering", "at": 0.45},
        {"name": "tide-70", "phase": "entering", "at": 0.7}, {"name": "present", "phase": "present"}], end=4000,
        until={"phase": "present"})
    entering, present = first(phases, phase="entering"), first(phases, phase="present")
    checks.expect("home-arrival", "an arrival comes in with the package's tide",
                  entering is not None and entering["entry"] == "arrival" and entering["kind"] == "tide"
                  and present is not None, (entering, present))
    took = present["t"] - entering["t"] if entering and present else None
    checks.duration("home-arrival", "the tide takes the package's 3.2 s (2.6 to 4.4 s)", took is not None and 2600 <= took <= 4400,
                    took)
    checks.expect("home-arrival", "adopted as an arrival, its cue due", [a["live"] for a in lines(out, "ADOPTED")] == [True],
                  lines(out, "ADOPTED"))
    cues = [s for s in lines(out, "SOUND") if s["name"] == "insert"]
    checks.expect("home-arrival", "the cue plays once, as the tide begins",
                  len(cues) == 1 and entering is not None and cues[0]["phase"] == "entering", (cues, entering and entering["t"]))
    checks.duration("home-arrival", "the cue within 0.3 s of the tide's start",
                    len(cues) == 1 and entering is not None and abs(cues[0]["t"] - entering["t"]) <= 300,
                    (cues, entering and entering["t"]))
    for name in ("tide-20", "tide-45", "tide-70", "present"):
        surfaces_hold("home-arrival", grabs.get(name), name, sample=name != "present")

    # A dialog open: the arrival waits for Home.
    x, rx = card(SAMPLES / "sea")
    result = {"type": "snapshot", "state": "idle", "last_result": {"session": "s1", "reason": "exited", "title": "Test"}}
    cardd, launchd = serve("home-dialog", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]], [[(0, result)]])
    out, phases, _ = run("home-dialog", cardd, launchd, [
        {"when": {"phase": "ready"}, "probe": "waiting"}, {"wait": 1500, "probe": "still-waiting"},
        {"call": "dismissResult", "probe": "dismissed"}], end=1000, until={"phase": "present"})
    still, dismissed, entering = first(phases, label="still-waiting"), first(phases, label="dismissed"), first(phases, phase="entering")
    checks.expect("home-dialog", "with the session's dialog open the identity waits, ready; dismissed, it comes in",
                  still is not None and still["phase"] == "ready" and still["modal"] and dismissed is not None
                  and entering is not None and entering["t"] >= dismissed["t"], (still, dismissed, entering))

    # Back from a game under the same dialog: a short fade, at once.
    x, rx = card(SAMPLES / "sea")
    cardd, launchd = serve("home-return", [[(0, snapshot(rx))]], [[(0, result)]])
    out, phases, _ = run("home-return", cardd, launchd, [], end=1000, until={"phase": "present"})
    entering, present = first(phases, phase="entering"), first(phases, phase="present")
    checks.expect("home-return", "found at start (after a game): a fade, even under a dialog",
                  entering is not None and entering["entry"] == "return" and entering["kind"] == "fade" and entering["modal"]
                  and present is not None, (entering, present))
    checks.duration("home-return", "the fade is short (1.2 s at most)",
                    entering is not None and present is not None and present["t"] - entering["t"] <= 1200, (entering, present))
    checks.expect("home-return", "no cue", [a["live"] for a in lines(out, "ADOPTED")] == [False]
                  and not [s for s in lines(out, "SOUND") if s["name"] == "insert"], lines(out, "ADOPTED"))
    sounded = [s["name"] for s in lines(out, "SYSSOUND")]
    checks.expect("home-return", "the game's result, shown on return, sounds once", sounded.count("game_return") == 1, sounded)

    # Removed while the tide comes in: back to MUN at once, the way it came.
    x, rx = card(slow)
    cardd, launchd = serve("home-removal", [[(0, snapshot()), (0.6, {"type": "card", "card": rx}),
                                             ({"on": "phase:entering", "after": 1.0},
                                              {"type": "removed", "slot": "c1", "insertion": x})]])
    out, phases, grabs = run("home-removal", cardd, launchd, [{"when": {"phase": "leaving"}, "probe": "left"}],
                             grabs=[{"name": "leaving", "phase": "leaving", "at": 0.99}], end=1000, until={"phase": "none"})
    leaving = first(phases, phase="leaving")
    gone = first(phases, since=leaving, phase="none") if leaving else None
    checks.expect("home-removal", "removed mid-tide: it leaves (removal) by the same tide, from where it was",
                  leaving is not None and leaving["exit"] == "removal" and leaving["kind"] == "tide" and leaving["progress"] < 1,
                  leaving)
    checks.expect("home-removal", "then MUN alone", gone is not None and gone["source"] == "none", gone)
    # docs/shape.md: 0.5 s back to MUN; 0.3 s more for the frames between.
    checks.duration("home-removal", "MUN in the 0.5 s the contract gives (0.8 s measured at most)",
                    gone is not None and leaving is not None and gone["t"] - leaving["t"] <= 800, (leaving, gone))

    # Eject safely: the identity stays until the release is confirmed, then leaves.
    def eject(ok):
        x, rx = card(SAMPLES / "sea")
        cardd = Service(shell.work / f"home-eject-{ok}.sock", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])

        def answer(service, message):
            if message.get("type") == "release":
                # Confirmed only once the scene has looked (`asked`), as a
                # card service takes its time; never if it does not look.
                if not service.expect("asked", 30):
                    return
                time.sleep(0.2)
                if ok:
                    cardd.push({"type": "card", "card": dict(rx, state="released", info=None)})
                    service.push({"type": "released", "ok": True, "slot": "c1", "serial": rx["serial"]})
                else:
                    service.push({"type": "released", "ok": False, "slot": "c1", "serial": rx["serial"],
                                  "error": {"code": "card_busy", "message": "La tarjeta sigue en uso; no la retires"}})
        launchd = Service(shell.work / f"home-eject-{ok}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]], answer)
        steps = [{"when": {"phase": "present"}, "probe": "before"}, {"wait": 300, "call": "eject"}, {"wait": 100, "probe": "asked"}]
        if ok:
            out, phases, _ = run("home-eject-ok", cardd, launchd, steps + [{"when": {"phase": "leaving"}, "probe": "leaving"}],
                                 end=1000, until={"phase": "none"})
        else:
            out, phases, _ = run("home-eject-busy", cardd, launchd, steps + [{"wait": 3000, "probe": "later"}], end=1000)
        return out, phases, launchd

    out, phases, launchd = eject(True)
    asked, leaving = first(phases, label="asked"), first(phases, phase="leaving")
    gone = first(phases, since=leaving, phase="none") if leaving else None
    checks.expect("home-eject-ok", "asked to eject, the identity stays until the release is confirmed",
                  asked is not None and asked["phase"] == "present" and any(m.get("type") == "release" for m in launchd.received),
                  (asked, launchd.received))
    checks.expect("home-eject-ok", "confirmed: it leaves (release) with the package's out tide, to MUN",
                  leaving is not None and leaving["exit"] == "release" and leaving["kind"] == "tide" and gone is not None,
                  (leaving, gone))
    checks.duration("home-eject-ok", "the out tide takes the package's 2.4 s (1.8 to 3.4 s)",
                    leaving is not None and gone is not None and 1800 <= gone["t"] - leaving["t"] <= 3400, (leaving, gone))
    sounded = [s["name"] for s in lines(out, "SYSSOUND")]
    checks.expect("home-eject-ok", "the release done sounds, and so does Shape leaving",
                  sounded.count("eject") == 1 and sounded.count("shape_exit") == 1 and "warning" not in sounded, sounded)
    out, phases, launchd = eject(False)
    later = first(phases, label="later")
    checks.expect("home-eject-busy", "a release that fails keeps the identity",
                  later is not None and later["phase"] == "present" and first(phases, phase="leaving") is None, later)
    sounded = [s["name"] for s in lines(out, "SYSSOUND")]
    checks.expect("home-eject-busy", "refused: a warning, not the release's sound",
                  sounded.count("warning") == 1 and "eject" not in sounded and "shape_exit" not in sounded, sounded)

    # Another card: the first leaves, the second comes in with its own transition.
    x, rx = card(SAMPLES / "sea")
    y, ry = card(SAMPLES / "paper")
    cardd, launchd = serve("home-change", [[(0, snapshot()), (0.6, {"type": "card", "card": rx}),
                                            ({"on": "phase:present", "after": 1.0}, {"type": "removed", "slot": "c1", "insertion": x}),
                                            ({"wait": 0.1}, {"type": "card", "card": ry})]])
    out, phases, _ = run("home-change", cardd, launchd, [], end=1000, until={"phase": "present", "insertion": y})
    left = [p for p in phases if p["phase"] in ("leaving", "none", "ready", "entering", "present")]
    second = [p for p in left if p["insertion"] == y and p["phase"] == "entering"]
    checks.expect("home-change", "A leaves (removal); B then comes in (arrival, its sweep)",
                  first(phases, phase="leaving", exit="removal") is not None and second and second[0]["entry"] == "arrival"
                  and second[0]["kind"] == "sweep", [(p["phase"], p["insertion"][-3:], p["exit"], p["kind"]) for p in left])

    # The player's choices.
    x, rx = card(SAMPLES / "sea")
    cardd, launchd = serve("home-reduce-motion", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, _ = run("home-reduce-motion", cardd, launchd, [
        {"when": {"phase": "present"}, "wait": 2500, "probe": "still-1"}, {"wait": 1500, "probe": "still-2"}],
        settings="[display]\nreduce-motion=on\n", end=1000)
    entering = first(phases, phase="entering")
    still = [first(phases, label=f"still-{i}") for i in (1, 2)]
    checks.expect("home-reduce-motion", "Reduce motion: a fade instead of the tide, and a still world",
                  entering is not None and entering["kind"] == "fade" and all(still)
                  and still[0]["still"] and still[1]["frames"] - still[0]["frames"] <= 1, (entering, still))

    x, rx = card(SAMPLES / "sea")
    cardd, launchd = serve("home-colours", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, _ = run("home-colours", cardd, launchd, [{"when": {"phase": "present"}, "wait": 500, "probe": "after"}],
                         settings="[shape]\nmode=colours\n", end=1000)
    after = first(phases, label="after")
    checks.expect("home-colours", "Colors only: the identity comes in without a world",
                  after is not None and after["phase"] == "present" and not after["world"] and not after["worldDrawn"], after)

    x, rx = card(SAMPLES / "sea")
    cardd, launchd = serve("home-off", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, _ = run("home-off", cardd, launchd, [{"at": 3000, "probe": "after"}], settings="[shape]\nmode=off\n", end=3500)
    checks.expect("home-off", "Off: MUN alone", all(p["phase"] == "none" and p["source"] == "none" for p in phases), phases)

    x, rx = card(broken)
    cardd, launchd = serve("home-broken", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, _ = run("home-broken", cardd, launchd, [{"when": {"phase": "present"}, "wait": 500, "probe": "after"}], end=1000)
    after = first(phases, label="after")
    checks.expect("home-broken", "a world that does not decode: the identity comes in, the palette over MUN's world",
                  after is not None and after["phase"] == "present" and after["worldFailed"] and not after["worldDrawn"], after)

    # Settings over the world, and the options focused, measured.
    x, rx = card(SAMPLES / "sea")
    cardd, launchd = serve("home-settings", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, grabs = run("home-settings", cardd, launchd, [
        {"when": {"phase": "present"}, "call": "enter"}, {"when": {"level": 2}, "wait": 1200, "grab": "options"},
        {"wait": 300, "call": "back"}, {"when": {"level": 0}, "wait": 200, "set": {"mainIndex": 2}},
        {"wait": 200, "call": "enter"}, {"when": {"level": 1}, "wait": 1300, "grab": "settings"},
        {"wait": 200, "probe": "settings"}], end=1000)
    surfaces_hold("home-settings", grabs.get("options"), "options focused")
    surfaces_hold("home-settings", grabs.get("settings"), "Settings over the scrimmed world")
    settings = first(phases, label="settings")
    checks.expect("home-settings", "in Settings the world is under MUN's scrim",
                  settings is not None and settings["level"] == 1 and settings["dim"] > 0.7, settings)
    checks.expect("home-settings", "Settings has its seven sections, in order, and no account",
                  settings is not None and settings["sections"] == ["display", "sound", "appearance", "language",
                                                                    "network", "controllers", "system"], settings)

    # Language and time's clock (src/timecontrol.h), against a stand-in for
    # timedatectl: who sets the time, the zone, and the zone list's way in
    # and out. The list opens on the region of the zone in use and on that
    # zone; Back steps out one list at a time and lands on Time zone.
    fake = shell.work / "fake-bin"
    fake.mkdir(parents=True, exist_ok=True)
    (fake / "timedatectl").write_text("#!/bin/sh\nprintf 'Timezone=Europe/Madrid\\nNTP=no\\nCanNTP=yes\\nNTPSynchronized=no\\n'\n")
    (fake / "timedatectl").chmod(0o755)
    language = 3
    steps = [{"at": 1500, "set": {"mainIndex": 2}}, {"wait": 200, "call": "enter"},
             {"when": {"level": 1}, "wait": 500, "set": {"settingsIndex": language}}, {"wait": 100, "call": "enter"},
             {"when": {"level": 2}, "wait": 1500, "probe": "section"},
             {"wait": 100, "set": {"optionIndex": 4}}, {"wait": 100, "call": "enter"}, {"wait": 600, "probe": "regions"},
             {"wait": 100, "call": "enter"}, {"wait": 600, "probe": "zones"},
             {"wait": 100, "call": "back"}, {"wait": 600, "probe": "back-regions"},
             {"wait": 100, "call": "back"}, {"wait": 600, "probe": "back-section"}]
    cardd, launchd = serve("home-clock", [[(0, snapshot())]])
    out, phases, _ = run("home-clock", cardd, launchd, steps, end=1000,
                         env={"PATH": str(fake) + os.pathsep + os.environ.get("PATH", "")})
    section, regions, zones, back_regions, back_section = (first(phases, label=label) for label in
                                                            ("section", "regions", "zones", "back-regions", "back-section"))
    picked = lambda p: p and (p.get("level"), p.get("title"), p.get("option"))
    checks.expect("home-clock", "Language and time says who sets the time and offers the zone",
                  section is not None and section.get("title") == "Language and time", picked(section))
    checks.expect("home-clock", "Time zone opens the regions on the zone's own region",
                  regions is not None and regions.get("title") == "Time zone" and regions.get("option") == "Europe", picked(regions))
    checks.expect("home-clock", "a region opens on the zone in use",
                  zones is not None and zones.get("title") == "Europe" and zones.get("option") == "Madrid", picked(zones))
    checks.expect("home-clock", "Back returns to the regions, on that region",
                  back_regions is not None and back_regions.get("title") == "Time zone" and back_regions.get("option") == "Europe",
                  picked(back_regions))
    checks.expect("home-clock", "and Back again to the section, on Time zone, still in Settings",
                  back_section is not None and back_section.get("level") == 2 and back_section.get("option") == "Time zone",
                  picked(back_section))

    # The time by hand: Left and Right change a field on screen, A sets the
    # time the fields show, A with nothing changed sets nothing, Back with a
    # change not set asks (Back in the dialog stays, the change kept; Leave
    # it goes back without setting). A stand-in for sudo records what the
    # shell asked the clock's helper.
    asked = shell.work / "sudo-asked.log"
    asked.unlink(missing_ok=True)
    (fake / "sudo").write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{asked}'\n")
    (fake / "sudo").chmod(0o755)
    hour_row = 8
    steps = [{"at": 1500, "set": {"mainIndex": 2}}, {"wait": 200, "call": "enter"},
             {"when": {"level": 1}, "wait": 500, "set": {"settingsIndex": language}}, {"wait": 100, "call": "enter"},
             {"when": {"level": 2}, "wait": 1500, "set": {"optionIndex": hour_row}},
             {"wait": 100, "call": "enter"}, {"wait": 400, "probe": "untouched"},
             {"wait": 100, "call": "side", "args": [1]}, {"wait": 300, "probe": "edited"},
             {"wait": 100, "call": "back"}, {"wait": 400, "probe": "asked"},
             {"wait": 100, "call": "back"}, {"wait": 400, "probe": "kept"},
             {"wait": 100, "call": "enter"}, {"wait": 900, "probe": "set"},
             {"wait": 100, "call": "side", "args": [1]}, {"wait": 100, "call": "back"},
             {"wait": 400, "set": {"modalIndex": 1}}, {"wait": 100, "call": "enter"}, {"wait": 600, "probe": "left"}]
    cardd, launchd = serve("home-clock-manual", [[(0, snapshot())]])
    out, phases, _ = run("home-clock-manual", cardd, launchd, steps, end=1000,
                         env={"PATH": str(fake) + os.pathsep + os.environ.get("PATH", "")})
    untouched, edited, asked_p, kept, set_p, left = (first(phases, label=label) for label in
                                                     ("untouched", "edited", "asked", "kept", "set", "left"))
    calls = asked.read_text().splitlines() if asked.exists() else []
    sets = [c for c in calls if " set " in c]
    draft = (edited or {}).get("timeDraft") or {}
    want = "set {:04d}-{:02d}-{:02d}T{:02d}:{:02d}".format(draft.get("year", 0), draft.get("month", 0), draft.get("day", 0),
                                                         draft.get("hour", 0), draft.get("minute", 0))
    checks.expect("home-clock-manual", "A on Hour with nothing changed sets nothing",
                  untouched is not None and untouched.get("option") == "Hour" and not untouched.get("timeEdited")
                  and not untouched.get("modal"), (picked(untouched), calls))
    checks.expect("home-clock-manual", "Right changes the hour on screen at once, not yet set",
                  edited is not None and edited.get("timeEdited") and untouched is not None
                  and draft.get("hour") == ((untouched.get("timeDraft") or {}).get("hour", -2) + 1) % 24,
                  (draft, (untouched or {}).get("timeDraft")))
    checks.expect("home-clock-manual", "Back with the change not set asks whether to set it",
                  asked_p is not None and asked_p.get("modalTitle") == "Set the time?" and asked_p.get("level") == 2,
                  asked_p and (asked_p.get("modalTitle"), asked_p.get("level")))
    checks.expect("home-clock-manual", "Back in the dialog stays in the section, the change kept",
                  kept is not None and not kept.get("modal") and kept.get("level") == 2 and kept.get("timeEdited"),
                  kept and (kept.get("modal"), kept.get("level"), kept.get("timeEdited")))
    checks.expect("home-clock-manual", "A sets the time the fields show, once, through the clock's helper",
                  len(sets) == 1 and sets[0].endswith(want) and "/usr/local/libexec/mun-time" in sets[0]
                  and set_p is not None and not set_p.get("timeEdited"), (calls, want))
    checks.expect("home-clock-manual", "Leave it goes back to the sections without setting the time",
                  left is not None and left.get("level") == 1 and not left.get("modal") and len(sets) == 1,
                  (left and (left.get("level"), left.get("modal")), calls))

    # Sound's Output and Format only inform. The image declares the output
    # (here a board's, "hdmi"); with no sound card, as in a container,
    # Output says there is none rather than the declared one, and Format has
    # nothing to show; with a card, the declared output and the console's
    # own format.
    sound = 1
    steps = [{"at": 1500, "set": {"mainIndex": 2}}, {"wait": 200, "call": "enter"},
             {"when": {"level": 1}, "wait": 500, "set": {"settingsIndex": sound}}, {"wait": 100, "call": "enter"},
             {"when": {"level": 2}, "wait": 1500, "set": {"optionIndex": 2}}, {"wait": 300, "probe": "output"},
             {"wait": 100, "set": {"optionIndex": 3}}, {"wait": 300, "probe": "format"}]
    cardd, launchd = serve("home-sound", [[(0, snapshot())]])
    out, phases, _ = run("home-sound", cardd, launchd, steps, end=1000, env={"MUN_SHELL_SOUND_OUTPUT": "hdmi"})
    output, format_ = first(phases, label="output"), first(phases, label="format")
    shown = lambda p: p and (p.get("title"), p.get("option"), p.get("optionValue"), p.get("optionNote"))
    cards = Path("/proc/asound/cards")
    has_card = cards.exists() and "no soundcards" not in cards.read_text(errors="replace")
    checks.expect("home-sound", "Output names the declared output with a card, and says there is none without one"
                  + (" (a card here)" if has_card else " (no card here)"),
                  output is not None and output.get("title") == "Sound" and output.get("option") == "Output"
                  and output.get("optionValue") == ("HDMI · TV" if has_card else "None"), shown(output))
    checks.expect("home-sound", "Format shows the console's own format with a card, nothing without one",
                  format_ is not None and format_.get("option") == "Format"
                  and format_.get("optionValue") == ("Stereo · 48 kHz" if has_card else "—"), shown(format_))

    # Network's Wi-Fi, against a stand-in for sudo that answers as
    # services/mun-network's helper does and records how it was asked. A
    # passphrase typed on the keyboard reaches the helper on its standard
    # input, never among its arguments; with a controller the focus moves
    # over the keys, A presses one, B erases; a refused passphrase can be
    # typed again; a network chosen can be forgotten; Wi-Fi can be turned
    # off; the connection to the internet can be withdrawn.
    netfake = shell.work / "network-fake"
    netfake.mkdir(exist_ok=True)
    asked = netfake / "asked.jsonl"
    asked.unlink(missing_ok=True)
    (netfake / "off").unlink(missing_ok=True)
    (netfake / "no-internet").unlink(missing_ok=True)
    hexed = lambda name: name.encode().hex()
    (netfake / "sudo").write_text(f"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
words = args[2:]
data = sys.stdin.read() if words[:1] in (["connect"], ["forget"]) else ""
with open({str(asked)!r}, "a") as log:
    log.write(json.dumps({{"args": args, "stdin": data}}) + "\\n")
off = {str(netfake / "off")!r}
no_internet = {str(netfake / "no-internet")!r}
if words == ["state"]:
    on = not os.path.exists(off)
    print(json.dumps({{"radio": True, "interface": "wlan0", "internet": not os.path.exists(no_internet),
                      "on": on, "running": on, "ssid": "", "name": "",
                      "saved": [{{"ssid": {hexed("Home")!r}, "name": "Home"}}]}}))
elif words == ["scan"]:
    print(json.dumps([{{"ssid": {hexed("Cafe")!r}, "name": "Cafe", "signal": -50, "security": "psk", "saved": False, "current": False}},
                      {{"ssid": {hexed("Lobby")!r}, "name": "Lobby", "signal": -70, "security": "open", "saved": False, "current": False}},
                      {{"ssid": {hexed("Office")!r}, "name": "Office", "signal": -60, "security": "enterprise", "saved": False, "current": False}}]))
elif words == ["connect"]:
    if json.loads(data).get("passphrase") == "wrongpass1":
        print("mun-network: the passphrase was refused", file=sys.stderr)
        sys.exit(66)
    print(json.dumps({{"ssid": json.loads(data)["ssid"], "name": "Cafe", "connected": True}}))
elif words == ["forget"]:
    print(json.dumps({{"ssid": json.loads(data)["ssid"], "forgotten": 1}}))
elif words in (["wifi", "on"], ["wifi", "off"]):
    if words[1] == "off":
        open(off, "w").close()
    print(json.dumps({{"on": words[1] == "on"}}))
elif words in (["internet", "on"], ["internet", "off"]):
    if words[1] == "off":
        open(no_internet, "w").close()
    print(json.dumps({{"internet": words[1] == "on"}}))
else:
    sys.exit(64)
""")
    (netfake / "sudo").chmod(0o755)
    typing = lambda text: [{"wait": 40, "call": "key", "args": [0x41, False, ch]} for ch in text]
    enter_key = {"wait": 60, "call": "key", "args": [0x01000004, False, "\r"]}
    network_section = 4
    steps = ([{"at": 1500, "set": {"mainIndex": 2}}, {"wait": 200, "call": "enter"},
              {"when": {"level": 1}, "wait": 500, "set": {"settingsIndex": network_section}}, {"wait": 100, "call": "enter"},
              {"when": {"level": 2}, "wait": 1500, "probe": "section"},
              {"wait": 100, "set": {"optionIndex": 7}}, {"wait": 100, "call": "enter"}, {"wait": 1500, "probe": "list"},
              {"wait": 100, "set": {"optionIndex": 1}}, {"wait": 100, "call": "enter"}, {"wait": 500, "probe": "keyboard"},
              {"wait": 100, "call": "enter"}, {"wait": 200, "probe": "pad-typed"},
              {"wait": 100, "call": "back"}, {"wait": 200, "probe": "pad-erased"}]
             + typing("secret12") + [enter_key, {"wait": 1500, "probe": "joined"},
                                     {"wait": 100, "call": "enter"}, {"wait": 500, "set": {"optionIndex": 1}},
                                     {"wait": 100, "call": "enter"}, {"wait": 500, "probe": "keyboard-again"}]
             + typing("wrongpass1") + [enter_key, {"wait": 1500, "probe": "wrong"},
                                       {"wait": 100, "call": "enter"}, {"wait": 500, "probe": "again"},
                                       {"wait": 100, "call": "back"}, {"wait": 500, "probe": "cancelled"},
                                       {"wait": 100, "call": "back"}, {"wait": 800, "probe": "back-section"},
                                       {"wait": 100, "set": {"optionIndex": 8}}, {"wait": 100, "call": "enter"},
                                       {"wait": 800, "probe": "saved"}, {"wait": 100, "call": "enter"}, {"wait": 500, "probe": "forget-asked"},
                                       {"wait": 100, "call": "enter"}, {"wait": 1500, "probe": "forgot"},
                                       {"wait": 100, "set": {"optionIndex": 5}}, {"wait": 100, "call": "side", "args": [1]},
                                       {"wait": 1500, "probe": "off"},
                                       {"wait": 100, "set": {"optionIndex": 1}}, {"wait": 100, "call": "side", "args": [1]},
                                       {"wait": 1500, "probe": "internet-off"}, {"wait": 100, "set": {"optionIndex": 5}},
                                       {"wait": 200, "probe": "wifi-without-internet"}])
    cardd, launchd = serve("home-network", [[(0, snapshot())]])
    out, phases, _ = run("home-network", cardd, launchd, steps, end=1000,
                         env={"PATH": str(netfake) + os.pathsep + os.environ.get("PATH", "")})
    seen = {label: first(phases, label=label) for label in
            ("section", "list", "keyboard", "pad-typed", "pad-erased", "joined", "keyboard-again", "wrong", "again",
             "cancelled", "back-section", "saved", "forget-asked", "forgot", "off", "internet-off", "wifi-without-internet")}
    calls = [json.loads(line) for line in asked.read_text().splitlines()] if asked.exists() else []
    helper = "/usr/local/libexec/mun-network"
    joins = [c for c in calls if c["args"] == ["-n", helper, "connect"]]
    look = lambda label, *keys: seen[label] and tuple(seen[label].get(k) for k in keys)
    checks.expect("home-network", "Network reads the Wi-Fi's state as it opens",
                  seen["section"] is not None and seen["section"].get("title") == "Network"
                  and any(c["args"] == ["-n", helper, "state"] for c in calls), look("section", "title"))
    checks.expect("home-network", "Find networks scans and lists what it found",
                  look("list", "title", "networkPicker") == ("Wi-Fi networks", "networks")
                  and any(c["args"] == ["-n", helper, "scan"] for c in calls), look("list", "title", "networkPicker"))
    checks.expect("home-network", "a network that asks for a password opens the keyboard",
                  look("keyboard", "keyboard", "keyboardTitle", "typed") == (True, "Password for “Cafe”", 0),
                  look("keyboard", "keyboard", "keyboardTitle", "typed"))
    checks.expect("home-network", "with a controller A types the key in focus and B erases it",
                  look("pad-typed", "typed") == (1,) and look("pad-erased", "typed", "keyboard") == (0, True),
                  (look("pad-typed", "typed"), look("pad-erased", "typed", "keyboard")))
    checks.expect("home-network", "the passphrase typed reaches the helper on its standard input, never among its arguments",
                  len(joins) >= 1 and json.loads(joins[0]["stdin"]) == {"ssid": hexed("Cafe"), "passphrase": "secret12"}
                  and not any("secret12" in " ".join(c["args"]) or "wrongpass1" in " ".join(c["args"]) for c in calls),
                  [c["args"] for c in calls])
    checks.expect("home-network", "joined: the console says so",
                  look("joined", "modalTitle", "keyboard") == ("Connected", False), look("joined", "modalTitle", "keyboard"))
    checks.expect("home-network", "a refused password says so and offers to type it again, on an empty field",
                  look("wrong", "modalTitle") == ("The password is not right",)
                  and look("again", "keyboard", "typed", "modal") == (True, 0, False),
                  (look("wrong", "modalTitle"), look("again", "keyboard", "typed", "modal")))
    checks.expect("home-network", "B on an empty field leaves the keyboard, and Back the list, on Find networks",
                  look("cancelled", "keyboard", "networkPicker") == (False, "networks")
                  and look("back-section", "networkPicker", "option") == ("", "Find networks"),
                  (look("cancelled", "keyboard", "networkPicker"), look("back-section", "networkPicker", "option")))
    checks.expect("home-network", "a saved network is forgotten after asking",
                  look("saved", "title", "option") == ("Saved networks", "Home")
                  and look("forget-asked", "modalTitle") == ("Forget “Home”?",)
                  and any(c["args"] == ["-n", helper, "forget"] and json.loads(c["stdin"]) == {"ssid": hexed("Home")} for c in calls),
                  (look("saved", "title", "option"), look("forget-asked", "modalTitle")))
    checks.expect("home-network", "Wi-Fi turned off through the helper",
                  any(c["args"] == ["-n", helper, "wifi", "off"] for c in calls) and look("off", "option") == ("Wi-Fi",),
                  look("off", "option", "optionValue"))
    checks.expect("home-network", "the internet connection withdrawn through the helper",
                  any(c["args"] == ["-n", helper, "internet", "off"] for c in calls)
                  and look("internet-off", "option", "optionValue") == ("Internet connection", "Off"),
                  look("internet-off", "option", "optionValue"))
    checks.expect("home-network", "without it Wi-Fi only says it is off",
                  look("wifi-without-internet", "option", "optionValue") == ("Wi-Fi", "Off"),
                  look("wifi-without-internet", "option", "optionValue"))

    # Controllers, against a stand-in for sudo that answers as
    # services/mun-bluetooth's helper does and records how it was asked: the
    # controllers paired, a scan, a pairing (the address on standard input,
    # never among the arguments), one refused, one disconnected by hand and
    # one forgotten.
    btfake = shell.work / "bluetooth-fake"
    btfake.mkdir(exist_ok=True)
    bt_asked = btfake / "asked.jsonl"
    bt_asked.unlink(missing_ok=True)
    nova, sense, odd = "AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02", "AA:BB:CC:DD:EE:03"
    (btfake / "sudo").write_text(f"""#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
words = args[2:]
data = sys.stdin.read() if words in (["pair"], ["forget"], ["disconnect"]) else ""
with open({str(bt_asked)!r}, "a") as log:
    log.write(json.dumps({{"args": args, "stdin": data}}) + "\\n")
if words == ["state"]:
    print(json.dumps({{"adapter": True, "powered": True, "devices": [{{"address": {nova!r}, "name": "Nova Lite",
                      "icon": "input-gaming", "kind": "controller", "paired": True, "connected": True,
                      "trusted": True, "blocked": False, "signal": None}}]}}))
elif words == ["scan"]:
    print(json.dumps([{{"address": {sense!r}, "name": "DualSense", "icon": "input-gaming", "kind": "controller"}},
                      {{"address": {odd!r}, "name": "Old keyboard", "icon": "input-keyboard", "kind": "keyboard"}}]))
elif words == ["pair"]:
    address = json.loads(data)["address"]
    if address == {odd!r}:
        print("mun-bluetooth: did not pair: Authentication Failed", file=sys.stderr)
        sys.exit(66)
    print(json.dumps({{"address": address, "name": "DualSense", "paired": True, "connected": True}}))
elif words == ["forget"]:
    print(json.dumps({{"address": json.loads(data)["address"], "forgotten": True}}))
elif words == ["disconnect"]:
    print(json.dumps({{"address": json.loads(data)["address"], "connected": False, "blocked": True}}))
else:
    sys.exit(64)
""")
    (btfake / "sudo").chmod(0o755)
    controllers_section = 5
    steps = [{"at": 1500, "set": {"mainIndex": 2}}, {"wait": 200, "call": "enter"},
             {"when": {"level": 1}, "wait": 500, "set": {"settingsIndex": controllers_section}}, {"wait": 100, "call": "enter"},
             {"when": {"level": 2}, "wait": 1500, "probe": "section"},
             {"wait": 100, "call": "enter"}, {"wait": 1500, "probe": "found"},
             {"wait": 100, "set": {"optionIndex": 2}}, {"wait": 100, "call": "enter"}, {"wait": 1500, "probe": "refused"},
             {"wait": 100, "call": "enter"}, {"wait": 400, "set": {"optionIndex": 1}}, {"wait": 100, "call": "enter"},
             {"wait": 1500, "probe": "paired"}, {"wait": 100, "call": "enter"},
             {"wait": 500, "set": {"optionIndex": 3}}, {"wait": 100, "call": "enter"}, {"wait": 500, "probe": "chosen"},
             {"wait": 100, "call": "enter"}, {"wait": 1500, "probe": "disconnected"},
             {"wait": 100, "set": {"optionIndex": 3}}, {"wait": 100, "call": "enter"},
             {"wait": 500, "set": {"modalIndex": 1}}, {"wait": 100, "call": "enter"}, {"wait": 500, "probe": "forget-asked"},
             {"wait": 100, "call": "enter"}, {"wait": 1500, "probe": "forgot"}]
    cardd, launchd = serve("home-controllers", [[(0, snapshot())]])
    out, phases, _ = run("home-controllers", cardd, launchd, steps, end=1000,
                         env={"PATH": str(btfake) + os.pathsep + os.environ.get("PATH", "")})
    seen = {label: first(phases, label=label) for label in ("section", "found", "refused", "paired", "chosen", "disconnected", "forget-asked", "forgot")}
    calls = [json.loads(line) for line in bt_asked.read_text().splitlines()] if bt_asked.exists() else []
    helper = "/usr/local/libexec/mun-bluetooth"
    look = lambda label, *keys: seen[label] and tuple(seen[label].get(k) for k in keys)
    checks.expect("home-controllers", "Controllers reads the controllers paired as it opens, Find controllers in focus",
                  look("section", "title", "option") == ("Controllers", "Find controllers")
                  and any(c["args"] == ["-n", helper, "state"] for c in calls), look("section", "title", "option"))
    checks.expect("home-controllers", "Find controllers scans and lists what it found",
                  look("found", "title", "controllerPicker") == ("Controllers found", "found")
                  and any(c["args"] == ["-n", helper, "scan"] for c in calls), look("found", "title", "controllerPicker"))
    checks.expect("home-controllers", "a device that refuses says it was not paired",
                  look("refused", "modalTitle") == ("Not paired",), look("refused", "modalTitle"))
    checks.expect("home-controllers", "a controller paired: the console says so and returns to the section, on Find controllers",
                  look("paired", "modalTitle", "controllerPicker") == ("Paired", "")
                  and any(c["args"] == ["-n", helper, "pair"] and json.loads(c["stdin"]) == {"address": sense} for c in calls)
                  and not any(sense in " ".join(c["args"]) for c in calls),
                  (look("paired", "modalTitle", "controllerPicker"), [c["args"] for c in calls]))
    checks.expect("home-controllers", "a controller paired, chosen, is disconnected by hand: its address on standard input",
                  look("chosen", "modalTitle") == ("“Nova Lite”",) and look("disconnected", "modal") == (False,)
                  and any(c["args"] == ["-n", helper, "disconnect"] and json.loads(c["stdin"]) == {"address": nova} for c in calls)
                  and not any(nova in " ".join(c["args"]) for c in calls),
                  (look("chosen", "modalTitle"), look("disconnected", "modal"), [c["args"] for c in calls]))
    checks.expect("home-controllers", "a controller paired is forgotten after asking",
                  look("forget-asked", "modalTitle") == ("Forget “Nova Lite”?",) and look("forgot", "modal") == (False,)
                  and any(c["args"] == ["-n", helper, "forget"] and json.loads(c["stdin"]) == {"address": nova} for c in calls),
                  (look("forget-asked", "modalTitle"), look("forgot", "modal")))

    # In Spanish, the longer language: every section with its options
    # focused, no text on screen cut short.
    steps = [{"at": 1500, "set": {"mainIndex": 2}}, {"wait": 200, "call": "enter"}]
    for i in range(7):
        steps += [{"when": {"level": 1}, "wait": 600, "set": {"settingsIndex": i}}, {"wait": 100, "call": "enter"},
                  {"when": {"level": 2}, "wait": 1100, "probe": f"section-{i}"}, {"wait": 100, "call": "back"}]
    cardd, launchd = serve("home-settings-es", [[(0, snapshot())]])
    out, phases, _ = run("home-settings-es", cardd, launchd, steps, settings="[interface]\nlanguage=es\n", end=1000)
    sections = [p for p in phases if p["label"].startswith("section-")]
    checks.expect("home-settings-es", "in Spanish, every section's options show whole, nothing cut short",
                  len(sections) == 7 and all(p["level"] == 2 and not p["cut"] for p in sections),
                  [(p["label"], p["level"], p["cut"]) for p in sections])

    # The options focused when the identity comes, goes or changes: a dressed
    # entry whole from its first frame (never easing out of MUN's fade),
    # measured frame by frame and on grabs from the first dressed frame on.
    edge = sample_copy(packages, "home-edge", "paper", change=lambda d: d.update(
        palette=EDGE["palette"], world={"backdrop": {"gradient": ["#FFFFFF", "#FFFFFF"]}},
        transition={"in": "fade", "out": "fade", "seconds": 4}))
    for name, package, grab_points in (
            ("home-late-options", edge, [("fade-02", 0.02), ("fade-10", 0.1), ("fade-50", 0.5)]),
            ("home-late-options-tide", SAMPLES / "sea", [("tide-20", 0.2), ("tide-45", 0.45), ("tide-70", 0.7)])):
        x, rx = card(package)
        preparing = dict(rx, shape={"state": "preparing", "insertion": x})
        cardd, launchd = serve(name, [[(0, snapshot()), (0.3, {"type": "card", "card": preparing}),
                                       ({"on": "focused", "after": 0.3}, {"type": "card", "card": rx})]])
        grabs_asked = [{"name": "first", "first": "shaped"}] + [{"name": g, "phase": "entering", "at": a} for g, a in grab_points] \
            + [{"name": "present", "phase": "present"}]
        out, phases, grabs = run(name, cardd, launchd, [{"when": {"card": "valid"}, "wait": 300, "call": "enter"},
                                                        {"when": {"level": 2}, "probe": "focused"}],
                                 grabs=grabs_asked, end=1000, trace=True, until={"phase": "present"})
        focused, entering = first(phases, label="focused"), first(phases, phase="entering")
        checks.expect(name, "the options focused before the package was ready; then it comes in",
                      focused is not None and focused["level"] == 2 and focused["phase"] == "none"
                      and entering is not None and entering["level"] == 2, (focused, entering))
        whole_when_dressed(name, out)
        for g in ["first"] + [g for g, _ in grab_points] + ["present"]:
            surfaces_hold(name, grabs.get(g), g, dressed_only=True, sample=g not in ("first", "present"))

    # Leaving with the options focused: Eject safely, confirmed.
    x, rx = card(SAMPLES / "sea")
    cardd = Service(shell.work / "home-leave-options.sock", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])

    def release(service, message):
        if message.get("type") == "release":
            time.sleep(0.3)
            cardd.push({"type": "card", "card": dict(rx, state="released", info=None)})
            service.push({"type": "released", "ok": True, "slot": "c1", "serial": rx["serial"]})
    launchd = Service(shell.work / "home-leave-options-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]], release)
    out, phases, grabs = run("home-leave-options", cardd, launchd,
                             [{"when": {"phase": "present"}, "call": "enter"}, {"when": {"level": 2}, "probe": "focused"},
                              {"wait": 200, "call": "eject"}, {"when": {"phase": "leaving"}, "probe": "leaving"}],
                             grabs=[{"name": f"leaving-{int(a * 100)}", "phase": "leaving", "at": a} for a in (0.8, 0.5, 0.2)],
                             end=1000, trace=True, until={"phase": "none"})
    leaving = first(phases, phase="leaving")
    checks.expect("home-leave-options", "Eject safely from the options: it leaves (release)",
                  (first(phases, label="focused") or {}).get("level") == 2 and leaving is not None
                  and leaving["exit"] == "release",
                  (first(phases, label="focused"), leaving))
    whole_when_dressed("home-leave-options", out)
    eases_to_mun("home-leave-options", out)
    for a in (80, 50, 20):
        surfaces_hold("home-leave-options", grabs.get(f"leaving-{a}"), f"leaving-{a}", dressed_only=True, sample=True)

    # A changed choice with the options focused: colours only, off, full again.
    x, rx = card(SAMPLES / "sea")
    cardd, launchd = serve("home-mode-options", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, grabs = run("home-mode-options", cardd, launchd, [
        {"when": {"phase": "present"}, "call": "enter"},
        {"when": {"level": 2}, "wait": 400, "settings": {"shapeMode": "colours"}, "mark": "colours"},
        {"when": {"phase": "present", "world": False}, "wait": 400, "probe": "colours"},
        {"settings": {"shapeMode": "off"}}, {"when": {"source": "none"}, "wait": 400, "probe": "off"},
        {"settings": {"shapeMode": "full"}, "mark": "full"}, {"when": {"phase": "present", "world": True}, "wait": 400, "probe": "full"}],
        grabs=[{"name": "leaving", "phase": "leaving", "at": 0.5, "after": "colours"},
               {"name": "colours-in", "phase": "entering", "at": 0.3, "after": "colours"},
               {"name": "full-in", "phase": "entering", "at": 0.5, "after": "full"}], end=1000, trace=True)
    probes = {k: first(phases, label=k) for k in ("colours", "off", "full")}
    checks.expect("home-mode-options", "colours only, off and full again, the options focused throughout",
                  all(probes.values()) and [probes[k]["level"] for k in probes] == [2, 2, 2]
                  and probes["colours"]["phase"] == "present" and not probes["colours"]["world"]
                  and probes["off"]["source"] == "none" and probes["full"]["phase"] == "present" and probes["full"]["world"],
                  probes)
    whole_when_dressed("home-mode-options", out)
    eases_to_mun("home-mode-options", out)
    for g in ("leaving", "colours-in", "full-in"):
        surfaces_hold("home-mode-options", grabs.get(g), g, dressed_only=True, sample=True)

    # Another card with the options focused: the first leaves, the second comes.
    x, rx = card(SAMPLES / "sea")
    y, ry = card(SAMPLES / "paper")
    cardd, launchd = serve("home-change-options", [[(0, snapshot()), (0.6, {"type": "card", "card": rx}),
                                                    ({"on": "focused", "after": 0.2}, {"type": "removed", "slot": "c1", "insertion": x}),
                                                    ({"wait": 0.1}, {"type": "card", "card": ry})]])
    out, phases, grabs = run("home-change-options", cardd, launchd,
                             [{"when": {"phase": "present"}, "call": "enter"}, {"when": {"level": 2}, "probe": "focused"}],
                             grabs=[{"name": f"b-{int(a * 100)}", "phase": "entering", "at": a, "insertion": y} for a in (0.3, 0.6)]
                             + [{"name": "b-present", "phase": "present", "insertion": y}], end=1000, trace=True,
                             until={"phase": "present", "insertion": y})
    second = [p for p in phases if p["insertion"] == y and p["phase"] == "entering"]
    checks.expect("home-change-options", "from the options: A leaves, B comes in",
                  (first(phases, label="focused") or {}).get("level") == 2 and bool(second),
                  (first(phases, label="focused"), second[:1]))
    whole_when_dressed("home-change-options", out)
    eases_to_mun("home-change-options", out)
    for g in ("b-30", "b-60", "b-present"):
        surfaces_hold("home-change-options", grabs.get(g), g, dressed_only=True, sample=g != "b-present")

    # An arrival waits for Home wholly on screen: back from Settings (its arc
    # fading in), a dialog closed (its layer fading out).
    x, rx = card(SAMPLES / "sea")
    cardd, launchd = serve("home-from-settings", [[(0, snapshot()), ({"on": "in-settings", "after": 0.5},
                                                                      {"type": "card", "card": rx})]])
    # Back to Home once the card is held (its shape ready, for an arrival)
    # and Settings has wholly replaced Home's menu, not after a fixed time.
    # As with a dialog's fade, the order is judged always (the card comes in
    # only once Home's menu has faded in whole, through the values between,
    # MENU lines), and the fade's 0.45 s, a duration, where durations are.
    out, phases, _ = run("home-from-settings", cardd, launchd, [
        {"at": 800, "set": {"mainIndex": 2}}, {"wait": 100, "call": "enter"}, {"when": {"level": 1}, "probe": "in-settings"},
        {"when": {"level": 1, "phase": "ready", "entry": "arrival", "menuOpacity": 0}, "call": "back", "probe": "back"}],
        end=1000, trace=True, until={"phase": "present"})
    entering, back = first(phases, phase="entering"), first(phases, label="back")
    menu = [line for line in lines(out, "MENU") if back is not None and line["t"] >= back["t"]]
    whole = next((line for line in menu if line["opacity"] == 1), None)
    between = [line for line in menu if 0 < line["opacity"] < 1 and (whole is None or line["t"] <= whole["t"])]
    checks.expect("home-from-settings", "inserted in Settings: it comes in once Home's menu has faded in whole",
                  entering is not None and back is not None and whole is not None and bool(between)
                  and entering["t"] >= whole["t"] and entering["entry"] == "arrival",
                  (back, whole, len(between), entering))
    checks.duration("home-from-settings", "Home's menu fades in in its 0.45 s: the card 0.4 s or more after the return",
                    entering is not None and back is not None and entering["t"] >= back["t"] + 400, (back, entering))
    whole_when_dressed("home-from-settings", out)
    x, rx = card(SAMPLES / "sea")
    cardd, launchd = serve("home-dialog-closed", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]], [[(0, result)]])
    # The dialog is closed once its layer is wholly on screen, for a fade to
    # follow: a busy shell may not have shown it yet a fixed time after Home
    # was ready, and a layer never shown has nothing to fade. Animations
    # follow the frames, not the clock (the same 0.5 s fade has taken 0.42
    # to 0.61 s of clock on the OpenGL path), so the order (the arrival only
    # once the layer has faded out, through the values between) is judged
    # always, and the 0.5 s, a duration, where durations are (--timing).
    out, phases, _ = run("home-dialog-closed", cardd, launchd,
                         [{"when": {"phase": "ready", "layerShown": True}, "wait": 1000, "call": "dismissResult",
                           "probe": "dismissed"}],
                         end=1000, trace=True, until={"phase": "present"})
    entering, dressed, dismissed = first(phases, phase="entering"), first_dressed(out), first(phases, label="dismissed")
    layer = [line for line in lines(out, "LAYER") if dismissed is not None and line["t"] >= dismissed["t"]]
    hidden = next((line for line in layer if not line["visible"]), None)
    between = [line for line in layer if 0 < line["opacity"] < 1 and (hidden is None or line["t"] <= hidden["t"])]
    checks.expect("home-dialog-closed", "the dialog closed: its layer fades out, then the card comes in",
                  entering is not None and dismissed is not None and hidden is not None and bool(between)
                  and entering["t"] >= hidden["t"] and dressed is not None and not dressed["modalShown"],
                  (dismissed, hidden, len(between), entering, dressed))
    checks.duration("home-dialog-closed", "the layer's fade takes its 0.5 s: the card 0.4 s or more after the dialog closed",
                    entering is not None and dismissed is not None and entering["t"] >= dismissed["t"] + 400,
                    (dismissed, entering))
    whole_when_dressed("home-dialog-closed", out)

    # Idle: once dimmed, the first key only brings the interface back (and
    # held down, its repeats do nothing); let go, its next press acts.
    cardd, launchd = serve("home-idle-dim", [[(0, snapshot())]])
    down = 0x01000015  # Qt::Key_Down
    out, phases, _ = run("home-idle-dim", cardd, launchd, [
        {"at": 1500, "probe": "awake"}, {"wait": 100, "set": {"dimmed": True}}, {"wait": 100, "probe": "dimmed"},
        {"wait": 100, "call": "key", "args": [down, False]}, {"wait": 100, "probe": "woken"},
        {"wait": 100, "call": "key", "args": [down, True]}, {"wait": 100, "probe": "held"},
        {"wait": 50, "call": "keyReleased", "args": [down]},
        {"wait": 50, "call": "key", "args": [down, False]}, {"wait": 100, "probe": "moved"}], end=3000)
    at = {p["label"]: p for p in phases if p["label"] in ("awake", "dimmed", "woken", "held", "moved")}
    checks.expect("home-idle-dim", "dimmed, the first key only undims: the focus stays",
                  len(at) == 5 and at["dimmed"]["dimmed"] and not at["woken"]["dimmed"]
                  and at["woken"]["mainIndex"] == at["awake"]["mainIndex"], at)
    checks.expect("home-idle-dim", "that key held down does nothing; let go, its next press moves the focus",
                  len(at) == 5 and at["held"]["mainIndex"] == at["awake"]["mainIndex"]
                  and at["moved"]["mainIndex"] != at["awake"]["mainIndex"], at)
    checks.expect("home-idle-dim", "the menu shows the entry in focus as chosen, and the next one once the focus moves",
                  len(at) == 5 and at["awake"]["focused"] != "" and at["moved"]["focused"] != at["awake"]["focused"]
                  and at["awake"]["chosen"] == [at["awake"]["focused"]] and at["moved"]["chosen"] == [at["moved"]["focused"]],
                  {label: (at[label]["focused"], at[label]["chosen"]) for label in at})
    # The key that woke it stays spent until it is let go, whatever is
    # pressed meanwhile: held Enter wakes, Down moves to Settings, a repeat
    # of Enter must not open it; let go, a fresh Enter does.
    cardd, launchd = serve("home-idle-held", [[(0, snapshot())]])
    enter = 0x01000004  # Qt::Key_Return
    out, phases, _ = run("home-idle-held", cardd, launchd, [
        {"at": 1500, "set": {"mainIndex": 1}}, {"wait": 100, "set": {"dimmed": True}},
        {"wait": 100, "call": "key", "args": [enter, False]}, {"wait": 100, "call": "key", "args": [down, False]},
        {"wait": 100, "probe": "moved"}, {"wait": 100, "call": "key", "args": [enter, True]}, {"wait": 600, "probe": "repeat"},
        {"wait": 100, "call": "keyReleased", "args": [enter]}, {"wait": 100, "call": "key", "args": [enter, False]},
        {"wait": 600, "probe": "fresh"}], end=4000)
    at = {p["label"]: p for p in phases if p["label"] in ("moved", "repeat", "fresh")}
    checks.expect("home-idle-held", "another key between: the waking key's repeat still does nothing",
                  len(at) == 3 and at["moved"]["mainIndex"] == 2 and at["repeat"]["level"] == at["moved"]["level"]
                  and at["repeat"]["sections"] == at["moved"]["sections"], at)
    checks.expect("home-idle-held", "let go, a fresh press of it acts (Settings opens)",
                  len(at) == 3 and (at["fresh"]["level"] != at["moved"]["level"]
                                    or at["fresh"]["sections"] != at["moved"]["sections"]), at)

    # The card object (docs/shape.md, "card"), MUN Disk in focus: the card's
    # window on screen in the object, from a package that gives only the
    # object and from one with a whole world; a window that does not decode
    # leaves MUN's object whole. The windows are solid colours MUN never
    # draws, so the grab shows the window itself, not an item holding it.
    def solid_window(rgb):
        return png(128, 128, [bytes(rgb) * 128] * 128)

    def window_seen(grab, rgb):
        # The pixels of the card object's square in the window's colour.
        cards = grab["regions"]["cards"] if grab and grab.get("path") else []
        if len(cards) != 1:
            return None
        found = focus_frame(read_ppm(Path(grab["path"])), cards[0]["box"], "#%02X%02X%02X" % rgb, near=40)
        return found["count"] if found else 0

    sea = json.loads((SAMPLES / "sea" / "shape.json").read_text(encoding="utf-8"))
    paper = json.loads((SAMPLES / "paper" / "shape.json").read_text(encoding="utf-8"))
    magenta, green, violet = (232, 0, 232), (0, 208, 64), (120, 40, 255)
    for name, package, rgb in (
            ("home-object-organic", write_package(packages / "home-object-organic", {"format": "mun-shape/1", "card": sea["card"]},
                                                  {"card/window.png": solid_window(magenta)}), magenta),
            ("home-object-card", write_package(packages / "home-object-card", {"format": "mun-shape/1", "card": paper["card"]},
                                               {"card/window.png": solid_window(green)}), green),
            ("home-object-world", sample_copy(packages, "home-object-world", "sea",
                                              replace={"card/window.png": solid_window(violet)}), violet)):
        x, rx = card(package)
        cardd, launchd = serve(name, [[(0, snapshot()), ({"on": "before", "after": 0.5}, {"type": "card", "card": rx})]])
        out, phases, grabs = run(name, cardd, launchd, [{"at": 1500, "probe": "before", "grab": "before"},
                                                        {"when": {"phase": "present"}, "wait": 1500, "probe": "after"},
                                                        {"wait": 100, "grab": "object"}],
                                 settings="[display]\nreduce-motion=on\n", end=1000)
        before, after, shown = grabs.get("before"), first(phases, label="after"), grabs.get("object")
        objects = shown["regions"]["cards"] if shown else []
        seen = (window_seen(before, rgb), window_seen(shown, rgb))
        report.setdefault("home", {})[f"{name} window pixels"] = {"before": seen[0], "object": seen[1]}
        checks.expect(name, "the identity is present, MUN Disk in focus",
                      after is not None and after["phase"] == "present" and after["mainIndex"] == 0, after)
        checks.expect(name, "the card object holds the package's window, wholly revealed, its outline the package's",
                      len(objects) == 1 and objects[0]["window"] and objects[0]["shown"] and objects[0]["reveal"] >= 0.999
                      and objects[0]["shape"] == json.loads((package / "shape.json").read_text(encoding="utf-8"))["card"]["shape"],
                      objects if shown else "no grab taken")
        checks.expect(name, "the window is on screen in the object (none of its colour before the card)",
                      seen[0] == 0 and seen[1] is not None and seen[1] >= 2000, seen)
        if name == "home-object-world":
            checks.expect(name, "the world covers MUN's night behind the object",
                          after is not None and after["world"] and after["worldDrawn"], after)
        applied = [line for line in out.splitlines() if "shape for insertion" in line]
        checks.expect(name, "the shell applied the window (128x128)", any("window 128x128" in line for line in applied), applied)

    # A window that does not decode: the identity comes, the object stays MUN's.
    broken_window = sample_copy(packages, "home-object-broken", "sea", replace={"card/window.png": short_png()})
    x, rx = card(broken_window)
    cardd, launchd = serve("home-object-broken", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, grabs = run("home-object-broken", cardd, launchd, [{"when": {"phase": "present"}, "wait": 1500, "probe": "after"},
                                                                    {"wait": 100, "grab": "object"}],
                             settings="[display]\nreduce-motion=on\n", end=1000)
    after, shown = first(phases, label="after"), grabs.get("object")
    objects = shown["regions"]["cards"] if shown else []
    applied = [line for line in out.splitlines() if "shape for insertion" in line]
    checks.expect("home-object-broken", "the identity comes in, its world drawn",
                  after is not None and after["phase"] == "present" and after["worldDrawn"], after)
    checks.expect("home-object-broken", "the object is MUN's: no window, MUN's outline",
                  len(objects) == 1 and not objects[0]["window"] and objects[0]["shape"] == "card",
                  objects if shown else "no grab taken")
    checks.expect("home-object-broken", "the shell says the object is MUN's",
                  any("card object MUN's (its image did not decode)" in line for line in applied), applied)

    motion_home_cases(shell, checks, packages, card, serve, run, first, design)


def motion_home_package(packages: Path, name: str, plane_rgb=(250, 250, 250), sheet: bytes = None) -> Path:
    """A mun-shape/1.1 package for Home's own Main.qml: a v1 world (a dark
    backdrop) and, as its motion, a plane of one colour (white by default:
    nothing of MUN's light text reads on it without a plate) and a small
    character whose sheet is `sheet` (one that decodes, by default)."""
    def rgba_rows(width, height, rgb):
        return [bytes(rgb + (255,)) * width] * height
    document = {
        "format": "mun-shape/1.1", "motion_draft": 1,
        "palette": {"light": "#E6FBFF", "mid": "#2A9DBA", "deep": "#02202E", "plate": "#04283A", "text": "#EFFFFF",
                    "accent": "#F2B85C"},
        "world": {"backdrop": {"image": "posters/dark.png"}},
        "scene": {"look": "pixel", "planes": [{"image": "planes/plane.png"}]},
        "actors": {"hero": {"sheet": {"image": "sheets/hero.png"}, "at": [960, 900]}},
    }
    files = {"posters/dark.png": shapetools.encode_png(192, 108, rgba_rows(192, 108, (10, 30, 40)), alpha=True),
             "planes/plane.png": shapetools.encode_png(640, 360, rgba_rows(640, 360, plane_rgb), alpha=True),
             "sheets/hero.png": sheet or shapetools.encode_png(16, 16, rgba_rows(16, 16, (240, 150, 40)), alpha=True)}
    return write_package(packages / name, document, files)


def heavy_motion_package(packages: Path, name: str) -> Path:
    """A mun-shape/1.1 package whose motion takes a while to decode, for
    catching the shell while it does: three planes of 2048 x 2048 (16 MiB
    each decoded, 48 MiB together, within the player's 64 MiB), each row a
    pattern of its own; and a dark v1 world."""
    def plane(seed):
        raw = b"".join(b"\x00" + bytes((i * 37 + y * 11 + seed) & 0xFF for i in range(256)) * 32 for y in range(2048))

        def chunk(kind, body):
            return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2048, 2048, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    document = {
        "format": "mun-shape/1.1", "motion_draft": 1,
        "palette": {"light": "#E6FBFF", "mid": "#2A9DBA", "deep": "#02202E", "plate": "#04283A", "text": "#EFFFFF",
                    "accent": "#F2B85C"},
        "world": {"backdrop": {"image": "posters/dark.png"}},
        "scene": {"look": "pixel", "planes": [{"image": f"planes/plane-{i}.png"} for i in range(3)]},
    }
    files = {"posters/dark.png": shapetools.encode_png(192, 108, [bytes((10, 30, 40, 255)) * 192] * 108, alpha=True)}
    files.update({f"planes/plane-{i}.png": plane(i * 50) for i in range(3)})
    return write_package(packages / name, document, files)


def reef_painted(packages: Path, name: str) -> Path:
    """The reef sample with its amber school's sheet painted magenta, its
    alpha kept: where the school goes, found by its pixels."""
    data = (SAMPLES / "reef" / "sheets" / "fish-near.png").read_bytes()
    chunks = list(shapetools._chunks(data))
    width, height, depth, kind = struct.unpack(">IIBB", next(body for key, body in chunks if key == b"IHDR")[:10])
    assert (depth, kind) == (8, 6), "an 8-bit RGBA sheet"
    rows = shapetools._unfilter(zlib.decompress(b"".join(body for key, body in chunks if key == b"IDAT")), width, height, 32)
    painted = [bytes(v for x in range(width) for v in (255, 0, 255, row[4 * x + 3])) for row in rows]
    return sample_copy(packages, name, "reef", replace={"sheets/fish-near.png": shapetools.encode_png(width, height, painted,
                                                                                                    alpha=True)})


def motion_home_cases(shell: Shell, checks: Checks, packages: Path, card, serve, run, first, design: str):
    """Shape motion with Home's own Main.qml (home_cases' stand-ins and
    runner): where the reef's school mills with Play in focus, measured from
    the card object, and every fish of it in sight all the way round; Play pressed, the launch refused and accepted; a focus
    reaction still settling when Play is pressed; coming back after a game;
    released and removed; MUN's panel over the motion; a motion that cannot
    be loaded, and one whose decoding took the shell down."""
    tag = design

    def game(rx):
        # a card with a game: Play among its options, first
        rx["info"].update(kind="game", entry="bin/game", title="Reef")
        return rx

    def actors(out, name):
        return [a for a in lines(out, "ACTOR") if a.get("label", "").startswith(name)]

    def applied(out, event):
        return [line for line in out.splitlines() if f"motion: {event} at step" in line]

    reef = SAMPLES / "reef"

    # Play in focus: the school mills below the card object, wherever the
    # design draws it (its points measured from the disc).
    x, rx = card(reef)
    cardd, launchd = serve(f"motion-home-play-{tag}", [[(0, snapshot()), (0.6, {"type": "card", "card": game(rx)})]])
    steps = [{"at": 6500, "call": "enter"}] + [{"at": 11000 + 2250 * i, "actor": "fish-near", "label": f"mill-{i}"}
                                             for i in range(4)]
    out, phases, _ = run(f"motion-home-play-{tag}", cardd, launchd, steps + [{"at": 18000, "probe": "end"}], end=18300)
    mills = actors(out, "mill")
    checks.expect(f"motion-home-play-{tag}", "Play in focus reaches the motion, once",
                  len(applied(out, "focus.play")) == 1, applied(out, "focus.play"))
    checks.expect(f"motion-home-play-{tag}", "the school mills below the card object, within 420 pixels either side "
                  "and 150 to 450 below its centre, all the way round",
                  len(mills) == 4 and all(m.get("state") == "gather" and abs(m["x"] - m["centre"][0]) <= 420
                                          and 150 <= m["y"] - m["centre"][1] <= 450 for m in mills),
                  [(m.get("state"), round(m.get("x", 0)), round(m.get("y", 0)), m.get("centre")) for m in mills])

    # Its whole round, every fish: below the card object and above the
    # console's bottom line (the hints' row: 60 + 36 pixels from the
    # bottom, Main.qml), the school painted magenta to be found.
    x, rx = card(reef_painted(packages, f"reef-magenta-{tag}"))
    cardd, launchd = serve(f"motion-home-school-{tag}", [[(0, snapshot()), (0.6, {"type": "card", "card": game(rx)})]])
    out, phases, grabs = run(f"motion-home-school-{tag}", cardd, launchd,
                             [{"at": 6500, "call": "enter"}, {"at": 6600, "probe": "focused"}]
                             + [{"at": 9000 + 750 * i, "grab": f"round-{i:02d}"} for i in range(13)], end=19000)
    focused, union = first(phases, label="focused"), None
    for grab in grabs.values():
        if grab.get("path"):
            count, box = coloured(read_ppm(Path(grab["path"])), (255, 0, 255), (0, 0, 1920, 1080), tolerance=70)
            if count:
                union = box if union is None else [min(union[0], box[0]), min(union[1], box[1]),
                                                   max(union[2], box[2]), max(union[3], box[3])]
    centre = focused["objectCentre"] if focused else None
    checks.expect(f"motion-home-school-{tag}", "all the way round the school is below the card object (140 pixels "
                  "below its centre and more) and above the bottom line (980 and above): in sight",
                  len(grabs) == 13 and union is not None and centre is not None and union[1] >= centre[1] + 140
                  and union[3] <= 980 and union[0] >= 0, (union, centre))

    def launching(name, accepted, quick=False):
        x, rx = card(reef)
        cardd = Service(shell.work / f"{name}.sock", [[(0, snapshot()), (0.6, {"type": "card", "card": game(rx)})]])

        def answer(service, message):
            if message.get("type") != "launch":
                return
            time.sleep(0.2)
            if accepted:
                service.push({"type": "launch_result", "accepted": True})
                service.push({"type": "session", "state": "launching"})
            else:
                service.push({"type": "launch_result", "accepted": False,
                              "error": {"code": "card_busy", "message": "La tarjeta está ocupada"}})
        launchd = Service(shell.work / f"{name}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]], answer)
        # Play in focus, then pressed: after its reaction has settled, or
        # (quick) 0.2 s after, while it is still settling.
        press = 6700 if quick else 10500
        steps = [{"at": 6500, "call": "enter"}, {"at": press, "call": "enter"},
                 {"at": press + 3200, "actor": "fish-near", "label": "after"}, {"at": press + 3300, "probe": "end"}]
        out, phases, _ = run(name, cardd, launchd, steps, end=press + 3600)
        after = next(iter(actors(out, "after")), {})
        return out, after, launchd

    name = f"motion-home-refused-{tag}"
    out, after, launchd = launching(name, accepted=False)
    checks.expect(name, "Play pressed: asked to launch, and the launch reaches the motion",
                  any(m.get("type") == "launch" for m in launchd.received) and len(applied(out, "launch")) == 1,
                  applied(out, "launch"))
    checks.expect(name, "refused: the motion is told, once", len(applied(out, "launch.refused")) == 1,
                  applied(out, "launch.refused"))
    checks.expect(name, "refused: the school is back, milling again with Play still in focus (not dived and gone)",
                  after.get("state") == "gather" and after.get("hidden") is False, after)

    name = f"motion-home-launched-{tag}"
    out, after, _ = launching(name, accepted=True)
    checks.expect(name, "accepted: the school dives into the disc and is gone, nothing given back",
                  after.get("hidden") is True and not applied(out, "launch.refused"), (after, applied(out, "launch.refused")))
    # Starting drops for a moment as the launcher accepts (its answer comes
    # before its new state): the motion takes that launch once.
    checks.expect(name, "the launch reaches the motion once, though starting dropped as it was accepted",
                  len(applied(out, "launch")) == 1, applied(out, "launch"))

    name = f"motion-home-quick-{tag}"
    out, after, _ = launching(name, accepted=True, quick=True)
    checks.expect(name, "Play pressed while its focus reaction settled: the reaction does not come after the dive",
                  after.get("hidden") is True and after.get("state") != "gather", after)
    checks.expect(name, "the launch reaches the motion once", len(applied(out, "launch")) == 1, applied(out, "launch"))

    # Accepted, then its preparation fails (the launcher ends the session
    # with the shell still running): the school comes back and Play can be
    # pressed again; the second launch is taken. Meanwhile an earlier
    # session's result and a repeated message come: only this shell's own
    # session, once, gives the launch back.
    x, rx = card(reef)
    name = f"motion-home-prepare-failed-{tag}"
    cardd = Service(shell.work / f"{name}.sock", [[(0, snapshot()), (0.6, {"type": "card", "card": game(rx)})]])
    earlier = {"session": "s-earlier", "reason": "exited", "message": "", "code": 0, "signal": None, "detail": "",
               "card_id": "mun.test", "title": "Reef", "version": "1.0.0", "ended_at": 1, "acknowledged": True}
    launches = []

    def failing(service, message):
        if message.get("type") != "launch":
            return
        launches.append(message)
        session = {"id": f"s-{len(launches)}", "slot": "c1", "serial": rx["serial"], "card_id": "mun.test",
                   "title": "Reef", "version": "1.0.0"}
        time.sleep(0.2)
        service.push({"type": "session", "state": "preparing", "session": session, "last_result": earlier})
        service.push({"type": "launch_result", "accepted": True, "session": session["id"]})
        if len(launches) > 1:
            service.push({"type": "session", "state": "starting", "session": session, "last_result": earlier})
            return
        time.sleep(0.6)
        # an earlier session's result, idle: not this launch's
        service.push({"type": "session", "state": "idle", "session": None, "last_result": earlier})
        time.sleep(0.4)
        service.push({"type": "session", "state": "preparing", "session": session, "last_result": earlier})
        time.sleep(0.4)
        failed = dict(earlier, session=session["id"], reason="prepare_failed", message="No se pudo preparar el juego",
                      code=None, acknowledged=False)
        for _ in range(2):   # said twice, as after a reconnection
            service.push({"type": "session", "state": "idle", "session": None, "last_result": failed})
    launchd = Service(shell.work / f"{name}-launch.sock",
                      [[(0, {"type": "snapshot", "state": "idle", "last_result": earlier})]], failing)
    out, phases, _ = run(name, cardd, launchd, [
        {"at": 6500, "call": "enter"}, {"at": 10500, "call": "enter"},
        {"at": 14500, "actor": "fish-near", "label": "failed"}, {"at": 14600, "call": "dismissResult"},
        {"at": 16000, "call": "enter"}, {"at": 19500, "actor": "fish-near", "label": "retried"},
        {"at": 19600, "probe": "end"}], end=19900)
    failed, retried = next(iter(actors(out, "failed")), {}), next(iter(actors(out, "retried")), {})
    checks.expect(name, "the failed launch is given back once, for its own session only",
                  len(applied(out, "launch.refused")) == 1, applied(out, "launch.refused"))
    checks.expect(name, "after it: the school is back, milling with Play in focus",
                  failed.get("state") == "gather" and failed.get("hidden") is False, failed)
    checks.expect(name, "Play pressed again: launched again, the second launch taken and the school gone",
                  len(launches) == 2 and len(applied(out, "launch")) == 2 and retried.get("hidden") is True,
                  (len(launches), applied(out, "launch"), retried))

    # Back from a game: the card is there when the shell starts.
    x, rx = card(reef)
    # as after a game: the launcher holds that game's result, not yet seen
    played = {"session": "s-played", "reason": "exited", "message": "", "code": 0, "signal": None, "detail": "",
              "card_id": "mun.test", "title": "Reef", "version": "1.0.0", "ended_at": 1, "acknowledged": False}
    cardd, launchd = serve(f"motion-home-return-{tag}", [[(0, snapshot(game(rx)))]],
                           launcher=[[(0, {"type": "snapshot", "state": "idle", "last_result": played})]])
    out, phases, _ = run(f"motion-home-return-{tag}", cardd, launchd,
                         [{"at": 6000, "actor": "fish-near", "label": "back"}, {"at": 6100, "probe": "end"}], end=6400)
    back = next(iter(actors(out, "back")), {})
    checks.expect(f"motion-home-return-{tag}", "coming back after a game reaches the motion as return",
                  len(applied(out, "return")) == 1 and not applied(out, "arrive"), (applied(out, "return"), applied(out, "arrive")))
    checks.expect(f"motion-home-return-{tag}", "the school is out, swimming", back.get("hidden") is False, back)
    checks.expect(f"motion-home-return-{tag}", "the game's result, found at start, gives nothing back",
                  not applied(out, "launch.refused"), applied(out, "launch.refused"))

    # Released (Eject safely): leave. Removed while Play's reaction runs:
    # the identity goes, and Home with it to MUN's.
    x, rx = card(reef)
    cardd = Service(shell.work / f"motion-home-leave-{tag}.sock", [[(0, snapshot()), (0.6, {"type": "card", "card": game(rx)})]])

    def release(service, message):
        if message.get("type") == "release":
            time.sleep(0.3)
            cardd.push({"type": "card", "card": dict(rx, state="released", info=None)})
            service.push({"type": "released", "ok": True, "slot": "c1", "serial": rx["serial"]})
    launchd = Service(shell.work / f"motion-home-leave-{tag}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]],
                      release)
    out, phases, _ = run(f"motion-home-leave-{tag}", cardd, launchd, [{"at": 6500, "call": "eject"}, {"at": 10500, "probe": "end"}],
                         end=10800)
    end = first(phases, label="end")
    checks.expect(f"motion-home-leave-{tag}", "released: leave reaches the motion, and the identity goes",
                  len(applied(out, "leave")) == 1 and end is not None and end["phase"] == "none" and not end["hasMotion"],
                  (applied(out, "leave"), end))

    x, rx = card(reef)
    cardd = Service(shell.work / f"motion-home-removed-{tag}.sock",
                    [[(0, snapshot()), (0.6, {"type": "card", "card": game(rx)}),
                      (9.5, {"type": "removed", "slot": "c1", "insertion": x})]])
    launchd = Service(shell.work / f"motion-home-removed-{tag}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]])
    out, phases, _ = run(f"motion-home-removed-{tag}", cardd, launchd,
                         [{"at": 6500, "call": "enter"}, {"at": 13000, "probe": "end"}], end=13300)
    end, leaving = first(phases, label="end"), first(phases, phase="leaving")
    checks.expect(f"motion-home-removed-{tag}", "removed during Play's reaction: the identity leaves (removal), "
                  "MUN's Home after it, the shell still running",
                  leaving is not None and leaving["exit"] == "removal" and end is not None and end["phase"] == "none"
                  and not end["hasMotion"] and "(exit status" not in out and not applied(out, "leave"),
                  (leaving, end, applied(out, "leave")))

    # MUN's panel over the motion: on its plate, as over a world. A white
    # plane, the focus on an entry that is not the card's.
    x, rx = card(motion_home_package(packages, f"motion-white-{tag}"))
    cardd, launchd = serve(f"motion-home-panel-{tag}", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, grabs = run(f"motion-home-panel-{tag}", cardd, launchd,
                             [{"at": 6000, "set": {"mainIndex": 1}}, {"at": 7500, "probe": "end"}, {"at": 7600, "grab": "panel"}],
                             end=8200)
    end, grab = first(phases, label="end"), grabs.get("panel")
    contrast = None
    if grab and grab.get("path") and grab["regions"]["panel"]:
        contrast = text_contrast(read_ppm(Path(grab["path"])), grab["regions"]["panel"]["text"])
    checks.expect(f"motion-home-panel-{tag}", "over the motion, the focus off the card: the panel on its plate",
                  end is not None and end["motionVisible"] and end["mainIndex"] == 1 and end["panelOverWorld"], end)
    checks.expect(f"motion-home-panel-{tag}", "its text reads on the white motion (4.5:1 at least)",
                  contrast is not None and contrast["ratio"] >= 4.5, contrast)

    # A motion that cannot be loaded (a sheet that does not decode): the
    # identity comes in with its v1 world instead, and the journal says why.
    x, rx = card(motion_home_package(packages, f"motion-broken-{tag}", sheet=short_png()))
    cardd, launchd = serve(f"motion-home-broken-{tag}", [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, _ = run(f"motion-home-broken-{tag}", cardd, launchd, [{"at": 6500, "probe": "end"}], end=6800)
    end = first(phases, label="end")
    checks.expect(f"motion-home-broken-{tag}", "a sheet that does not decode: no motion drawn, the v1 world instead, "
                  "the identity present",
                  end is not None and end["phase"] == "present" and end["motionFailed"] and not end["motionDrawn"]
                  and end["worldDrawn"], end)
    checks.expect(f"motion-home-broken-{tag}", "the journal says which image and that the v1 look is drawn",
                  any("sheets/hero.png could not be decoded" in line and "v1 look instead" in line for line in out.splitlines()),
                  [line for line in out.splitlines() if "motion:" in line][:4])

    # The last start ended while this insertion's motion was decoded: its
    # motion is skipped, its v1 look shown.
    x, rx = card(motion_home_package(packages, f"motion-crashed-{tag}", plane_rgb=(30, 60, 90)))
    cardd, launchd = serve(f"motion-home-crashed-{tag}", [[(0, snapshot(rx))]])
    runtime = shell.work / f"motion-home-crashed-{tag}" / "runtime"
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    (runtime / "shape-decoding-motion").write_text(x)
    out, phases, _ = run(f"motion-home-crashed-{tag}", cardd, launchd, [{"at": 6000, "probe": "end"}], end=6300)
    end = first(phases, label="end")
    checks.expect(f"motion-home-crashed-{tag}", "the motion whose decoding took the shell down is skipped; the v1 world "
                  "is drawn", end is not None and not end["hasMotion"] and end["worldDrawn"]
                  and not (runtime / "shape-decoding-motion").exists(), end)
    checks.expect(f"motion-home-crashed-{tag}", "the journal says so",
                  any("its motion is skipped" in line for line in out.splitlines()), out[-600:])

    # The shell taken down while it decodes a motion (killed, as a crash
    # would be): the marker named the insertion then. Started again with
    # that card in, it shows the insertion's v1 look; in that same start,
    # another insertion's motion plays, its own decoding guarded by a marker
    # naming it, which is gone once it is decoded.
    heavy = heavy_motion_package(packages, f"motion-heavy-{tag}")
    a, ra = card(heavy)
    b, rb = card(heavy)
    runtime = shell.work / f"motion-home-interrupted-{tag}" / "runtime"
    marker = runtime / "shape-decoding-motion"
    caught = []

    def decoding():
        # whole: a marker caught as it is written reads empty
        try:
            text = marker.read_text()
        except OSError:
            return False
        if text:
            caught.append(text)
        return bool(text)
    name = f"motion-home-interrupted-{tag}"
    cardd, launchd = serve(name, [[(0, snapshot()), (0.6, {"type": "card", "card": ra})]])
    out, phases, _ = run(name, cardd, launchd, [{"at": 9000, "probe": "end"}], end=9300, runtime=runtime,
                         kill_when=decoding)
    left = marker.read_text() if marker.is_file() else None
    checks.expect(name, "taken down while decoding: the marker named the insertion, and stays",
                  "(killed)" in out and caught[:1] == [a] and left == a, (caught[:1], left, a, out[-300:]))

    name = f"motion-home-after-crash-{tag}"
    seen, stop = [], threading.Event()

    def watch():
        while not stop.is_set():
            try:
                seen.append(marker.read_text())
            except OSError:
                pass
            time.sleep(0.002)
    watcher = threading.Thread(target=watch, daemon=True)
    cardd, launchd = serve(name, [[(0, snapshot(ra)), (6.5, {"type": "removed", "slot": "c1", "insertion": a}),
                                   (8.0, {"type": "card", "card": rb})]])
    watcher.start()
    try:
        out, phases, _ = run(name, cardd, launchd, [{"at": 6000, "probe": "skipped"}, {"at": 15500, "probe": "end"}],
                             end=15800, runtime=runtime)
    finally:
        stop.set()
        watcher.join()
    skipped, end = first(phases, label="skipped"), first(phases, label="end")
    checks.expect(name, "started again with that card in: its motion skipped, its v1 world drawn",
                  skipped is not None and skipped["insertion"] == a and not skipped["hasMotion"] and skipped["worldDrawn"],
                  skipped)
    checks.expect(name, "the journal says which insertion's motion is skipped",
                  any("motion of insertion " + a in line and "its motion is skipped" in line for line in out.splitlines()),
                  [line for line in out.splitlines() if "shape:" in line][:3])
    checks.expect(name, "another insertion in that start: its motion decoded and drawn",
                  end is not None and end["insertion"] == b and end["hasMotion"] and end["motionDrawn"]
                  and not end["motionFailed"], end)
    checks.expect(name, "its decoding guarded by a marker naming it, removed once decoded",
                  b in seen and not marker.exists(), (sorted(set(seen)), marker.exists()))

    # The marker cannot be written (a directory stands where it goes): the
    # motion is not decoded, unguarded; the v1 world is drawn.
    x, rx = card(motion_home_package(packages, f"motion-unguarded-{tag}", plane_rgb=(30, 60, 90)))
    name = f"motion-home-unguarded-{tag}"
    runtime = shell.work / name / "runtime"
    (runtime / "shape-decoding-motion").mkdir(parents=True)
    cardd, launchd = serve(name, [[(0, snapshot()), (0.6, {"type": "card", "card": rx})]])
    out, phases, _ = run(name, cardd, launchd, [{"at": 6500, "probe": "end"}], end=6800, runtime=runtime)
    end = first(phases, label="end")
    checks.expect(name, "the marker cannot be written: no motion decoded, the v1 world drawn, the identity present",
                  end is not None and end["phase"] == "present" and end["motionFailed"] and not end["motionDrawn"]
                  and end["worldDrawn"], end)
    checks.expect(name, "the journal says why, and no start is taken for a crash",
                  any("decoding marker could not be written" in line for line in out.splitlines())
                  and not any("its motion is skipped" in line for line in out.splitlines()),
                  [line for line in out.splitlines() if "motion" in line][:4])


def since_drawn(output: str) -> tuple:
    """The BOOT states of a run that stamped its lines (STAMPED), each with
    `up`: milliseconds since the interface's first frame (the scene's DRAWN
    line), and when that frame came, in milliseconds since the process began.
    The stamps are the process's own monotonic clock; the scene's `at` is the
    date's, which a machine may correct meanwhile."""
    def stamped(tag):
        return [(float(m.group(1)) * 1000, json.loads(m.group(2)))
                for m in re.finditer(rf"^\s*([0-9.]+) .*?{tag} (\{{.*\}})\s*$", output, re.M)]
    drawn = next((stamp for stamp, _ in stamped("DRAWN")), None)
    if drawn is None:
        return [], None
    return [dict(state, up=round(stamp - drawn)) for stamp, state in stamped("BOOT")], round(drawn)


STAMPED = {"QT_MESSAGE_PATTERN": "%{time process} %{message}"}


def boot_cases(shell: Shell, checks: Checks, report: dict):
    """The start-up as the first start of a boot plays it (boot.qml)."""
    with_intro = {"MUN_SHELL_STARTUP_SOUND": str(silent_startup(shell))}
    without_intro = {"MUN_SHELL_STARTUP_SOUND": str(shell.work / "no-such-startup.wav")}

    def run(name, ready_at=None, steps=(), end=16000, settings="", env=None):
        cardd = launchd = None
        if ready_at is not None:
            cardd = Service(shell.work / f"{name}.sock", [[(ready_at, snapshot())]])
            launchd = Service(shell.work / f"{name}-launch.sock", [[(ready_at, {"type": "snapshot", "state": "idle"})]])
        try:
            output = shell.run(name, "boot.qml", {"steps": list(steps) + [{"at": end, "quit": True}]},
                               socket_path=cardd.path if cardd else None, launcher=launchd.path if launchd else None,
                               settings=settings, timeout=end / 1000 + 60, env=dict(with_intro, **(env or {})))
        finally:
            for service in (cardd, launchd):
                if service:
                    service.close()
        clocks[name] = re.findall(r"mun-shell: start-up: the picture (follows the sound|runs on its own[^\n]*)", output)
        waits[name] = re.findall(r"mun-shell: start-up: waited ([0-9.]+) s for the sound device: ([^\n]*)", output)
        sounds_off[name] = output.count("mun-shell: interface sounds off")
        alsa_after[name] = output.partition("mun-shell: interface sounds off")[2].count("ALSA lib ")
        outputs[name] = output
        return lines(output, "BOOT"), lines(output, "KEY")

    def first(states, **match):
        return next((s for s in states if all(s[k] == v for k, v in match.items())), None)

    clocks = {}   # what each run's start-up said about its clock
    waits = {}    # what it said about waiting for the sound device
    sounds_off = {}  # how many times it said the interface sounds are off
    alsa_after = {}  # ALSA's own lines about the device after the shell said so
    outputs = {}

    # Both services answer at once: the hint shows; Down does nothing, A ends it.
    states, keys = run("boot-ready", ready_at=0, steps=[{"at": 2000, "key": "Down"}, {"at": 3000, "key": "A"}], end=5000)
    hinted = first(states, hint=1)
    checks.expect("boot-ready", "the system ready, the Skip hint shows before any key",
                  hinted is not None and hinted["at"] < 2000 and hinted["canSkip"], hinted)
    checks.expect("boot-ready", "another key (Down) does nothing: the start-up plays on",
                  all(s["playing"] and not s["powered"] for s in states if 2000 <= s["at"] < 3000), keys)
    home = first(states, powered=True)
    checks.expect("boot-ready", "A skips it: Home within 0.7 s, the layer leaving",
                  home is not None and 3000 <= home["at"] < 3700 and not home["playing"] and not home["shown"], home)
    played = [s["t"] for s in states if s["at"] < 3000 and s["playing"]]
    checks.expect("boot-ready", "its clock ran before the skip", played and max(played) > 1.0, played[-3:])
    gone = [s for s in states if home and s["at"] >= home["at"] + 1000]
    checks.expect("boot-ready", "once it has faded out, its drawing is let go",
                  gone and all(s["hint"] == -1 and s["drawn"] == -1 for s in gone), gone[:2])
    checks.expect("boot-ready", "the memory settles once it is over, not while it plays",
                  home is not None and not any(s["settled"] for s in states if s["at"] < home["at"] and s["playing"])
                  and all(s["settled"] for s in states if s["at"] >= home["at"]), home)
    early = next((s for s in states if s["at"] >= 1500), None)
    checks.expect("boot-ready", "without a sound device the picture does not wait for one",
                  early is not None and early["t"] >= 0.5, early)
    checks.expect("boot-ready", "none expected: the start-up never waits for one before it begins",
                  not any(s["warming"] for s in states) and not waits.get("boot-ready"), waits.get("boot-ready"))
    checks.expect("boot-ready", "standby from the first frame: black, the intro not begun",
                  states and states[0]["standby"] and states[0]["hasIntro"] and states[0]["t"] < 0, states[:1])
    running = next((s for s in states if s["t"] >= 0.7), None)
    checks.expect("boot-ready", "the intro is drawn at the clock's time once it has begun",
                  running is not None and not running["standby"] and running["drawn"] == 1
                  and abs(running["introT"] - running["t"]) < 0.01, running)
    checks.expect("boot-ready", "the journal says which clock the picture follows", bool(clocks.get("boot-ready")),
                  clocks.get("boot-ready"))

    # The services answer at 15 s: nothing skips it before; the intro ends
    # (5 s of the sound) and its mark stays, still, until they do; Home follows.
    states, keys = run("boot-late", ready_at=15.0, steps=[{"at": 5000, "key": "A"}, {"at": 14000, "key": "A"}], end=17000)
    checks.expect("boot-late", "before the system is ready no Skip shows and A does nothing",
                  all(not s["canSkip"] and s["hint"] == 0 for s in states if s["at"] < 15000)
                  and all(s["playing"] for s in states if 5000 <= s["at"] < 14900), keys)
    waiting = first(states, waiting=True)
    checks.expect("boot-late", "once the intro is over, its mark waits for the system",
                  waiting is not None and waiting["t"] >= 4.95 and waiting["playing"] and not waiting["powered"]
                  and waiting["drawn"] == 1, waiting)
    held = [s for s in states if waiting and waiting["at"] <= s["at"] < 14900]
    checks.expect("boot-late", "while it waits nothing moves: the clock stays at the intro's end",
                  held and len({s["t"] for s in held}) == 1, (held[:1], held[-1:]))
    home = first(states, powered=True)
    checks.expect("boot-late", "the memory settles once Home comes, not while the mark waits",
                  home is not None and not any(s["settled"] for s in states if s["at"] < home["at"])
                  and all(s["settled"] for s in states if s["at"] >= home["at"]), home)
    checks.expect("boot-late", "Home follows the system's answer",
                  home is not None and 15000 <= home["at"] < 16500, home)
    # No sound device for 17 s, the interface awake: it is tried again every
    # 5 s, and only the first failure is explained, by ALSA and by the shell.
    checks.expect("boot-late", "a missing sound device is said once, and its retries say nothing, ALSA's lines included",
                  sounds_off.get("boot-late") == 1 and alsa_after.get("boot-late") == 0,
                  (sounds_off.get("boot-late"), alsa_after.get("boot-late")))

    # Neither answers: Home after the start-up's 20 s, whatever they do.
    # Timed from the interface's first frame: how long it took to draw it is
    # the machine's, and is recorded below.
    run("boot-never", steps=[], end=23000, env=STAMPED)
    states, never_drawn = since_drawn(outputs["boot-never"])
    home = first(states, powered=True)
    checks.expect("boot-never", "no Skip ever shows: hidden while the start-up is on screen, gone after",
                  all(not s["canSkip"] and (s["hint"] == 0 if s["shown"] else s["hint"] <= 0) for s in states), "")
    checks.expect("boot-never", "the memory settles once Home comes, not before",
                  home is not None and not any(s["settled"] for s in states if s["at"] < home["at"])
                  and all(s["settled"] for s in states if s["at"] >= home["at"]), home)
    checks.expect("boot-never", "Home after 20 s without the system", home is not None and 20000 <= home["up"] < 21500, home)

    # The interface sounds off: the picture's clock runs from the start.
    run("boot-silent", ready_at=0, steps=[], end=3000, settings="[audio]\nsystem-sounds=off\n", env=STAMPED)
    states, silent_drawn = since_drawn(outputs["boot-silent"])
    early = next((s for s in states if s["up"] >= 1300), None)
    checks.expect("boot-silent", "without the sound, its clock runs from the start (no wait for a device)",
                  early is not None and early["t"] >= 0.8 and early["drawn"] == 1, early)
    checks.expect("boot-silent", "standby still from the first frame, the sounds off",
                  states and states[0]["standby"] and states[0]["t"] < 0, states[:1])
    for name, drawn in (("boot-never", never_drawn), ("boot-silent", silent_drawn)):
        report.setdefault("boot_first_frame_ms", {})[name] = drawn
        print(f"  time  {name}: the interface's first frame {drawn} ms after the shell began (recorded, not judged)", flush=True)

    # A sound device expected within 4 s of the shell's start (a board's
    # sound card comes up after the shell starts) that never comes: the
    # screen stays black until the wait is over, then the picture runs on
    # its own. The scene's clock starts once the interface has loaded.
    states, _ = run("boot-expected", ready_at=0, steps=[], end=7000, env={"MUN_SHELL_SOUND_WAIT": "4"})
    begun = first(states, playing=True)
    held = [s for s in states if begun and begun["at"] <= s["at"] < min(begun["at"] + 1000, 2500)]
    checks.expect("boot-expected", "while the device is expected the start-up waits, the screen black",
                  held and all(s["warming"] and s["standby"] and s["t"] < 0 and s["playing"] for s in held), held[-2:])
    late = next((s for s in states if s["at"] >= 6000), None)
    checks.expect("boot-expected", "once none is expected any more, the picture runs on its own",
                  late is not None and not late["warming"] and late["t"] >= 1.0, late)
    said = waits.get("boot-expected") or []
    checks.expect("boot-expected", "the journal says how long it waited and that none came",
                  len(said) == 1 and 1.5 <= float(said[0][0]) <= 4.2 and said[0][1] == "none came", said)
    checks.expect("boot-expected", "one player of sounds: the device's absence is said once, after the wait",
                  sounds_off.get("boot-expected") == 1, sounds_off.get("boot-expected"))

    # Without the start-up's sound (an image that does not carry it) there
    # is no intro: Home as soon as the system is ready, never later for it.
    states, _ = run("boot-no-intro", ready_at=0, steps=[], end=3000, env=without_intro)
    home = first(states, powered=True)
    checks.expect("boot-no-intro", "no intro: nothing drawn, no Skip, the clock never runs",
                  all(not s["hasIntro"] and s["drawn"] <= 0 and s["hint"] <= 0 and s["t"] < 0 for s in states), states[:2])
    checks.expect("boot-no-intro", "Home as soon as the system is ready",
                  home is not None and home["at"] < 1500, home)
    checks.expect("boot-no-intro", "the journal says the sound is not there",
                  "mun-shell: no startup sound at " in outputs.get("boot-no-intro", ""), "")
    states, _ = run("boot-no-intro-late", ready_at=3.0, steps=[], end=5000, env=without_intro)
    home = first(states, powered=True)
    checks.expect("boot-no-intro-late", "black until the system answers, then Home at once",
                  home is not None and 3000 <= home["at"] < 4000
                  and all(not s["powered"] and s["shown"] for s in states if s["at"] < 2900), home)


class Xvfb:
    """An X server of its own for the OpenGL path, 1920x1080, or None where
    Xvfb is not installed."""

    def __init__(self):
        self.process, self.display = None, None

    def __enter__(self):
        if not shutil.which("Xvfb"):
            return None
        read, write = os.pipe()
        self.process = subprocess.Popen(["Xvfb", "-displayfd", str(write), "-screen", "0", "1920x1080x24",
                                         "-nolisten", "tcp"], pass_fds=(write,), stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
        os.close(write)
        with os.fdopen(read) as numbers:
            number = numbers.readline().strip()
        if not number.isdigit():
            self.process.kill()
            return None
        self.display = f":{number}"
        return self

    def __exit__(self, *exc):
        if self.process:
            self.process.kill()
            self.process.wait()


def difference(a, b, box=None):
    """Mean absolute channel difference of two same-size frames (within
    `box`, x0, y0, x1, y1) and the share of channels that differ by more
    than 16 levels."""
    width, height, da = a
    _, _, db = b
    x0, y0, x1, y1 = box or (0, 0, width, height)
    total = large = count = 0
    for y in range(y0, y1):
        row = (y * width + x0) * 3
        for i in range(row, row + (x1 - x0) * 3):
            d = abs(da[i] - db[i])
            total += d
            large += d > 16
            count += 1
    return total / count, large / count


def motion_package(packages: Path, name: str, busy: bool, bend: bool = False) -> Path:
    """A mun-shape/1.1 package with motion (pixel look): a striped plane, a
    character of four 32 x 32 frames that answers Play in focus by going to
    the right, the disc's glow and, `busy`, an emitter whose particles keep
    appearing (60 at most)."""
    def rgba_rows(width, height, colour_at):
        return [b"".join(bytes(colour_at(x, y)) for x in range(width)) for y in range(height)]
    plane = shapetools.encode_png(640, 360, rgba_rows(640, 360, lambda x, y: (30, 60, 90, 255) if (x // 40) % 2
                                                      else (60, 110, 140, 255)), alpha=True)
    tones = [(250, 200, 40, 255), (240, 120, 40, 255), (200, 60, 60, 255), (240, 120, 40, 255)]
    hero = shapetools.encode_png(128, 32, rgba_rows(128, 32, lambda x, y: tones[x // 32] if 4 <= x % 32 < 28 and 4 <= y < 28
                                                    else (0, 0, 0, 0)), alpha=True)
    dot = shapetools.encode_png(4, 4, rgba_rows(4, 4, lambda x, y: (255, 255, 255, 220)), alpha=True)
    document = {
        "format": "mun-shape/1.1", "motion_draft": 1,
        "palette": {"light": "#E6FBFF", "mid": "#2A9DBA", "deep": "#02202E", "plate": "#04283A", "text": "#EFFFFF",
                    "accent": "#F2B85C"},
        "scene": {"look": "pixel", "planes": [{"image": "backgrounds/stripes.png"}]},
        "actors": {"hero": {"sheet": {"image": "actors/hero.png", "frame": [32, 32]}, "at": [480, 540], "z": 0.3}},
        "paths": {"visit": {"points": [[1440, 540]], "seconds": 1.0, "ease": "linear"}},
        "states": {"hero.visit": {"path": "visit"}},
        "lights": {"glow": {"effect": "glow", "at": "disc", "radius": 200, "opacity": 0.5}},
        "react": {"focus.play": {"settle": 0.2, "cooldown": 0, "do": {"hero": "visit"}}},
    }
    files = {"backgrounds/stripes.png": plane, "actors/hero.png": hero}
    if bend:
        # a plant of 48 rows bending from its foot (8 bands)
        stem = shapetools.encode_png(16, 48, rgba_rows(16, 48, lambda x, y: (60, 160, 90, 255) if 5 <= x < 11
                                                       else (0, 0, 0, 0)), alpha=True)
        files["actors/stem.png"] = stem
        document["actors"]["stem"] = {"sheet": {"image": "actors/stem.png", "frame": [16, 48]}, "at": [960, 860],
                                      "z": 0.1, "bend": {"amount": 30, "period": 2}}
    if busy:
        document["emitters"] = {"sparks": {"sheet": {"image": "effects/dot.png"}, "region": [0, 0, 1920, 1080],
                                           "rate": 30, "life": [5, 6], "max": 60, "z": 0.2}}
        files["effects/dot.png"] = dot
    return write_package(packages / name, document, files)


def motion_cases(shell: Shell, checks: Checks, exports: Path, packages: Path, report: dict):
    def motion_of(shape_record):
        document = json.loads((Path(shape_record["path"]) / shape.MANIFEST).read_text(encoding="utf-8"))
        return document["motion"], shape_record["path"]

    busy, busy_root = motion_of(export(exports, insertion(0x900), motion_package(packages, "motion-busy", True)))
    calm, calm_root = motion_of(export(exports, insertion(0x901), motion_package(packages, "motion-calm", False)))
    plant, plant_root = motion_of(export(exports, insertion(0x902), motion_package(packages, "motion-plant", False, True)))
    out_dir = shell.work / "motion-grabs"
    out_dir.mkdir(exist_ok=True)

    def run(name, backend, steps, env=None):
        output = shell.run(name, "motion.qml", {"steps": steps, "out": str(out_dir)}, exports=exports,
                           env={"MUN_SHELL_MOTION_BACKEND": backend, "MUN_SHELL_MOTION_TRACE": "1"} if env is None else env)
        return output, {m["label"]: m for m in lines(output, "MOTION")}, {g["name"]: g for g in lines(output, "GRAB")}

    # A console package's motion is loaded from its own insertion's export
    # (<insertion>.<attempt>, as the card service names it), its marker
    # written first and gone once decoded. Another insertion's export, or a
    # folder named otherwise, is not decoded.
    unnamed = exports / "calm-unnamed"
    shutil.copytree(calm_root, unnamed)
    for case, root, own in (("motion-export-own", calm_root, True), ("motion-export-another", busy_root, False),
                            ("motion-export-unnamed", str(unnamed), False)):
        out, probes, _ = run(case, "graph", [
            {"at": 0, "insertion": insertion(0x901), "root": root, "motion": calm, "running": True},
            {"at": 1500, "probe": "end"}, {"at": 1600, "quit": True}])
        end, marker = probes.get("end", {}), shell.work / case / "runtime" / "shape-decoding-motion"
        if own:
            checks.expect(case, "its own insertion's export: decoded and drawn, its marker gone once decoded",
                          end.get("drawn") and not end.get("failed") and not marker.exists(), end)
        else:
            checks.expect(case, "not its insertion's export: nothing decoded or drawn, and the journal says whose it is "
                          "not", end.get("failed") and not end.get("drawn") and not marker.exists()
                          and any("is not insertion " + insertion(0x901) in line for line in out.splitlines()),
                          (end, [line for line in out.splitlines() if "motion:" in line][:2]))

    # A motion with nothing to draw (the checker refuses it): not drawn in
    # the v1 world's place.
    empty = dict(calm, planes=[], actors={}, emitters={}, lights={})
    out, probes, _ = run("motion-empty", "graph", [
        {"at": 0, "root": calm_root, "motion": empty, "running": True}, {"at": 1200, "probe": "end"}, {"at": 1300, "quit": True}])
    end = probes.get("end", {})
    checks.expect("motion-empty", "nothing to draw: not drawn, failed (the v1 world drawn instead), the journal says so",
                  end.get("failed") and not end.get("drawn")
                  and any("nothing to draw" in line for line in out.splitlines()), end)

    grabs_by_backend = {}
    for backend in ("graph", "cpu"):
        # What it draws grows while it is on screen: particles keep appearing
        # (a node added to a live scene graph must be drawable at once).
        case = f"motion-grow-{backend}"
        out, probes, _ = run(case, backend, [
            {"at": 0, "root": busy_root, "motion": busy, "running": True}, {"at": 400, "probe": "start"},
            {"at": 2600, "probe": "grown"}, {"at": 2700, "quit": True}])
        start, grown = probes.get("start", {}), probes.get("grown", {})
        checks.expect(case, f"the {backend} way is the one taken", grown.get("backend") == backend, grown)
        checks.expect(case, "it keeps running while what it draws grows (the shell ends by itself)",
                      "(exit status" not in out and "(timed out)" not in out and bool(grown), out[-400:])
        checks.expect(case, "more is drawn as particles appear",
                      grown.get("drawn") and grown.get("things", 0) >= start.get("things", 0) + 20, (start, grown))
        # Steps are the simulation's (its rate); ticks are frames drawn.
        steps_taken = grown.get("steps", 0) - start.get("steps", 0)
        checks.expect(case, "it simulates at its rate: 20 steps a second (2.2 s: 38 to 50)",
                      38 <= steps_taken <= 50, (start, grown))
        checks.expect(case, "it draws on every frame, at least once a step",
                      grown.get("ticks", 0) - start.get("ticks", 0) >= steps_taken, (start, grown))

        # A still frame (Reduce motion) of the calm package, for comparing the two ways.
        case = f"motion-still-{backend}"
        out, probes, grabs = run(case, backend, [
            {"at": 0, "root": calm_root, "motion": calm, "still": True, "running": True},
            {"at": 1200, "grab": case}, {"at": 2700, "grab": f"{case}-later"}, {"at": 2800, "probe": "end"},
            {"at": 2900, "quit": True}])
        grab, later = grabs.get(case, {}), grabs.get(f"{case}-later", {})
        checks.expect(case, "a still frame is drawn and grabbed", probes.get("end", {}).get("drawn") and grab.get("path"),
                      (probes, grab))
        if grab.get("path") and later.get("path"):
            first_frame, second_frame = read_ppm(Path(grab["path"])), read_ppm(Path(later["path"]))
            checks.expect(case, "held still: 1.5 s later the same frame, pixel for pixel",
                          difference(first_frame, second_frame) == (0, 0), difference(first_frame, second_frame))
            hero, _ = coloured(first_frame, (250, 200, 40), (430, 490, 530, 590), tolerance=30)
            checks.expect(case, "the character is in it (its first frame, warm, at its place)", hero > 2000, hero)
            grabs_by_backend[backend] = first_frame

    if len(grabs_by_backend) == 2:
        mean, large = difference(grabs_by_backend["graph"], grabs_by_backend["cpu"])
        report.setdefault("motion", {})["still_difference"] = {"mean": round(mean, 3), "large_share": round(large, 5)}
        # Measured on the software renderer (2026-11-09): mean 0.015, share
        # 0.0. Both ways place the frames on whole scene pixels and sample
        # without smoothing; the glow is drawn from the same image.
        checks.expect("motion-still", "the two ways draw the same still frame (mean channel difference under 1.5, "
                      "under 1% of channels off by more than 16)", mean < 1.5 and large < 0.01, (mean, large))
        # The whole frame is mostly the plane: the character and the glow,
        # small, are compared where they are.
        for what, box in (("the character", (430, 490, 530, 590)), ("the glow", (760, 340, 1160, 740))):
            mean, large = difference(grabs_by_backend["graph"], grabs_by_backend["cpu"], box)
            checks.expect("motion-still", f"the two ways draw {what} alike (within its box: mean under 3, under 3% "
                          "of channels off by more than 16)", mean < 3 and large < 0.03, (mean, large))

    # A plant bends from its foot: drawn in bands, the same both ways.
    plant_grabs = {}
    for backend in ("graph", "cpu"):
        case = f"motion-bend-{backend}"
        out, probes, grabs = run(case, backend, [
            {"at": 0, "root": plant_root, "motion": plant, "running": True}, {"at": 900, "still": True},
            {"at": 1500, "grab": case}, {"at": 1600, "probe": "end"}, {"at": 1700, "quit": True}])
        end = probes.get("end", {})
        checks.expect(case, "the plant is drawn in its 8 bands (with the plane, the character and the glow: 11)",
                      end.get("things") == 11, end)
        if grabs.get(case, {}).get("path"):
            plant_grabs[backend] = read_ppm(Path(grabs[case]["path"]))
            stem, _ = coloured(plant_grabs[backend], (60, 160, 90), (840, 620, 1080, 980), tolerance=30)
            checks.expect(case, "the plant is in the frame", stem > 1500, stem)
    if len(plant_grabs) == 2:
        mean, large = difference(plant_grabs["graph"], plant_grabs["cpu"])
        checks.expect("motion-bend", "the two ways bend it alike (mean under 1.5, under 1% of channels off by more than 16)",
                      mean < 1.5 and large < 0.01, (mean, large))
        mean, large = difference(plant_grabs["graph"], plant_grabs["cpu"], (840, 620, 1080, 980))
        checks.expect("motion-bend", "and where the plant is (mean under 3, under 3% of channels off by more than 16)",
                      mean < 3 and large < 0.03, (mean, large))

    # Play in focus: after its settle the character goes along its path and
    # stays at its end while the focus does.
    case = "motion-react"
    out, probes, grabs = run(case, "graph", [
        {"at": 0, "root": calm_root, "motion": calm, "running": True}, {"at": 500, "grab": "react-before"},
        {"at": 600, "event": "focus.play"}, {"at": 2600, "grab": "react-after"}, {"at": 2700, "probe": "end"},
        {"at": 2800, "quit": True}])
    before, after = grabs.get("react-before", {}), grabs.get("react-after", {})
    if before.get("path") and after.get("path"):
        a, b = read_ppm(Path(before["path"])), read_ppm(Path(after["path"]))
        def at(image, x, y):
            i = (y * image[0] + x) * 3
            return tuple(image[2][i:i + 3])
        hero = lambda pixel: pixel[0] > 180 and pixel[2] < 120    # a warm frame over the cool stripes
        checks.expect(case, "before: the character at its place, not at the path's end",
                      hero(at(a, 480, 540)) and not hero(at(a, 1440, 540)), (at(a, 480, 540), at(a, 1440, 540)))
        checks.expect(case, "after Play in focus: at the path's end, gone from its place",
                      hero(at(b, 1440, 540)) and not hero(at(b, 480, 540)), (at(b, 480, 540), at(b, 1440, 540)))
    else:
        checks.expect(case, "frames grabbed before and after", False, (before, after))

    depth_cases(shell, checks, exports, packages, out_dir, run, report)
    away_cases(checks, exports, packages, run)
    loading_cases(shell, checks, exports, packages, calm, calm_root, run)
    event_cases(checks, exports, packages, calm, calm_root, run)


def loading_cases(shell: Shell, checks: Checks, exports: Path, packages: Path, calm: dict, calm_root: str, run):
    """What the player loads, and when it will not: an export that is gone,
    an image missing from it, images over their decoded budget, a list of
    things over its bound, and the backend chosen by the test, not by the
    environment it inherits."""
    case = "motion-export-gone"
    out, probes, _ = run(case, "graph", [{"at": 0, "root": str(shell.work / "no-such-export"), "motion": calm, "running": True},
                                         {"at": 1500, "probe": "end"}, {"at": 1600, "quit": True}])
    end = probes.get("end", {})
    checks.expect(case, "its export gone: nothing drawn, and the scene says it failed",
                  end.get("failed") is True and end.get("drawn") is False, end)
    checks.expect(case, "the journal says why", "is not there; nothing of it is drawn" in out, out[-400:])

    case = "motion-image-missing"
    gone = shell.work / "motion-image-missing-export"
    shutil.copytree(calm_root, gone)
    (gone / "actors" / "hero.png").unlink()
    out, probes, _ = run(case, "graph", [{"at": 0, "root": str(gone), "motion": calm, "running": True},
                                         {"at": 1500, "probe": "end"}, {"at": 1600, "quit": True}])
    end = probes.get("end", {})
    checks.expect(case, "an image missing: nothing drawn (not a scene without it), the scene failed",
                  end.get("failed") is True and end.get("drawn") is False, end)
    checks.expect(case, "the journal names it", "actors/hero.png is not in its export" in out, out[-400:])

    # Five flat 2048 x 2048 images: small files, 80 MiB decoded.
    case = "motion-decoded-budget"
    big = shell.work / "motion-big-export"
    (big / "planes").mkdir(parents=True)
    flat = shapetools.encode_png(2048, 2048, [bytes((20, 40, 60, 255)) * 2048] * 2048, alpha=True)
    planes = []
    for i in range(5):
        (big / "planes" / f"p{i}.png").write_bytes(flat)
        planes.append({"image": f"planes/p{i}.png", "z": 0.5, "at": [0, 0], "drift": {"x": 0, "y": 0}, "vary": {}})
    heavy = dict(calm, planes=planes, sheets={}, actors={}, states={}, react={}, lights={})
    out, probes, _ = run(case, "graph", [{"at": 0, "root": str(big), "motion": heavy, "running": True},
                                         {"at": 6000, "probe": "end"}, {"at": 6100, "quit": True}])
    end = probes.get("end", {})
    checks.expect(case, "images over their decoded budget (64 MiB): nothing drawn, the scene failed, the journal "
                  "says why", end.get("failed") is True and end.get("drawn") is False
                  and "its images decode to more than 67108864 bytes" in out, (end, out[-300:]))

    # A list over its bound: twelve drifting things one pixel wide at the
    # native look (the checker refuses them; the player bounds them anyway).
    case = "motion-bound"
    narrow = shell.work / "motion-narrow-export"
    (narrow / "planes").mkdir(parents=True)
    (narrow / "planes" / "dot.png").write_bytes(shapetools.encode_png(1, 1, [bytes((255, 255, 255, 255))], alpha=True))
    rows = [{"image": "planes/dot.png", "z": 0.5, "at": [0, 10 * i], "drift": {"x": 10, "y": 0}, "vary": {}} for i in range(12)]
    native = dict(calm, look={"resolution": None, "colour": 24, "dither": "none", "sampling": "smooth"}, planes=rows,
                  sheets={}, actors={}, states={}, react={}, lights={})
    out, probes, _ = run(case, "graph", [{"at": 0, "root": str(narrow), "motion": native, "running": True},
                                         {"at": 1500, "probe": "end"}, {"at": 1600, "quit": True}])
    end = probes.get("end", {})
    checks.expect(case, "a frame lists 8192 things at most, and the journal says the rest are not drawn",
                  end.get("drawn") and 0 < end.get("things", 0) <= 8192 and "things in a frame" in out, end)

    # The backend is the one the test gives: an inherited choice is not
    # taken (Shell.run clears it).
    case = "motion-inherited"
    os.environ["MUN_SHELL_MOTION_BACKEND"] = "cpu"
    try:
        out, probes, _ = run(case, "graph", [{"at": 0, "root": calm_root, "motion": calm, "running": True},
                                             {"at": 800, "probe": "end"}, {"at": 900, "quit": True}], env={})
    finally:
        del os.environ["MUN_SHELL_MOTION_BACKEND"]
    checks.expect(case, "an inherited MUN_SHELL_MOTION_BACKEND is not passed on (the default, graph, is taken)",
                  probes.get("end", {}).get("backend") == "graph", probes.get("end"))


def event_cases(checks: Checks, exports: Path, packages: Path, calm: dict, calm_root: str, run):
    """Events while held still, events in quick succession, and the same
    events at the same steps giving the same simulation whichever way it is
    drawn (with particles, lights and reactions)."""
    def applied(out):
        return [line for line in out.splitlines() if re.search(r"motion: [a-z.]+ at step", line)]

    # Held still (Reduce motion), the console's events do not pile up: once
    # it moves again only where the focus is applies.
    case = "motion-still-events"
    burst = ["focus.play", "focus.away", "arrive", "launch"] * 100 + ["focus.play"]
    out, probes, _ = run(case, "graph", [{"at": 0, "root": calm_root, "motion": calm, "running": True},
                                         {"at": 800, "still": True}, {"at": 1000, "events": burst},
                                         {"at": 1200, "still": False}, {"at": 2500, "probe": "end"}, {"at": 2600, "quit": True}])
    checks.expect(case, "400 events while still: one applied once it moves again, the focus's latest",
                  [re.search(r"motion: ([a-z.]+) at", line).group(1) for line in applied(out)] == ["focus.play"],
                  applied(out)[:6])

    # The focus coming and going quickly, ending away: the character is
    # back at its place, and nothing piles up.
    case = "motion-quick-focus"
    out, probes, _ = run(case, "graph", [{"at": 0, "root": calm_root, "motion": calm, "running": True}]
                         + [{"at": 600 + 30 * i, "event": "focus.play" if i % 2 == 0 else "focus.away"} for i in range(21)]
                         + [{"at": 1300, "event": "focus.away"}, {"at": 4500, "actor": "hero", "label": "after"},
                            {"at": 4600, "probe": "end"}, {"at": 4700, "quit": True}])
    after = next((a for a in lines(out, "ACTOR") if a.get("label") == "after"), {})
    checks.expect(case, "at most one focus event a step, the last one away", len(applied(out)) <= 22
                  and applied(out) and "focus.away" in applied(out)[-1], applied(out)[-3:])
    checks.expect(case, "the character back at its place, at rest",
                  abs(after.get("x", 0) - 480) < 3 and abs(after.get("y", 0) - 540) < 3, after)

    # The same events at the same steps: the same simulation, drawn either
    # way, with particles coming and going, a light and three reactions.
    document = json.loads((Path(export(exports, insertion(0x906), away_package(packages, "motion-trace-events"))["path"])
                           / shape.MANIFEST).read_text(encoding="utf-8"))
    root = str(exports / f"{insertion(0x906)}.1")
    traces, events = {}, {}
    for backend in ("graph", "cpu"):
        out, probes, _ = run(f"motion-trace-events-{backend}", backend,
                             [{"at": 0, "root": root, "motion": document["motion"], "running": True},
                              {"at": 300, "eventsAt": [["focus.play", 20], ["focus.away", 70], ["focus.play", 110],
                                                       ["launch", 150]]},
                              {"at": 9500, "quit": True}])
        traces[backend] = {m.group(1): m.group(2) for m in re.finditer(r"motion: trace step (\d+) ([0-9a-f]{16})", out)}
        events[backend] = [re.search(r"(motion: [a-z.]+ at step \d+)", line).group(1) for line in applied(out)]
    common = sorted(set(traces["graph"]) & set(traces["cpu"]), key=int)
    checks.expect("motion-trace-events", "the same events at the same steps, either way",
                  len(events["graph"]) == 4 and events["graph"] == events["cpu"], events)
    checks.expect("motion-trace-events", "the same simulation step by step (particles, a light, reactions), either way",
                  len(common) >= 7 and all(traces["graph"][k] == traces["cpu"][k] for k in common),
                  {k: (traces["graph"].get(k), traces["cpu"].get(k)) for k in common})


def away_package(packages: Path, name: str) -> Path:
    """A mun-shape/1.1 package whose Play reaction moves an actor, brightens a
    light and starts an emitter, and whose focus.away reaction puts the light
    and the emitter back (the reef's pattern): over a dark plane, MUN's glow
    at the disc (0.15, bright 0.9), sparks over a square at the top left, a
    warm block that goes 240 pixels right."""
    def rgba_rows(width, height, colour_at):
        return [b"".join(bytes(colour_at(x, y)) for x in range(width)) for y in range(height)]
    plane = shapetools.encode_png(640, 360, rgba_rows(640, 360, lambda x, y: (20, 20, 30, 255)), alpha=True)
    block = shapetools.encode_png(16, 16, rgba_rows(16, 16, lambda x, y: (240, 150, 40, 255)), alpha=True)
    dot = shapetools.encode_png(2, 2, rgba_rows(2, 2, lambda x, y: (255, 255, 255, 255)), alpha=True)
    document = {
        "format": "mun-shape/1.1", "motion_draft": 1,
        "palette": {"light": "#E6FBFF", "mid": "#2A9DBA", "deep": "#02202E", "plate": "#04283A", "text": "#EFFFFF",
                    "accent": "#F2B85C"},
        "scene": {"look": "pixel", "planes": [{"image": "planes/dark.png", "z": 1}]},
        "sheets": {"block": {"image": "sheets/block.png"}, "dot": {"image": "sheets/dot.png"}},
        "actors": {"hero": {"sheet": "block", "at": [480, 800], "z": 0.3}},
        "paths": {"visit": {"points": [[720, 800]], "seconds": 1.0, "ease": "linear"}},
        "states": {"hero.visit": {"path": "visit"}, "glow.bright": {"opacity": 0.9}, "sparks.flow": {"on": True}},
        "emitters": {"sparks": {"sheet": "dot", "region": [200, 200, 200, 200], "rate": 40, "life": [0.4, 0.5],
                                "max": 30, "z": 0.2, "on": False}},
        "lights": {"glow": {"effect": "glow", "at": "disc", "radius": 200, "opacity": 0.15, "z": 0.5}},
        "react": {"focus.play": {"settle": 0.2, "cooldown": 0, "do": {"hero": "visit", "glow": "bright", "sparks": "flow"}},
                  "focus.away": {"glow": "on", "sparks": "off"}},
    }
    files = {"planes/dark.png": plane, "sheets/block.png": block, "sheets/dot.png": dot}
    return write_package(packages / name, document, files)


def away_cases(checks: Checks, exports: Path, packages: Path, run):
    """Play in focus and away, twice: the declared focus.away reaction puts
    the light back to its own opacity and stops the emitter, and the actor
    still goes back to rest."""
    document = json.loads((Path(export(exports, insertion(0x905), away_package(packages, "motion-away"))["path"])
                           / shape.MANIFEST).read_text(encoding="utf-8"))
    away, away_root = document["motion"], str(exports / f"{insertion(0x905)}.1")
    case = "motion-away"
    out, probes, grabs = run(case, "graph", [
        {"at": 0, "root": away_root, "motion": away, "running": True}, {"at": 700, "grab": "away-base"},
        {"at": 900, "event": "focus.play"}, {"at": 2900, "grab": "away-play-1"},
        {"at": 3000, "event": "focus.away"}, {"at": 6200, "grab": "away-away-1"},
        {"at": 6400, "event": "focus.play"}, {"at": 8400, "grab": "away-play-2"},
        {"at": 8500, "event": "focus.away"}, {"at": 11700, "grab": "away-away-2"},
        {"at": 11800, "probe": "end"}, {"at": 11900, "quit": True}])
    frames = {name: read_ppm(Path(g["path"])) for name, g in grabs.items() if g.get("path")}
    if len(frames) != 5:
        checks.expect(case, "five frames grabbed", False, sorted(frames))
        return

    def glow(image):
        width, _, data = image
        i = (540 * width + 960) * 3
        return data[i]

    def sparks(image):
        return coloured(image, (255, 255, 255), (190, 190, 410, 410), tolerance=30)[0]

    def hero_at(image):
        _, box = coloured(image, (240, 150, 40), (300, 740, 1000, 860), tolerance=30)
        return (box[0] + box[2]) / 2 if box[2] >= box[0] else None

    seen = {name: (glow(f), sparks(f), hero_at(f)) for name, f in frames.items()}
    base = seen["away-base"]
    checks.expect(case, "at rest: the light dim, no sparks, the actor at its place",
                  base[0] < 80 and base[1] == 0 and base[2] is not None and abs(base[2] - 480) < 20, base)
    for n in (1, 2):
        play, back = seen[f"away-play-{n}"], seen[f"away-away-{n}"]
        checks.expect(case, f"Play in focus ({n}): the light bright, sparks flowing, the actor at its path's end",
                      play[0] > 140 and play[1] > 0 and play[2] is not None and abs(play[2] - 720) < 20, play)
        checks.expect(case, f"focus away ({n}): the light back to its own opacity and the sparks stopped, "
                      "as the package's focus.away says", back[0] < 80 and back[1] == 0, back)
        checks.expect(case, f"focus away ({n}): the actor back at its place", back[2] is not None and abs(back[2] - 480) < 20,
                      back)


def depth_package(packages: Path, name: str) -> Path:
    """A mun-shape/1.1 package for depth (pixel look, scene.depth far 0.25):
    a sheet of four headings, a square of one colour each (red going right,
    green going away, blue going left, yellow coming near); one actor going
    right, one going away from depth 0 to 1 in 1.2 s; a pair of copies at
    their own places, depths and clips (magenta near, cyan deeper); a white
    block that keeps away from another standing beside it."""
    def rgba_rows(width, height, colour_at):
        return [b"".join(bytes(colour_at(x, y)) for x in range(width)) for y in range(height)]
    plane = shapetools.encode_png(640, 360, rgba_rows(640, 360, lambda x, y: (20, 20, 30, 255)), alpha=True)
    headings = [(220, 40, 40, 255), (40, 200, 60, 255), (40, 80, 230, 255), (230, 210, 40, 255)]
    marks = shapetools.encode_png(32, 64, rgba_rows(32, 64, lambda x, y: headings[y // 16]), alpha=True)
    duo = shapetools.encode_png(32, 16, rgba_rows(32, 16, lambda x, y: (220, 40, 220, 255) if x < 16 else (40, 220, 220, 255)),
                                alpha=True)
    block = shapetools.encode_png(16, 16, rgba_rows(16, 16, lambda x, y: (235, 235, 235, 255)), alpha=True)
    document = {
        "format": "mun-shape/1.1", "motion_draft": 1,
        "palette": {"light": "#E6FBFF", "mid": "#2A9DBA", "deep": "#02202E", "plate": "#04283A", "text": "#EFFFFF",
                    "accent": "#F2B85C"},
        "scene": {"look": "pixel", "depth": {"far": 0.25, "span": 2000}, "planes": [{"image": "planes/dark.png", "z": 1}]},
        "sheets": {"marks": {"image": "sheets/marks.png", "frame": [16, 16], "views": 4, "clips": {"go": [0, 2, 4]}},
                   "duo": {"image": "sheets/duo.png", "frame": [16, 16], "clips": {"a": [0, 1, 1], "b": [1, 1, 1]}},
                   "block": {"image": "sheets/block.png"}},
        "actors": {
            "across": {"sheet": "marks", "face": "views", "at": [200, 200], "z": 0, "rest": "east"},
            "away": {"sheet": "marks", "face": "views", "at": [960, 700], "z": 0, "rest": "recede"},
            "pair": {"sheet": "duo", "at": [960, 420], "z": 0.2,
                     "copies": {"places": [[-200, 0, 0], [200, 0, 0.5]], "clips": ["a", "b"]}},
            "shy": {"sheet": "block", "at": [600, 920], "z": 0.3, "avoid": {"actor": "bully", "radius": 300, "push": 200}},
            "bully": {"sheet": "block", "at": [700, 920], "z": 0.3},
        },
        "paths": {"east": {"points": [[1700, 200, 0]], "seconds": 60, "ease": "linear"},
                  "recede": {"points": [[960, 700, 1]], "seconds": 1.2, "ease": "linear"}},
        "states": {"across.east": {"path": "east"}, "away.recede": {"path": "recede", "then": "stay"}, "away.stay": {}},
    }
    files = {"planes/dark.png": plane, "sheets/marks.png": marks, "sheets/duo.png": duo, "sheets/block.png": block}
    return write_package(packages / name, document, files)


def coloured(image, colour, box, tolerance=40):
    """The pixels of `colour` within `box` (x0, y0, x1, y1): their count and
    their bounding box."""
    width, _, data = image
    x0, y0, x1, y1 = box
    count, found = 0, [x1, y1, x0, y0]
    for y in range(y0, y1):
        for x in range(x0, x1):
            i = (y * width + x) * 3
            if all(abs(data[i + c] - colour[c]) <= tolerance for c in range(3)):
                count += 1
                found = [min(found[0], x), min(found[1], y), max(found[2], x), max(found[3], y)]
    return count, found


def depth_cases(shell: Shell, checks: Checks, exports: Path, packages: Path, out_dir: Path, run, report: dict):
    """Depth: headings shown from the sheet's rows, perspective as a course
    goes deeper, copies at their own places and clips, keeping away; and the
    graph backend's batches on the graphics path (OpenGL through Xvfb, or a
    board's GPU) drawing the reef sample as the composed way does."""
    document = json.loads((Path(export(exports, insertion(0x903), depth_package(packages, "motion-depth"))["path"])
                           / shape.MANIFEST).read_text(encoding="utf-8"))
    depth, depth_root = document["motion"], str(exports / f"{insertion(0x903)}.1")
    traces = {}
    for backend in ("graph", "cpu"):
        case = f"motion-depth-{backend}"
        out, probes, grabs = run(case, backend, [
            {"at": 0, "root": depth_root, "motion": depth, "running": True}, {"at": 2600, "grab": case},
            {"at": 2700, "probe": "end"}, {"at": 2800, "quit": True}])
        traces[backend] = dict(re.findall(r"motion: trace step (\d+) ([0-9a-f]{16})", out))
        if not grabs.get(case, {}).get("path"):
            checks.expect(case, "a frame grabbed", False, (probes, grabs))
            continue
        image = read_ppm(Path(grabs[case]["path"]))
        red, _ = coloured(image, (220, 40, 40), (0, 140, 1920, 260))
        others = sum(coloured(image, c, (0, 140, 1920, 260))[0] for c in ((40, 200, 60), (40, 80, 230), (230, 210, 40)))
        checks.expect(case, "going right it shows the first row (red), no other", red > 400 and others == 0, (red, others))
        green, box = coloured(image, (40, 200, 60), (860, 600, 1060, 800))
        side = box[2] - box[0] + 1
        checks.expect(case, "gone away it shows the row turned away (green), at a quarter of its size at depth 0 "
                      "(16 scene pixels: 48 on the canvas, 12 at depth 1)", green > 0 and 9 <= side <= 15, (green, box))
        magenta, near = coloured(image, (220, 40, 220), (600, 340, 960, 500))
        cyan, deep = coloured(image, (40, 220, 220), (960, 340, 1320, 500))
        checks.expect(case, "each copy at its place with its clip, at its own size where it rests (48 pixels)",
                      magenta > 0 and cyan > 0 and 45 <= near[2] - near[0] + 1 <= 51 and 45 <= deep[2] - deep[0] + 1 <= 51,
                      (near, deep))
        _, shy = coloured(image, (235, 235, 235), (300, 860, 660, 980), tolerance=12)
        checks.expect(case, "kept away from the one beside it (pushed left of its place by over 80 pixels)",
                      shy[2] >= shy[0] and (shy[0] + shy[2]) / 2 < 520, shy)

    # The simulation is the backends' common part: its trace (a digest of
    # every actor, particle and light each second of scene time) is the same.
    common = sorted(set(traces.get("graph", {})) & set(traces.get("cpu", {})), key=int)
    checks.expect("motion-trace", "the scene's trace is the same, step by step, whichever way it is drawn",
                  len(common) >= 2 and all(traces["graph"][k] == traces["cpu"][k] for k in common),
                  {k: (traces["graph"].get(k), traces["cpu"].get(k)) for k in common})

    # What is empty of a picture is not drawn on the graphics path: a full
    # backdrop, a foreground with a 160 x 90 patch in 640 x 360 and a
    # character of 24 x 24 in its 32 x 32 frame, taken with a pixel more on
    # each side (src/spritetrim.h). In canvases of 1920 x 1080 at three
    # pixels each: 1 + 160 x 90 / (640 x 360) + 26 x 26 x 9 / (1920 x 1080).
    # The software renderer draws it whole: the two pictures are the same.
    folder = motion_package(packages, "motion-trim", False)
    document = json.loads((folder / shape.MANIFEST).read_text(encoding="utf-8"))
    document["scene"]["planes"] = [{"image": "backgrounds/stripes.png", "z": 0.9}, {"image": "backgrounds/patch.png", "z": 0.6}]
    document["lights"] = {}
    row = lambda y: bytes(4 * 240) + bytes((90, 160, 60, 255) * 160 if 135 <= y < 225 else 4 * 160) + bytes(4 * 240)
    (folder / "backgrounds" / "patch.png").write_bytes(shapetools.encode_png(640, 360, [row(y) for y in range(360)], alpha=True))
    (folder / shape.MANIFEST).write_text(json.dumps(document), encoding="utf-8")
    trimmed_root = export(exports, insertion(0x90A), folder)["path"]
    trimmed = json.loads((Path(trimmed_root) / shape.MANIFEST).read_text(encoding="utf-8"))["motion"]
    with contextlib.nullcontext(False) if shell.platform == "eglfs" else Xvfb() as server:
        checks.expect("motion-trim", "Xvfb gives the OpenGL path a display (it is required)", server is not None)
        pictures = {}
        for route, args in (("opengl", {"display": server.display} if server else {}), ("software", {"software": True})):
            case = f"motion-trim-{route}"
            output = shell.run(case, "motion.qml", {"out": str(out_dir), "steps": [
                {"at": 0, "root": trimmed_root, "motion": trimmed, "still": True, "running": True},
                {"at": 1500, "grab": case}, {"at": 1600, "probe": "end"}, {"at": 3500, "quit": True}]}, exports=exports, **args)
            end = {m["label"]: m for m in lines(output, "MOTION")}.get("end", {})
            grabbed = [g["path"] for g in lines(output, "GRAB") if g["path"]]
            if grabbed:
                pictures[route] = read_ppm(Path(grabbed[0]))
            if route == "opengl":
                want = 1 + 160 * 90 / (640 * 360) + 26 * 26 * 9 / (1920 * 1080)
                checks.expect(case, "only what shows of each picture is drawn", abs(end.get("filled", 0) - want) < 1e-5, (end, want))
        mean, large = difference(pictures["opengl"], pictures["software"]) if len(pictures) == 2 else (255, 1)
        checks.expect("motion-trim", "and the picture is the one drawn whole", mean < 0.01 and large == 0, (mean, large))

    # The reef sample on the graphics path: its things drawn in a few runs,
    # the still frame as the composed way draws it.
    reef = SAMPLES / "reef"
    if not (reef / shape.MANIFEST).is_file():
        checks.expect("motion-batches", "the reef sample is here", False, str(reef))
        return
    document = json.loads((Path(export(exports, insertion(0x904), reef)["path"]) / shape.MANIFEST).read_text(encoding="utf-8"))
    reef_motion, reef_root = document["motion"], str(exports / f"{insertion(0x904)}.1")
    # (on the graphics path a grab comes with the next frame drawn: time for it)
    steps = [{"at": 0, "root": reef_root, "motion": reef_motion, "still": True, "running": True},
             {"at": 2500, "grab": "STILL"}, {"at": 2600, "probe": "end"}, {"at": 5000, "quit": True}]
    native = shell.platform == "eglfs"
    frames = {}
    with contextlib.nullcontext(False) if native else Xvfb() as server:
        if server is None:
            checks.expect("motion-batches", "Xvfb gives the OpenGL path a display (it is required)", False,
                          "Xvfb is not installed: the graphics path was not drawn")
            return
        for route, backend in (("opengl", "graph"), ("software", "graph"), ("software", "cpu")):
            case = f"motion-batches-{route}-{backend}"
            config = {"steps": [dict(s, grab=case) if s.get("grab") else s for s in steps], "out": str(out_dir)}
            if route == "opengl":
                route_args = {"display": server.display} if server else {}
            else:
                route_args = {"software": True}
            output = shell.run(case, "motion.qml", config, exports=exports, env={"MUN_SHELL_MOTION_BACKEND": backend}, **route_args)
            probes = {m["label"]: m for m in lines(output, "MOTION")}
            grabs = {g["name"]: g for g in lines(output, "GRAB")}
            end = probes.get("end", {})
            checks.expect(case, "the reef is drawn, its hundreds of things listed", end.get("drawn") and end.get("things", 0) > 500, end)
            if route == "opengl":
                checks.expect(case, "on the graphics path its things are drawn in runs of one image (far fewer nodes)",
                              0 < end.get("runs", 0) < end.get("things", 0) / 4, end)
                report.setdefault("motion", {})["reef_runs"] = {"things": end.get("things"), "runs": end.get("runs")}
            checks.expect(case, "its still frame grabbed", bool(grabs.get(case, {}).get("path")), grabs)
            if grabs.get(case, {}).get("path"):
                frames[case] = read_ppm(Path(grabs[case]["path"]))
    gl, sw, cpu = (frames.get(f"motion-batches-{r}") for r in ("opengl-graph", "software-graph", "software-cpu"))
    if sw and cpu:
        mean, large = difference(sw, cpu)
        report.setdefault("motion", {})["reef_nodes_vs_composed"] = {"mean": round(mean, 3), "large_share": round(large, 5)}
    if gl and sw:
        mean, large = difference(gl, sw)
        report.setdefault("motion", {})["reef_batches_vs_nodes"] = {"mean": round(mean, 3), "large_share": round(large, 5)}
        checks.expect("motion-batches", "the batches draw what a node each draws (mean under 1.5, under 1% of channels "
                      "off by more than 16)", mean < 1.5 and large < 0.01, (mean, large))
    if gl and cpu:
        mean, large = difference(gl, cpu)
        report.setdefault("motion", {})["reef_batches_vs_composed"] = {"mean": round(mean, 3), "large_share": round(large, 5)}
        checks.expect("motion-batches", "the batches draw what the composed way draws (mean under 3, under 4% of "
                      "channels off by more than 16: turned things are sampled at different sizes)",
                      mean < 3 and large < 0.04, (mean, large))


def paths_cases(shell: Shell, checks: Checks, report: dict):
    """The software renderer and OpenGL draw the same still screen. OpenGL
    is llvmpipe on an X server from Xvfb, or, with --platform eglfs, a
    board's own GPU."""
    steps = lambda icon: {"icon": "card", "steps": [{"at": 1500, "icon": icon}, {"at": 6000, "grab": icon},
                                                    {"at": 9000, "quit": True}]}
    native = shell.platform == "eglfs"
    with contextlib.nullcontext(False) if native else Xvfb() as server:
        if server is None:
            checks.expect("paths", "Xvfb gives the OpenGL path a display (it is required)", False,
                          "Xvfb is not installed: the OpenGL path was not drawn")
            return
        route_args = {"software": {"software": True}, "opengl": {"display": server.display} if server else {}}
        frames = {}
        for route in ("software", "opengl"):
            for icon in ("none", "settings", "card"):
                name = f"paths-{route}-{icon}"
                config = dict(steps(icon), out=str(shell.work / name))
                (shell.work / name).mkdir(parents=True, exist_ok=True)
                output = shell.run(name, "paths.qml", config, **route_args[route])
                said = [p for p in lines(output, "PATHS") if p["label"] == "renderer"]
                if icon == "none":
                    if route == "software":
                        checks.expect(name, "the software renderer says so, its clock a timer",
                                      bool(said) and said[0]["api"] == "software" and not said[0]["rhi"]
                                      and "motion: on a timer" in output, said)
                    elif native:
                        checks.expect(name, "OpenGL says so, accelerated, its clock Qt's animation driver",
                                      bool(said) and said[0]["api"] == "opengl" and said[0]["rhi"]
                                      and said[0]["accelerated"] and "motion: on the frames" in output, said)
                    else:
                        checks.expect(name, "OpenGL says so and that llvmpipe is not accelerated, its clock a timer",
                                      bool(said) and said[0]["api"] == "opengl" and said[0]["rhi"]
                                      and not said[0]["accelerated"] and "motion: on a timer" in output, said)
                path = shell.work / name / f"{icon}.ppm"
                frames[route, icon] = read_ppm(path) if path.exists() else None
                checks.expect(name, "the still screen is grabbed", frames[route, icon] is not None)
        # Measured with this scene (levels in 255, on average): the network
        # 0.05, the objects 0.03 to 0.09, the panel 0.09, the bar and knob
        # 0.22; the bounds leave a margin, not room for another look.
        regions = {"the whole screen": (None, 0.15, 0.0005),
                   "the panel's surface and shadow": ((1100, 120, 1920, 760), 0.3, 0.0005),
                   "the chosen bar, its glow and the knob": ((940, 700, 1660, 920), 0.6, 0.001),
                   "the object": ((150, 250, 790, 890), 0.3, 0.0005)}
        for icon in ("none", "settings", "card"):
            a, b = frames.get(("software", icon)), frames.get(("opengl", icon))
            if not a or not b or a[:2] != b[:2]:
                continue
            for what, (box, mean, share) in regions.items():
                if icon != "none" and box is None:
                    continue
                if icon == "none" and what == "the object":
                    continue
                got_mean, got_share = difference(a, b, box)
                report.setdefault("paths", {})[f"{icon}: {what}"] = {"mean": round(got_mean, 3), "over16": round(got_share, 5)}
                checks.expect(f"paths-{icon}", f"{what} matches (mean {got_mean:.3f} <= {mean}, over 16 levels "
                              f"{got_share:.4%} <= {share:.2%})", got_mean <= mean and got_share <= share)



def stage_cases(shell: Shell, checks: Checks, exports: Path):
    """The stage of the interface to come (stage.qml): its background, top
    bar and navigation arc, at both sizes the console shows, and that it
    draws nothing while nothing changes."""
    def run(name, width, height, steps, settings="", env=None):
        out = shell.work / name / "grabs"
        out.mkdir(parents=True, exist_ok=True)
        output = run_stage(shell, name, {"width": width, "height": height, "steps": steps, "out": str(out)},
                           settings=settings, timeout=60, env=env)
        return ({p["label"]: p for p in lines(output, "PROBE")},
                {g["name"]: read_ppm(Path(g["path"])) for g in lines(output, "GRAB") if g["path"]}, output)

    def pixel(image, x, y):
        return tuple(next(pixels(image, (int(x), int(y), int(x) + 1, int(y) + 1))))

    def amber(p):
        return p[0] > 150 and p[1] > 90 and p[2] < 110

    order = ["games", "universe", "home", "settings", "power", "restart"]
    # Without its services Home says what there is only after a moment.
    steps = [{"wait": 2600, "probe": "settled"}, {"wait": 2000, "probe": "rest"}, {"wait": 50, "grab": "home"},
             {"wait": 300, "move": 1}, {"wait": 600, "probe": "settings"}, {"wait": 50, "grab": "settings"},
             {"wait": 300, "key": "right"}, {"wait": 400, "probe": "power"}, {"wait": 50, "key": "right"},
             {"wait": 50, "key": "right"}, {"wait": 400, "probe": "restart"},
             {"wait": 50, "move": -5}, {"wait": 700, "probe": "games"}, {"wait": 50, "grab": "plain"}]
    name = "stage-1080"
    probes, grabs, output = run(name, 1920, 1080, steps)
    checks.expect(name, "the stage comes up and answers every step", len(probes) == 6 and len(grabs) == 3
                  and "(timed out)" not in output and "(exit status" not in output, output[-600:])
    if len(probes) == 6 and len(grabs) == 3:
        first, rest = probes["settled"], probes["rest"]
        checks.expect(name, "it starts on Home, with its pictures loaded",
                      first["destination"] == "home" and first["backdrop"] and first["moon"] and first["header"] == "",
                      first)
        checks.expect(name, "its text is set in Outfit", first["family"] == "Outfit", first["family"])
        checks.expect(name, "the destinations in order, Restart last, each on the arc: lower the farther from the middle",
                      [k for k, _ in sorted(first["nodes"].items(), key=lambda kv: kv[1]["x"])] == order
                      and first["nodes"]["home"]["y"] < first["nodes"]["universe"]["y"] < first["nodes"]["games"]["y"]
                      and first["nodes"]["universe"]["y"] == first["nodes"]["settings"]["y"]
                      and first["nodes"]["games"]["y"] == first["nodes"]["power"]["y"] < first["nodes"]["restart"]["y"],
                      first["nodes"])
        # The clock's minute may turn between the two probes: that frame is
        # the clock's own.
        checks.expect(name, "at rest it draws no frame: none in two seconds without input",
                      rest["frames"] == first["frames"] or rest["clock"] != first["clock"],
                      {"settled": first["frames"], "rest": rest["frames"]})
        moved = probes["settings"]
        checks.expect(name, "a step along the arc changes the destination, its title and what is drawn",
                      moved["destination"] == "settings" and moved["header"] == "Settings"
                      and moved["nodes"]["settings"]["chosen"] and not moved["nodes"]["home"]["chosen"]
                      and moved["frames"] > rest["frames"], moved)
        checks.expect(name, "the arc ends at Restart, its last; over it and Power off the screen shown stays, and a long "
                      "step stops at the first",
                      [probes[k]["arc"]["current"] for k in ("power", "restart")] == ["power", "restart"]
                      and probes["restart"]["destination"] == "settings" and probes["restart"]["header"] == "Settings"
                      and probes["games"]["destination"] == "games" and probes["games"]["header"] == "Games",
                      {k: (probes[k]["arc"], probes[k]["destination"]) for k in ("power", "restart", "games")})
        # The arc's contract: Restart is out of sight until the controller is
        # two steps before it (30 %), clearer one step before (60 %) and
        # whole under it. The others are always whole.
        near = {"settled": 0, "settings": 0.3, "power": 0.6, "restart": 1, "games": 0}
        checks.expect(name, "Restart shows as the controller comes near, and whole only under it; the others always",
                      all(abs(probes[k]["nodes"]["restart"]["shown"] - v) < 0.001 for k, v in near.items())
                      and all(n["shown"] == 1 for k in near for key, n in probes[k]["nodes"].items() if key != "restart"),
                      {k: probes[k]["nodes"]["restart"]["shown"] for k in near})
        fades = probes["settings"]["fades"]
        checks.expect(name, "it comes in as a fade, not at once",
                      fades == sorted(fades) and any(0 < shown < 0.3 for shown in fades[:-1]), fades)
        home, settings, plain = grabs["home"], grabs["settings"], grabs["plain"]
        # The sky is the picture drawn in navy (src/stageimages.cpp, navy()):
        # a ramp from kSkyTop (#0A1630) at the top to kSkyLow (#16305C) at
        # the bottom, t = (y / 1079) ** 1.4, the clouds moving it by at most
        # kCloudRelief (22 %) either way. At y 620, t = 0.574 ** 1.4 = 0.460:
        # (10 + 12 t, 22 + 26 t, 48 + 44 t) = (15.5, 34.0, 68.2).
        # The horizon's light is an amber haze on the far ground's ridge at
        # the screen's sides: the glow's colour (#FF9D00, hue 37) turned at
        # most 16 degrees towards red, so no red or crimson anywhere (a hue
        # under 15, allowing for the navy it is added to); fading upwards
        # (35 pixels up, under half of the ridge's red); the sky's navy
        # higher and towards the middle (sampled beside the arc's line,
        # which passes there); all on a console with no game, in Games, as
        # Home then has a light of its own. At x 100 the far ground's edge is at y 907, so
        # the ridge is sampled 5 pixels above it, "above" 17 and "gone" 35.
        def hue(p):
            top, low = max(p), min(p)
            if top == low:
                return 0.0
            if top == p[0]:
                return (60.0 * (p[1] - p[2]) / (top - low)) % 360
            if top == p[1]:
                return 60.0 * (p[2] - p[0]) / (top - low) + 120
            return 60.0 * (p[0] - p[1]) / (top - low) + 240

        def navy(p):
            return p[2] > p[0] + 20 and p[0] < 45

        sky, ridge, above, gone, high, middle = (pixel(plain, 960, 620), pixel(plain, 100, 902), pixel(plain, 100, 890),
                                                 pixel(plain, 100, 872), pixel(plain, 100, 740), pixel(plain, 840, 885))
        expected = (15.5, 34.0, 68.2)
        checks.expect(name, "the night sky in navy, the ramp's colour at its row within the clouds' relief",
                      all(abs(sky[i] - want) <= want * 0.22 + 4 for i, want in enumerate(expected)), sky)
        checks.expect(name, "the horizon's light: amber on the ridge, never red, fading upwards; the sky's navy above and in the middle",
                      ridge[0] > 180 and ridge[0] > ridge[1] > ridge[2] and 15 <= hue(ridge) <= 45
                      and above[0] > above[2] and 15 <= hue(above) <= 45
                      and gone[0] < 0.5 * ridge[0] and navy(high) and navy(middle),
                      {"ridge": ridge, "above": above, "gone": gone, "high": high, "middle": middle,
                       "hues": [round(hue(ridge)), round(hue(above))]})
        # Between two nodes, on the line itself, beside the chosen one.
        at = moved["nodes"]["settings"]
        beside = (at["x"] + 70, at["y"] + 2)
        checks.expect(name, "the arc is lit in the accent colour beside the chosen destination, and only there",
                      any(amber(pixel(settings, beside[0], beside[1] + dy)) for dy in range(-4, 8))
                      and not any(amber(pixel(home, beside[0], beside[1] + dy)) for dy in range(-4, 8)),
                      [pixel(settings, beside[0], beside[1] + dy) for dy in range(-4, 8)])

    # The laboratory's timings on the stage (MUN_SHELL_TIMING, src/framewatch.h):
    # with a log, each key's time to its frame is written; the stage goes
    # where it goes without one, and still draws nothing at rest.
    steps = [{"wait": 2600, "probe": "settled"}, {"wait": 2000, "probe": "rest"}, {"wait": 300, "key": "right"},
             {"wait": 700, "key": "right"}, {"wait": 700, "key": "left"}, {"wait": 700, "probe": "moved"}]
    plain, _, _ = run("stage-timing-off", 1920, 1080, steps)
    log = shell.work / "stage-timing.log"
    log.unlink(missing_ok=True)
    name = "stage-timing"
    timed, _, output = run(name, 1920, 1080, steps, env={"MUN_SHELL_TIMING": str(log)})
    written = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    kinds = [line.split()[1] for line in written if len(line.split()) > 1]
    checks.expect(name, "both runs answer every step", len(plain) == 3 and len(timed) == 3, output[-600:])
    if len(plain) == 3 and len(timed) == 3:
        checks.expect(name, "with a log: the time from each of the three keys to its frame, and to the frame that shows it",
                      kinds.count("key") == 3 and kinds.count("shown") == 3, written)
        checks.expect(name, "with a log: frame times are gathered while the stage moves",
                      any(line.split()[1:3] == ["window", "frames"] for line in written), written)
        checks.expect(name, "with a log the stage goes where it goes without one",
                      [timed[p]["arc"]["current"] for p in ("settled", "rest", "moved")]
                      == [plain[p]["arc"]["current"] for p in ("settled", "rest", "moved")]
                      and timed["moved"]["arc"]["current"] == "settings",
                      [timed[p]["arc"]["current"] for p in timed])
        checks.expect(name, "with a log, at rest, no frame is drawn (unless the minute changed)",
                      timed["rest"]["frames"] == timed["settled"]["frames"] or timed["rest"]["clock"] != timed["settled"]["clock"],
                      (timed["settled"]["frames"], timed["rest"]["frames"]))
    checks.expect("stage-timing-off", "with no log named, none is written", not (shell.work / "stage-timing-off.log").exists()
                  and "timing log" not in output)

    # Settings on the stage, by the controller alone: from the arc into the
    # sections, into a section's options, a choice changed, a dialog opened
    # and left, and back down to the arc.
    def keys(*names, wait=120):
        return [{"wait": wait, "key": k} for k in names]

    name = "stage-settings"
    steps = ([{"wait": 1500, "key": "right"}, {"wait": 300, "probe": "arc"}] + keys("a") + [{"wait": 300, "probe": "sections"}]
             + keys("a") + [{"wait": 300, "probe": "options"}] + keys("down", "right") + [{"wait": 300, "probe": "changed"}]
             + keys("down", "a") + [{"wait": 300, "probe": "dialog"}, {"wait": 50, "grab": "dialog"}]
             + keys("b") + [{"wait": 300, "probe": "closed"}, {"wait": 50, "grab": "display"}]
             + keys("b", "down", "down") + [{"wait": 300, "probe": "third"}]
             + keys("b") + [{"wait": 300, "probe": "left"}]
             + keys("up", "down", "down", "down", "down", "down", "down", "down", "down", "down", "down")
             + [{"wait": 300, "probe": "below"}])
    probes, grabs, output = run(name, 1920, 1080, steps)
    ok = len(probes) == 9 and len(grabs) == 2 and "(timed out)" not in output and "(exit status" not in output
    checks.expect(name, "Settings comes up on the stage and answers every step", ok, output[-900:])
    if ok:
        checks.expect(name, "on the arc, right moves the controller's place to Settings; Home stays shown",
                      probes["arc"]["zone"] == "arc" and not probes["arc"]["settings"]["shown"]
                      and probes["arc"]["arc"] == {"current": "settings", "opened": "home", "active": True},
                      probes["arc"]["arc"])
        at = probes["sections"]["settings"]
        checks.expect(name, "A on the arc opens Settings and takes the controller into its sections, the first one's options beside them",
                      probes["sections"]["zone"] == "content" and at["shown"] and at["active"] and at["level"] == 1
                      and at["section"] == "display"
                      and at["sections"] == ["display", "sound", "controllers", "storage", "network", "appearance", "privacy",
                                             "language", "system"]
                      and [o["label"] for o in at["options"]][:2] == ["Resolution", "Safe area"], at)
        at = probes["options"]["settings"]
        checks.expect(name, "A on a section goes into its options, on the first that can be chosen",
                      at["level"] == 2 and at["option"] in ("Resolution", "Safe area"), at)
        before, after = probes["options"], probes["changed"]
        checks.expect(name, "right on a choice changes it at once, and the row says the new value",
                      after["settings"]["option"] == "Safe area" and before["safeArea"] == 100 and after["safeArea"] == 97
                      and next(o["value"] for o in after["settings"]["options"] if o["label"] == "Safe area") == "97 %",
                      {"before": before["safeArea"], "after": after["safeArea"]})
        checks.expect(name, "the option in focus explains itself under the list", after["settings"]["note"] != "",
                      after["settings"]["note"])
        dialog = probes["dialog"]["dialog"]
        checks.expect(name, "A on an option that asks opens its dialog, with its answers",
                      probes["dialog"]["settings"]["option"] == "Color range" and dialog is not None
                      and len(dialog["actions"]) >= 2, dialog)
        checks.expect(name, "B closes the dialog and the focus is where it was",
                      probes["closed"]["dialog"] is None and probes["closed"]["settings"]["option"] == "Color range"
                      and probes["closed"]["settings"]["level"] == 2, probes["closed"]["settings"])
        at = probes["third"]["settings"]
        checks.expect(name, "B goes back to the sections; down moves along them and the options follow",
                      at["level"] == 1 and at["section"] == "controllers" and at["options"]
                      and at["options"] != probes["closed"]["settings"]["options"], at)
        checks.expect(name, "B on the sections gives the controller back to the arc",
                      probes["left"]["zone"] == "arc" and not probes["left"]["settings"]["active"]
                      and probes["left"]["destination"] == "settings", probes["left"]["zone"])
        at = probes["below"]
        checks.expect(name, "up from the arc enters again; down past the last section returns to the arc",
                      at["zone"] == "arc" and at["settings"]["section"] == "system", at["settings"]["section"])
        at = probes["sections"]["settings"]
        for key in ("storage", "privacy"):
            checks.expect(name, f"{key}: listed", key in at["sections"])
        # The row in focus is a lit plate with the accent's light along its
        # left edge (6 wide at x 10, in the plate inset 6 from its 72-high
        # row: SettingRow.qml).
        display = grabs["display"]
        # The safe area was set to 97 % on the way: the rows drew in
        # towards the centre with it.
        rows_x, rows_y = 692, 196 + 16
        row = rows_y + 2 * 72
        bar = [pixel(display, 960 + (rows_x + 14 - 960) * 0.97, 540 + (row + dy - 540) * 0.97) for dy in range(22, 52, 6)]
        checks.expect(name, "the option in focus carries the accent on its left edge", any(amber(p) for p in bar), bar)
        dark = pixel(grabs["dialog"], 60, 600)
        checks.expect(name, "a dialog dims the stage behind it", max(dark) < 40, dark)

    # Games on the stage, against stand-ins for the card service (a library
    # of seven games in three places, one of them twice) and the launcher.
    name = "stage-games"
    covers = shell.work / name / "covers"
    covers.mkdir(parents=True, exist_ok=True)

    def package(title, location, edition=None, cover=True):
        slug = title.lower().replace(" ", "-")
        path = covers / f"{slug}.png"
        if cover == "too wide":
            # One pixel wider than a cover may be: never decoded.
            path.write_bytes(png(1025, 2, [bytes((200, 120, 55)) * 1025] * 2))
        elif cover:
            shade = (sum(title.encode()) * 37) % 200 + 40
            path.write_bytes(png(96, 54, [bytes((shade, 120, 255 - shade)) * 96] * 54))
        return {"key": f"{location}/{slug}.mun", "location": location, "file": f"{slug}.mun", "state": "valid",
                "kind": "game", "title": title, "version": "1.0.0", "edition": edition or f"ed-{slug}", "trust": "official",
                "cover": str(path) if cover else "", "error": {}}

    packages_list = [package("Northline", "console"), package("Stillwater", "c1"), package("Ember Vale", "usb1"),
                     package("Salt Circuit", "c1"), package("Paper Orchard", "console"), package("Relay Ghost", "usb1"),
                     package("Zenith", "console", cover="too wide"), package("Zenith", "c1", edition="ed-zenith", cover=False),
                     {"key": "console/broken.mun", "location": "console", "file": "broken.mun", "state": "invalid",
                      "kind": "game", "title": "Broken", "version": "1", "edition": "ed-broken", "trust": "official",
                      "cover": "", "error": {"code": "bad", "message": "bad"}}]
    cardd = Service(shell.work / f"{name}.sock",
                    [[(0, dict(snapshot(), library={"locations": ["console", "c1", "usb1"], "packages": packages_list}))]])
    launchd = Service(shell.work / f"{name}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]])
    steps = ([{"wait": 1500, "key": "left"}, {"wait": 60, "key": "left"}, {"wait": 500, "probe": "arc"}]
             + keys("a") + [{"wait": 500, "probe": "grid"}, {"wait": 50, "grab": "grid"}]
             + keys("right", "down") + [{"wait": 300, "probe": "moved"}]
             + keys("down") + [{"wait": 400, "probe": "scrolled"}] + keys("left") + [{"wait": 300, "probe": "zenith"}]
             + keys("up", "up", "up", "right") + [{"wait": 400, "probe": "console"}]
             + keys("right") + [{"wait": 400, "probe": "removable"}]
             + keys("left", "left", "down", "right", "a") + [{"wait": 600, "probe": "asked"}])
    out = shell.work / name / "grabs"
    out.mkdir(parents=True, exist_ok=True)
    try:
        output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(out)},
                           socket_path=cardd.path, launcher=launchd.path, timeout=60)
    finally:
        cardd.close()
        launchd.close()
    probes = {p["label"]: p for p in lines(output, "PROBE")}
    grabs = {g["name"]: read_ppm(Path(g["path"])) for g in lines(output, "GRAB") if g["path"]}
    ok = len(probes) == 8 and len(grabs) == 1 and "(timed out)" not in output and "(exit status" not in output
    checks.expect(name, "Games comes up on the stage and answers every step", ok, output[-900:])
    if ok:
        titles = ["Ember Vale", "Northline", "Paper Orchard", "Relay Ghost", "Salt Circuit", "Stillwater", "Zenith"]
        at = probes["arc"]["games"]
        checks.expect(name, "every valid game once, by title: a game in two places is one, and a broken one is left out",
                      probes["arc"]["arc"]["current"] == "games" and probes["grid"]["destination"] == "games"
                      and probes["grid"]["games"]["shown"] and at["titles"] == titles
                      and at["places"][-1] == "console+removable", at)
        at = probes["grid"]["games"]
        checks.expect(name, "A on the arc goes into the grid, on the first game",
                      probes["grid"]["zone"] == "content" and at["area"] == "grid" and at["focus"] == "Ember Vale", at)
        checks.expect(name, "two rows of three on screen, each with its cover drawn and its place under its title",
                      [c["title"] for c in at["covers"]] == titles[:6] and all(c["drawn"] for c in at["covers"])
                      and [c["origin"] for c in at["covers"]] == ["microSD", "Console", "Console", "microSD", "microSD", "microSD"]
                      and [c["selected"] for c in at["covers"]] == [True] + [False] * 5, at["covers"])
        checks.expect(name, "right and down move by one game and by one row",
                      probes["moved"]["games"]["focus"] == "Salt Circuit", probes["moved"]["games"]["focus"])
        at = probes["scrolled"]["games"]
        # Down from Salt Circuit, the middle of the second row: More games
        # is under it, after Zenith, the last game.
        checks.expect(name, "down past the rows on screen brings the next row, only the rows shown are kept, and a cover wider than a cover may be is not drawn",
                      at["firstRow"] == 1 and [c["title"] for c in at["covers"]] == titles[3:]
                      and not at["covers"][-1]["drawn"], at)
        checks.expect(name, "More games follows the last game: off screen with the first rows, beside Zenith with the last, under Salt Circuit",
                      probes["grid"]["games"]["more"]["shown"] is False and at["focus"] == ""
                      and at["more"] == {"shown": True, "selected": True, "place": 4}
                      and probes["zenith"]["games"]["focus"] == "Zenith" and not probes["zenith"]["games"]["more"]["selected"],
                      (probes["grid"]["games"]["more"], at["more"], probes["zenith"]["games"]["focus"]))
        at = probes["console"]["games"]
        checks.expect(name, "up from the first row reaches the filters; a filter applies as the focus reaches it",
                      at["area"] == "top" and at["filter"] == "console"
                      and at["titles"] == ["Northline", "Paper Orchard", "Zenith"], at)
        checks.expect(name, "microSD lists the games on every medium, whatever its slot",
                      probes["removable"]["games"]["filter"] == "removable"
                      and probes["removable"]["games"]["titles"] == ["Ember Vale", "Relay Ghost", "Salt Circuit", "Stillwater", "Zenith"],
                      probes["removable"]["games"])
        asked = [m for m in launchd.received if m.get("type") == "select"]
        checks.expect(name, "A on a cover asks the launcher for that game, once, and for no session",
                      probes["asked"]["games"]["filter"] == "all" and probes["asked"]["games"]["focus"] == "Northline"
                      and len(asked) == 1 and asked[0].get("key") == "console/northline.mun"
                      and asked[0].get("edition") == "ed-northline"
                      and not any(m.get("type") == "launch" for m in launchd.received),
                      (probes["asked"]["games"]["focus"], launchd.received))
        # A cover fills its tile, corners rounded: its colour inside, the
        # sky at the very corner. The first cover is in focus, grown 4 %
        # about its centre (CoverTile.qml): its 570 x 258 tile at (82, 170)
        # reaches 11.4 pixels further left and 5.16 higher; 2 pixels inside
        # that corner the rounding leaves the sky.
        grid = grabs["grid"]
        inside = pixel(grid, 82 + 285, 170 + 129)
        corner = pixel(grid, round(82 - 570 * 0.02 + 2), round(170 - 258 * 0.02 + 2))
        checks.expect(name, "a cover fills its tile with rounded corners", inside[1] == 120 and max(corner) < 80,
                      {"inside": inside, "corner": corner})

    # Under a place's filter, a game kept in two places is that place's copy.
    name = "stage-games-copy"
    cardd = Service(shell.work / f"{name}.sock",
                    [[(0, dict(snapshot(), library={"locations": ["console", "c1", "usb1"], "packages": packages_list}))]])
    launchd = Service(shell.work / f"{name}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]])
    steps = ([{"wait": 1500, "key": "left"}, {"wait": 60, "key": "left"}] + keys("a", "up", "right", "right", "down", "right", "down")
             + [{"wait": 400, "probe": "focus"}] + keys("a") + [{"wait": 600, "probe": "asked"}])
    try:
        output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(out)},
                           socket_path=cardd.path, launcher=launchd.path, timeout=60)
    finally:
        cardd.close()
        launchd.close()
    probes = {p["label"]: p for p in lines(output, "PROBE")}
    asked = [m for m in launchd.received if m.get("type") == "select"]
    at = probes.get("focus", {}).get("games", {})
    checks.expect(name, "under microSD, a game also on the console is the medium's copy: shown and asked for",
                  at.get("filter") == "removable" and at.get("focus") == "Zenith" and at.get("focusKey") == "c1/zenith.mun"
                  and len(asked) == 1 and asked[0].get("key") == "c1/zenith.mun", (at, launchd.received))

    # A whole card put in while the grid is open: its cover is drawn on its
    # tile. The picture travels inside the card's record and the shell hands
    # it to the image provider; handed over after the grid had asked for it,
    # the tile stayed blank until the game was opened.
    name = "stage-card-cover"
    shade = png(96, 54, [bytes((90, 120, 165)) * 96] * 54)
    arrived = record(insertion(7), None, cover=shade)
    arrived["info"]["kind"] = "game"
    cardd = Service(shell.work / f"{name}.sock", [[(0, snapshot()), ({"on": "empty", "after": 0.5}, snapshot(arrived))]])
    launchd = Service(shell.work / f"{name}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]])
    steps = ([{"wait": 1500, "key": "left"}, {"wait": 60, "key": "left"}] + keys("a")
             + [{"wait": 300, "probe": "empty"}, {"wait": 2200, "probe": "arrived"}])
    try:
        output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(out)},
                           socket_path=cardd.path, launcher=launchd.path, timeout=60, watch=probed(cardd))
    finally:
        cardd.close()
        launchd.close()
    probes = {p["label"]: p for p in lines(output, "PROBE")}
    before = probes.get("empty", {}).get("games", {})
    after = probes.get("arrived", {}).get("games", {})
    checks.expect(name, "every moment the card service waited for came", not cardd.errors, cardd.errors[:3])
    checks.expect(name, "no game before the card is put in", before.get("titles") == [], before.get("titles"))
    checks.expect(name, "the card that arrives is listed with its cover drawn on its tile",
                  after.get("titles") == ["Test"] and [c["drawn"] for c in after.get("covers", [])] == [True],
                  (after.get("titles"), after.get("covers")))

    # Turning off: the screen goes dark while the console is asked to go
    # down, and comes back with the reason when it cannot (here nothing
    # can turn this machine off). No sound device is open here, so the
    # wait for the sound to play out is not exercised.
    name = "stage-power"
    steps = ([{"wait": 1500, "key": "right"}] + keys("right", "a") + [{"wait": 400, "probe": "asked"}]
             + keys("a") + [{"wait": 2500, "probe": "after"}])
    probes, _, output = run(name, 1920, 1080, steps)
    asked, after = probes.get("asked", {}), probes.get("after", {})
    checks.expect(name, "Power off asks first; refused, the screen is back and says so",
                  (asked.get("dialog") or {}).get("title") == "Turn the console off?" and asked.get("dark") is False
                  and (after.get("dialog") or {}).get("title") == "The console could not turn off"
                  and after.get("dark") is False, (asked.get("dialog"), after.get("dialog"), after.get("dark")))

    # Restarting: beside Power off, and its question starts on Cancel, so
    # that a press too many restarts nothing. A stand-in for sudo records
    # what is asked of the system, and refuses it.
    name = "stage-restart"
    fake = shell.work / name / "bin"
    fake.mkdir(parents=True, exist_ok=True)
    asked_of = fake / "asked"
    asked_of.unlink(missing_ok=True)
    (fake / "sudo").write_text(f"#!/bin/sh\necho \"$*\" >> {asked_of}\necho refused\nexit 1\n")
    (fake / "sudo").chmod(0o755)
    steps = ([{"wait": 1500, "key": "right"}] + keys("right", "right", "a") + [{"wait": 400, "probe": "asked"}]
             + keys("a") + [{"wait": 400, "probe": "cancelled"}] + keys("a", "left", "a") + [{"wait": 2500, "probe": "after"}])
    probes, _, output = run(name, 1920, 1080, steps, env={"PATH": f"{fake}:{os.environ['PATH']}"})
    asked, cancelled, after = (probes.get(k, {}) for k in ("asked", "cancelled", "after"))
    requests = [line for line in (asked_of.read_text().splitlines() if asked_of.exists() else []) if "mun-power" in line]
    checks.expect(name, "Restart asks first, with Cancel chosen: A there leaves the console as it was",
                  (asked.get("dialog") or {}).get("title") == "Restart the console?"
                  and (asked.get("dialog") or {}).get("actions") == ["Restart", "Cancel"]
                  and (asked.get("dialog") or {}).get("selected") == 1
                  and cancelled.get("dialog", "") is None and cancelled.get("dark") is False,
                  (asked.get("dialog"), cancelled.get("dialog")))
    checks.expect(name, "chosen, the system is asked once, to start again; refused, the screen is back and says so",
                  requests == ["-n /usr/local/libexec/mun-power reboot"]
                  and (after.get("dialog") or {}).get("title") == "The console could not restart" and after.get("dark") is False,
                  (requests, after.get("dialog"), after.get("dark")))

    # A game's world. A on a cover enters it; Play starts the game; B goes
    # back to the same cover, the game given back to the library. Here a
    # game with no identity of its own: the stage shows its cover.
    held = {"slot": "c1", "insertion": insertion(901), "device": "loop0", "serial": "NPT-lib-north", "state": "reading",
            "active": True, "info": None, "error": None, "shape": None, "edition": "", "trust": "",
            "library": {"key": "console/northline.mun", "location": "console", "saves": "console"}}
    opened = dict(held, state="valid", edition="ed-northline", trust="official",
                  info={"id": "studio.north", "title": "Northline", "version": "1.0.0", "kind": "game",
                        "entry": "content/north", "root": "content", "runnable": True})
    library = {"locations": ["console", "c1", "usb1"], "packages": packages_list}

    def world_run(name, steps, first=None, launcher=None, answer=None, settings="", late=0, then=(), env=None,
                  shelves=None):
        # What the card service tells during the scene (`then`) follows the
        # scene's own probes, as {"on": LABEL}: the scene waits between its
        # steps, so on a loaded machine it runs behind a clock of its own.
        cardd = Service(shell.work / f"{name}.sock",
                        [[(0, dict(snapshot(*([first] if first else [])), library=shelves or library))] + list(then)])

        def reply(service, message):
            kind = message.get("type")
            if answer and answer(service, cardd, message):
                return
            if kind == "select":
                # The game asked for, by its key: a stand-in that opened one
                # game whatever was asked would hide a wrong choice.
                chosen = dict(held["library"], key=message.get("key"))
                service.push({"type": "selected", "ok": True, "slot": "c1", "serial": held["serial"]})
                cardd.push({"type": "card", "card": dict(held, library=chosen)})
                time.sleep(0.3)
                cardd.push({"type": "card", "card": dict(opened, library=chosen)})
            elif kind == "release" and message.get("serial") == held["serial"]:
                cardd.push({"type": "removed", "slot": "c1", "insertion": held["insertion"], "device": "loop0",
                            "serial": held["serial"]})
                service.push({"type": "released", "ok": True, "slot": "c1", "serial": held["serial"]})
        launchd = Service(shell.work / f"{name}-launch.sock", [[(late, launcher or {"type": "snapshot", "state": "idle"})]], reply)
        grabs_at = shell.work / name / "grabs"
        grabs_at.mkdir(parents=True, exist_ok=True)
        try:
            output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(grabs_at)},
                               socket_path=cardd.path, launcher=launchd.path, timeout=90, settings=settings, env=env,
                               watch=probed(cardd) if then else None)
        finally:
            cardd.close()
            launchd.close()
        if then:
            checks.expect(name, "every moment the card service waited for came", not cardd.errors, cardd.errors[:3])
        return {p["label"]: p for p in lines(output, "PROBE")}, launchd.received, output

    name = "stage-world"
    to_grid = [{"wait": 1500, "key": "left"}, {"wait": 60, "key": "left"}] + keys("a")
    probes, received, output = world_run(name, to_grid + keys("right", "a") + [{"wait": 1500, "probe": "world"}, {"wait": 50, "grab": "world"}]
                                         + keys("a") + [{"wait": 500, "probe": "played"}])
    ok = len(probes) == 2
    checks.expect(name, "the stage answers every step into a game's world", ok, output[-900:])
    if ok:
        at = probes["world"]
        checks.expect(name, "A on a cover enters the game's world: its title, Play, its cover, and no grid",
                      at["world"]["open"] and at["world"]["title"] == "Northline" and at["world"]["actions"] == ["Play"]
                      and at["world"]["cover"] and not at["world"]["drawn"] and at["games"]["covers"] == []
                      and at["destination"] == "games" and at["zone"] == "content" and at["header"] == ""
                      and not any(m.get("type") == "launch" for m in received[:received.index(next(
                          m for m in received if m.get("type") == "launch"))]), at["world"])
        launches = [m for m in received if m.get("type") == "launch"]
        checks.expect(name, "Play starts that game, once",
                      len(launches) == 1 and launches[0].get("serial") == held["serial"] and "entry" not in launches[0]
                      and len([m for m in received if m.get("type") == "select"]) == 1, received)
        checks.expect(name, "a game without a world is laid out as Home lays one out: its title and row beside its "
                      "cover, under the stage's bar and with its hints; the dashboard's arc waits outside",
                      at["world"]["plain"] and not at["world"]["row"]
                      and sorted(at["world"]["dashboard"]) == ["stageBar", "stageHints"], at["world"])

    # The game's own row (docs/game-cards.md, The game's menu): Play, the
    # options its card declares in their order, Eject safely only for a
    # medium in the reader (this game is the library's). Right moves along
    # the row; A on an option starts the game with its id.
    name = "stage-world-menu"
    menu = [{"id": "achievements", "label": "Achievements", "icon": "achievements"},
            {"id": "gallery", "label": "Gallery", "icon": None}]

    def with_menu(service, cardd, message):
        if message.get("type") != "select":
            return False
        chosen = dict(held["library"], key=message.get("key"))
        service.push({"type": "selected", "ok": True, "slot": "c1", "serial": held["serial"]})
        cardd.push({"type": "card", "card": dict(opened, library=chosen, info=dict(opened["info"], menu=menu))})
        return True
    probes, received, output = world_run(name, to_grid + keys("right", "a") + [{"wait": 1500, "probe": "world"}]
                                         + keys("right") + [{"wait": 200, "probe": "option"}] + keys("a")
                                         + [{"wait": 500, "probe": "chosen"}], answer=with_menu)
    ok = len(probes) == 3
    checks.expect(name, "the stage answers every step along a game's own row", ok, output[-900:])
    if ok:
        checks.expect(name, "the row is Play, then the options the card declares, in their order",
                      probes["world"]["world"]["actions"] == ["Play", "Achievements", "Gallery"]
                      and probes["option"]["world"]["index"] == 1, (probes["world"]["world"], probes["option"]["world"]))
        launches = [m for m in received if m.get("type") == "launch"]
        checks.expect(name, "A on an option starts the game once, with that option's id",
                      len(launches) == 1 and launches[0].get("entry") == "achievements"
                      and launches[0].get("serial") == held["serial"], received)

    # A game whose package is on a medium in the reader: Eject safely is on
    # its row too, and asks for the medium, not for the game. The card service
    # gives the game back first, so its page goes, and the player is told.
    name = "stage-world-eject-carried"
    medium = {"slot": "c9", "insertion": insertion(905), "device": "vdb", "serial": "NPT-sd", "state": "library",
              "active": False, "info": None, "error": None, "shape": None, "edition": "", "trust": "", "library": None}

    def carried(service, cardd, message):
        chosen = dict(held["library"], location="c1", medium="NPT-sd")
        if message.get("type") == "select":
            chosen["key"] = message.get("key")
            service.push({"type": "selected", "ok": True, "slot": "c1", "serial": held["serial"]})
            cardd.push({"type": "card", "card": dict(opened, library=chosen)})
            return True
        if message.get("type") == "release" and message.get("serial") == "NPT-sd":
            cardd.push({"type": "removed", "slot": "c1", "insertion": held["insertion"], "device": "loop0",
                        "serial": held["serial"]})
            cardd.push({"type": "library", "library": {"locations": ["console"], "packages": []}})
            cardd.push({"type": "card", "card": dict(medium, state="released")})
            service.push({"type": "released", "ok": True, "slot": "c9", "serial": "NPT-sd",
                          "insertion": medium["insertion"]})
            return True
        return False
    probes, received, output = world_run(name, to_grid + keys("right", "a") + [{"wait": 1500, "probe": "world"}]
                                         + keys("right", "a") + [{"wait": 900, "probe": "gone"}], first=medium, answer=carried)
    ok = len(probes) == 2
    checks.expect(name, "the stage answers every step out of a game on a medium", ok, output[-900:])
    if ok:
        releases = [m for m in received if m.get("type") == "release"]
        checks.expect(name, "Eject safely is on its row, and asks once for the medium's own insertion",
                      probes["world"]["world"]["actions"] == ["Play", "Eject safely"]
                      and [(m.get("serial"), m.get("insertion")) for m in releases] == [("NPT-sd", medium["insertion"])],
                      (probes["world"]["world"]["actions"], releases))
        at = probes["gone"]
        checks.expect(name, "ejected: its page is gone and the player is told it can be taken out",
                      not at["world"]["open"] and (at["dialog"] or {}).get("title") == "You can remove the card",
                      (at["world"]["open"], at["dialog"]))

    name = "stage-world-back"
    probes, received, output = world_run(name, to_grid + keys("right", "a") + [{"wait": 1500, "probe": "world"}]
                                         + keys("b") + [{"wait": 900, "probe": "back"}])
    ok = len(probes) == 2
    checks.expect(name, "the stage answers every step out of a game's world", ok, output[-900:])
    if ok:
        at = probes["back"]
        checks.expect(name, "B gives the game back and returns to the same cover",
                      probes["world"]["world"]["open"] and not at["world"]["open"] and at["games"]["focus"] == "Northline"
                      and at["games"]["area"] == "grid" and at["zone"] == "content" and len(at["games"]["covers"]) == 6
                      and [m.get("type") for m in received].count("release") == 1
                      and not any(m.get("type") == "launch" for m in received), (at["world"], at["games"]["focus"], received))
        checks.expect(name, "and out of the game's pre-screen the dashboard is there again: its arc, bar and hints",
                      sorted(at["world"]["dashboard"]) == ["stageArc", "stageBar", "stageHints"], at["world"])

    # Back from a session: the game is still held, and the stage starts in
    # its world, a notice saying it was saved and how long it was played,
    # with nothing to answer; B then returns to its cover. The launcher is
    # told that it was seen once the notice has gone.
    name = "stage-world-return"
    probes, received, output = world_run(
        name, [{"wait": 1800, "probe": "start"}, {"wait": 5200, "probe": "seen"}] + keys("b") + [{"wait": 900, "probe": "back"}],
        first=opened, launcher={"type": "snapshot", "state": "idle",
                                "last_result": {"session": "s1", "reason": "exited", "title": "Northline", "version": "1.0.0",
                                                "card_id": "studio.north", "where": "console", "storage": "console",
                                                "edition": "ed-northline", "played": 2539.6,
                                                "saves": {"ok": True, "where": "console", "synced_at": 1796598457.6,
                                                          "notes": [{"code": "saved", "saved_at": 1796598457.6}]}}})
    ok = len(probes) == 3
    checks.expect(name, "the stage answers every step after a session", ok, output[-900:])
    if ok:
        at = probes["start"]
        checks.expect(name, "after a session the stage is in the game's world, saying how the session ended",
                      at["world"]["open"] and at["world"]["title"] == "Northline" and at["destination"] == "games"
                      and at["zone"] == "content" and at["dialog"] is None
                      and at["notice"] == {"icon": "row-play", "text": "Northline · Game saved", "detail": "42 min played"}
                      and probes["seen"]["notice"] is None and probes["seen"]["world"]["open"]
                      and not any(m.get("type") == "release" for m in received[:1]), (at["world"], at["dialog"], at["notice"]))
        checks.expect(name, "the launcher is told once that it was seen",
                      [m.get("type") for m in received].count("ack") == 1, received)
        kept = (shell.work / name / "state" / "settings.ini").read_text(encoding="utf-8")
        checks.expect(name, "the game that ran is kept as the last one, with where it saves and what held it, in the player's file",
                      probes["seen"]["home"]["last"] == {"title": "Northline", "version": "1.0.0", "edition": "ed-northline",
                                                         "where": "console", "serial": "", "storage": "console"}
                      and "last-title=Northline" in kept and "last-edition=ed-northline" in kept
                      and "last-where=console" in kept and "last-storage=console" in kept and "last-key" not in kept
                      and "last-session=s1" in kept, (probes["seen"]["home"]["last"], kept))
        at = probes["back"]
        checks.expect(name, "B from there returns to that game's cover",
                      not at["world"]["open"] and at["games"]["focus"] == "Northline" and at["games"]["area"] == "grid"
                      and [m.get("type") for m in received].count("release") == 1, (at["world"], at["games"]["focus"], received))

    # A title longer than the room beside the cover is told whole, in two lines.
    name = "stage-world-title-long"
    probes, received, output = world_run(
        name, [{"wait": 1800, "probe": "start"}],
        first=dict(opened, info=dict(opened["info"], title="Northline: the last winter")),
        launcher={"type": "snapshot", "state": "idle",
                  "last_result": {"session": "s1", "reason": "exited", "title": "Northline: the last winter", "version": "1.0.0",
                                  "played": 40, "saves": {"ok": True, "notes": []}}})
    at = (probes.get("start") or {}).get("world") or {}
    checks.expect(name, "a game's page tells a long title whole",
                  at.get("open") and at["title"] == "Northline: the last winter" and at["titleCut"] is False, (at, output[-600:]))

    # With a world of its own the game's time is in the middle of the top,
    # where a notice comes down.
    name = "stage-world-return-reef"
    drawn = record(insertion(907), export(exports, insertion(907), SAMPLES / "reef"))
    probes, received, output = world_run(
        name, [{"wait": 3200, "probe": "start"}], first=dict(opened, insertion=drawn["insertion"], shape=drawn["shape"]),
        launcher={"type": "snapshot", "state": "idle",
                  "last_result": {"session": "s1", "reason": "exited", "title": "Northline", "version": "1.0.0", "played": 600,
                                  "saves": {"ok": True, "notes": []}}})
    at = probes.get("start") or {}
    (notice, _), (_, clock) = at.get("tops") or ((0, 0), (0, 0))
    checks.expect(name, "a notice stands under the time of the game's world, and covers none of it",
                  at.get("notice") and at["world"]["open"] and notice > clock > 0, (at.get("tops"), at.get("notice"), output[-600:]))

    # A session that ended well and of which there is nothing to say but the
    # game's name: nothing is shown, and it is not left waiting to be seen.
    name = "stage-result-nothing"
    probes, received, output = world_run(name, [{"wait": 1800, "probe": "start"}], first=opened,
                                         launcher={"type": "snapshot", "state": "idle",
                                                   "last_result": {"session": "s1", "reason": "closed_by_player", "title": "Northline",
                                                                   "version": "1.0.0", "played": 40, "saves": {"ok": True, "notes": []}}})
    at = probes.get("start") or {}
    checks.expect(name, "a session with nothing to tell shows nothing, and the launcher is told so",
                  at.get("dialog", 0) is None and at.get("notice", 0) is None
                  and [m.get("type") for m in received].count("ack") == 1, (at, received, output[-300:]))

    # What the result says of the saves and of a failure, on the shell's
    # executable: the launcher's notes worded with their time, the place
    # they name, and nothing of the launcher's own sentences or detail.
    words, saved_at = "Frase del lanzador que no debe verse", 1796598457.6
    clock_time = time.strftime("%H:%M", time.localtime(saved_at))
    ended = {"session": "s1", "title": "Northline", "version": "1.0.0", "card_id": "studio.north", "message": words}
    for name, result, text, facts in (
            ("stage-result-lost",
             dict(ended, reason="card_removed", detail="detalle del lanzador",
                  saves={"ok": False, "where": "card", "message": words,
                         "notes": [{"code": "restored_previous"}, {"code": "lost_after", "held_at": saved_at}]}),
             "Northline · The card left the slot during the session.",
             ["The save was recovered from its previous copy.\n"
              f"Progress after {clock_time} was not saved on the card."]),
            ("stage-result-unknown",
             dict(ended, reason="a_reason_of_tomorrow", detail="detalle del lanzador",
                  saves={"ok": False, "message": words, "notes": [{"code": "a_note_of_tomorrow"}]},
                  platform={"ok": False, "code": "timeout", "message": words}),
             "Northline · The session ended.",
             ["The latest progress may not have been saved.", "The console did not close the session normally."])):
        probes, _, output = world_run(name, [{"wait": 1800, "probe": "start"}], first=opened,
                                      launcher={"type": "snapshot", "state": "idle", "last_result": result})
        dialog = (probes.get("start") or {}).get("dialog") or {}
        checks.expect(name, "the result is worded from its reason and its notes, with nothing of the launcher's sentences",
                      dialog.get("text") == text and dialog.get("facts") == facts, (dialog, output[-300:]))

    # Home: the last game that got to start. At hand, its first action
    # starts it again (its world entered on the way): Continue when the
    # launcher knows a save of it, Play when not. Not at hand, Home says so
    # at its foot and stands on another: the one played last among those
    # here, or one not played yet; with none, Universe. A game that did not
    # get to start is not kept.
    last = "[home]\nlast-title=Northline\nlast-version=1.0.0\nlast-edition={}\nlast-where=console\n"

    def said_of(at, *names):
        return {key: at.get(key) for key in names or ("mode", "title", "place", "note", "actions")}
    name = "stage-home-play"
    probes, received, output = world_run(name, [{"wait": 1500, "probe": "home"}, {"wait": 50, "grab": "home"}] + keys("a")
                                         + [{"wait": 1800, "probe": "played"}], settings=last.format("ed-northline"))
    ok = len(probes) == 2
    checks.expect(name, "Home comes up with the last game", ok, output[-900:])
    if ok:
        at = probes["home"]["home"]
        checks.expect(name, "the last game is at hand: its title, where it is, its cover and Play",
                      at["shown"] and at["chosen"] and at["cover"] and at["room"] and at["when"] == ""
                      and said_of(at) == {"mode": "resume", "title": "Northline", "place": "Console", "note": "", "actions": ["Play"]}
                      and at["action"] == "Play" and probes["home"]["zone"] == "arc", at)
        kinds = [m.get("type") for m in received]
        checks.expect(name, "A plays it: chosen, its world entered, launched once",
                      "world" not in kinds and kinds.count("select") == 1 and kinds.count("launch") == 1 and kinds.index("select") < kinds.index("launch")
                      and next(m for m in received if m.get("type") == "select").get("key") == "console/northline.mun"
                      and probes["played"]["world"]["open"] and probes["played"]["destination"] == "games", received)

    # What the launcher counts of each game (services/mun-launchd/play_time.py).
    # Yesterday at noon, and a game with a save: in both languages.
    noon = time.mktime(time.localtime()[:3] + (12, 0, 0, 0, 0, -1)) - 24 * 3600

    def with_ids(rows):
        return [dict(row, id="studio." + row["edition"][3:]) for row in rows]
    counted = {"locations": ["console", "c1", "usb1"], "packages": with_ids(packages_list)}
    count = {"id": "studio.northline", "title": "Northline", "seconds": 12300.4, "last": noon,
             "saves": [{"edition": "ed-northline", "where": "console"}]}
    for language, when, action in (("en", " · Last played yesterday · 3 h 25 min in all", "Continue"),
                                   ("es", " · Última vez, ayer · 3 h 25 min en total", "Continuar")):
        name = f"stage-home-continue-{language}"
        probes, _, output = world_run(name, [{"wait": 1500, "probe": "home"}], shelves=counted,
                                      settings=last.format("ed-northline") + f"[interface]\nlanguage={language}\n",
                                      launcher={"type": "snapshot", "state": "idle", "played": [count]})
        at = (probes.get("home") or {}).get("home") or {}
        checks.expect(name, "a game with a save: when it was played last, for how long in all, and Continue",
                      at.get("when") == when and at.get("actions") == [action], (at, output[-600:]))

    name = "stage-home-insert"
    probes, received, output = world_run(name, [{"wait": 1500, "probe": "home"}] + keys("up", "right") + [{"wait": 200, "probe": "second"}]
                                         + keys("a") + [{"wait": 500, "probe": "games"}],
                                         settings=last.format("ed-not-here"))
    ok = len(probes) == 3
    checks.expect(name, "Home comes up with a last game that is not at hand", ok, output[-900:])
    if ok:
        at = probes["home"]["home"]
        checks.expect(name, "the last game not at hand and no other played: a new one, and what became of the last",
                      said_of(at, "mode", "eyebrow", "title", "place", "when", "note", "actions")
                      == {"mode": "new", "eyebrow": "New on your MUN", "title": "Ember Vale", "place": "microSD",
                          "when": " · Not played yet", "note": "Northline, your last game, is not available.",
                          "actions": ["Play", "See your 7 games"]}, at)
        at = probes["second"]
        checks.expect(name, "up goes to its actions and right to the second, offered as A",
                      at["zone"] == "content" and at["home"]["active"] and at["home"]["focused"] == 1
                      and at["home"]["action"] == "See your 7 games" and at["hints"] == ["A", "B"], (at["zone"], at["home"]))
        checks.expect(name, "A on it goes to Games, in its grid, and asks the launcher for nothing",
                      probes["games"]["destination"] == "games" and probes["games"]["zone"] == "content"
                      and probes["games"]["games"]["area"] == "grid" and not probes["games"]["world"]["open"]
                      and not any(m.get("type") in ("select", "launch") for m in received), received)

    # The last game away and another played before it here: that one, though
    # there are new ones. One here twice is two saves, and is not chosen.
    name = "stage-home-recent"
    before = time.localtime(noon - 60 * 24 * 3600)
    day = time.strftime("%B ", before) + str(before.tm_mday) + ("" if before.tm_year == time.localtime().tm_year else f", {before.tm_year}")
    counts = [dict(count, id=f"studio.{slug}", title=title, last=noon - 60 * 24 * 3600,
                   saves=[{"edition": f"ed-{slug}", "where": "console"}] if saved else [])
              for slug, title, saved in (("away", "Away", True), ("zenith", "Zenith", True), ("salt-circuit", "Salt Circuit", False))]
    probes, _, output = world_run(name, [{"wait": 1500, "probe": "home"}], settings=last.format("ed-not-here"),
                                  shelves=dict(counted, packages=with_ids(packages_list) + [
                                      dict(with_ids(packages_list)[6], key="c1/zenith-2.mun", edition="ed-zenith-2", location="c1")]),
                                  launcher={"type": "snapshot", "state": "idle", "played": counts})
    at = (probes.get("home") or {}).get("home") or {}
    checks.expect(name, "the one played last among those here, with Play when it has no save",
                  at.get("when") == f" · Last played {day} · 3 h 25 min in all"
                  and said_of(at) == {"mode": "resume", "title": "Salt Circuit", "place": "microSD",
                                  "note": "Northline, your last game, is not available.", "actions": ["Play"]}, (at, output[-600:]))

    # Played from a microSD: it is said to be on one while the reader holds
    # none; with one in, it may be that one, the game no longer on it, and
    # that is not said. Opened from the console, or by a console that did
    # not keep what held it: the same.
    removable = last.format("ed-not-here") + "last-storage=removable\n"
    alone = {"locations": ["console"], "packages": []}
    away, gone_from = ("Northline, your last game, is on a microSD that is not inserted.",
                       "Northline, your last game, is not available.")
    for name, settings, shelf, note in (
            ("stage-home-storage-out", removable, alone, away),
            ("stage-home-storage-in", removable, dict(alone, locations=["console", "c1"]), gone_from),
            ("stage-home-console-gone", removable.replace("removable", "console"), alone, gone_from),
            ("stage-home-storage-unknown", last.format("ed-not-here"), alone, gone_from)):
        probes, received, output = world_run(name, [{"wait": 1500, "probe": "home"}], settings=settings, shelves=shelf)
        at = (probes.get("home") or {}).get("home") or {}
        checks.expect(name, "Home says the last game is on a microSD only when it is certain that it is out",
                      said_of(at, "mode", "note", "actions") == {"mode": "empty", "note": note, "actions": ["Enter Universe"]},
                      (at, output[-600:]))

    # Played from a whole card that is not in the reader.
    name = "stage-home-card-out"
    probes, received, output = world_run(name, [{"wait": 1500, "probe": "home"}],
                                         settings=last.format("ed-not-here").replace("last-where=console", "last-where=card"))
    at = (probes.get("home") or {}).get("home") or {}
    checks.expect(name, "a whole card not in the reader: Home says where its game is and stands on another",
                  at.get("mode") == "new" and at.get("note") == away, (at, output[-600:]))

    # That card put in while Home is shown: the card service says it is valid
    # first and its edition later, in a message of its own ({"type":
    # "edition"}, services/mun-cardd/README.md). Home then has it at hand. An
    # edition told for another insertion of the slot is not this card's.
    name = "stage-home-card-in"
    card_in = dict(opened, serial="NPT-north", library=None, edition="", trust="")
    told = {"type": "edition", "slot": card_in["slot"], "insertion": card_in["insertion"],
            "edition": "ed-on-card", "trust": "local"}
    probes, received, output = world_run(
        name, [{"wait": 1500, "probe": "out"}, {"wait": 2000, "probe": "other"}, {"wait": 2000, "probe": "in"}] + keys("a")
        + [{"wait": 1500, "probe": "played"}],
        settings=last.format("ed-on-card").replace("last-where=console", "last-where=card\nlast-serial=NPT-north"),
        then=[({"on": "out", "after": 0.5}, {"type": "card", "card": card_in}),
              ({"wait": 0.2}, dict(told, insertion=insertion(902))), ({"on": "other", "after": 0.5}, told)])
    ok = len(probes) == 4
    checks.expect(name, "the stage answers every step as a card comes in", ok, output[-900:])
    if ok:
        checks.expect(name, "Home says that its game is away until its card is in, and takes it for the last one once its own edition is told",
                      probes["out"]["home"]["note"] == away
                      and said_of(probes["other"]["home"], "mode", "title", "note") == {"mode": "new", "title": "Northline", "note": ""},
                      (probes["out"]["home"], probes["other"]["home"]))
        at = probes["in"]["home"]
        checks.expect(name, "with its edition told, Home has the game at hand: where it is, and Play",
                      said_of(at) == {"mode": "resume", "title": "Northline", "place": "microSD", "note": "", "actions": ["Play"]}, at)
        checks.expect(name, "A plays it from the card, once",
                      [m.get("serial") for m in received if m.get("type") == "launch"] == ["NPT-north"]
                      and not any(m.get("type") == "select" for m in received), received)

    name = "stage-home-new"
    library = {"locations": ["console"], "packages": []}
    probes, received, output = world_run(
        # The first A closes what the session came to; the second is Home's.
        name, [{"wait": 1500, "probe": "home"}] + keys("a", "a") + [{"wait": 500, "probe": "games"}],
        launcher={"type": "snapshot", "state": "idle",
                  "last_result": {"session": "s2", "reason": "start_failed", "title": "Northline", "version": "1.0.0"}})
    ok = len(probes) == 2
    checks.expect(name, "Home comes up on a console with no game", ok, output[-900:])
    if ok:
        at = probes["home"]["home"]
        checks.expect(name, "no game played and none here: ready to play, Universe's covers and the way into it",
                      said_of(at) == {"mode": "empty", "title": "Your MUN is ready to play", "place": "", "note": "",
                                      "actions": ["Enter Universe"]}
                      and at["fan"] and not at["room"] and not at["cover"], at)
        checks.expect(name, "a game that did not start is not kept, and A enters Universe",
                      probes["games"]["home"]["last"] == {} and probes["games"]["destination"] == "universe"
                      and probes["games"]["zone"] == "content", (probes["games"]["home"], probes["games"]["destination"]))

    # Until the packages of a medium have been read, or the services have
    # answered, Home says nothing of what there is.
    name = "stage-home-wait"
    reading = {"locations": ["console", "c1"], "packages": [dict(packages_list[1], state="reading")]}
    probes, received, output = world_run(name, [{"wait": 1500, "probe": "home"}, {"wait": 2000, "probe": "read"}], shelves=reading,
                                         then=[({"on": "home", "after": 0.5},
                                                {"type": "library", "library": dict(reading, packages=[packages_list[1]])})])
    ok = len(probes) == 2
    checks.expect(name, "Home comes up while a medium is read", ok, output[-900:])
    if ok:
        at = probes["home"]["home"]
        checks.expect(name, "nothing is said until the packages have been read, and then of the game they bring",
                      said_of(at) == {"mode": "wait", "title": "", "place": "", "note": "", "actions": []} and not at["fan"]
                      and said_of(probes["read"]["home"], "mode", "title", "actions")
                      == {"mode": "new", "title": "Stillwater", "actions": ["Play"]}, (at, probes["read"]["home"]))

    # A game with a world of its own: it is behind Home, in the cover's
    # place, and asked for by the game's key without the game being chosen
    # (docs/library.md, "The game shown"). The paper sample is a light world,
    # so what stands on it is measured.
    name = "stage-home-world"
    worldly = dict(with_ids(packages_list)[0], shape={"state": "available"})
    shelf = {"locations": ["console"], "packages": [worldly, packages_list[4]]}

    def showing(service, cardd, message):
        if message.get("type") != "world":
            return False
        for shape_record, pause in (({"state": "preparing"}, 0.2), (export(exports, insertion(905), SAMPLES / "paper"), 0)):
            cardd.push({"type": "library", "library": dict(shelf, packages=[dict(worldly, shape=shape_record), packages_list[4]])})
            time.sleep(pause)
        return True
    probes, received, output = world_run(
        name, [{"wait": 4500, "probe": "home"}, {"wait": 50, "grab": "home"}] + keys("right", "a") + [{"wait": 1500, "probe": "away"}]
        + keys("b", "left", "a") + [{"wait": 2500, "probe": "back"}],
        settings=last.format("ed-northline"), shelves=shelf, answer=showing,
        launcher={"type": "snapshot", "state": "idle", "played": [count]})
    ok = len(probes) == 3
    checks.expect(name, "the stage answers every step with a game's world behind Home", ok, output[-900:])
    if ok:
        at, world = probes["home"]["home"], probes["home"]["world"]
        checks.expect(name, "the last game's own world is behind Home, on the stage's ground, in place of its cover",
                      at["behind"] == 1 and at["ground"] and not at["cover"] and not at["room"] and at["title"] == "Northline"
                      and world["drawn"] and world["phase"] == "present" and world["source"] == "shape" and not world["open"], (at, world))
        checks.expect(name, "the menus keep MUN's sounds: the game's are for its world entered", not world["sounds"], world)
        checks.expect(name, "asked for once, by its key, and the game is neither chosen nor played",
                      [m for m in received if m.get("type") in ("world", "select", "launch")] == [{"type": "world", "key": worldly["key"]}],
                      received)
        checks.expect(name, "it leaves with Home, and is there again with it",
                      probes["away"]["destination"] == "settings" and probes["away"]["home"]["behind"] == 0 and not probes["away"]["world"]["drawn"]
                      and probes["back"]["home"]["behind"] == 1, (probes["away"]["world"], probes["back"]["home"]))
        # The ivory of the words (Tokens.ivory) against the lightest of what
        # is around them: above and below each, clear of the letters.
        image = read_ppm(shell.work / name / "grabs" / "home.ppm")
        ivory = luminance(bytes.fromhex("F3EBDD"))
        for what, box in (("the bar's time and network", (1500, 52, 1880, 58)), ("the title", (168, 322, 500, 326)),
                          ("where it is and when", (168, 482, 700, 488))):
            lightest = max(map(luminance, pixels(image, box)))
            checks.expect(name, f"{what} read at 4.5:1 over a light world", ratio(ivory, lightest) >= 4.5, ratio(ivory, lightest))

    # A world that does not come, though the row says there is one, leaves
    # the cover its place back; and none is asked for when the player keeps
    # to colours.
    name = "stage-home-world-late"
    probes, received, output = world_run(name, [{"wait": 1500, "probe": "home"}, {"wait": 3500, "probe": "late"}],
                                         settings=last.format("ed-northline"), shelves=shelf)
    at = {label: p["home"] for label, p in probes.items()}
    checks.expect(name, "the cover comes back when the world does not come in a while",
                  len(at) == 2 and not at["home"]["cover"] and at["home"]["room"] and at["late"]["cover"] and at["late"]["behind"] == 0
                  and [m.get("type") for m in received].count("world") == 1, (at, received, output[-600:]))
    name = "stage-home-world-colours"
    probes, received, output = world_run(name, [{"wait": 1500, "probe": "home"}], shelves=shelf, answer=showing,
                                         settings=last.format("ed-northline") + "[shape]\nmode=colours\n")
    at = (probes.get("home") or {}).get("home") or {}
    checks.expect(name, "with colours alone Home keeps the cover and asks for no world",
                  at.get("cover") and at.get("behind") == 0 and not any(m.get("type") == "world" for m in received),
                  (at, received, output[-600:]))

    # A medium that is itself a game has its world from its own record.
    name = "stage-home-world-medium"
    reef = record(insertion(906), export(exports, insertion(906), SAMPLES / "reef"))
    reef = dict(reef, info=dict(reef["info"], title="Reef", kind="game", entry="content/reef", root="content", runnable=True))
    probes, received, output = world_run(name, [{"wait": 4500, "probe": "home"}], first=reef,
                                         shelves={"locations": ["console"], "packages": []})
    at = (probes.get("home") or {}).get("home") or {}
    checks.expect(name, "a game in the reader not played yet is offered over its own world, asked of nobody",
                  at.get("mode") == "new" and at.get("title") == "Reef" and at.get("behind") == 1 and not at.get("cover")
                  and not any(m.get("type") == "world" for m in received), (at, received, output[-600:]))

    # With no controller left, the notice that asks for one comes over what the
    # player left: the world stops where it is, its last picture on screen,
    # and nothing more is drawn; it goes on from there once a controller is
    # back. The hold lasts 4.1 s at least, 82 of the scene's steps (20 a
    # second): a scene that had counted them would jump by as many.
    name = "stage-home-world-held"
    away, back = {"known": True, "pads": 0, "keyboards": 0}, {"known": True, "pads": 1, "keyboards": 0}
    probes, received, output = world_run(
        name, [{"wait": 300, "controllers": back}, {"wait": 4200, "probe": "first"}, {"wait": 700, "probe": "moving"},
               {"wait": 50, "controllers": away}, {"wait": 2500, "probe": "held"}, {"wait": 1600, "probe": "still"},
               {"wait": 50, "controllers": back}, {"wait": 900, "probe": "back"}],
        first=reef, shelves={"locations": ["console"], "packages": []})
    ok = len(probes) == 5
    checks.expect(name, "Home answers every step as the controller goes and comes back", ok, output[-900:])
    if ok:
        first, moving, paused, still, after = (probes[k]["home"]["motion"] for k in ("first", "moving", "held", "still", "back"))
        checks.expect(name, "with a controller the world moves", moving["running"] and moving["ticks"] > first["ticks"]
                      and moving["steps"] > first["steps"], (first, moving))
        checks.expect(name, "without one, under the notice, it is still there and stays as it is",
                      probes["held"]["pairing"]["plate"] is not None and probes["held"]["home"]["behind"] == 1
                      and not paused["running"] and paused["things"] > 0 and still == paused, (probes["held"]["pairing"], paused, still))
        checks.expect(name, "and the console draws nothing more (unless the minute changed)",
                      probes["still"]["frames"] == probes["held"]["frames"] or probes["still"]["clock"] != probes["held"]["clock"],
                      (probes["held"]["frames"], probes["still"]["frames"]))
        checks.expect(name, "with one again it goes on from where it was",
                      probes["back"]["pairing"]["plate"] is None and after["running"] and 0 < after["steps"] - paused["steps"] < 82
                      and probes["back"]["world"]["events"] == probes["held"]["world"]["events"], (paused, after))
    name = "stage-home-world-held-start"
    probes, received, output = world_run(name, [{"wait": 50, "controllers": away}, {"wait": 5200, "probe": "home"}],
                                         first=reef, shelves={"locations": ["console"], "packages": []})
    at = probes.get("home") or {}
    checks.expect(name, "started without a controller, the world comes in whole all the same, and holds under the notice",
                  bool(at) and at["pairing"]["plate"] is not None and at["home"]["behind"] == 1 and at["home"]["motion"]["ticks"] > 0
                  and not at["home"]["motion"]["running"], (at.get("pairing"), at.get("home"), output[-600:]))
    seen = [float(m) for m in re.findall(r"on screen: the world's first picture, at ([\d.]+) s", output)]
    whole = [float(m) for m in re.findall(r"on screen: the world whole, at ([\d.]+) s", output)]
    checks.expect(name, "the journal says when it was first on screen, and then when it was whole",
                  len(seen) == len(whole) == 1 and seen[0] < whole[0] and time.monotonic() - 60 < seen[0] < time.monotonic(),
                  (seen, whole))

    # What the console says by itself (Notices.qml): a microSD put in, once
    # its packages have been read and with how many games it brings; the
    # connection lost, and still lost a moment later; a controller running
    # low, once.
    name = "stage-notice-medium"
    shelf = {"locations": ["console"], "packages": [packages_list[0]]}
    with_medium = dict(shelf, locations=["console", "c1"])
    probes, received, output = world_run(
        name, [{"wait": 1500, "probe": "before"}, {"wait": 2300, "probe": "reading"}, {"wait": 3200, "probe": "read"},
               {"wait": 4200, "probe": "after"}], shelves=shelf,
        then=[({"on": "before", "after": 0.9},
               {"type": "library", "library": dict(with_medium, packages=[packages_list[0], dict(packages_list[1], state="reading"),
                                                                          dict(packages_list[3], state="reading")])}),
              ({"on": "reading", "after": 0.9},
               {"type": "library", "library": dict(with_medium, packages=[packages_list[0], packages_list[1], packages_list[3]])})])
    ok = len(probes) == 4
    checks.expect(name, "the stage answers every step as a microSD comes in", ok, output[-900:])
    if ok:
        checks.expect(name, "a microSD put in is told once read, with its games, and the notice goes by itself",
                      probes["before"]["notice"] is None and probes["reading"]["notice"] is None
                      and probes["read"]["notice"] == {"icon": "microsd", "text": "microSD ready", "detail": "2 games"}
                      and probes["after"]["notice"] is None and all(p["zone"] == "arc" for p in probes.values()),
                      {label: p["notice"] for label, p in probes.items()})
    name = "stage-notice-medium-in"
    probes, received, output = world_run(name, [{"wait": 2600, "probe": "start"}], shelves=dict(with_medium, packages=packages_list[:2]))
    checks.expect(name, "a microSD that was in as the shell started is not news",
                  "start" in probes and probes["start"]["notice"] is None, (probes, output[-600:]))

    name = "stage-notice-connection"
    probes, received, output = world_run(name, [{"wait": 1500, "online": True}, {"wait": 200, "online": False}, {"wait": 2000, "online": True},
                                                {"wait": 5600, "probe": "back"}, {"wait": 50, "online": False}, {"wait": 5600, "probe": "lost"}])
    ok = len(probes) == 2
    checks.expect(name, "the stage answers every step as the connection goes", ok, output[-900:])
    if ok:
        checks.expect(name, "a connection lost is told when it is still lost a moment later, and not when it came back",
                      probes["back"]["notice"] is None and probes["lost"]["notice"]
                      == {"icon": "set-network", "text": "Connection lost", "detail": "You can keep playing"},
                      {label: p["notice"] for label, p in probes.items()})

    name = "stage-notice-battery"

    def pads(*levels):
        return {"controllers": {"list": [{"name": f"Pad {n}", "address": f"00:0{n}", "battery": level, "charging": False}
                                         for n, level in enumerate(levels)]}}
    probes, received, output = world_run(name, [{"wait": 1500, **pads(60, 16)}, {"wait": 300, "probe": "well"}, {"wait": 50, **pads(60, 15)},
                                                {"wait": 300, "probe": "low"}, {"wait": 4600, **pads(60, 14)}, {"wait": 300, "probe": "lower"}])
    ok = len(probes) == 3
    checks.expect(name, "the stage answers every step as a controller runs low", ok, output[-900:])
    if ok:
        checks.expect(name, "a controller running low is told by its number, once",
                      probes["well"]["notice"] is None and probes["lower"]["notice"] is None and probes["low"]["notice"]
                      == {"icon": "set-controllers", "text": "Controller 2", "detail": "15 % battery"},
                      {label: p["notice"] for label, p in probes.items()})
    library = {"locations": ["console", "c1", "usb1"], "packages": packages_list}

    # The medium in the reader, a game with a MUN Shape identity (the reef
    # sample): its world is drawn when entered, not before, and Eject
    # safely lets the medium go from there.
    name = "stage-world-reef"
    reef = record(insertion(902), export(exports, insertion(902), SAMPLES / "reef"))
    reef = dict(reef, info=dict(reef["info"], title="Reef", kind="game", entry="content/reef", root="content", runnable=True))

    def let_go(service, cardd, message):
        if message.get("type") == "release":
            cardd.push({"type": "card", "card": dict(reef, state="released", info=None)})
            service.push({"type": "released", "ok": True, "slot": "c1", "serial": reef["serial"]})
            return True
        return False
    library = {"locations": ["console"], "packages": []}
    probes, received, output = world_run(
        name, to_grid + [{"wait": 1000, "probe": "outside"}] + keys("a") + [{"wait": 7000, "probe": "world"}, {"wait": 50, "grab": "world"}]
        + keys("down") + [{"wait": 200, "probe": "eject"}] + keys("a") + [{"wait": 4000, "probe": "gone"}], first=reef, answer=let_go)
    ok = len(probes) == 4
    checks.expect(name, "the stage answers every step in a game's own world", ok, output[-900:])
    if ok:
        checks.expect(name, "a medium in the reader does not dress Games by itself, though Home, which stands on it, had its world",
                      probes["outside"]["games"]["titles"] == ["Reef"] and not probes["outside"]["world"]["open"]
                      and not probes["outside"]["world"]["drawn"] and probes["outside"]["world"]["phase"] not in ("entering", "present"),
                      probes["outside"]["world"])
        at = probes["world"]["world"]
        checks.expect(name, "entered, the game's world is drawn, with Play and Eject safely",
                      at["open"] and at["title"] == "Reef" and at["actions"] == ["Play", "Eject safely"] and at["phase"] == "present" and at["sounds"]
                      and at["source"] == "shape" and at["drawn"] and not at["cover"], at)
        # No ground of the stage's over the world: the world fills the
        # screen; only the arc and its hints are drawn over it.
        checks.expect(name, "over a game's world the stage draws no ground: the world fills the screen",
                      not at["ground"], at)
        checks.expect(name, "and over it the pre-screen is the game's: its row at the foot, nothing of the dashboard's",
                      at["row"] and not at["plain"] and at["dashboard"] == [], at)
        words_hold(checks, name, probes["world"]["world"], surface_colours(reef), ["Mark", "Clock", "Name"])
        at = probes["gone"]
        checks.expect(name, "Eject safely lets the medium go: its world leaves and the grid is back, without it",
                      probes["eject"]["world"]["index"] == 1 and [m.get("type") for m in received].count("release") == 1
                      and not at["world"]["open"] and not at["world"]["drawn"] and at["games"]["titles"] == []
                      and not any(m.get("type") == "launch" for m in received), (at["world"], received))

    # The paper sample: dark words on a light plate. A name too long for its
    # room, and Eject safely, whose word stands over the row until the
    # service answers (it does not here).
    name = "stage-world-words"
    paper = record(insertion(904), export(exports, insertion(904), SAMPLES / "paper"))
    paper = dict(paper, info=dict(paper["info"], title="Northline and the Lighthouse at the End of the Long Winter Sea",
                                  kind="game", entry="content/paper", root="content", runnable=True))
    probes, received, output = world_run(
        name, to_grid[:2] + [{"wait": 1500, "key": "a"}] + keys("a") + [{"wait": 7000, "probe": "world"}] + keys("down", "a")
        + [{"wait": 400, "probe": "ejecting"}, {"wait": 50, "grab": "ejecting"}],
        first=paper, answer=lambda service, cardd, message: message.get("type") == "release")
    ok = len(probes) == 2 and all(p["world"]["open"] and p["world"]["drawn"] for p in probes.values())
    checks.expect(name, "the stage answers every step in a light game's world", ok, output[-900:])
    if ok:
        words_hold(checks, name, probes["world"]["world"], surface_colours(paper), ["Mark", "Clock", "Name"])
        words_hold(checks, name, probes["ejecting"]["world"], surface_colours(paper), ["Mark", "Clock", "Name", "Note"])

    # A medium in the reader does not close the library. A game of the
    # console is chosen: the card service sets the medium aside (waiting,
    # not active) and opens the game; given back, the medium is the card
    # again, the same insertion, and that is not an arrival.
    name = "stage-card-aside"
    aside = dict(reef, state="waiting", active=False, info=None, shape=None,
                 error={"code": "another_card_active", "message": "Hay otro juego abierto"})
    chosen = dict(held, slot="c2", insertion=insertion(903))

    def set_aside(service, cardd, message):
        if message.get("type") == "select":
            cardd.push({"type": "card", "card": aside})
            service.push({"type": "selected", "ok": True, "slot": "c2", "serial": chosen["serial"]})
            cardd.push({"type": "card", "card": chosen})
            time.sleep(0.3)
            cardd.push({"type": "card", "card": dict(opened, slot="c2", insertion=chosen["insertion"])})
            return True
        if message.get("type") == "release" and message.get("serial") == chosen["serial"]:
            cardd.push({"type": "removed", "slot": "c2", "insertion": chosen["insertion"], "device": "loop0",
                        "serial": chosen["serial"]})
            service.push({"type": "released", "ok": True, "slot": "c2", "serial": chosen["serial"],
                          "insertion": chosen["insertion"]})
            cardd.push({"type": "card", "card": dict(reef, state="reading", info=None, shape=None)})
            time.sleep(0.3)
            cardd.push({"type": "card", "card": reef})
            return True
        return False
    library = {"locations": ["console"], "packages": packages_list[:1]}
    probes, received, output = world_run(
        name, to_grid + [{"wait": 300, "probe": "grid"}] + keys("right", "a") + [{"wait": 2500, "probe": "inside"}]
        + keys("b") + [{"wait": 3000, "probe": "back"}], first=reef, answer=set_aside)
    library = {"locations": ["console", "c1", "usb1"], "packages": packages_list}
    ok = len(probes) == 3
    checks.expect(name, "the stage answers every step with a medium in the reader and a game of the console", ok, output[-900:])
    if ok:
        asked = [m for m in received if m.get("type") in ("select", "release")]
        checks.expect(name, "the medium and the console's game are both on the grid",
                      probes["grid"]["games"]["titles"] == ["Reef", "Northline"], probes["grid"]["games"]["titles"])
        at = probes["inside"]
        checks.expect(name, "the console's game is asked for and opens, with the medium still in the reader",
                      [m.get("type") for m in asked[:1]] == ["select"] and asked[0].get("key") == "console/northline.mun"
                      and at["world"]["open"] and at["world"]["title"] == "Northline" and at["dialog"] is None,
                      (asked, at["world"], at["dialog"]))
        at = probes["back"]
        checks.expect(name, "given back, the medium is on the grid again and its return is no arrival: nothing is dressed or opened",
                      [m.get("type") for m in asked] == ["select", "release"] and asked[1].get("insertion") == chosen["insertion"]
                      and not at["world"]["open"] and not at["world"]["drawn"] and at["world"]["phase"] not in ("entering", "present")
                      and at["games"]["titles"] == ["Reef", "Northline"] and at["games"]["focus"] == "Northline"
                      and at["dialog"] is None, (asked, at["world"], at["games"]["titles"], at["games"]["focus"], at["dialog"]))

    # Navigation first on the stage (src/framewatch.h): with a game's world
    # drawn, keys that take too long to show step the world down, one level
    # at a time; the stage itself stays where it is. Without the load the
    # same keys leave the world at the detail it had. The load is the
    # scene's: every turn of the event loop held 80 ms. The sea sample: a
    # world of layers, which has levels of detail to give up (the reef's is
    # a motion scene, which has none).
    sea = record(insertion(903), export(exports, insertion(903), SAMPLES / "sea"))
    sea = dict(sea, info=dict(sea["info"], title="Sea", kind="game", entry="content/sea", root="content", runnable=True))
    presses = [step for _ in range(7) for step in ({"wait": 450, "key": "down"}, {"wait": 450, "key": "up"})]
    enter = to_grid[:2] + [{"wait": 1500, "probe": "outside"}] + keys("a", "a") + [{"wait": 7000, "probe": "world"}]
    library = {"locations": ["console"], "packages": []}
    runs = {}
    for name, busy in (("stage-world-calm", 0), ("stage-world-strain", 80)):
        log = shell.work / (name + "-timing.log")
        log.unlink(missing_ok=True)
        probes, received, output = world_run(
            name, enter + [{"wait": 100, "load": busy}] + presses + [{"wait": 100, "load": 0}, {"wait": 600, "probe": "after"}],
            first=sea, env={"MUN_SHELL_TIMING": str(log)})
        written = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        runs[name] = (probes, written, output)
        checks.expect(name, "the stage answers every step", len(probes) == 3, output[-900:])
    if all(len(probes) == 3 for probes, _, _ in runs.values()):
        calm, strain = runs["stage-world-calm"], runs["stage-world-strain"]
        shown = {name: [float(line.split()[2]) for line in written if line.split()[1:2] == ["shown"]]
                 for name, (_, written, _) in runs.items()}
        checks.expect("stage-world-calm", "with nothing in its way the world keeps its detail and no strain is said",
                      calm[0]["world"]["world"]["drawn"] and calm[0]["after"]["world"]["detail"] == calm[0]["world"]["world"]["detail"]
                      and not any(" strain" in line for line in calm[1]),
                      (calm[0]["world"]["world"]["detail"], calm[0]["after"]["world"]["detail"], [l for l in calm[1] if "strain" in l]))
        checks.expect("stage-world-strain", "keys that take too long to show step the world down",
                      strain[0]["after"]["world"]["detail"] > strain[0]["world"]["world"]["detail"]
                      and any(line.split()[1:2] == ["strained"] for line in strain[1]),
                      (strain[0]["world"]["world"]["detail"], strain[0]["after"]["world"]["detail"],
                       [l for l in strain[1] if "strain" in l][:4]))
        checks.expect("stage-world-strain", "one level at a time, and not again before the calm time has passed",
                      sum(line.split()[1:2] == ["strained"] for line in strain[1]) == 1
                      and strain[0]["after"]["world"]["detail"] == strain[0]["world"]["world"]["detail"] + 1,
                      [l for l in strain[1] if "strained" in l])
        checks.expect("stage-world-strain", "the keys were late (median over 50 ms) and were not without the load",
                      len(shown["stage-world-strain"]) >= 10 and sorted(shown["stage-world-strain"])[len(shown["stage-world-strain"]) // 2] > 50
                      and len(shown["stage-world-calm"]) >= 10 and sorted(shown["stage-world-calm"])[len(shown["stage-world-calm"]) // 2] <= 50,
                      {name: (len(v), sorted(v)[len(v) // 2] if v else None) for name, v in shown.items()})
        checks.expect("stage-world-strain", "the stage did not move: the same place, panel and nodes as without the load",
                      all(strain[0]["after"][key] == calm[0]["after"][key] for key in ("destination", "nodes", "header", "safe", "unit"))
                      and strain[0]["after"]["world"]["actions"] == calm[0]["after"]["world"]["actions"]
                      and strain[0]["after"]["world"]["index"] == calm[0]["after"]["world"]["index"],
                      (strain[0]["after"]["nodes"], calm[0]["after"]["nodes"]))

    # Back from a session of the medium in the reader: in its world too,
    # though nothing holds it as chosen, and though the launcher says what
    # the session came to only after the stage is up.
    name = "stage-world-reef-return"
    library = {"locations": ["console"], "packages": []}
    probes, received, output = world_run(
        name, [{"wait": 2600, "probe": "start"}] + keys("b") + [{"wait": 2500, "probe": "back"}],
        first=dict(reef, edition="ed-reef"), late=0.6,
        launcher={"type": "snapshot", "state": "idle",
                  "last_result": {"session": "s3", "reason": "exited", "title": "Reef", "version": "1.0.0",
                                  "card_id": "mun.test", "where": "card", "serial": reef["serial"],
                                  "edition": "ed-reef", "played": 7265}})
    library = {"locations": ["console", "c1", "usb1"], "packages": packages_list}
    ok = len(probes) == 2
    checks.expect(name, "the stage answers every step after a session of the medium", ok, output[-900:])
    if ok:
        at = probes["start"]
        checks.expect(name, "after a session of the medium in the reader the stage is in its world, not on Home",
                      at["world"]["open"] and at["world"]["title"] == "Reef" and at["destination"] == "games"
                      and at["dialog"] is None and at["notice"] == {"icon": "row-play", "text": "Reef", "detail": "2 h 1 min played"}
                      and at["home"]["last"].get("title") == "Reef", (at["world"], at["destination"], at["dialog"], at["notice"]))
        at = probes["back"]
        checks.expect(name, "B from there returns to the grid, the medium still in the reader and nothing asked of the launcher",
                      not at["world"]["open"] and at["games"]["titles"] == ["Reef"] and at["games"]["focus"] == "Reef"
                      and not any(m.get("type") in ("release", "launch", "select") for m in received), (at["world"], received))

    # Play asked from Home is for that game only. Its edition has changed
    # and the player cancels: the next cover opened is entered and waits
    # for Play, as any other.
    # A medium put in while a cover is in focus comes first in the grid:
    # the focus stays on the game it was on, not on its position.
    name = "stage-games-arrival"
    probes, received, output = world_run(name, to_grid + keys("right") + [{"wait": 600, "probe": "before"},
                                                                         {"wait": 3500, "probe": "after"}],
                                         then=[({"on": "before", "after": 0.5}, {"type": "card", "card": reef})])
    ok = len(probes) == 2
    checks.expect(name, "the stage answers every step while a medium comes in", ok, output[-900:])
    if ok:
        before, after = probes["before"]["games"], probes["after"]["games"]
        checks.expect(name, "a medium coming in leaves the focus on the same game",
                      before["focus"] == "Northline" and after["focus"] == "Northline"
                      and after["titles"][0] == "Reef" and "Reef" not in before["titles"],
                      (before["focus"], before["titles"], after["focus"], after["titles"]))

    # A whole card the console refuses has no cover and no world: the
    # stage says why in its dialog, once for an insertion. Here one that
    # is already in when the shell starts, the same record repeated, then
    # another card refused for another reason.
    def refused_card(number, code, slot="c2"):
        return {"slot": slot, "insertion": insertion(number), "device": "vdb", "serial": f"NPT-refused-{number}",
                "state": "invalid", "active": True, "info": None, "shape": None, "edition": "", "trust": "",
                "error": {"code": code, "message": "a sentence of the service, never shown", "detail": "for the journal"}}
    long_version, no_manifest = refused_card(911, "version_too_long"), refused_card(912, "manifest_missing")
    texts = {"version_too_long": ("This game's version is longer than this console accepts. It was not opened and its saves were not touched.",
                                  "La versión de este juego es más larga de lo que admite esta consola. No se ha abierto y sus partidas no se han tocado."),
             "manifest_missing": ("The card has no manifest (mun.toml).", "La tarjeta no tiene manifiesto (mun.toml).")}
    gone = {"type": "removed", "slot": "c2", "insertion": long_version["insertion"], "device": "vdb", "serial": long_version["serial"]}
    for language, words in (("en", ("Card not valid", "Close", "Code: ")), ("es", ("Tarjeta no válida", "Cerrar", "Código: "))):
        name = f"stage-refused-card-{language}"
        column = 0 if language == "en" else 1
        probes, received, output = world_run(
            name, [{"wait": 1800, "probe": "start"}, {"wait": 50, "grab": "start"}] + keys("a") + [{"wait": 400, "probe": "closed"},
                                                                                              {"wait": 2500, "probe": "repeated"},
                                                                                              {"wait": 2500, "probe": "other"}]
            + keys("b") + [{"wait": 400, "probe": "end"}],
            first=long_version, settings=f"[interface]\nlanguage={language}\n",
            then=[({"on": "closed", "after": 0.5}, {"type": "card", "card": long_version}),
                  ({"wait": 0.4}, {"type": "card", "card": dict(long_version)}),
                  ({"on": "repeated", "after": 0.5}, gone), ({"wait": 0.3}, {"type": "card", "card": no_manifest})])
        ok = len(probes) == 5
        checks.expect(name, "the stage answers every step with a refused card in", ok, output[-900:])
        if not ok:
            continue
        said = probes["start"]["dialog"] or {}
        checks.expect(name, "a card already in and refused is explained by its code, in the console's language",
                      (said.get("title"), said.get("actions"), said.get("text"), said.get("facts"))
                      == (words[0], [words[1]], texts["version_too_long"][column], [words[2] + "version_too_long"]), said)
        checks.expect(name, "closed, the keys are where they were and nothing was asked of the services",
                      probes["closed"]["dialog"] is None and probes["closed"]["zone"] == probes["start"]["zone"] == "arc"
                      and probes["closed"]["destination"] == probes["start"]["destination"] and received == [],
                      (probes["closed"]["dialog"], probes["closed"]["zone"], received))
        checks.expect(name, "the same card told again is not explained again",
                      probes["repeated"]["dialog"] is None, probes["repeated"]["dialog"])
        other = probes["other"]["dialog"] or {}
        checks.expect(name, "another card refused for another reason is explained with its own words",
                      (other.get("title"), other.get("text"), other.get("facts"))
                      == (words[0], texts["manifest_missing"][column], [words[2] + "manifest_missing"]), other)
        checks.expect(name, "B closes it as Close does", probes["end"]["dialog"] is None, probes["end"]["dialog"])

    # The same card put in again is a new insertion: explained again. In
    # the grid, the focus stays on the cover it was on, before and after.
    name = "stage-refused-card-focus"
    again = dict(long_version, insertion=insertion(913))
    probes, received, output = world_run(
        name, to_grid + keys("right") + [{"wait": 600, "probe": "before"}, {"wait": 2800, "probe": "said"}, {"wait": 50, "grab": "said"}]
        + keys("a") + [{"wait": 400, "probe": "closed"}, {"wait": 2600, "probe": "taken"}, {"wait": 1800, "probe": "again"}]
        + keys("a", "right") + [{"wait": 400, "probe": "moved"}],
        then=[({"on": "before", "after": 0.5}, {"type": "card", "card": long_version}), ({"on": "closed", "after": 0.5}, gone),
              ({"on": "taken", "after": 0.3}, {"type": "card", "card": again})])
    ok = len(probes) == 6
    checks.expect(name, "the stage answers every step while a refused card comes and goes", ok, output[-900:])
    if ok:
        before, said, closed = probes["before"], probes["said"], probes["closed"]
        checks.expect(name, "a card refused while the player is in the grid is explained there",
                      before["dialog"] is None and (said["dialog"] or {}).get("title") == "Card not valid"
                      and said["games"]["titles"] == before["games"]["titles"], (before["dialog"], said["dialog"]))
        checks.expect(name, "closed, the grid has the keys and the same cover its focus",
                      closed["dialog"] is None and closed["zone"] == before["zone"] == "content"
                      and closed["games"]["focus"] == before["games"]["focus"] != "" and closed["games"]["active"],
                      (closed["zone"], closed["games"]["focus"], before["games"]["focus"]))
        checks.expect(name, "taken out, nothing is said; put in again, it is explained again",
                      probes["taken"]["dialog"] is None and (probes["again"]["dialog"] or {}).get("title") == "Card not valid",
                      (probes["taken"]["dialog"], probes["again"]["dialog"]))
        checks.expect(name, "and the grid goes on from the same cover",
                      probes["moved"]["dialog"] is None and probes["moved"]["games"]["focus"] not in ("", before["games"]["focus"]),
                      (probes["moved"]["games"]["focus"], before["games"]["focus"]))

    # Another dialog is not interrupted: the refusal waits for it. A card
    # taken out while its explanation is shown takes the explanation along.
    name = "stage-refused-card-waits"
    probes, received, output = world_run(
        name, [{"wait": 1500, "key": "right"}] + keys("right", "a") + [{"wait": 500, "probe": "asked"}, {"wait": 2600, "probe": "kept"}]
        + keys("b") + [{"wait": 500, "probe": "said"}, {"wait": 2600, "probe": "gone"}],
        then=[({"on": "asked", "after": 0.5}, {"type": "card", "card": long_version}), ({"on": "said", "after": 0.5}, gone)])
    ok = len(probes) == 4
    checks.expect(name, "the stage answers every step with a dialog open as a refused card comes", ok, output[-900:])
    if ok:
        asked = (probes["asked"]["dialog"] or {}).get("title")
        checks.expect(name, "a dialog that was open stays as it was when a card is refused",
                      asked not in (None, "Card not valid") and probes["kept"]["dialog"] == probes["asked"]["dialog"],
                      (probes["asked"]["dialog"], probes["kept"]["dialog"]))
        checks.expect(name, "the refusal is explained once that dialog is closed",
                      (probes["said"]["dialog"] or {}).get("title") == "Card not valid", probes["said"]["dialog"])
        checks.expect(name, "the card taken out, its explanation goes with it",
                      probes["gone"]["dialog"] is None and probes["gone"]["zone"] == "arc", probes["gone"]["dialog"])

    # A game of the library that is refused is the Games screen's to
    # explain, as before: said once there, not a second time here.
    name = "stage-refused-package"

    def refused_package(service, cardd, message):
        if message.get("type") != "select":
            return False
        service.push({"type": "selected", "ok": True, "slot": "c1", "serial": held["serial"]})
        cardd.push({"type": "card", "card": dict(held, state="invalid", library=dict(held["library"], key=message.get("key")),
                                                 error={"code": "mount_failed", "message": "x", "detail": ""})})
        return True
    probes, received, output = world_run(name, to_grid + keys("a") + [{"wait": 1200, "probe": "said"}] + keys("a")
                                         + [{"wait": 900, "probe": "closed"}], answer=refused_package)
    ok = len(probes) == 2
    checks.expect(name, "the stage answers every step of a refused game of the library", ok, output[-900:])
    if ok:
        checks.expect(name, "a refused game of the library keeps its own explanation, once",
                      (probes["said"]["dialog"] or {}).get("title") == "This game cannot be opened"
                      and probes["closed"]["dialog"] is None, (probes["said"]["dialog"], probes["closed"]["dialog"]))
        checks.expect(name, "closed, the refused game is given back, once",
                      [m.get("serial") for m in received if m.get("type") == "release"] == [held["serial"]], received)
    for way, key in (("b", "b"), ("left-open", None)):
        probes, received, output = world_run(f"{name}-{way}", to_grid + keys("a") + [{"wait": 1200, "probe": "said"}]
                                             + (keys(key) if key else []) + [{"wait": 1500, "probe": "end"}], answer=refused_package)
        ok = len(probes) == 2
        checks.expect(f"{name}-{way}", "the stage answers every step", ok, output[-900:])
        if ok:
            releases = [m.get("serial") for m in received if m.get("type") == "release"]
            checks.expect(f"{name}-{way}", "B gives the refused game back as Close does; left open, it is kept until then",
                          releases == ([held["serial"]] if key else []) and (probes["end"]["dialog"] is None) == bool(key),
                          (releases, probes["end"]["dialog"]))

    name = "stage-home-cancel"
    selects = []

    def changed_once(service, cardd, message):
        if message.get("type") != "select":
            return False
        selects.append(message.get("key"))
        if len(selects) > 1:
            return False
        service.push({"type": "selected", "ok": True, "slot": "c1", "serial": held["serial"]})
        cardd.push({"type": "card", "card": dict(held, state="invalid",
                                                 error={"code": "edition_changed", "message": "changed", "detail": "ed-new"})})
        return True
    probes, received, output = world_run(
        name, [{"wait": 1500, "key": "a"}, {"wait": 900, "probe": "asked"}] + keys("down", "a") + [{"wait": 900, "probe": "cancelled"}]
        + keys("left", "left", "a", "a") + [{"wait": 1800, "probe": "other"}],
        settings=last.format("ed-northline"), answer=changed_once)
    ok = len(probes) == 3
    checks.expect(name, "the stage answers every step of a cancelled Play", ok, output[-900:])
    if ok:
        checks.expect(name, "Play from Home, the game changed: asked, and cancelled, with nothing launched",
                      (probes["asked"]["dialog"] or {}).get("title") == "This game has changed"
                      and probes["cancelled"]["dialog"] is None and not probes["cancelled"]["world"]["open"]
                      and not any(m.get("type") == "launch" for m in received), (probes["asked"]["dialog"], received))
        at = probes["other"]
        checks.expect(name, "another cover opened afterwards is entered and not played",
                      selects == ["console/northline.mun", "usb1/ember-vale.mun"] and at["world"]["open"]
                      and not any(m.get("type") == "launch" for m in received) and not at["starting"], (selects, received))

    # The player accepts the game as it is now: asked once, the game that
    # then opens is the new one, its world entered and not played. The
    # refused record is still the card's until the new selection answers.
    name = "stage-home-accept"
    selects = []

    def changed_then_opened(service, cardd, message):
        if message.get("type") != "select":
            return False
        selects.append((message.get("key"), message.get("edition")))
        service.push({"type": "selected", "ok": True, "slot": "c1", "serial": held["serial"]})
        if len(selects) == 1:
            cardd.push({"type": "card", "card": dict(held, state="invalid",
                                                     error={"code": "edition_changed", "message": "changed", "detail": "ed-new"})})
        else:
            # As the card service does it: the refused one goes, then the
            # one chosen now comes, under a new slot and insertion.
            time.sleep(0.3)
            cardd.push({"type": "removed", "slot": "c1", "insertion": held["insertion"], "device": "loop0",
                        "serial": held["serial"]})
            time.sleep(0.2)
            cardd.push({"type": "card", "card": dict(opened, slot="c2", insertion=insertion(902), edition="ed-new")})
        return True
    probes, received, output = world_run(
        name, [{"wait": 1500, "key": "a"}, {"wait": 900, "probe": "asked"}] + keys("a") + [{"wait": 150, "probe": "waiting"},
                                                                                         {"wait": 1200, "probe": "accepted"}],
        settings=last.format("ed-northline"), answer=changed_then_opened)
    ok = len(probes) == 3
    checks.expect(name, "the stage answers every step of an accepted change", ok, output[-900:])
    if ok:
        checks.expect(name, "the change is asked about once: accepted, it is not asked again while the game opens",
                      (probes["asked"]["dialog"] or {}).get("title") == "This game has changed"
                      and probes["waiting"]["dialog"] is None and probes["accepted"]["dialog"] is None,
                      (probes["asked"]["dialog"], probes["waiting"]["dialog"], probes["accepted"]["dialog"]))
        checks.expect(name, "the game as it is now is the one asked for, and its world is entered without playing it",
                      selects == [("console/northline.mun", "ed-northline"), ("console/northline.mun", "ed-new")]
                      and probes["accepted"]["world"]["open"] and not probes["accepted"]["starting"]
                      and not any(m.get("type") == "launch" for m in received), (selects, probes["accepted"]["world"], received))

    # A shell started again is told the same last session by the launcher.
    # The game has been given back since: what Home keeps of it stays. A
    # session not yet noted keeps what the launcher says of it, the game
    # held or not: from a launcher that says where it saves, its edition and
    # place; from one that does not, no edition. A file written before the
    # place was kept says it by the game's key.
    told = {"session": "s1", "reason": "exited", "title": "Northline", "version": "1.0.0", "card_id": "studio.north"}
    earlier = "[home]\nlast-title=Northline\nlast-version=1.0.0\nlast-edition=ed-northline\nlast-key=console/northline.mun\n"
    for name, settings, result, edition, mode in (
            ("stage-home-restart", last.format("ed-northline") + "last-session=s1\n", told, "ed-northline", "resume"),
            ("stage-home-unheld", last.format("ed-northline") + "last-session=s0\n", told, "", "new"),
            ("stage-home-told", last.format("ed-other") + "last-session=s0\n",
             dict(told, where="console", edition="ed-northline"), "ed-northline", "resume"),
            ("stage-home-earlier-file", earlier + "last-session=s1\n", told, "ed-northline", "resume")):
        probes, received, output = world_run(name, [{"wait": 1800, "probe": "home"}], settings=settings,
                                             launcher={"type": "snapshot", "state": "idle", "last_result": result})
        kept = (shell.work / name / "state" / "settings.ini").read_text(encoding="utf-8")
        at = (probes.get("home") or {}).get("home") or {}
        checks.expect(name, f"s1 told with the game not held: the edition kept is {edition!r}, and Home's mode {mode!r}",
                      (at.get("last") or {}).get("edition") == edition and f"last-edition={edition}\n" in kept
                      and "last-title=Northline" in kept and at.get("mode") == mode, (at.get("last"), at.get("mode"), kept))

    # Home takes no other game for the one it remembers: one of the same
    # title and version, of another edition, is another game.
    name = "stage-home-namesake"
    probes, received, output = world_run(name, [{"wait": 1500, "probe": "home"}], settings=last.format("ed-another-northline"))
    at = (probes.get("home") or {}).get("home") or {}
    checks.expect(name, "a game of the same title and version but another edition is not the last game",
                  at.get("mode") == "new" and at.get("note") == gone_from, at)

    # Which copy of a game Home stands on, and when it offers to continue.
    home_games.cases(checks, world_run, package, dict(opened, library=None), insertion(903),
                     lambda case: (shell.work / case / "state" / "settings.ini").read_text(encoding="utf-8"))

    # A launch that ended before the game started (its medium taken out
    # while it was prepared) is not the last game played; and a launch or
    # an ejection the launcher refuses is explained, the world as it was.
    name = "stage-world-refusals"
    stage_of = {"launches": 0}

    def refusing(service, cardd, message):
        kind = message.get("type")
        if kind == "launch":
            stage_of["launches"] += 1
            if stage_of["launches"] == 1:
                service.push({"type": "launch_result", "accepted": False, "error": {"code": "busy", "message": words}})
            else:
                service.push({"type": "launch_result", "accepted": True, "session": "s9"})
                service.push({"type": "session", "state": "preparing"})
                time.sleep(0.4)
                service.push({"type": "session", "state": "idle",
                              "last_result": {"session": "s9", "reason": "card_removed", "title": "Reef", "version": "1.0.0",
                                              "card_id": "mun.test"}})
            return True
        if kind == "release":
            service.push({"type": "released", "ok": False, "error": {"code": "in_use", "message": words}})
            return True
        return False
    library = {"locations": ["console"], "packages": []}
    probes, received, output = world_run(
        name, to_grid[:2] + keys("a", "a") + [{"wait": 7000, "probe": "world"}] + keys("down") + [{"wait": 300, "probe": "away"}]
        + keys("up") + [{"wait": 300, "probe": "focus"}] + keys("a") + [{"wait": 700, "probe": "refused"}]
        + keys("a", "down", "a") + [{"wait": 700, "probe": "held"}] + keys("a", "up", "a") + [{"wait": 1500, "probe": "failed"}],
        first=reef, answer=refusing)
    library = {"locations": ["console", "c1", "usb1"], "packages": packages_list}
    ok = len(probes) == 6
    checks.expect(name, "the stage answers every step through the refusals", ok, output[-900:])
    if ok:
        events = {k: (v["world"]["event"], v["world"]["events"]) for k, v in probes.items()}
        checks.expect(name, "the game's motion is told of Play in focus, of its leaving, and of a launch and its refusal",
                      probes["world"]["world"]["event"] == "focus.play" and probes["away"]["world"]["event"] == "focus.away"
                      and probes["focus"]["world"]["event"] == "focus.play"
                      and probes["refused"]["world"]["event"] in ("launch.refused", "focus.away")
                      and probes["refused"]["world"]["events"] >= probes["focus"]["world"]["events"] + 1, events)
        at = probes["refused"]
        checks.expect(name, "Play refused is explained, the world still open with Play in focus",
                      (at["dialog"] or {}).get("title") == "The game could not start" and at["world"]["open"]
                      and at["world"]["index"] == 0 and not at["starting"], at["dialog"])
        checks.expect(name, "and worded from the launcher's code, never with its sentence",
                      (at["dialog"] or {}).get("text") == "A game is already running."
                      and (probes["held"]["dialog"] or {}).get("text") == "A game session is using the card."
                      and (probes["held"]["dialog"] or {}).get("facts") == ["It is still in use. Do not take it out yet."],
                      (at["dialog"], probes["held"]["dialog"]))
        at = probes["held"]
        checks.expect(name, "Eject safely refused is explained: the medium is still in use, its world still open",
                      (at["dialog"] or {}).get("title") == "The medium was not ejected" and at["world"]["open"]
                      and at["world"]["index"] == 1 and at["games"]["titles"] == ["Reef"], at["dialog"])
        at = probes["failed"]
        checks.expect(name, "a launch over before the game started leaves no last game, and Play can be pressed again",
                      stage_of["launches"] == 2 and at["home"]["last"] == {} and at["world"]["open"] and not at["starting"],
                      (stage_of, at["home"]["last"], at["dialog"]))

    # A game that cannot be opened (the card in the reader could not be let
    # go, or a reason this shell does not know): said from the code.
    for name, code, text in (("stage-select-refused", "unmount_failed", "The game package could not be closed safely."),
                             ("stage-select-refused-unknown", "a_code_of_tomorrow", "The console could not do that.")):
        def not_opened(service, cardd, message, code=code):
            if message.get("type") != "select":
                return False
            service.push({"type": "selected", "ok": False, "error": {"code": code, "message": words, "detail": "detalle"}})
            return True
        probes, _, output = world_run(name, to_grid + keys("a") + [{"wait": 900, "probe": "asked"}], answer=not_opened)
        dialog = (probes.get("asked") or {}).get("dialog") or {}
        checks.expect(name, "a game that cannot be opened is explained from the service's code, never with its sentence",
                      dialog.get("title") == "This game cannot be opened" and dialog.get("text") == text
                      and dialog.get("facts") == [], (dialog, output[-300:]))

    # The safe area: at 97 % what is read and used draws in towards the
    # centre; the landscape and the arc stay where they are. At both sizes.
    for width, height in ((1920, 1080), (1280, 720)):
        name = f"stage-safe-{height}"
        seen = {}
        for area in (100, 97):
            probes, grabs, output = run(f"{name}-{area}", width, height,
                                        [{"wait": 1500, "move": 1}, {"wait": 600, "probe": "settings"}, {"wait": 50, "grab": "settings"}],
                                        settings=f"[display]\nsafe-area={area}\n")
            seen[area] = (probes.get("settings"), grabs.get("settings"))
        ok = all(p and g for p, g in seen.values())
        checks.expect(name, "the stage comes up at 100 % and at 97 %", ok, output[-600:])
        if ok:
            (full, whole), (safe, inner) = seen[100], seen[97]
            a, b = full["safe"], safe["safe"]
            inset_x, inset_y = width * 0.015, height * 0.015
            checks.expect(name, "at 97 % the title and the hints are further in, by the safe area's margin",
                          full["safeArea"] == 100 and safe["safeArea"] == 97 and a["scale"] == 1 and abs(b["scale"] - 0.97) < 1e-6
                          and b["headerX"] > a["headerX"] + 1 and b["headerY"] > a["headerY"] + 1
                          and b["hintsRight"] < a["hintsRight"] - 1 and b["hintsBottom"] < a["hintsBottom"] - 1
                          and b["hintsRight"] <= width - inset_x + 1 and b["hintsBottom"] <= height - inset_y + 1, (a, b))
            unit = height / 1080
            still = [(int(960 * unit), int(620 * unit)), (int(100 * unit), int(902 * unit)), (int(100 * unit), int(1000 * unit))]
            checks.expect(name, "the sky, the horizon, the ground and the arc's nodes are where they were",
                          all(pixel(whole, *at) == pixel(inner, *at) for at in still)
                          and full["nodes"] == safe["nodes"], ([(pixel(whole, *at), pixel(inner, *at)) for at in still]))

    # At rest: dimmed, the first key only brings the interface back, and
    # held it does nothing more; let go, its next press acts.
    name = "stage-rest"
    steps = ([{"wait": 1500, "probe": "awake"}, {"wait": 100, "set": {"dimmed": True}}, {"wait": 2600, "probe": "dimmed"}]
             + keys("right") + [{"wait": 600, "probe": "woken"}] + keys("right") + [{"wait": 200, "probe": "held"},
             {"wait": 50, "release": "right"}] + keys("right") + [{"wait": 300, "probe": "moved"}])
    probes, _, output = run(name, 1920, 1080, steps)
    ok = len(probes) == 5
    checks.expect(name, "the stage answers every step at rest", ok, output[-600:])
    if ok:
        checks.expect(name, "dimmed, a veil is over the screen; the first key only lifts it",
                      probes["awake"]["veil"] == 0 and probes["dimmed"]["dimmed"] and abs(probes["dimmed"]["veil"] - 0.5) < 0.01
                      and not probes["woken"]["dimmed"] and probes["woken"]["veil"] == 0
                      and probes["woken"]["arc"]["current"] == "home",
                      {k: (v["dimmed"], v["veil"], v["arc"]["current"]) for k, v in probes.items()})
        checks.expect(name, "that key held does nothing; let go, its next press moves",
                      probes["held"]["arc"]["current"] == "home" and probes["moved"]["arc"]["current"] == "settings",
                      {k: v["arc"]["current"] for k, v in probes.items()})

    # The pads in the top bar (TopBar.qml, Controllers.list): one icon each,
    # numbered in order, with its battery when the system knows it.
    name = "stage-pads"
    two = [{"name": "Wireless Controller", "battery": 65, "charging": False},
           {"name": "USB Gamepad", "battery": -1, "charging": False}]
    probes, grabs, output = run(name, 1920, 1080, [{"wait": 1500, "probe": "none"},
                                                   {"wait": 50, "controllers": {"list": two}}, {"wait": 300, "probe": "two"},
                                                   {"wait": 50, "controllers": {"list": [dict(two[0], battery=12)]}},
                                                   {"wait": 300, "probe": "low"}])
    ok = len(probes) == 3
    checks.expect(name, "the stage answers every step with pads", ok, output[-600:])
    if ok:
        checks.expect(name, "no pad: nothing in the top bar", not probes["none"]["pads"]["shown"], probes["none"]["pads"])
        checks.expect(name, "two pads: two icons, the first with its battery, the second without one known",
                      probes["two"]["pads"] == {"shown": True, "batteries": ["65 %", ""]}, probes["two"]["pads"])
        checks.expect(name, "one pad left, its battery low", probes["low"]["pads"] == {"shown": True, "batteries": ["12 %"]},
                      probes["low"]["pads"])

    # The arc: left and right move the controller's place only, the screen
    # shown stays; A opens the destination it is on and goes into its screen;
    # B comes back to the arc on the destination open; on Power off A asks.
    # On the arc a beam follows the place and every icon is ivory; in a screen
    # the open destination's icon is in the accent (NavArc.qml).
    name = "stage-arc-open"
    probes, grabs, output = run(name, 1920, 1080, [{"wait": 1500, "probe": "home"}] + keys("right")
                                + [{"wait": 300, "probe": "moved"}] + keys("a") + [{"wait": 400, "probe": "opened"}]
                                + keys("b") + [{"wait": 300, "probe": "back"}] + keys("right")
                                + [{"wait": 300, "probe": "power"}] + keys("a") + [{"wait": 400, "probe": "asked"}])
    ok = len(probes) == 6
    checks.expect(name, "the stage answers every step on the arc", ok, output[-600:])
    if ok:
        checks.expect(name, "right moves along the arc and the screen shown stays",
                      probes["moved"]["arc"] == {"current": "settings", "opened": "home", "active": True}
                      and probes["moved"]["destination"] == "home" and probes["moved"]["hints"][:1] == ["A"],
                      (probes["moved"]["arc"], probes["moved"]["destination"]))
        checks.expect(name, "A opens the destination the controller is on and goes into its screen",
                      probes["opened"]["arc"] == {"current": "settings", "opened": "settings", "active": False}
                      and probes["opened"]["destination"] == "settings" and probes["opened"]["zone"] == "content",
                      (probes["opened"]["arc"], probes["opened"]["zone"]))
        checks.expect(name, "B comes back to the arc on the destination open",
                      probes["back"]["arc"] == {"current": "settings", "opened": "settings", "active": True}
                      and probes["back"]["zone"] == "arc", probes["back"]["arc"])
        checks.expect(name, "Power off opens no screen: A asks the question, the screen shown stays",
                      probes["power"]["arc"]["current"] == "power" and probes["power"]["destination"] == "settings"
                      and probes["asked"]["dialog"] is not None and probes["asked"]["destination"] == "settings",
                      (probes["power"]["arc"], probes["asked"]["dialog"]))

    # Without a game, Games holds More games alone, which goes to Universe:
    # four parts, gone over with left and right, opening nothing; those and
    # B are offered there, and B returns to the arc.
    name = "stage-games-empty"
    probes, grabs, output = run(name, 1920, 1080, [{"wait": 1500, "key": "left"}, {"wait": 60, "key": "left"}]
                                + keys("a") + [{"wait": 400, "probe": "empty"}] + keys("down") + [{"wait": 300, "probe": "left"}]
                                + keys("a") + [{"wait": 300, "probe": "again"}] + keys("a") + [{"wait": 900, "probe": "universe"}]
                                + keys("right", "right") + [{"wait": 900, "probe": "moved"}] + keys("a")
                                + [{"wait": 300, "probe": "accepted"}] + keys("b") + [{"wait": 300, "probe": "back"}])
    ok = len(probes) == 7
    checks.expect(name, "Games comes up without a library", ok, output[-600:])
    if ok:
        at = probes["empty"]["games"]
        checks.expect(name, "without games, More games is the grid's only tile, in focus, and nothing says it is empty",
                      at["titles"] == [] and at["note"] == "" and at["area"] == "grid"
                      and at["more"] == {"shown": True, "selected": True, "place": 0}, at)
        checks.expect(name, "down from there returns to the arc", probes["left"]["zone"] == "arc", probes["left"]["zone"])
        checks.expect(name, "A on More games opens Universe, its four parts, the first in focus",
                      probes["again"]["games"]["more"]["selected"] and probes["universe"]["destination"] == "universe"
                      and probes["universe"]["zone"] == "content"
                      and probes["universe"]["universe"]["parts"] == ["Store", "Catalog", "Create", "Community"]
                      and probes["universe"]["universe"]["index"] == 0,
                      (probes["universe"]["destination"], probes["universe"]["universe"]))
        checks.expect(name, "Universe says it is under construction; the part in focus, whether it is here yet and what "
                      "it is, and its picture alone is at the right",
                      probes["universe"]["badge"] == "Under construction" and probes["empty"]["badge"] == ""
                      and probes["universe"]["universe"]["state"] == "Coming soon"
                      and probes["universe"]["universe"]["pictures"] == ["store"]
                      and probes["moved"]["universe"]["state"] == "Available now · playmun.com/create"
                      and probes["moved"]["universe"]["text"] != probes["universe"]["universe"]["text"] != ""
                      and probes["moved"]["universe"]["pictures"] == ["create"],
                      (probes["universe"]["universe"], probes["moved"]["universe"]))
        checks.expect(name, "in Universe, right goes over the parts, A opens nothing: the sides and B are offered",
                      probes["moved"]["universe"]["index"] == 2 and probes["accepted"]["universe"]["index"] == 2
                      and probes["accepted"]["destination"] == "universe" and probes["accepted"]["dialog"] is None
                      and probes["moved"]["hints"] == ["sides", "B"], (probes["moved"]["universe"], probes["moved"]["hints"]))
        checks.expect(name, "B returns to the arc, Universe chosen",
                      probes["back"]["zone"] == "arc" and probes["back"]["destination"] == "universe", probes["back"]["zone"])

    name = "stage-720-es"
    probes, grabs, output = run(name, 1280, 720, [{"wait": 1500, "probe": "settled"}, {"wait": 50, "move": 1},
                                                  {"wait": 500, "probe": "settings"}, {"wait": 50, "grab": "settings"}],
                                settings="[interface]\nlanguage=es\n")
    ok = len(probes) == 2 and len(grabs) == 1
    checks.expect(name, "the stage comes up at 720p", ok, output[-600:])
    if ok:
        first = probes["settled"]
        checks.expect(name, "everything is two thirds of its 1080p size and place",
                      abs(first["unit"] - 2 / 3) < 0.001 and first["nodes"]["home"]["x"] == 640
                      and first["nodes"]["home"]["y"] == 720 - round(260 * 2 / 3) + round(100 * 2 / 3), first)
        checks.expect(name, "in Spanish, the title and the state follow the language",
                      probes["settings"]["header"] == "Configuración" and first["network"] == "Sin conexión", probes["settings"])

    # The first start of a boot over the stage: the start-up (BootLayer)
    # covers it and takes every key; A skips it once the system is ready,
    # and the stage answers from then on.
    name = "stage-start-up"
    cardd = Service(shell.work / f"{name}.sock", [[(0, snapshot())]])
    launchd = Service(shell.work / f"{name}-launch.sock", [[(0, {"type": "snapshot", "state": "idle"})]])
    steps = [{"wait": 1000, "probe": "intro"}, {"wait": 50, "key": "right"}, {"wait": 300, "probe": "ignored"},
             {"wait": 1000, "key": "a"}, {"wait": 1200, "probe": "skipped"}, {"wait": 50, "key": "right"},
             {"wait": 400, "probe": "moved"}]
    out = shell.work / name / "grabs"
    out.mkdir(parents=True, exist_ok=True)
    try:
        output = shell.run(name, "stage.qml", {"width": 1920, "height": 1080, "steps": steps, "out": str(out)},
                           socket_path=cardd.path, launcher=launchd.path, timeout=60, settings=welcomed(),
                           env={"MUN_SHELL_STARTUP_SOUND": str(silent_startup(shell))})
    finally:
        cardd.close()
        launchd.close()
    probes = {p["label"]: p for p in lines(output, "PROBE")}
    ok = len(probes) == 4
    checks.expect(name, "the stage at a first start answers every step", ok, output[-600:])
    if ok:
        intro, ignored = probes["intro"], probes["ignored"]
        checks.expect(name, "the start-up covers the stage, which is not on yet",
                      intro["intro"] and not intro["powered"], intro)
        checks.expect(name, "a key during the start-up does not move the stage",
                      ignored["intro"] and not ignored["powered"] and ignored["destination"] == intro["destination"],
                      ignored)
        skipped, moved = probes["skipped"], probes["moved"]
        checks.expect(name, "A skips it: the stage is on and the start-up's drawing let go",
                      skipped["powered"] and not skipped["intro"], skipped)
        checks.expect(name, "the stage answers the controller after it",
                      moved["arc"]["current"] != skipped["arc"]["current"], moved["arc"])

    # A controller paired without menus (qml/stage/Pairing.qml): with neither
    # a pad nor a keyboard, the stage looks for one, pairs the first that
    # says it is a controller (a keyboard in pairing mode is let be) and keeps
    # it once A and B are held together on it.
    pad, board = "AA:BB:CC:DD:EE:21", "AA:BB:CC:DD:EE:22"
    found = [{"address": board, "name": "Old keyboard", "icon": "input-keyboard", "kind": "keyboard"},
             {"address": pad, "name": "Wireless Controller", "icon": "input-gaming", "kind": "controller"}]
    path_with = lambda directory: {"PATH": str(directory) + os.pathsep + os.environ.get("PATH", "")}
    name = "stage-pairing"
    asked = bluetooth_fake(shell.work / name / "bluetooth", found)
    steps = [{"wait": 600, "probe": "before"}, {"wait": 50, "controllers": {"known": True, "pads": 0, "keyboards": 0}},
             {"wait": 5000, "probe": "confirming"}, {"wait": 50, "controllers": {"pads": 1}},
             {"wait": 100, "key": "a"}, {"wait": 60, "key": "b"}, {"wait": 700, "probe": "kept"},
             {"wait": 50, "release": "a"}, {"wait": 50, "release": "b"}, {"wait": 300, "key": "right"},
             {"wait": 500, "probe": "after"}]
    output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(shell.work / name)},
                       timeout=60, env=path_with(asked.parent))
    probes = {p["label"]: p for p in lines(output, "PROBE")}
    calls = [json.loads(line) for line in asked.read_text().splitlines()] if asked.exists() else []
    ok = len(probes) == 4
    checks.expect(name, "the stage at its pairing answers every step", ok, output[-600:])
    if ok:
        checks.expect(name, "nothing is asked before the console's input is known",
                      not probes["before"]["pairing"]["shown"], probes["before"]["pairing"])
        confirming = probes["confirming"]["pairing"]
        checks.expect(name, "with neither a pad nor a keyboard, it looks, pairs the controller and asks for A and B",
                      confirming["shown"] and confirming["phase"] == "confirming" and confirming["address"] == pad
                      and confirming["name"] == "Wireless Controller"
                      and confirming["plate"] == ["Press A and B together", "on the new controller, to keep it"], confirming)
        checks.expect(name, "the keyboard found is let be: only the controller is paired",
                      [json.loads(c["stdin"])["address"] for c in calls if c["words"] == ["pair"]] == [pad], calls)
        checks.expect(name, "A and B held together keep it: the layer goes", not probes["kept"]["pairing"]["shown"]
                      and probes["kept"]["pairing"]["phase"] == "idle", probes["kept"]["pairing"])
        checks.expect(name, "the stage answers the controller after it",
                      probes["after"]["arc"]["current"] != probes["kept"]["arc"]["current"], probes["after"]["arc"])

    # No A and B within its 30 s: the controller is forgotten and the stage
    # looks again.
    name = "stage-pairing-unanswered"
    asked = bluetooth_fake(shell.work / name / "bluetooth", found[1:])
    steps = [{"wait": 600, "controllers": {"known": True, "pads": 0, "keyboards": 0}},
             {"wait": 5000, "probe": "confirming"}, {"wait": 31500, "probe": "later"}]
    output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(shell.work / name)},
                       timeout=90, env=path_with(asked.parent))
    probes = {p["label"]: p for p in lines(output, "PROBE")}
    calls = [json.loads(line) for line in asked.read_text().splitlines()] if asked.exists() else []
    ok = len(probes) == 2
    checks.expect(name, "the stage answers every step", ok, output[-600:])
    if ok:
        checks.expect(name, "it asks for A and B with 30 s to answer",
                      probes["confirming"]["pairing"]["phase"] == "confirming"
                      and probes["confirming"]["pairing"]["left"] > 25, probes["confirming"]["pairing"])
        forgotten = [json.loads(c["stdin"])["address"] for c in calls if c["words"] == ["forget"]]
        checks.expect(name, "without them, the controller is forgotten", forgotten[:1] == [pad], calls[-4:])
        checks.expect(name, "and the stage goes on looking", probes["later"]["pairing"]["shown"], probes["later"]["pairing"])

    # A controller disconnected by hand (Settings, Controllers) is kept away.
    # With nothing left to drive the console the stage lets it back, and it
    # has to answer with A and B as a new one does; unanswered, it is
    # disconnected again, never forgotten, and let back once more when the
    # console is again without input.
    name = "stage-pairing-let-back"
    away = [{"address": pad, "name": "Wireless Controller", "icon": "input-gaming", "kind": "controller",
             "paired": True, "connected": False, "trusted": True, "blocked": True, "signal": None}]
    asked = bluetooth_fake(shell.work / name / "bluetooth", [], paired=away)
    steps = [{"wait": 600, "controllers": {"known": True, "pads": 0, "keyboards": 0}},
             {"wait": 5000, "probe": "looking"}, {"wait": 50, "controllers": {"pads": 1}},
             {"wait": 1500, "probe": "back"}, {"wait": 31000, "controllers": {"pads": 0}},
             {"wait": 6000, "probe": "later"}]
    output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(shell.work / name)},
                       timeout=100, env=path_with(asked.parent))
    probes = {p["label"]: p for p in lines(output, "PROBE")}
    calls = [json.loads(line) for line in asked.read_text().splitlines()] if asked.exists() else []
    words = [c["words"] for c in calls]
    ok = len(probes) == 3
    checks.expect(name, "the stage answers every step", ok, output[-600:])
    if ok:
        checks.expect(name, "with nothing to drive the console, the controller kept away is let back",
                      probes["looking"]["pairing"]["shown"] and ["release"] in words, words[:8])
        back = probes["back"]["pairing"]
        checks.expect(name, "back, it has to answer with A and B",
                      back["shown"] and back["phase"] == "confirming" and back["address"] == pad, back)
        again = [json.loads(c["stdin"])["address"] for c in calls if c["words"] == ["disconnect"]]
        checks.expect(name, "unanswered, it is disconnected again and not forgotten",
                      again == [pad] and ["forget"] not in words, words[-8:])
        checks.expect(name, "and let back once more when the console is again without input",
                      words.count(["release"]) == 2 and probes["later"]["pairing"]["shown"], words[-8:])

    # What the stage says while it looks. After the first start it is a plate
    # over what was left, that waits a moment for a controller coming back by
    # itself: one that is paired is asked back, and with none it says how to
    # connect one. Only the first start takes the whole screen for it.
    known = [dict(away[0], blocked=False)]
    usb, both_ways = "Plug it in with a USB cable", "Plug it in with a USB cable, or hold down its pairing button"
    for name, paired, first, asked_for in (
            ("stage-pairing-known", known, False, ["Reconnect your controller", "Press its center button, or connect a new one "
                                                   "by USB or with its pairing button"]),
            ("stage-pairing-none", [], False, ["Connect a controller", both_ways]),
            ("stage-pairing-no-bluetooth", None, False, ["Connect a controller", usb]),
            ("stage-pairing-first-start", known, True, None)):
        # Without the helper there is no Bluetooth to look with.
        env = None if paired is None else path_with(bluetooth_fake(shell.work / name / "bluetooth", [], paired=paired).parent)
        steps = [{"wait": 600, "controllers": {"known": True, "pads": 0, "keyboards": 0}}, {"wait": 300, "probe": "at once"},
                 {"wait": 9000 if paired is None else 2000, "probe": "asked"}, {"wait": 50, "controllers": {"pads": 1}},
                 {"wait": 800, "probe": "back"}]
        output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(shell.work / name)},
                           welcome_done=not first, timeout=60, env=env)
        probes = {p["label"]: p["pairing"] for p in lines(output, "PROBE")}
        ok = len(probes) == 3
        checks.expect(name, "the stage answers every step", ok, output[-600:])
        if not ok:
            continue
        checks.expect(name, "a controller coming back is given a moment: nothing is asked at once",
                      probes["at once"]["shown"] and probes["at once"]["plate"] is None and probes["at once"]["veil"] == 0,
                      probes["at once"])
        checks.expect(name, "then it says what to do, the whole screen only at the first start",
                      probes["asked"]["plate"] == asked_for and probes["asked"]["whole"] == first, probes["asked"])
        checks.expect(name, "MUN's name is on the screen once: large at the first start, in the bar after it",
                      probes["asked"]["marks"] == {"large": first, "bar": not first}, probes["asked"]["marks"])
        checks.expect(name, "a controller there, nothing is asked",
                      not probes["back"]["shown"] and probes["back"]["plate"] is None and probes["back"]["veil"] == 0,
                      probes["back"])
        checks.expect(name, "what the player left is still seen meanwhile: dimmed, never covered",
                      first or 0 < probes["asked"]["veil"] < 0.7, probes["asked"])

    # The welcome (qml/stage/Welcome.qml): at a first start, with a controller
    # there, the language is chosen, then whether the console may go online
    # (No in focus first; B goes back to the language). A last screen asks
    # nothing, and A there ends the welcome, for good.
    name = "stage-welcome"
    asked = internet_fake(shell.work / name / "network")
    steps = [{"wait": 600, "controllers": {"known": True, "pads": 1, "keyboards": 0}}, {"wait": 300, "probe": "welcome"},
             {"wait": 50, "key": "right"}, {"wait": 100, "key": "a"}, {"wait": 500, "probe": "asked"},
             {"wait": 50, "key": "b"}, {"wait": 300, "probe": "back"}, {"wait": 50, "key": "a"},
             {"wait": 300, "key": "left"}, {"wait": 100, "key": "a"}, {"wait": 500, "probe": "ready"},
             {"wait": 50, "key": "b"}, {"wait": 300, "probe": "asked again"}, {"wait": 50, "key": "a"},
             {"wait": 300, "key": "a"}, {"wait": 1500, "probe": "done"},
             {"wait": 300, "key": "right"}, {"wait": 500, "probe": "after"}]
    output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(shell.work / name)},
                       welcome_done=False, settings="", timeout=60, env=path_with(asked.parent))
    probes = {p["label"]: p for p in lines(output, "PROBE")}
    calls = [json.loads(line)["words"] for line in asked.read_text().splitlines()] if asked.exists() else []
    ok = len(probes) == 7
    checks.expect(name, "the stage at its welcome answers every step", ok, output[-600:])
    if ok:
        checks.expect(name, "a first start shows the welcome, nothing chosen yet",
                      probes["welcome"]["welcome"] and not probes["welcome"]["welcomed"]
                      and not probes["welcome"]["pairing"]["shown"], probes["welcome"])
        checks.expect(name, "Español taken with A: the language is Spanish, and the internet is asked about, No first",
                      probes["asked"]["welcome"] and not probes["asked"]["welcomed"] and probes["asked"]["language"] == "es"
                      and probes["asked"]["welcomeStep"] == "internet" and probes["asked"]["internetChoice"] == "no",
                      probes["asked"])
        checks.expect(name, "B goes back to the language", probes["back"]["welcomeStep"] == "language", probes["back"])
        checks.expect(name, "Sí taken with A: the last screen, the welcome not over yet",
                      probes["ready"]["welcome"] and probes["ready"]["welcomeStep"] == "ready"
                      and not probes["ready"]["welcomed"], probes["ready"])
        checks.expect(name, "B goes back to the question, its answer kept",
                      probes["asked again"]["welcomeStep"] == "internet" and probes["asked again"]["internetChoice"] == "yes",
                      probes["asked again"])
        checks.expect(name, "A on the last screen: the internet allowed through the helper, and the welcome is over",
                      ["internet", "on"] in calls and ["internet", "off"] not in calls
                      and not probes["done"]["welcome"] and probes["done"]["welcomed"] and probes["done"]["internet"],
                      (calls, probes["done"]))
        kept = (shell.work / name / "state" / "settings.ini").read_text(encoding="utf-8")
        checks.expect(name, "the welcome and the language are kept in the settings file",
                      "welcomed=on" in kept and "language=es" in kept, kept)
        checks.expect(name, "the stage answers the controller after it",
                      probes["after"]["arc"]["current"] != probes["done"]["arc"]["current"], probes["after"]["arc"])
    welcome_answer_cases(shell, checks)
    welcome_unsaved_cases(shell, checks)


def welcome_run(shell: Shell, checks: Checks, name: str, steps: list, asked: Path, **options):
    """The welcome with internet_fake()'s stand-in: its probes by label, or
    None if it did not get through every step."""
    path = {"PATH": str(asked.parent) + os.pathsep + os.environ.get("PATH", "")}
    output = run_stage(shell, name, {"width": 1920, "height": 1080, "steps": steps, "out": str(shell.work / name)},
                       welcome_done=False, timeout=40, env=path, **dict({"settings": ""}, **options))
    probes = {p["label"]: p for p in lines(output, "PROBE")}
    wanted = [step["probe"] for step in steps if "probe" in step]
    # A shell killed on purpose stops at the probe that asked for it.
    whole = bool(probes) if options.get("kill_when") else list(probes) == wanted
    checks.expect(name, "the welcome answers every step", whole, output[-600:])
    return probes if whole else None


def internet_kept(asked: Path):
    """The requests to change it, in order, and what the console holds."""
    calls = [json.loads(line)["words"] for line in asked.read_text().splitlines()] if asked.exists() else []
    return [words[1] for words in calls if words[0] == "internet"], (asked.parent / "allowed").exists()


def welcome_unsaved_cases(shell: Shell, checks: Checks):
    """A No the console is not known to keep: the player is told that it may
    still be allowed to connect and goes Home at the first press, however the
    network service fails, and the welcome is left for the next boot."""
    def key(name, wait=120):
        return {"wait": wait, "key": name}

    def probe(label, wait=900):
        return {"wait": wait, "probe": label}

    pad = {"wait": 400, "controllers": {"known": True, "pads": 1, "keyboards": 0}}
    say_no, say_yes = [pad, key("a"), key("a"), key("a")], [pad, key("a"), key("left"), key("a"), key("a")]
    leave = [key("right"), key("a")]
    never = 1000   # more requests than any of these makes

    def at_home(probes):
        return not probes["home"]["welcome"] and not probes["home"]["welcomed"]

    # Allowed from before, and every No refused: the console says that it may
    # still connect, or says nothing at all.
    for name, broken in (("stage-welcome-unsaved-still-on", {"refused": {"off": never}}),
                         ("stage-welcome-unsaved-mute", {"mute": True})):
        asked = internet_fake(shell.work / name / "network", allowed_before=True, **broken)
        probes = welcome_run(shell, checks, name, say_no + [probe("refused")] + leave + [probe("home")], asked)
        if not probes:
            continue
        checks.expect(name, "the refused No offers Home without saving, trying again in focus",
                      probes["refused"]["failed"] == "again" and probes["refused"]["failedWays"] == ["again", "unsaved"]
                      and not probes["refused"]["welcomed"], probes["refused"])
        checks.expect(name, "one press is Home, asking for nothing more, the welcome not over and the permission as it was",
                      at_home(probes) and internet_kept(asked) == (["off"], True), (internet_kept(asked), probes["home"]))
        # The launcher starts a fresh shell after a game in the same boot.
        probes = welcome_run(shell, checks, name, [pad, probe("home", 250)], asked, settings=None)
        if probes:
            checks.expect(name, "after a game it is still Home, nothing asked of the player or the console",
                          at_home(probes) and internet_kept(asked) == (["off"], True), probes["home"])
        # The next boot, the service answering again: a fresh runtime
        # directory, the settings kept.
        (shell.work / name / "runtime").rename(shell.work / name / "runtime-before")
        asked = internet_fake(shell.work / name / "network", allowed_before=True)
        probes = welcome_run(shell, checks, name, [pad, probe("again", 120)] + say_no[1:] + [probe("over")], asked, settings=None)
        if probes:
            checks.expect(name, "the next boot asks again, and the No kept then ends the welcome",
                          probes["again"]["welcomeStep"] == "language" and probes["over"]["welcomed"]
                          and internet_kept(asked) == (["off"], False), (internet_kept(asked), probes))

    # A Yes that is kept and fails all the same, and no way to take it back.
    name = "stage-welcome-unsaved-after-yes"
    asked = internet_fake(shell.work / name / "network", undone=("on",), refused={"off": never})
    probes = welcome_run(shell, checks, name, say_yes + [probe("yes refused")] + leave + [probe("no refused")] + leave
                         + [probe("home")], asked)
    if probes:
        checks.expect(name, "playing without a connection is offered after the Yes, and Home without saving once that fails too",
                      probes["yes refused"]["failedWays"] == ["again", "without"] and probes["no refused"]["failed"] == "again"
                      and probes["no refused"]["failedWays"] == ["again", "unsaved"],
                      (probes["yes refused"], probes["no refused"]))
        checks.expect(name, "Home is reached with the Yes still in the console, the welcome not over",
                      at_home(probes) and internet_kept(asked) == (["on", "off"], True), (internet_kept(asked), probes["home"]))

    # A withdrawal slower than the player is asked to wait: followed to its
    # end from Home, whichever way it ends.
    for name, broken, over in (("stage-welcome-unsaved-late", {}, True),
                               ("stage-welcome-unsaved-late-refused", {"refused": {"off": never}}, False)):
        asked = internet_fake(shell.work / name / "network", allowed_before=True, slow=3, **broken)
        probes = welcome_run(shell, checks, name, [pad, {"wait": 50, "patience": 700}] + say_no[1:]
                             + [probe("given up", 1000)] + leave + [probe("home", 300), probe("later", 3500)], asked)
        if probes:
            checks.expect(name, "the wait is given up in time, and Home is one press away",
                          probes["given up"]["failedWays"] == ["again", "unsaved"] and at_home(probes),
                          (probes["given up"], probes["home"]))
            checks.expect(name, "the welcome is over only if the No was kept after all",
                          probes["later"]["welcomed"] == over and not probes["later"]["welcome"]
                          and internet_kept(asked) == (["off"], not over), (internet_kept(asked), probes["later"]))


def welcome_answer_cases(shell: Shell, checks: Checks):
    """What the welcome does with the answer about the internet: the last one
    given is the one the console keeps, whatever the helper takes to answer
    or refuses, and the welcome is over only once it is kept."""
    def key(name, wait=120):
        return {"wait": wait, "key": name}

    def probe(label, wait=120):
        return {"wait": wait, "probe": label}

    pad = {"wait": 400, "controllers": {"known": True, "pads": 1, "keyboards": 0}}
    to_question = [pad, key("a")]
    yes, no = [key("left"), key("a")], [key("right"), key("a")]
    kept = internet_kept

    def play(name, steps, asked, **options):
        return welcome_run(shell, checks, name, steps, asked, **options)

    # Changed with B before the welcome is left, either way, the helper slow:
    # the first answer never reaches the console, and A pressed again and
    # again while it waits asks nothing more.
    for name, first, last, word in (("stage-welcome-last-no", yes, no, "off"), ("stage-welcome-last-yes", no, yes, "on")):
        asked = internet_fake(shell.work / name / "network", slow=1.2)
        probes = play(name, to_question + first + [probe("first"), key("b")] + last
                      + [key("a"), key("a"), key("a"), probe("waiting", 500), key("a"), probe("over", 1500)], asked)
        if not probes:
            continue
        checks.expect(name, "nothing is over while the console has not answered, and the wait is said",
                      probes["waiting"]["keeping"] and probes["waiting"]["waiting"] and not probes["waiting"]["welcomed"],
                      probes["waiting"])
        checks.expect(name, f"the last answer is the only one asked for ({word}), once, and the welcome is over with it kept",
                      kept(asked) == ([word], word == "on") and probes["over"]["welcomed"] and not probes["over"]["welcome"],
                      (kept(asked), probes["over"]))
        checks.expect(name, "the first answer only leads to the last screen", probes["first"]["welcomeStep"] == "ready"
                      and not probes["first"]["keeping"], probes["first"])

    # Changed while the first one is being kept: it goes after it.
    name = "stage-welcome-changed-late"
    asked = internet_fake(shell.work / name / "network", slow=1.2)
    probes = play(name, to_question + yes + [key("a"), probe("yes on its way", 200), key("b")] + no
                  + [key("a"), probe("no waits", 200), probe("over", 3000)], asked)
    if probes:
        checks.expect(name, "a No given while a Yes is being kept is asked for after it, and is what holds",
                      probes["yes on its way"]["keeping"] and not probes["no waits"]["welcomed"]
                      and kept(asked) == (["on", "off"], False) and probes["over"]["welcomed"],
                      (kept(asked), probes["over"]))

    # Refused: the welcome is not over, and there are two ways on.
    name = "stage-welcome-refused-again"
    asked = internet_fake(shell.work / name / "network", refused={"on": 1})
    probes = play(name, to_question + yes + [key("a"), probe("refused", 900), key("a"), probe("over", 900)], asked)
    if probes:
        checks.expect(name, "a refused Yes is said, the welcome not over, trying again in focus",
                      probes["refused"]["welcome"] and not probes["refused"]["welcomed"]
                      and probes["refused"]["failed"] == "again", probes["refused"])
        checks.expect(name, "trying again asks for the same, and ends the welcome",
                      kept(asked) == (["on", "on"], True) and probes["over"]["welcomed"], (kept(asked), probes["over"]))
    name = "stage-welcome-refused-without"
    asked = internet_fake(shell.work / name / "network", undone=("on",))
    probes = play(name, to_question + yes + [key("a"), probe("refused", 900), key("right"), key("a"), probe("over", 900)], asked)
    if probes:
        checks.expect(name, "playing without a connection withdraws what a failed Yes left allowed",
                      probes["refused"]["failed"] == "again" and kept(asked) == (["on", "off"], False)
                      and probes["over"]["welcomed"], (kept(asked), probes["over"]))
    # A No the console cannot keep, an earlier Yes still in it.
    name = "stage-welcome-refused-no"
    asked = internet_fake(shell.work / name / "network", refused={"off": 2}, allowed_before=True)
    probes = play(name, to_question + [key("a"), key("a"), probe("refused", 900), key("a"),
                                       probe("still", 900), key("b"), probe("back"), key("a"), key("a"),
                                       probe("over", 900)], asked)
    if probes:
        checks.expect(name, "a refused No never ends the welcome while the console may connect",
                      all(probes[at]["welcome"] and not probes[at]["welcomed"] and probes[at]["failed"]
                          for at in ("refused", "still")), (probes["refused"], probes["still"]))
        checks.expect(name, "B goes back to the question, and the No kept at last ends it",
                      probes["back"]["welcomeStep"] == "internet" and probes["back"]["internetChoice"] == "no"
                      and kept(asked) == (["off"] * 3, False) and probes["over"]["welcomed"], (kept(asked), probes["over"]))
    name = "stage-welcome-no-holds"
    asked = internet_fake(shell.work / name / "network", undone=("off",))
    probes = play(name, to_question + [key("a"), key("a"), probe("over", 900)], asked)
    if probes:
        checks.expect(name, "a No that fails on a console not allowed to connect holds: the welcome is over",
                      kept(asked) == (["off"], False) and probes["over"]["welcomed"], (kept(asked), probes["over"]))

    # The state read after the first refused No is still on its way when a Yes
    # that fails leaves the console allowed to connect and the second No is
    # refused too: it is older than both, and says nothing of what they left.
    name = "stage-welcome-old-state"
    asked = internet_fake(shell.work / name / "network", refused={"off": 2}, undone=("on",), state_slow=2.5)
    probes = play(name, to_question + [key("a"), key("a"), key("b", 400), key("left"), key("a"), key("a"),
                                       probe("refused", 400), key("right"), key("a"), probe("still", 6000),
                                       key("a"), probe("over", 900)], asked)
    if probes:
        checks.expect(name, "a state read before the last request never ends the welcome",
                      probes["refused"]["failed"] == "again" and probes["still"]["failed"] == "again"
                      and probes["still"]["welcome"] and not probes["still"]["welcomed"],
                      (probes["refused"], probes["still"]))
        checks.expect(name, "the No kept at last ends it",
                      kept(asked) == (["off", "on", "off", "off"], False) and probes["over"]["welcomed"],
                      (kept(asked), probes["over"]))

    # A helper that says nothing at all, and one that takes too long: the
    # player is never held, and the welcome comes back at the next boot.
    name = "stage-welcome-mute"
    asked = internet_fake(shell.work / name / "network", mute=True)
    probes = play(name, to_question + [key("a"), key("a"), probe("refused", 900), key("right"), key("a"),
                                       probe("home", 900)], asked)
    if probes:
        checks.expect(name, "with a helper that answers nothing the player can still play, the welcome not taken for over",
                      probes["refused"]["failed"] == "again" and not probes["home"]["welcome"]
                      and not probes["home"]["welcomed"], (probes["refused"], probes["home"]))
        asked = internet_fake(shell.work / name / "network")
        # The next boot: a fresh runtime directory, the settings kept.
        (shell.work / name / "runtime").rename(shell.work / name / "runtime-before")
        probes = play(name, to_question + [probe("asked"), key("a"), key("a"), probe("over", 900)], asked, settings=None)
        if probes:
            checks.expect(name, "the next boot asks again, and ends it once the helper answers",
                          probes["asked"]["welcomeStep"] == "internet" and kept(asked) == (["off"], False)
                          and probes["over"]["welcomed"], (kept(asked), probes["over"]))
    name = "stage-welcome-too-long"
    asked = internet_fake(shell.work / name / "network", slow=3)
    probes = play(name, to_question + [{"wait": 50, "patience": 700}] + yes
                  + [key("a"), probe("refused", 1000), key("right"), key("a"), probe("no refused", 1000),
                     key("right"), key("a"), probe("home", 100), probe("later", 5500)], asked)
    if probes:
        checks.expect(name, "an answer that does not come is given up in time",
                      probes["refused"]["failed"] == "again" and not probes["home"]["welcome"]
                      and not probes["home"]["welcomed"], (probes["refused"], probes["home"]))
        checks.expect(name, "the Yes that arrives after all is withdrawn: playing without a connection was the last word",
                      kept(asked) == (["on", "off"], False) and probes["later"]["welcomed"], (kept(asked), probes["later"]))

    # The shell killed while a Yes is being kept, as when the power goes: the
    # welcome starts over, and a No then withdraws what the Yes left. After
    # that the console never asks again, nor asks the helper anything.
    name = "stage-welcome-interrupted"
    asked = internet_fake(shell.work / name / "network", slow=2)
    stopped = []
    probes = play(name, to_question + yes + [key("a"), probe("cut", 500), probe("never", 3000)], asked,
                  watch=lambda line: stopped.append(1) if any(p["label"] == "cut" for p in lines(line, "PROBE")) else None,
                  kill_when=lambda: bool(stopped))
    if probes:
        checks.expect(name, "cut while the Yes is being kept: the welcome is not over",
                      list(probes) == ["cut"] and probes["cut"]["keeping"] and kept(asked) == (["on"], True),
                      (kept(asked), probes))
        asked = internet_fake(shell.work / name / "network", allowed_before=True)
        probes = play(name, [pad, probe("again"), key("a"), key("a"), key("a"), probe("over", 900)], asked, settings=None)
        if probes:
            checks.expect(name, "the next start asks from the beginning, and the No given then is what holds",
                          probes["again"]["welcomeStep"] == "language" and probes["again"]["internetChoice"] == "no"
                          and kept(asked) == (["off"], False) and probes["over"]["welcomed"], (kept(asked), probes["over"]))
        asked = internet_fake(shell.work / name / "network")
        probes = play(name, [pad, probe("home", 600)], asked, settings=None)
        if probes:
            checks.expect(name, "a console past its welcome starts at Home and leaves the internet as it is",
                          not probes["home"]["welcome"] and kept(asked) == ([], False), (kept(asked), probes["home"]))


def settings_cases(shell: Shell, checks: Checks):
    """The player's settings file (settings.qml)."""
    defaults = {"language": "en", "clockFormat": "24h", "safeArea": 100, "systemSounds": True, "gameSounds": True,
                "shapeMode": "full", "reduceMotion": False, "autoPowerOffHours": 2}

    def run(name, settings, steps, before=None):
        state = shell.work / name / "state"
        state.mkdir(parents=True, exist_ok=True)
        if before:
            before(state)
        output = shell.run(name, "settings.qml", {"steps": steps}, settings=settings)
        return {r["label"]: r for r in lines(output, "SETTINGS")}, state / "settings.ini"

    def values(state):
        return {k: state[k] for k in defaults} if state else None

    def ini(path):
        import configparser
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read_string(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, configparser.Error):
            return None
        return {f"{section}/{key}": value for section in parser.sections() for key, value in parser[section].items()}

    # A damaged file: the defaults, an error said once, and the next choice
    # writes a valid file with it.
    damaged = b"\x00\xff\xfe[display\nsafe-area=\x01\x02\n\xc3\x28=\n[interface\nlanguage"
    states, path = run("settings-damaged", damaged, [{"set": {"language": "es"}}, {"report": "chosen"}])
    start = states.get("start")
    checks.expect("settings-damaged", "a damaged file reads as the defaults", values(start) == defaults, start)
    written = ini(path)
    checks.expect("settings-damaged", "the next choice writes a valid file that holds it",
                  written is not None and written.get("interface/language") == "es"
                  and states.get("chosen", {}).get("lastError") == "", (written, states.get("chosen")))

    # Values outside the allowed set read as their defaults.
    states, _ = run("settings-out-of-range", "[display]\nsafe-area=55\nreduce-motion=maybe\n"
                    "[interface]\nlanguage=fr\nclock=13h\n[power]\nauto-off-hours=4\n[shape]\nmode=loud\n", [])
    checks.expect("settings-out-of-range", "a value outside the allowed set reads as its default",
                  values(states.get("start")) == defaults, states.get("start"))

    # A change replaces the file whole: a new file renamed over the old one
    # (another inode), so a write cut short leaves the old file as it was. A
    # temporary file such a write left behind is not read.
    opened = {}
    def prepare(state):
        (state / "settings.ini").write_text("[interface]\nclock=12h\n", encoding="utf-8")
        (state / "settings.ini.Xq3Lp9").write_text("[interface]\nlanguage=es\n", encoding="utf-8")
        opened["inode"] = (state / "settings.ini").stat().st_ino
    states, path = run("settings-atomic", None, [{"report": "read"}, {"set": {"safeArea": 94}}, {"report": "chosen"}],
                       before=prepare)
    read = states.get("read", {})
    checks.expect("settings-atomic", "a temporary file left by an interrupted write is ignored",
                  read.get("language") == "en" and read.get("clockFormat") == "12h", read)
    written = ini(path)
    checks.expect("settings-atomic", "a change keeps the rest of the file and adds itself",
                  written == {"interface/clock": "12h", "display/safe-area": "94"}, written)
    checks.expect("settings-atomic", "the change is a new file renamed over the old one, never written in place",
                  path.exists() and path.stat().st_ino != opened.get("inode"), opened)

    # Reset settings: every choice back to its default but the language;
    # the resolution's key goes too (Automatic).
    chosen = ("[interface]\nlanguage=es\nclock=12h\n[display]\nsafe-area=91\nreduce-motion=on\n"
              "resolution=1920x1080\n[audio]\nsystem-sounds=off\ngame-sounds=off\n[power]\nauto-off-hours=6\n"
              "[shape]\nmode=off\n")
    states, path = run("settings-reset", chosen, [{"report": "before"}, {"call": "resetKeepingLanguage"},
                                                  {"report": "after"}])
    before = states.get("before")
    checks.expect("settings-reset", "the choices are read before the reset",
                  before is not None and before["language"] == "es" and before["safeArea"] == 91
                  and before["shapeMode"] == "off" and not before["systemSounds"], before)
    after = values(states.get("after"))
    checks.expect("settings-reset", "Reset settings keeps the language and returns everything else to its default",
                  after == dict(defaults, language="es"), after)
    checks.expect("settings-reset", "the file keeps the language alone", ini(path) == {"interface/language": "es"},
                  ini(path))


def front_display_cases(shell: Shell, checks: Checks):
    """What the shell tells the front display's service (frontdisplay.qml, src/frontdisplay.h), against a
    stand-in that answers every request: the console's language at the start (the settings file says es), then
    once for each change of it (to en) and not for another setting's change nor the same language again; with a
    dashboard told as the scene is made, the language goes first, so the greeting is in it. A service that starts
    after the dashboard is on the TV hears both on its own; where there is none, nothing waits on it."""
    for name, dashboard in (("front-language", False), ("front-language-dashboard", True)):
        heard = []

        def answer(service, message, heard=heard):
            heard.append((message.get("op"), message.get("language")))
            service.push({"ok": True})

        service = Service(shell.work / f"{name}.sock", [[], []], answer)
        try:
            output = shell.run(name, "frontdisplay.qml", {
                "dashboard": dashboard,
                "steps": [{"wait": 600, "set": {"language": "en"}}, {"wait": 600, "set": {"clockFormat": "12h"}},
                          {"wait": 600, "set": {"language": "en"}}, {"wait": 800}]},
                settings="[interface]\nlanguage=es\n", env={"MUN_DISPLAYD_SOCKET": str(service.path)}, timeout=30)
        finally:
            service.close()
        said = [language for op, language in heard if op == "language"]
        checks.expect(name, "the scene ran to its end", "FRONT done" in output, output[-2000:])
        checks.expect(name, "the console's language at the start, then once for its change alone",
                      said == ["es", "en"], heard)
        if dashboard:
            checks.expect(name, "the language before the dashboard told at once, so the greeting is in it",
                          ("dashboard", None) in heard and ("language", "es") in heard
                          and heard.index(("language", "es")) < heard.index(("dashboard", None)), heard)

    # The service starts after Home is on the TV (udev starts it once its device is there; systemd starts it again
    # 2 s after a failure), or not at all: the shell tells it the language and the dashboard on its own, with no key
    # press, and sends nothing that would wake a panel or undo the player's Off.
    for name, late in (("front-late-service", 1.0), ("front-absent-service", None)):
        heard, started = [], []

        def answer(service, message, heard=heard):
            heard.append((message.get("op"), message.get("language")))
            service.push({"ok": True, "off": True, "level": 6})

        path = shell.work / f"{name}.sock"

        def start(path=path, answer=answer, started=started):
            started.append(Service(path, [[], [], [], []], answer))
        timer = threading.Timer(late, start) if late is not None else None
        if timer:
            timer.start()
        try:
            output = shell.run(name, "frontdisplay.qml", {"dashboard": True, "steps": [{"wait": 7000}]},
                               settings="[interface]\nlanguage=es\n", env={"MUN_DISPLAYD_SOCKET": str(path)},
                               timeout=40)
        finally:
            if timer:
                timer.cancel()
            for service in started:
                service.close()
        ops = [op for op, _ in heard]
        checks.expect(name, "the scene ran to its end, the shell never waiting on the service", "FRONT done" in output,
                      output[-2000:])
        if late is None:
            checks.expect(name, "nothing heard where there is no service", heard == [], heard)
            continue
        checks.expect(name, "the dashboard told once the service is there, the language before it, with no key press",
                      ops.count("dashboard") == 1 and ("language", "es") in heard
                      and heard.index(("language", "es")) < heard.index(("dashboard", None)), heard)
        checks.expect(name, "no activity, enable, level or off: a panel the player turned off stays off",
                      not set(ops) & {"activity", "enable", "level", "off"}, heard)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("binary", type=Path)
    parser.add_argument("--work", type=Path, help="keep the scenes, logs, grabs and report here")
    parser.add_argument("--platform", choices=("offscreen", "eglfs"), default="offscreen",
                        help="offscreen with the software renderer (default), or eglfs: a board's display and GPU, "
                             "with the console's shell service stopped first")
    parser.add_argument("--only", choices=("card", "cue", "frames", "surfaces", "presence", "world", "memory", "boot", "home", "settings", "stage",
                                           "motion", "paths"),
                        action="append")
    parser.add_argument("--timing", choices=("check", "record"), default="check",
                        help="judge how long things take (check, the default, on a steady machine), or measure and "
                             "record them without judging (record: a busy builder); what happens is always judged")
    args = parser.parse_args(argv)
    binary = args.binary.resolve()
    if not os.access(binary, os.X_OK):
        print(f"{binary} is not an executable", file=sys.stderr)
        return 2
    work = args.work.resolve() if args.work else Path(tempfile.mkdtemp(prefix="mun-shell-behaviour."))
    if work.exists() and any(work.iterdir()):
        print(f"{work} is not empty", file=sys.stderr)
        return 2
    work.mkdir(parents=True, exist_ok=True)
    exports, packages = work / "exports", work / "packages"
    exports.mkdir()
    packages.mkdir()
    shell, checks, report = Shell(binary, work, args.platform), Checks(), {}
    checks.timing = args.timing
    only = set(args.only or ("card", "cue", "frames", "surfaces", "presence", "world", "memory", "boot", "home", "settings", "stage", "motion",
                             "paths"))
    try:
        if "card" in only:
            print("MUN Shell behaviour: the card object")
            card_cases(shell, checks, exports, packages)
        if "cue" in only:
            print("MUN Shell behaviour: the insertion cue")
            cue_cases(shell, checks, exports, packages)
        if "frames" in only:
            print("MUN Shell behaviour: the longest line from a service")
            frame_cases(shell, checks, exports, packages)
            library_part_cases(shell, checks)
        if "surfaces" in only:
            print("MUN Shell behaviour: the dressed surfaces' contrast")
            surface_cases(shell, checks, exports, packages, report)
        if "presence" in only:
            print("MUN Shell behaviour: presence (phases, reasons, what waits)")
            presence_cases(shell, checks, exports, packages)
        if "world" in only:
            print("MUN Shell behaviour: the world")
            world_cases(shell, checks, exports, packages)
        if "memory" in only:
            print("MUN Shell behaviour: the world's memory at 1080p and 1440p")
            memory_cases(shell, checks, exports, packages, report)
        if "boot" in only:
            print("MUN Shell behaviour: the start-up, as a boot plays it")
            boot_cases(shell, checks, report)
        if "home" in only:
            # The same moments three ways, each required: the previous design
            # on the software renderer, kept as the reference it is compared
            # with; the orbital design on the software renderer, as the
            # virtual console draws it; and the orbital design through
            # OpenGL, as a console with a GPU draws it (an X server of its
            # own here, a board's display and GPU there). A way that cannot
            # run fails: it does not count as passed.
            print("MUN Shell behaviour: Home, as a player meets it (the previous design, software renderer)")
            home_cases(shell, checks, exports, packages, report)
            for tag, api, title in (("orbital-sw", "software", "the orbital design, software renderer"),
                                    ("orbital-gl", "opengl", "the orbital design, OpenGL")):
                print(f"MUN Shell behaviour: Home, as a player meets it ({title})")
                folder = work / tag
                (folder / "exports").mkdir(parents=True)
                (folder / "packages").mkdir()
                checks.tag = tag + "/"
                try:
                    if api == "software" or args.platform == "eglfs":
                        home_cases(Shell(binary, folder, args.platform), checks, folder / "exports", folder / "packages",
                                   report.setdefault(tag, {}), design="orbital", api=api)
                    else:
                        with Xvfb() as server:
                            if server is None:
                                checks.expect("home", "Xvfb gives the OpenGL way a display (it is required)", False,
                                              "Xvfb is not installed: Home in the orbital design through OpenGL was not run")
                            else:
                                home_cases(Shell(binary, folder, args.platform), checks, folder / "exports",
                                           folder / "packages", report.setdefault(tag, {}), design="orbital", api=api,
                                           display=server.display)
                finally:
                    checks.tag = ""
        if "settings" in only:
            print("MUN Shell behaviour: the player's settings file")
            settings_cases(shell, checks)
            print("MUN Shell behaviour: what the shell tells the front display")
            front_display_cases(shell, checks)
        if "stage" in only:
            print("MUN Shell behaviour: the stage of the interface to come")
            stage_cases(shell, checks, exports)
        if "motion" in only:
            print("MUN Shell behaviour: the Shape motion player (draft)")
            motion_cases(shell, checks, exports, packages, report)
        if "paths" in only:
            print("MUN Shell behaviour: the software and OpenGL drawing paths")
            paths_cases(shell, checks, report)
        report["durations"] = {"timing": checks.timing, "recorded": checks.timings}
        (work / "report.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        for folder in checks.failing:
            log = work / folder / "output.log"
            if log.exists():
                # The start-up's whole run: what it did first is what explains its end.
                kept = 400 if folder.startswith("boot-") else 40
                print(f"--- {folder}: the shell's output (last {kept} lines)")
                print("\n".join(log.read_text(encoding="utf-8").splitlines()[-kept:]))
    finally:
        if not args.work:
            shutil.rmtree(work, ignore_errors=True)
    outside = sum(not t["within"] for t in checks.timings)
    print(f"MUN Shell behaviour: {checks.passed} passed, {checks.failed} failed"
          + (f", {checks.skipped} skipped" if checks.skipped else "")
          + (f"; {len(checks.timings)} durations recorded, {outside} outside their bounds (not judged here)"
             if checks.timing == "record" else ""))
    return 1 if checks.failed else 0


if __name__ == "__main__":
    sys.exit(main())
