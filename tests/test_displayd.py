"""The front display's service (services/mun-displayd): the contrast ceiling,
scoped scenes and the player's Off, preferences, recovery after a device
error, panel care, the control socket, a game's session: its frames
under the same rules and its endpoint (`mun-display/1`, games.py), and the
console's own moments: the start-up's scene until the dashboard, the
greeting once a boot (its welcome up for welcome_for seconds, then dark),
care's sweep when nothing is played, the sleep sweep across a dark panel,
and scenes the console does not carry; a game played, the launcher's word
whatever the game may draw, which keeps both sweeps away, also across a
restart; and the console's language, which picks each scene's file and is
kept for the next start.

Expected values come from the service's contract (its README and the
docstring of displayd.py): contrast 1..20; dimming from dim_after (30 s)
over dim_ramp (10 s) down to dim_contrast (6) or the player's level if it is
lower; dark at off_after (120 s). The locked-controller model follows the
SSD1362 sheet: a locked command interface (FDh 16h) ignores every command
but FDh 12h."""
import errno
import hashlib
import importlib.util
import json
import os
import re
import shutil
import selectors
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "services" / "mun-displayd"
sys.path.insert(0, str(SERVICE))

from display_fixture import connect_control  # noqa: E402
import journal  # noqa: E402
import panel  # noqa: E402
from panel import H, PIXELS, W, Care, DeviceError, Panel, frame_of, levels, pack  # noqa: E402
import games  # noqa: E402
import control  # noqa: E402
from control import dispatch, may_manage_sessions  # noqa: E402
from player import BOOT_SCENES, GOODBYE, GOODBYE_SCOPE, GREETING, Player  # noqa: E402
from policy import POLICY, parse_policy, validate  # noqa: E402
from scenes import SCENE_MAX, MissingScene, load_scene  # noqa: E402
from preferences import Preferences, Remembered  # noqa: E402

journal.log = lambda *words: None  # the journal lines are not under test here


def solid(level):
    return frame_of(bytes([level]) * PIXELS)


def scene(*frames):
    return b"".join(frames)


class Bus:
    """A device standing for the panel: records 9-bit command words and 8-bit data, and models the lock.
    `fail` lists write numbers (from 1) that raise EIO; `short` lists those that take half their bytes."""

    chunk = 4096 // 9 * 9

    def __init__(self, locked=False, lit=False, fail=(), short=()):
        self.locked, self.lit, self.fail, self.short = locked, lit, set(fail), set(short)
        self.width, self.count, self.commands, self.data = 9, 0, [], bytearray()

    def bits(self, n):
        self.width = n

    def write(self, data):
        self.count += 1
        if self.count in self.fail:
            raise OSError(errno.EIO, "EIO")
        if self.count in self.short:
            return len(data) // 2
        if self.width == 8:
            self.data += data
            return len(data)
        words = list(struct.unpack("<%dH" % (len(data) // 2), data))
        self.commands.append(words)
        for i, word in enumerate(words):
            if self.locked:
                if word == 0xFD and words[i + 1:i + 2] == [0x12]:
                    self.locked = False
                continue
            if word == 0xAE:
                self.lit = False
            elif word == 0xAF:
                self.lit = True
        return len(data)

    def contrasts(self):
        out = []
        for words in self.commands:
            for i, word in enumerate(words[:-1]):
                if word == 0x81:
                    out.append(words[i + 1])
        return out

    def close(self):
        pass


class Scenes:
    """A scene directory: `loading` (4 frames), `still` (one frame), `stars` (the saver, 2 frames)."""

    def __init__(self, case):
        self.dir = tempfile.mkdtemp()
        case.addCleanup(shutil.rmtree, self.dir)
        self.write("loading", scene(solid(3), solid(5), solid(7), solid(9)))
        self.write("still", solid(4))
        self.write("stars", scene(solid(1), solid(2)))

    def write(self, name, data):
        Path(self.dir, name + ".bin").write_bytes(data)


def player(case, bus=None, preferences=None, **options):
    """A player on a recording bus. `boot_marker`, `game_marker` and `language_file`, when given, go to the player;
    the other options are the policy's."""
    markers = {name: options.pop(name) for name in ("boot_marker", "game_marker", "language_file") if name in options}
    p = validate(dict(POLICY, **options))
    bus = bus or Bus()
    pl = Player(Panel(bus, p["contrast"]), Scenes(case).dir, p, preferences or Remembered(p["contrast"]),
                sleep=lambda seconds: None, **markers)
    pl.panel.off()
    return pl, bus


def drive(pl, start, end):
    """The service's loop (control.Loop) from `start` to `end`: let the player act, then wait what it asks.
    Every frame the panel took, in order, each once."""
    now, seen = start, []
    while True:
        pl.tick(now)
        if pl.shown is not None and (not seen or seen[-1] != pl.shown):
            seen.append(pl.shown)
        if now >= end:
            return seen
        now = min(end, now + max(pl.timeout(now), 1e-6))


class Pace(unittest.TestCase):
    """A scene's frames are due one every 1 / panel.FPS, whether it is played or held."""

    def test_a_held_scene_shows_every_frame_on_time_as_a_played_one_does(self):
        # `loading` has 4 frames: the last is due at 3 / FPS. The loop is the service's (displayd.py): wait what
        # the player asks, then let it act. A frame skipped because the wait was too long counts as dropped.
        for kind in ("play", "hold"):
            with self.subTest(kind=kind):
                pl, _ = player(self)
                t = 100.0
                getattr(pl, kind)("loading", "boot", t)
                content, now = pl.content, t
                while now < t + 3 / panel.FPS + 0.005:
                    now += max(pl.timeout(now), 1e-6)
                    pl.tick(now)
                self.assertEqual((content.index, content.dropped), (3, 0))


class Ceiling(unittest.TestCase):
    """nothing past contrast 20 reaches the panel, by any path."""

    def test_the_panel_refuses_a_code_past_the_ceiling_before_writing(self):
        for value in (0, 21, 42, 47, True, 12.0):
            with self.assertRaises(ValueError, msg=value):
                panel.check_contrast(value)
            with self.assertRaises(ValueError):
                Panel(Bus(), value)
        bus = Bus()
        p = Panel(bus, 12)
        with self.assertRaises(ValueError):
            p.wake(solid(5), 21)
        with self.assertRaises(ValueError):
            p.set_contrast(42)
        self.assertEqual(bus.commands, [], "a refused contrast wrote nothing")

    def test_the_policy_refuses_a_level_past_the_ceiling(self):
        for item in ("contrast=21", "contrast=42", "dim_contrast=21", "contrast=0"):
            with self.assertRaises(ValueError, msg=item):
                parse_policy(item)
        for level in (6, 12, 20):
            self.assertEqual(parse_policy("contrast=%d" % level)["contrast"], level)

    def test_live_level_changes_stop_at_the_ceiling(self):
        pl, bus = player(self)
        t = 1000.0
        pl.play("loading", "s", t, loops=100)
        for value in (6, 12, 20, 21, 42, 0):
            try:
                pl.set_level(value, t)
            except ValueError:
                pass
        # The first 12 is the initialisation's; then one 81h per accepted change.
        self.assertEqual(bus.contrasts(), [12, 6, 12, 20])
        self.assertEqual(pl.level, 20)


class Dimming(unittest.TestCase):
    """idle dims to 6 (or the player's lower level) and never brightens the panel."""

    def test_each_level_dims_to_six_by_forty_seconds_and_goes_dark_at_120(self):
        for base in (6, 12, 20):
            pl, bus = player(self, contrast=base, saver="")
            t = 500.0
            pl.hold("still", "s", t)
            seen = {}
            for delta in (0, 29, 30, 35, 40, 60, 119, 120):
                pl.tick(t + delta)
                seen[delta] = pl.panel.contrast if pl.panel.state == "on" else pl.panel.state
            self.assertEqual(seen[0], base)
            self.assertEqual(seen[29], base)
            self.assertEqual(seen[40], 6)
            self.assertEqual(seen[119], 6)
            self.assertEqual(seen[120], "off")
            sent = bus.contrasts()
            self.assertTrue(all(b <= a for a, b in zip(sent, sent[1:])), "never brighter while idle: %s" % sent)
            self.assertTrue(all(6 <= c <= base for c in sent), sent)

    def test_a_level_below_the_dim_level_is_never_raised(self):
        pl, bus = player(self, contrast=3, saver="")
        t = 10.0
        pl.hold("still", "s", t)
        for delta in (0, 35, 45, 100):
            pl.tick(t + delta)
        self.assertEqual(set(bus.contrasts()), {3})


class Scopes(unittest.TestCase):
    """a system scene ends with clear and its scope; Off belongs to the player."""

    def test_no_request_takes_or_ends_a_game_sessions_frames(self):
        pl, _ = player(self)
        for request in ({"op": "play", "scene": "loading", "scope": "game:s1"},
                        {"op": "hold", "scene": "still", "scope": "game:s1"}, {"op": "clear", "scope": "game:s1"}):
            self.assertEqual(dispatch(pl, request, 100.0)["error"]["code"], "bad_value", request)
        self.assertTrue(dispatch(pl, {"op": "play", "scene": "loading", "scope": "launch-1"}, 100.0)["ok"])

    def test_only_the_launcher_opens_and_closes_sessions(self):
        # Root (the launcher), or the service's own user; the shell, also in the socket's group, is another uid.
        self.assertTrue(may_manage_sessions(0))
        self.assertTrue(may_manage_sessions(os.getuid()))
        self.assertFalse(may_manage_sessions(os.getuid() + 1 if os.getuid() else 1))
        self.assertFalse(may_manage_sessions(-1), "a peer that cannot be read is refused")

    def test_two_launches_each_clearing_their_own_loading_scene(self):
        pl, bus = player(self)
        t = 100.0
        self.assertTrue(pl.play("loading", "launch-1", t, loops=100)["shown"])
        self.assertTrue(pl.clear("launch-1", t + 4)["cleared"])
        self.assertEqual(pl.panel.state, "off")
        self.assertTrue(pl.play("loading", "launch-2", t + 10, loops=100)["shown"])
        self.assertEqual(pl.panel.state, "on")
        self.assertTrue(bus.lit)

    def test_a_late_clear_from_an_earlier_launch_leaves_the_next_one_alone(self):
        pl, _ = player(self)
        t = 100.0
        pl.play("loading", "launch-1", t, loops=100)
        pl.play("loading", "launch-2", t + 1, loops=100)
        self.assertFalse(pl.clear("launch-1", t + 2)["cleared"])
        self.assertEqual(pl.content.scope, "launch-2")
        self.assertEqual(pl.panel.state, "on")

    def test_the_players_off_wins_until_they_enable_the_display(self):
        pl, bus = player(self)
        t = 100.0
        pl.play("loading", "launch-1", t, loops=100)
        self.assertEqual(pl.user_off(t + 1), {"kept": "kept"})
        self.assertFalse(bus.lit)
        self.assertEqual(pl.play("loading", "launch-2", t + 2), {"shown": False, "why": "off"})
        self.assertFalse(pl.clear("launch-2", t + 3)["cleared"])
        pl.enable(t + 4)
        self.assertTrue(pl.play("loading", "launch-2", t + 5)["shown"])

    def test_scenes_after_the_idle_deadline_wait_for_a_trusted_action(self):
        pl, _ = player(self, saver="")
        t = 100.0
        pl.play("loading", "dash", t)
        pl.tick(t + 1)  # the scene ended: dark, the clock still runs
        self.assertEqual(pl.play("loading", "dash", t + 140)["why"], "asleep")
        pl.note_activity(t + 141)
        self.assertTrue(pl.play("loading", "dash", t + 142)["shown"])

    def test_bad_requests_are_refused_before_touching_the_panel(self):
        pl, bus = player(self)
        before = list(bus.commands)
        for call in (lambda: pl.play("../etc/passwd", "s", 1.0),
                     lambda: pl.play("loading", "bad scope", 1.0), lambda: pl.play("loading", "s", 1.0, loops=0),
                     lambda: pl.play("loading", "s", 1.0, loops=101), lambda: pl.clear("", 1.0),
                     lambda: pl.set_level("12", 1.0)):
            with self.assertRaises(ValueError):
                call()
        self.assertEqual(bus.commands, before)


class Kept(unittest.TestCase):
    """preferences are read before anything is lit, and a reply never claims more than was kept."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "state").mkdir()
        (self.dir / "run").mkdir()

    def preferences(self):
        return Preferences(str(self.dir / "state" / "preferences.json"), str(self.dir / "run" / "off"), 12)

    def readonly(self, folder):
        folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(folder.chmod, stat.S_IRWXU)
        if os.access(folder, os.W_OK):
            self.skipTest("this user can write to a read-only folder (root)")

    def test_an_off_and_a_level_survive_a_restart(self):
        pl, _ = player(self, preferences=self.preferences())
        pl.set_level(20, 1.0)
        self.assertEqual(pl.user_off(2.0), {"kept": "kept"})
        again, bus = player(self, preferences=self.preferences())
        self.assertTrue(again.off)
        self.assertEqual(again.level, 20)
        self.assertEqual(again.play("loading", "s", 3.0), {"shown": False, "why": "off"})
        self.assertFalse(bus.lit)
        self.assertNotIn([0xAF], bus.commands)

    def test_an_off_the_disk_cannot_take_holds_until_the_next_boot_and_says_so(self):
        self.readonly(self.dir / "state")
        pl, _ = player(self, preferences=self.preferences())
        self.assertEqual(pl.user_off(1.0), {"kept": "this_boot"})
        self.assertEqual(pl.status(1.0)["kept"], "this_boot")
        again, _ = player(self, preferences=self.preferences())
        self.assertTrue(again.off, "a restart in the same boot finds the Off")

    def test_an_off_nothing_could_take_is_reported_as_not_kept(self):
        self.readonly(self.dir / "state")
        self.readonly(self.dir / "run")
        pl, bus = player(self, preferences=self.preferences())
        self.assertEqual(pl.user_off(1.0), {"kept": "not_kept"})
        self.assertTrue(pl.off)
        self.assertFalse(pl.play("loading", "s", 2.0)["shown"], "this process still honours it")

    def test_preferences_that_cannot_be_read_keep_the_display_dark_until_enabled(self):
        (self.dir / "state" / "preferences.json").write_text("{not json")
        pl, bus = player(self, preferences=self.preferences())
        self.assertEqual(pl.status(0.0)["preferences"], "unknown")
        self.assertEqual(pl.play("loading", "s", 1.0), {"shown": False, "why": "preferences_unknown"})
        self.assertFalse(bus.lit)
        self.assertEqual(pl.enable(2.0), {"kept": "kept"})
        self.assertTrue(pl.play("loading", "s", 3.0)["shown"])
        self.assertEqual(json.loads((self.dir / "state" / "preferences.json").read_text()),
                         {"v": 1, "off": False, "contrast": 12})

    def test_a_file_past_the_ceiling_is_not_believed(self):
        (self.dir / "state" / "preferences.json").write_text('{"v": 1, "off": false, "contrast": 42}')
        loaded = self.preferences().load()
        self.assertFalse(loaded["known"])
        self.assertEqual(loaded["contrast"], 12)

    def test_enabling_when_the_off_marker_cannot_be_removed_is_not_kept(self):
        prefs = self.preferences()
        pl, _ = player(self, preferences=prefs)
        pl.user_off(1.0)
        self.readonly(self.dir / "run")
        self.assertEqual(pl.enable(2.0), {"kept": "not_kept"})


class Recovery(unittest.TestCase):
    """after a device error the service says the state is unknown, and only a whole unlock-and-AEh makes
    it dark again."""

    def test_a_locked_panel_whose_first_write_fails_is_unlocked_by_the_recovery(self):
        bus = Bus(locked=True, lit=True, fail={1})
        p = validate(dict(POLICY))
        pl = Player(Panel(bus, 12), Scenes(self).dir, p, sleep=lambda s: None)
        with self.assertRaises(DeviceError):
            pl.panel.off()
        self.assertEqual(pl.panel.state, "unknown")
        self.assertTrue(pl.fail(DeviceError("first write")))
        self.assertEqual(pl.panel.state, "off")
        self.assertFalse(bus.lit, "the recovery's AEh reached an unlocked controller")
        self.assertEqual(bus.commands[-1], [0xFD, 0x12, 0xAE])

    def test_a_short_frame_write_stops_playback_and_recovers_dark(self):
        pl, bus = player(self)
        pl.play("loading", "s", 1.0, loops=100)
        bus.short = {bus.count + 3}  # inside the next frame's data
        with self.assertRaises(DeviceError):
            pl.tick(1.2)
        self.assertEqual(pl.panel.state, "unknown")
        self.assertTrue(pl.fail(DeviceError("short")))
        self.assertIsNone(pl.content)
        self.assertEqual((pl.panel.state, bus.lit), ("off", False))

    def test_a_device_that_keeps_failing_is_left_unknown_not_off(self):
        pl, bus = player(self)
        pl.play("loading", "s", 1.0)
        bus.fail = set(range(bus.count + 1, bus.count + 100))
        self.assertFalse(pl.fail(DeviceError("gone")))
        self.assertEqual(pl.panel.state, "unknown")
        self.assertEqual(pl.status(2.0)["display"], "unknown")


class Protection(unittest.TestCase):
    """Panel care: static images, static regions, alternating bright pixels."""

    def icon_frames(self, alternate):
        for i in range(121):  # 60 s at one sample every 0.5 s
            pixels = bytearray(PIXELS)
            for row in range(8):
                pixels[W * row:W * row + 16] = bytes([15 - (i % 2 if alternate else 0)]) * 16
            pixels[-1] = i % 2  # something else changes, so the whole frame is never static
            yield frame_of(pixels), i * 0.5

    def test_an_icon_alternating_between_14_and_15_is_a_static_region(self):
        for alternate in (False, True):
            care = Care(validate({}))
            for frame, t in self.icon_frames(alternate):
                care.sample(frame, t)
            self.assertEqual(care.count, 16 * 8, "alternate=%s" % alternate)
            self.assertFalse(care.static_image(60.0))

    def test_a_moving_sprite_and_a_fading_trail_are_not(self):
        care = Care(validate({}))
        for i in range(121):
            pixels = bytearray(PIXELS)
            x = i % (W - 16)  # one pixel a sample: each column is covered 16 samples, 8 s < region_after
            for row in range(8):
                pixels[W * row + x:W * row + x + 16] = bytes([15]) * 16
            # A trail: 64 pixels that fade one level a sample from 15, then start again.
            pixels[W * 40:W * 40 + 64] = bytes([15 - i % 16]) * 64
            care.sample(frame_of(pixels), i * 0.5)
        self.assertEqual(care.count, 0)

    def test_a_static_region_is_dimmed_on_the_panel(self):
        pl, bus = player(self, saver="")
        t = 10.0
        pixels = bytearray(PIXELS)
        pixels[0:64] = bytes([14]) * 64
        moving = frame_of(bytes(pixels[:-1]) + b"\x01")  # the last pixel blinks: the frame is never static
        Path(pl.scenes, "icon.bin").write_bytes(scene(*[frame_of(pixels), moving] * 30))
        pl.play("icon", "s", t, loops=100)
        step = 0.0
        while step < 25:
            pl.tick(t + step)
            step += 0.25
        self.assertGreaterEqual(pl.care.count, 64)
        shown = levels(pl.shown)
        self.assertEqual(max(shown[0:66]), 7, "level 14 dimmed by 0.5 (region_dim), shifted at most one pixel")

    def test_a_static_image_gives_way_to_the_saver_and_the_deadline_still_holds(self):
        pl, _ = player(self)
        t = 10.0
        pl.hold("still", "s", t)
        step = 0.0
        while step < 11:
            pl.tick(t + step)
            step += 0.5
        self.assertEqual(pl.content.kind, "saver")
        pl.tick(t + 120)
        self.assertEqual(pl.panel.state, "off")


class Frames(unittest.TestCase):

    def test_pack_matches_a_bit_by_bit_reference(self):
        data = bytes(range(16))
        bits = "".join("1" + format(b, "08b") for b in data)
        self.assertEqual(pack(data), int(bits, 2).to_bytes(len(bits) // 8, "big"))

    def test_every_grey_level_reaches_the_wire_as_it_was_drawn(self):
        pixels = bytes((x // 16 + y) % 16 for y in range(H) for x in range(W))
        for contrast in (6, 12, 20):
            bus = Bus()
            Panel(bus, contrast).wake(frame_of(pixels), contrast)
            decoded = bytearray()
            for i in range(0, len(bus.data), 9):
                block = int.from_bytes(bus.data[i:i + 9], "big")
                for shift in range(63, -1, -9):
                    word = (block >> shift) & 511
                    self.assertTrue(word & 256, "D/C# set on every data word")
                    decoded += bytes(((word >> 4) & 15, word & 15))
            self.assertEqual(bytes(decoded), pixels)
            self.assertEqual(len(set(decoded)), 16)
            self.assertEqual(bus.contrasts(), [contrast])
            self.assertEqual(bus.commands[-1], [0xAF], "lit only after the frame is written")


def picture(level):
    """A game's frame: every pixel at `level`."""
    return solid(level)


class Restart(unittest.TestCase):

    def test_sockets_an_earlier_run_left_are_removed_when_the_service_starts(self):
        # The runtime directory outlives a restart (mun-displayd.service, RuntimeDirectoryPreserve=yes); no session
        # does, so its socket is no one's.
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory, True)
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(str(directory / "s1.sock"))
        stale.close()
        (directory / "notes.txt").write_text("x")
        pl, _ = player(self)
        games.Games(pl, str(directory), selectors.DefaultSelector())
        self.assertEqual(sorted(p.name for p in directory.iterdir()), ["notes.txt"])


class Endpoints(unittest.TestCase):

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(socket, "SO_PEERCRED"),
                         "SOCK_SEQPACKET endpoints and SO_PEERCRED are Linux")
    def test_a_connection_that_fails_on_the_way_in_costs_the_service_nothing(self):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory, True)
        pl, _ = player(self)
        g = games.Games(pl, str(directory), selectors.DefaultSelector())
        g.open("s1", os.getuid(), 100.0)
        endpoint, real = g.endpoint, g.endpoint.listener

        def aborted():
            raise ConnectionAbortedError(errno.ECONNABORTED, "Software caused connection abort")

        class Half:
            closed = False

            def getsockopt(self, *args):
                raise OSError(errno.ENOTCONN, "Transport endpoint is not connected")

            def close(self):
                self.closed = True
        half = Half()
        try:
            for listener in (types.SimpleNamespace(accept=aborted), types.SimpleNamespace(accept=lambda: (half, None))):
                endpoint.listener = listener
                g._accept(endpoint)   # raises nothing: the service's loop goes on
                self.assertIsNone(endpoint.conn)
        finally:
            endpoint.listener = real
        self.assertTrue(half.closed, "a connection that cannot be read is closed")
        self.assertTrue(g.close("s1", 101.0))

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(socket, "SO_PEERCRED"),
                         "SOCK_SEQPACKET endpoints and SO_PEERCRED are Linux")
    def test_clears_and_frames_read_in_one_turn_reach_the_panel_once(self):
        # The endpoint as a game reaches it: what one turn of the loop reads (games.READS_PER_TURN datagrams at
        # one time) is drawn at the rate the hello gave, the newest at its slot.
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory, True)
        sel = selectors.DefaultSelector()
        self.addCleanup(sel.close)
        pl, bus = player(self)
        g = games.Games(pl, str(directory), sel)
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(conn.close)
        conn.settimeout(5)

        def turn():
            events = sel.select(5)
            self.assertTrue(events)
            now = time.monotonic()
            for key, _ in events:
                g.event(key, now)
            pl.tick(now)
            return now

        conn.connect(g.open("s1", os.getuid(), time.monotonic())["socket"])
        turn()
        conn.send(games.message(games.HELLO))
        turn()
        reply = conn.recv(64)
        self.assertEqual(reply, games.HELLO_REPLY)
        written = []
        pl.panel.frame = lambda frame, send=pl.panel.frame: (written.append(frame), send(frame))[1]
        before = len(bus.commands)
        for level in (1, 2, 3, 4):
            conn.send(games.message(games.CLEAR))
            conn.send(games.message(games.FRAME_KIND, picture(level)))
        now = turn()
        self.assertEqual((pl.session.received, g.endpoint.refused), (4, 0), "all read in that turn")
        self.assertEqual((written, lit(bus, before)), ([picture(1)], 1))
        drive(pl, now, now + 2 / reply[games.HEADER.size + 5])
        self.assertEqual((pl.shown, lit(bus, before)), (picture(4), 2))
        g.close_all(time.monotonic())


class GameSession(unittest.TestCase):
    """A session's frames under the player's rules (player.py's docstring; decisions of 15 December: the
    panel is the game's while it sends frames, under the player's Off and care; after it, what the system
    has then, nothing of the start-up played again)."""

    def test_only_the_open_sessions_frames_are_shown_and_the_newest_wins(self):
        pl, _ = player(self)
        self.assertFalse(pl.game_frame("s1", picture(5), 0, 1.0), "no session yet")
        pl.session_open("s1", 1.0)
        self.assertFalse(pl.game_frame("other", picture(5), 0, 1.1))
        self.assertIsNone(pl.content)
        self.assertTrue(pl.game_frame("s1", picture(5), 0, 1.2))
        self.assertEqual((pl.content.kind, pl.shown), ("game", picture(5)))
        pl.game_frame("s1", picture(6), 0, 1.25)
        pl.game_frame("s1", picture(7), 0, 1.26)
        pl.tick(1.3)
        self.assertEqual(pl.shown, picture(7), "the newest frame, not a queue")
        self.assertEqual(pl.panel.contrast, 12, "the player's level; a game has no say in it")

    def test_a_game_sending_faster_than_the_rate_gets_at_most_the_rate_the_newest_each_time(self):
        # The hello gives the rate the panel shows (games.py, panel.FPS a second). A game sending a frame every
        # millisecond wakes the service's loop with each datagram (displayd.py): the panel still takes at most one
        # frame a slot of 1 / FPS, and the one it takes is the newest. Over 0.3 s that is 0.3 * FPS slots, plus the
        # first frame, which is up at once.
        pl, _ = player(self)
        written = []
        pl.panel.frame = lambda frame, send=pl.panel.frame: (written.append(frame), send(frame))[1]
        pl.session_open("s1", 1.0)
        pl.game_frame("s1", picture(1), 0, 1.0)
        for k in range(1, 301):
            now = 1.0 + k / 1000
            pl.game_frame("s1", picture(1 + k % 15), 0, now)
            pl.tick(now)
        self.assertLessEqual(len(written), 1 + int(0.3 * panel.FPS), "%d frames written in 0.3 s" % len(written))
        pl.tick(1.0 + 0.3 + 1 / panel.FPS)
        self.assertEqual(pl.shown, picture(1 + 300 % 15), "the newest frame when its slot came")

    def test_the_session_rate_also_holds_while_the_picture_sweeps_to_sleep(self):
        # During the first 300 ms of the sweep the rightmost pixel still comes from the game. Count
        # changes there as well as transfers, so a drawing hidden by the sweep cannot explain a pass.
        for speed in (30, 60, 120):
            with self.subTest(hz=speed):
                pl, _ = player(self, saver="")
                pl.game("s1", True, 0.0)
                pl.session_open("s1", 0.0)
                pl.game_frame("s1", picture(1), 0, 0.0)
                start, dark = pl.deadlines()
                pl.tick(start - 0.1)
                written = []
                pl.panel.frame = lambda frame, send=pl.panel.frame, out=written: (out.append(frame), send(frame))[1]
                for i in range(1 + int(0.3 * speed)):
                    now = start + 0.001 + i / speed
                    pl.game_frame("s1", picture(2 + i % 12), 0, now)
                    pl.tick(now)
                self.assertTrue(pl.sleeping)
                self.assertGreater(len({frame[-1] & 15 for frame in written}), 1)
                self.assertLessEqual(len(written), 1 + int(0.3 * panel.FPS))
                pl.tick(dark)
                self.assertEqual(pl.panel.state, "off")
                dispatch(pl, {"op": "activity"}, dark + 1)
                self.assertEqual(pl.shown, picture(2 + int(0.3 * speed) % 12))

    def test_a_sleep_sweep_waits_for_the_next_game_slot_but_not_past_expiry(self):
        pl, _ = player(self, saver="")
        pl.session_open("s1", 0.0)
        pl.game_frame("s1", picture(1), 0, 0.0)
        start, _ = pl.deadlines()
        before = start - 0.002
        pl.game_frame("s1", picture(2), 0, before)
        pl.tick(before)
        now = start + 0.001
        pl.tick(now)
        self.assertTrue(pl.sleeping)
        self.assertAlmostEqual(pl.timeout(now), before + 1 / panel.FPS - now)
        pl.game_frame("s1", picture(3), 0.005, now)
        pl.tick(now)
        self.assertAlmostEqual(pl.timeout(now), 0.005)
        pl.tick(now + 0.005)
        self.assertIsNone(pl.shown)

    def test_the_rate_is_the_sessions_a_clear_or_an_expiry_gives_no_new_first_picture(self):
        # The rate is the session's (docs/front-display.md): a game at 60 Hz that clears before each frame, or
        # whose frames expire 5 ms after they come, gets no more pictures than one that only draws: over 0.3 s,
        # 0.3 * FPS slots plus the first picture. The last frame comes at its slot with nothing more sent (the
        # loop wakes for it, drive), and one that expired is not shown again.
        for gap in ("none", "clear", "expiry"):
            with self.subTest(gap=gap):
                pl, _ = player(self)
                written = []
                pl.panel.frame = lambda frame, send=pl.panel.frame, out=written: (out.append(frame), send(frame))[1]
                pl.session_open("s1", 1.0)
                for n in range(19):
                    now = 1.0 + n / 60
                    if gap == "clear":
                        pl.game_clear("s1", now)
                    pl.game_frame("s1", picture(1 + n % 14), 0.005 if gap == "expiry" else 0, now)
                    pl.tick(now)
                    if gap == "expiry" and n < 18:
                        pl.tick(now + 0.010)
                self.assertLessEqual(len(written), 1 + int(0.3 * panel.FPS), "%d pictures in 0.3 s" % len(written))
                drive(pl, 1.3, 1.3 + 2 / panel.FPS)
                if gap == "expiry":
                    self.assertIsNone(pl.shown, "an expired frame stays gone")
                else:
                    self.assertEqual(pl.shown, picture(1 + 18 % 14), "the last frame, with nothing more sent")

    def test_clears_and_frames_in_one_turn_share_one_slot_and_light_the_panel_once_a_slot(self):
        # The service reads up to games.READS_PER_TURN datagrams a turn, all at the same time. Four clear-then-draw
        # pairs: the first picture is up at once and goes with the next clear; the others wait for the next slot,
        # where the newest alone is drawn. The panel is lit once for each: twice, not once a pair.
        pl, bus = player(self)
        written = []
        pl.panel.frame = lambda frame, send=pl.panel.frame: (written.append(frame), send(frame))[1]
        pl.session_open("s1", 1.0)
        before = len(bus.commands)
        for level in (1, 2, 3, 4):
            pl.game_clear("s1", 1.0)
            pl.game_frame("s1", picture(level), 0, 1.0)
        pl.tick(1.0)
        self.assertEqual((written, lit(bus, before)), ([picture(1)], 1), "one picture in the turn")
        drive(pl, 1.0, 1.0 + 0.9 / panel.FPS)
        self.assertIsNone(pl.shown, "dark until the slot: the clear took the first picture off at once")
        drive(pl, 1.0 + 0.9 / panel.FPS, 1.0 + 2 / panel.FPS)
        self.assertEqual((pl.shown, written), (picture(4), [picture(1), picture(4)]), "the newest at its slot")
        self.assertEqual(lit(bus, before), 2)

    def test_a_picture_waiting_for_its_slot_goes_with_a_clear_or_its_expiry_and_never_comes_back(self):
        for case in ("clear", "expiry"):
            with self.subTest(case):
                pl, bus = player(self)
                pl.session_open("s1", 1.0)
                pl.game_frame("s1", picture(1), 0, 1.0)
                pl.game_clear("s1", 1.005)
                pl.game_frame("s1", picture(2), 0.010 if case == "expiry" else 0, 1.006)   # its slot: 1 + 1 / FPS
                if case == "clear":
                    pl.game_clear("s1", 1.007)
                before = len(bus.commands)
                self.assertEqual(drive(pl, 1.007, 1.5), [])
                self.assertEqual((pl.content, pl.panel.state, lit(bus, before)), (None, "off", 0))
                pl.player_acted(1.6)
                self.assertIsNone(pl.content, "nothing stands to come back")

    def test_a_picture_waiting_for_its_slot_keeps_the_players_off_sleep_and_the_systems_scenes(self):
        # What keeps a game's frame away keeps one waiting for its slot away too; what brings a standing frame
        # back (enable, the player's next action, the end of the scene) brings it back.
        for case in ("off", "sleep", "scene"):
            with self.subTest(case):
                pl, _ = player(self)
                dispatch(pl, {"op": "activity"}, 0.0)
                t = pl.deadlines()[0] - 0.02 if case == "sleep" else 1.0   # its slot comes after sleep starts
                pl.session_open("s1", t)
                pl.game_frame("s1", picture(1), 0, t)
                pl.game_clear("s1", t + 0.005)
                pl.game_frame("s1", picture(2), 0, t + 0.010)
                if case == "off":
                    pl.user_off(t + 0.015)
                elif case == "scene":
                    pl.play("loading", "launch-2", t + 0.015)   # 4 frames
                drive(pl, t + 0.015, t + 0.1)
                self.assertNotEqual(pl.shown, picture(2), "not at its slot")
                if case == "off":
                    pl.enable(t + 0.2)
                elif case == "sleep":
                    pl.player_acted(t + 0.2)
                else:
                    drive(pl, t + 0.1, t + 0.2)
                self.assertEqual((pl.content.kind, pl.shown), ("game", picture(2)))

    def test_after_sleep_the_players_next_action_brings_the_games_standing_frame_back(self):
        # A frame stands until replaced, or until its expiry (docs/front-display.md); the panel's sleep two minutes
        # after the player's last action is care, not a replacement. The game sends nothing more: the player's
        # next action puts its frame up again, unless the frame's expiry passed meanwhile.
        for expiry, back in ((0, True), (5.0, False)):
            with self.subTest(expiry=expiry):
                pl, _ = player(self)
                dispatch(pl, {"op": "activity"}, 0.0)
                pl.session_open("s1", 0.0)
                pl.game_frame("s1", picture(5), expiry, 0.0)
                off_at = pl.deadlines()[1]
                drive(pl, 0.0, off_at + 1)
                self.assertEqual((pl.panel.state, pl.content), ("off", None), "asleep")
                self.assertEqual(dispatch(pl, {"op": "activity"}, off_at + 10)["ok"], True)
                if back:
                    self.assertIsNotNone(pl.content, "the player's action puts the standing frame up again")
                    self.assertEqual((pl.content.kind, pl.shown), ("game", picture(5)))
                else:
                    self.assertIsNone(pl.content, "its expiry passed while the panel slept")

    def test_the_players_off_keeps_frames_away_until_enable(self):
        pl, _ = player(self)
        pl.session_open("s1", 1.0)
        pl.game_frame("s1", picture(5), 0, 1.0)
        pl.user_off(2.0)
        self.assertFalse(pl.game_frame("s1", picture(6), 0, 2.1))
        self.assertEqual((pl.panel.state, pl.content), ("off", None))
        pl.enable(3.0)
        self.assertEqual(pl.shown, picture(6), "the frame standing when the player turns the panel on is up again")
        self.assertTrue(pl.game_frame("s1", picture(7), 0, 3.1))
        pl.tick(3.0 + 4 / panel.FPS)
        self.assertEqual(pl.shown, picture(7), "the next one at its slot")

    def test_a_held_scene_comes_back_on_its_last_frame_when_the_games_frame_goes(self):
        pl, _ = player(self)
        pl.hold("loading", "boot", 1.0)          # 4 frames: 3, 5, 7, 9
        pl.tick(1.0 + 4 / panel.FPS)
        self.assertEqual(pl.shown, solid(9))
        pl.session_open("s1", 2.0)
        pl.game_frame("s1", picture(2), 0, 2.0)
        self.assertEqual(pl.shown, picture(2))
        sent = []
        pl.panel.frame = lambda frame, send=pl.panel.frame: (sent.append(frame), send(frame))[1]
        pl.game_clear("s1", 3.0)
        pl.tick(3.01)
        pl.tick(3.5)
        self.assertEqual((pl.content.kind, pl.content.scope), ("hold", "boot"))
        self.assertEqual(sent, [solid(9)], "its last frame, and none of its frames played again")

    def test_a_scene_the_system_plays_ends_first_then_the_standing_frame_takes_the_panel(self):
        pl, _ = player(self)
        pl.play("loading", "launch-1", 1.0, loops=100)
        pl.session_open("launch-1", 1.0)
        self.assertFalse(pl.game_frame("launch-1", picture(6), 0, 1.1), "the loading scene is not cut")
        self.assertEqual(pl.content.kind, "scene")
        self.assertEqual(pl.clear("launch-1", 1.5), {"cleared": True}, "the game's frame does not wear the launch's scope")
        self.assertEqual((pl.content.kind, pl.shown), ("game", picture(6)))
        self.assertEqual(pl.clear("launch-1", 1.6), {"cleared": False}, "a late clear of the launch leaves the game's frame")

    def test_a_frame_goes_at_its_expiry_and_with_the_session_and_nothing_replays(self):
        pl, _ = player(self)
        pl.session_open("s1", 1.0)
        pl.game_frame("s1", picture(5), 0.5, 1.0)
        pl.tick(1.4)
        self.assertEqual(pl.content.kind, "game")
        pl.tick(1.51)
        self.assertEqual((pl.content, pl.panel.state), (None, "off"), "expired, nothing held: dark")
        pl.game_frame("s1", picture(6), 0, 2.0)
        self.assertEqual(pl.shown, picture(6))
        self.assertTrue(pl.session_close("s1", 3.0))
        self.assertEqual((pl.content, pl.panel.state, pl.session), (None, "off", None))
        self.assertFalse(pl.game_frame("s1", picture(7), 0, 3.1), "a closed session's frames go nowhere")

    def test_a_new_session_ends_the_one_before(self):
        pl, _ = player(self)
        pl.session_open("s1", 1.0)
        pl.game_frame("s1", picture(5), 0, 1.0)
        pl.session_open("s2", 2.0)
        self.assertEqual((pl.content, pl.panel.state), (None, "off"))
        self.assertFalse(pl.game_frame("s1", picture(6), 0, 2.1))
        self.assertTrue(pl.game_frame("s2", picture(7), 0, 2.2))

    def test_sleep_and_the_saver_keep_care_over_a_games_frame(self):
        pl, _ = player(self)
        pl.session_open("s1", 0.0)
        pl.game_frame("s1", picture(5), 0, 0.0)
        for step in range(1, 120):
            pl.tick(step / 10.0)
        self.assertEqual(pl.content.kind, "saver", "an unchanged frame gives way to the saver after static_after")
        self.assertFalse(pl.game_frame("s1", picture(6), 0, 12.0))
        pl.note_activity(12.5)
        self.assertTrue(pl.game_frame("s1", picture(7), 0, 12.6), "after the player's action the game has it again")
        pl.tick(12.6 + 120.0)
        self.assertEqual(pl.panel.state, "off", "no frame moves the sleep deadline")


def console(case, have=("pleaseWait", "startingUp", "mark", "welcome"), **options):
    """A player whose scene directory also holds the console's own scenes named in `have`, each made of frames of
    its own levels (CONSOLE_LEVELS), and no saver: what is shown is what the console asked for."""
    pl, bus = player(case, saver="", **options)
    for name in have:
        Path(pl.scenes, name + ".bin").write_bytes(scene(*(solid(level) for level in CONSOLE_LEVELS[name])))
    return pl, bus


# The Spanish files differ from the English ones in their levels, and pleaseWait.es in its length too (the status
# says a scene's frames, so a test of the process can tell which file it holds).
CONSOLE_LEVELS = {"pleaseWait": (2, 3), "startingUp": (6,), "mark": (10, 11, 12), "welcome": (13, 14),
                  "pleaseWait.es": (4, 5, 7), "welcome.es": (8, 9), "powerOff": (15, 1, 2), "powerOff.es": (3, 4, 5)}


def first_levels(frames):
    return [levels(frame)[0] for frame in frames]


def lit(bus, since=0):
    """How many times the panel was lit (AFh) in the commands from `since`."""
    return sum(words.count(0xAF) for words in bus.commands[since:])


class ConsoleMoments(unittest.TestCase):
    """The console's own scenes (player.py's docstring): the start-up's scene until the dashboard, then the
    greeting once a boot (the mark, then the welcome, up for welcome_for seconds from its first frame, then
    dark), under the idle policy."""

    def test_the_start_up_scene_moves_until_the_dashboard_then_the_mark_then_the_welcome_for_a_while(self):
        pl, bus = console(self)
        t = 100.0
        self.assertEqual(pl.start_up(t), {"shown": True})
        self.assertEqual((pl.content.kind, pl.content.name, pl.content.scope), ("repeat", BOOT_SCENES[0], "boot"))
        # The scene's two frames over and over while the console starts: its animation never stops on a frame.
        self.assertEqual(first_levels(drive(pl, t, t + 20))[:6], [2, 3, 2, 3, 2, 3], "played over and over")
        before = len(bus.commands)
        self.assertEqual(pl.dashboard(t + 25), {"shown": True})
        self.assertEqual((pl.content.name, pl.content.scope), ("mark", "greeting"))
        self.assertNotIn(0xAE, [w for words in bus.commands[before:] for w in words],
                         "the greeting takes the start-up's place without a dark frame between them")
        self.assertEqual(first_levels(drive(pl, t + 25, t + 30)), [10, 11, 12, 13, 14],
                         "the mark, then the welcome, each frame once")
        self.assertEqual((pl.content.kind, pl.content.name, pl.content.scope), ("hold", "welcome", "greeting"))
        self.assertEqual(pl.dashboard(t + 31), {"shown": False, "why": "done"}, "once a boot")
        self.assertEqual(pl.content.name, "welcome")
        # The welcome's first frame follows the mark's three, at panel.FPS; it stays welcome_for seconds from there.
        ends = t + 25 + len(CONSOLE_LEVELS["mark"]) / panel.FPS + POLICY["welcome_for"]
        drive(pl, t + 30, ends - 0.05)
        self.assertEqual((pl.panel.state, pl.content.name), ("on", "welcome"))
        drive(pl, ends - 0.05, ends + 0.05)
        self.assertEqual((pl.content, pl.panel.state), (None, "off"), "then the panel goes dark")
        lit_then = lit(bus)
        drive(pl, ends + 0.05, t + 25 + POLICY["off_after"] - 5)
        self.assertEqual((lit(bus), pl.panel.state), (lit_then, "off"), "and stays dark until the idle deadline")

    def test_a_boot_that_never_reaches_the_dashboard_goes_dark_at_the_idle_deadline(self):
        pl, _ = console(self)
        t = 100.0
        pl.start_up(t)
        pl.tick(t + POLICY["off_after"] - 1)
        self.assertEqual(pl.panel.state, "on")
        pl.tick(t + POLICY["off_after"])
        self.assertEqual(pl.panel.state, "off", "the start-up's scene starts the idle clock, and off_after ends it")
        # A dashboard that comes late still greets: the player has just turned the console on.
        late = t + POLICY["off_after"] + 30
        self.assertEqual(pl.dashboard(late), {"shown": True})
        self.assertEqual((pl.content.name, pl.content.scope), ("mark", "greeting"))
        pl.tick(late + POLICY["off_after"])
        self.assertEqual(pl.panel.state, "off")

    def test_a_late_first_dashboard_leaves_the_game_and_its_farewell_alone(self):
        for moment in ("loading", "loading_only", "frame", "farewell", "active"):
            with self.subTest(moment=moment):
                pl, _ = console(self)
                pl.start_up(100.0)
                if moment in ("active", "loading"):
                    pl.game("s1", True, 101.0)
                if moment in ("loading", "loading_only", "farewell"):
                    name, scope = ("goodGame", "farewell") if moment == "farewell" else ("loading", "s1")
                    Path(pl.scenes, name + ".bin").write_bytes(scene(solid(4), solid(5)))
                    self.assertTrue(pl.play(name, scope, 101.0)["shown"])
                if moment == "frame":
                    pl.session_open("s1", 101.0)
                    pl.clear("boot", 101.0)
                    self.assertTrue(pl.game_frame("s1", picture(6), 0, 101.0))
                keep = None if moment == "active" else pl.content
                clock = pl.activity
                self.assertEqual(pl.dashboard(101.01), {"shown": False, "why": "done"})
                self.assertIs(pl.content, keep)
                self.assertEqual(pl.activity, clock)
                pl.game("s1", False, 102.0)
                pl.session_close("s1", 102.0)
                if pl.content is not None:
                    pl.clear(pl.content.scope, 102.0)
                self.assertEqual(pl.dashboard(103.0), {"shown": False, "why": "done"})
                self.assertIsNone(pl.content)

    def test_without_please_wait_the_start_up_holds_starting_up_and_without_either_nothing(self):
        pl, _ = console(self, have=("startingUp", "mark", "welcome"))
        self.assertEqual(pl.start_up(100.0), {"shown": True})
        self.assertEqual((pl.content.name, pl.content.scope), ("startingUp", "boot"))
        pl, bus = console(self, have=())
        self.assertEqual(pl.start_up(100.0), {"shown": False, "why": "missing"})
        self.assertEqual(pl.dashboard(110.0), {"shown": False, "why": "missing"})
        self.assertEqual((pl.panel.state, lit(bus)), ("off", 0), "nothing was lit")

    def test_a_greeting_without_the_mark_is_the_welcome_alone(self):
        pl, _ = console(self, have=("pleaseWait", "welcome"))
        pl.start_up(100.0)
        self.assertEqual(pl.dashboard(110.0), {"shown": True})
        self.assertEqual((pl.content.kind, pl.content.name, pl.content.scope), ("hold", "welcome", "greeting"))

    def test_a_restart_of_the_service_in_the_same_boot_does_not_bring_the_start_up_back(self):
        run = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, run, True)
        marker = str(run / "greeted")
        pl, _ = console(self, boot_marker=marker)
        pl.start_up(100.0)
        again, _ = console(self, boot_marker=marker)
        self.assertEqual(again.start_up(105.0), {"shown": True}, "a restart before the dashboard: still starting")
        pl.dashboard(110.0)
        self.assertTrue(os.path.exists(marker))
        again, bus = console(self, boot_marker=marker)
        self.assertEqual(again.start_up(120.0), {"shown": False, "why": "done"})
        self.assertEqual(again.dashboard(121.0), {"shown": False, "why": "done"})
        self.assertEqual((again.panel.state, lit(bus)), ("off", 0))

    def test_the_players_off_keeps_the_start_up_and_the_greeting_dark(self):
        pl, bus = console(self, preferences=Remembered(12, off=True))
        self.assertEqual(pl.start_up(100.0), {"shown": False, "why": "off"})
        self.assertEqual(pl.dashboard(110.0), {"shown": False, "why": "off"})
        pl.enable(120.0)
        self.assertIsNone(pl.content, "turning the display on later replays nothing")
        self.assertEqual(pl.dashboard(121.0), {"shown": False, "why": "done"})
        self.assertEqual(lit(bus), 0)


class Welcome(unittest.TestCase):
    """The greeting's welcome stays welcome_for seconds (five to ten; eight by default), then dark."""

    def test_its_policy_key_eight_seconds_by_default_within_five_and_ten(self):
        self.assertEqual(POLICY["welcome_for"], 8.0)
        for good in ("welcome_for=5", "welcome_for=10"):
            self.assertIn(parse_policy(good)["welcome_for"], (5.0, 10.0))
        for bad in ("welcome_for=4.9", "welcome_for=10.1", "welcome_for=0", "welcome_for=nan"):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    parse_policy(bad)

    def test_a_greeting_without_the_mark_counts_the_welcome_from_the_dashboard(self):
        pl, _ = console(self, have=("pleaseWait", "welcome"), welcome_for=5.0)
        pl.start_up(100.0)
        pl.dashboard(110.0)
        drive(pl, 110.0, 114.9)
        self.assertEqual((pl.panel.state, pl.content.name), ("on", "welcome"))
        drive(pl, 114.9, 115.1)
        self.assertEqual((pl.content, pl.panel.state), (None, "off"))

    def test_a_games_frame_that_took_the_welcome_gives_it_back_only_before_its_end(self):
        for gone, back in ((3.0, True), (9.0, False)):
            with self.subTest(gone=gone):
                pl, _ = console(self, have=("welcome",))
                pl.dashboard(100.0)                      # the welcome alone, from 100 to 100 + welcome_for (8 s)
                pl.session_open("s1", 101.0)
                self.assertTrue(pl.game_frame("s1", picture(5), 0, 101.0))
                pl.session_close("s1", 100.0 + gone)
                if back:
                    self.assertEqual((pl.content.name, pl.content.until), ("welcome", 100.0 + POLICY["welcome_for"]))
                    drive(pl, 100.0 + gone, 100.0 + POLICY["welcome_for"] + 0.05)
                self.assertEqual((pl.content, pl.panel.state), (None, "off"))


class SleepSweep(unittest.TestCase):
    """At the idle deadline the sleep sweep ends: over a picture it wipes it to dark (Dimming), and a dark panel
    (the welcome is over) is lit for it alone, once an idle period, then stays dark; never while a game is played,
    during a game's session, under the player's Off or with sleep_sweep 0."""

    LENGTH = panel.sweep_length(POLICY["sweep_time"])   # 1.6 s * (W + 60) / (W + 40) = 1.708 s

    def dark_after_the_welcome(self, **options):
        """A console greeted at D = 100 s whose welcome (alone) has ended: the idle deadline is D + off_after."""
        pl, bus = console(self, have=("welcome",), **options)
        pl.dashboard(100.0)
        drive(pl, 100.0, 100.0 + POLICY["welcome_for"] + 1)
        self.assertEqual(pl.panel.state, "off")
        return pl, bus, 100.0 + POLICY["off_after"]

    def test_at_the_idle_deadline_a_dark_panel_is_swept_once_and_stays_dark(self):
        pl, bus, deadline = self.dark_after_the_welcome()
        before = lit(bus)
        self.assertEqual(drive(pl, 100.0 + POLICY["welcome_for"] + 1, deadline - self.LENGTH - 0.01), [])
        self.assertEqual(lit(bus), before, "dark until the sleep transition begins")
        frames = drive(pl, deadline - self.LENGTH - 0.01, deadline - 0.05)
        self.assertEqual((lit(bus), pl.panel.state), (before + 1, "on"), "lit once, for the sweep")
        xs = PanelCareSweep.columns(frames)
        self.assertTrue(xs and xs == sorted(xs), "left to right: %s" % xs)
        self.assertEqual(pl.activity, 100.0, "the idle clock is not moved by the sweep")
        drive(pl, deadline - 0.05, deadline + 0.05)
        self.assertEqual((pl.content, pl.panel.state), (None, "off"), "dark at the deadline")
        self.assertEqual(drive(pl, deadline + 0.05, deadline + 600), [], "and it stays dark")
        self.assertEqual(lit(bus), before + 1)
        self.assertEqual(pl.play("still", "s", deadline + 601)["why"], "asleep", "asleep until the next action")

    def test_a_new_idle_period_is_swept_again_and_a_deadline_already_past_is_not(self):
        pl, bus, deadline = self.dark_after_the_welcome()
        drive(pl, 100.0 + POLICY["welcome_for"] + 1, deadline + 1)
        self.assertEqual(lit(bus), 2, "the welcome, then the sweep")
        pl.note_activity(deadline + 10)            # the player presses a key: a new idle period
        drive(pl, deadline + 10, deadline + 10 + POLICY["off_after"] + 1)
        self.assertEqual((lit(bus), pl.panel.state), (3, "off"))
        # A game played over the whole transition: when it ends, the deadline is past and nothing is swept.
        start = deadline + 200
        pl.note_activity(start)
        pl.game("s1", True, start)
        drive(pl, start, start + POLICY["off_after"] + 5)
        pl.game("s1", False, start + POLICY["off_after"] + 5)
        drive(pl, start + POLICY["off_after"] + 5, start + POLICY["off_after"] + 60)
        self.assertEqual((lit(bus), pl.panel.state), (3, "off"))

    def test_never_during_a_game_a_session_the_players_off_or_with_sleep_sweep_0(self):
        cases = {"a game played": lambda pl: pl.game("s1", True, 110.0),
                 "a game's session": lambda pl: pl.session_open("s1", 110.0),
                 "the player's Off": lambda pl: pl.user_off(110.0),
                 "sleep_sweep 0": lambda pl: None}
        for name, before in cases.items():
            with self.subTest(name):
                pl, bus, deadline = self.dark_after_the_welcome(**({"sleep_sweep": 0} if name == "sleep_sweep 0" else {}))
                lit_before = lit(bus)
                before(pl)
                drive(pl, 110.0, deadline + 60)
                self.assertEqual((lit(bus), pl.panel.state), (lit_before, "off"))

    def test_nor_after_a_restart_of_the_service_during_a_game(self):
        run = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, run, True)
        pl, _ = console(self, have=(), game_marker=str(run / "game"))
        pl.game("s1", True, 100.0)
        again, bus = console(self, have=(), game_marker=str(run / "game"))   # the same boot's runtime directory
        again.note_activity(110.0)                                          # the idle clock runs in the new run
        drive(again, 110.0, 110.0 + POLICY["off_after"] + 60)
        self.assertEqual((lit(bus), again.panel.state), (0, "off"), "the game is still played: no sweep")
        again.game("s1", False, 300.0)
        again.note_activity(300.0)
        drive(again, 300.0, 300.0 + POLICY["off_after"] + 1)
        self.assertEqual((lit(bus), again.panel.state), (1, "off"), "once it is over, the next deadline sweeps")

    def test_a_picture_swept_to_sleep_is_not_swept_again_once_dark(self):
        pl, bus = player(self, saver="")
        pl.hold("still", "s", 100.0)
        drive(pl, 100.0, 100.0 + POLICY["off_after"] + 60)
        self.assertEqual((lit(bus), pl.panel.state), (1, "off"))


class Language(unittest.TestCase):
    """The console's language, from the shell (`language`): each scene asked for afterwards is SCENE.LANG.bin
    where the console has it, else SCENE.bin; kept in the state directory for the next start."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = str(self.dir / "language")

    def test_the_loader_takes_the_languages_file_where_there_is_one(self):
        folder = Scenes(self).dir
        Path(folder, "loading.es.bin").write_bytes(solid(8))
        self.assertEqual(load_scene(folder, "loading", "es"), solid(8))
        self.assertEqual(load_scene(folder, "loading", "fr"), load_scene(folder, "loading"), "none in French")
        self.assertEqual(load_scene(folder, "still", "es"), solid(4), "a scene without a Spanish file")
        with self.assertRaises(MissingScene):
            load_scene(folder, "nothere", "es")
        for bad in ("ES", "spa", "e", "", "../x", 1):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    load_scene(folder, "loading", bad)
        Path(folder, "still.es.bin").write_bytes(bytes(100))
        with self.assertRaises(ValueError, msg="a broken file in the language is not passed over"):
            load_scene(folder, "still", "es")
        with self.assertRaises(ValueError):
            load_scene(folder, "loading.es")      # a scene's name never carries the language

    def test_scenes_asked_for_after_it_follow_it_and_what_is_up_stays(self):
        pl, _ = console(self, have=("pleaseWait", "pleaseWait.es", "welcome", "welcome.es"))
        pl.start_up(100.0)
        self.assertEqual(pl.content.frames, 2, "English: nothing was said yet")
        self.assertEqual(dispatch(pl, {"op": "language", "language": "es"}, 101.0),
                         {"ok": True, "language": "es", "kept": "not_kept"}, "this player has no file to keep it in")
        self.assertEqual((pl.content.name, pl.content.frames), ("pleaseWait", 2), "what is up stays as it is")
        pl.dashboard(102.0)
        self.assertEqual(first_levels(drive(pl, 102.0, 103.0)), [8, 9], "the greeting in Spanish")
        self.assertTrue(pl.play("loading", "s1", 104.0)["shown"], "a scene without a Spanish file: its own")
        self.assertEqual(pl.content.data, load_scene(pl.scenes, "loading"))
        self.assertEqual(pl.status(104.0)["language"], "es")
        pl.set_language("en", 105.0)
        pl.play("welcome", "w", 105.0)
        self.assertEqual(first_levels(drive(pl, 105.0, 106.0)), [13, 14], "back in English")
        for bad in ({"language": "Spanish"}, {"language": "ES"}, {"language": None}, {}, {"language": 7}):
            with self.subTest(bad):
                self.assertEqual(dispatch(pl, dict(bad, op="language"), 107.0)["error"]["code"], "bad_value")
        self.assertEqual(pl.status(107.0)["language"], "en", "what was refused changed nothing")

    def test_it_is_kept_and_the_next_start_holds_please_wait_in_it(self):
        have = ("pleaseWait", "pleaseWait.es")
        pl, _ = console(self, have=have, language_file=self.file)
        self.assertEqual(pl.set_language("es", 100.0), {"language": "es", "kept": "kept"})
        self.assertEqual(Path(self.file).read_text(), "es\n")
        again, _ = console(self, have=have, language_file=self.file)   # the service starts again, or the next boot
        self.assertEqual(again.status(0.0)["language"], "es", "read back as it starts")
        again.start_up(200.0)
        self.assertEqual(first_levels(drive(again, 200.0, 201.0))[:3], [4, 5, 7], "the start-up in Spanish")
        before = os.stat(self.file).st_mtime_ns
        self.assertEqual(again.set_language("es", 202.0), {"language": "es", "kept": "kept"})
        self.assertEqual(os.stat(self.file).st_mtime_ns, before, "said again at the shell's start: not rewritten")

    def test_a_file_that_cannot_be_read_or_written_never_keeps_the_display_dark(self):
        have = ("pleaseWait", "pleaseWait.es")
        Path(self.file).write_bytes(b"\xff\xfe")
        pl, bus = console(self, have=have, language_file=self.file)
        self.assertIsNone(pl.status(0.0)["language"])
        self.assertEqual(pl.start_up(100.0), {"shown": True})
        self.assertEqual(pl.content.frames, 2, "the scenes in their own files")
        folder = self.dir / "readonly"
        folder.mkdir()
        folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(folder.chmod, stat.S_IRWXU)
        if os.access(folder, os.W_OK):
            self.skipTest("this user can write to a read-only folder (root)")
        pl, _ = console(self, have=have, language_file=str(folder / "language"))
        self.assertEqual(pl.set_language("es", 100.0), {"language": "es", "kept": "not_kept"})
        self.assertEqual(pl.start_up(101.0), {"shown": True})
        self.assertEqual(pl.content.frames, 3, "followed in this run all the same")


class ConsoleReset(unittest.TestCase):
    """Settings › System › Reset console (services/mun-reset) brings the display back to its first start: lit, at
    the normal level, the start-up's scene from its own file, whatever the player had set."""

    def test_after_a_reset_the_display_starts_as_it_did_the_first_time(self):
        sys.path.insert(0, str(ROOT / "services" / "mun-reset"))
        self.addCleanup(sys.path.remove, str(ROOT / "services" / "mun-reset"))
        import reset
        from preferences import keep_language, read_language
        shipped = ROOT / "services" / "mun-displayd" / "scenes"
        english = (shipped / "pleaseWait.bin").read_bytes()
        self.assertNotEqual(english, (shipped / "pleaseWait.es.bin").read_bytes())
        for off, level in ((True, 6), (False, 20)):
            with self.subTest(off=off, level=level):
                root = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, root, True)
                state, run = root / "var/lib/mun/display", root / "run/mun-display"
                state.mkdir(parents=True)
                run.mkdir(parents=True)
                language, marker = str(state / "language"), str(run / "off")
                preferences = Preferences(str(state / "preferences.json"), marker, POLICY["contrast"])
                self.assertEqual(keep_language(language, "es"), "kept")
                self.assertEqual(preferences.save(off, level), "kept")
                reset.write_mark(root)
                self.assertTrue(reset.apply(root, log=lambda line: None))
                os.unlink(marker) if os.path.exists(marker) else None     # /run goes with the restart
                self.assertEqual(preferences.load(), {"off": False, "contrast": POLICY["contrast"], "known": True})
                self.assertIsNone(read_language(language))
                pl = Player(Panel(Bus(), POLICY["contrast"]), str(shipped), validate(dict(POLICY)), preferences,
                            sleep=lambda seconds: None, language_file=language)
                pl.panel.off()
                pl.start_up(100)
                self.assertFalse(pl.off)
                self.assertEqual(pl.level, POLICY["contrast"], "the normal level, 12")
                self.assertEqual(pl.content.data, english, "the start-up's scene in its own file, not the Spanish one")


class MissingScenes(unittest.TestCase):
    """A scene the console does not carry: nothing visible, said once in the journal, never an error."""

    def test_a_missing_scene_shows_nothing_and_is_said_once(self):
        said = []
        self.addCleanup(setattr, journal, "log", journal.log)
        journal.log = said.append
        pl, bus = player(self)
        before = list(bus.commands)
        for t in (100.0, 101.0):
            self.assertEqual(pl.play("nothere", "s", t), {"shown": False, "why": "missing"})
            self.assertEqual(pl.hold("nothere", "s", t), {"shown": False, "why": "missing"})
        reply = dispatch(pl, {"op": "play", "scene": "nothere", "scope": "s"}, 102.0)
        self.assertEqual(reply, {"ok": True, "shown": False, "why": "missing"})
        self.assertEqual(bus.commands, before, "the panel was not touched")
        self.assertEqual(len([line for line in said if "nothere" in line]), 1, said)
        # A scene that is there but broken is still the caller's mistake.
        Path(pl.scenes, "partial.bin").write_bytes(bytes(100))
        self.assertEqual(dispatch(pl, {"op": "play", "scene": "partial", "scope": "s"}, 103.0)["error"]["code"],
                         "bad_value")


class PanelCareSweep(unittest.TestCase):
    """Care's sweep (sweep_every): when nothing is played, the sweep crosses the panel once that often; a dark
    panel is lit for it and goes dark again, without touching the idle clock."""

    EVERY = POLICY["sweep_every"]

    @staticmethod
    def columns(frames):
        """For each frame, the first column lit at 15 from top to bottom (the sweep's), when there is one."""
        found = []
        for frame in frames:
            lv = levels(frame)
            full = [x for x in range(W) if all(lv[y * W + x] == 15 for y in range(H))]
            if full:
                found.append(full[0])
        return found

    def test_it_crosses_a_dark_panel_left_to_right_every_sweep_every_and_leaves_it_dark(self):
        pl, bus = player(self, saver="")
        t = 1000.0
        pl.tick(t)                       # care begins to count
        pl.tick(t + self.EVERY - 1)
        self.assertEqual((pl.panel.state, lit(bus)), ("off", 0), "not before sweep_every")
        frames = drive(pl, t + self.EVERY, t + self.EVERY + 3)
        self.assertEqual(lit(bus), 1, "lit once, for the sweep")
        self.assertEqual(pl.panel.state, "off", "dark again")
        self.assertFalse(pl.started, "the idle clock is not started by care")
        xs = self.columns(frames)
        # panel.swept: the column is at t / sweep_time * (W + 40) - 20, a frame every 1 / FPS seconds, so it moves
        # (W + 40) / (sweep_time * FPS) columns a frame; it is seen from the left edge to the right one.
        step = (W + 40) / (POLICY["sweep_time"] * panel.FPS)
        self.assertEqual(xs, sorted(xs), "left to right")
        self.assertLess(xs[0], step + 1)
        self.assertGreater(xs[-1], W - 1 - step - 1)
        self.assertFalse(any(all(v == 15 for v in levels(frame)) for frame in frames), "never every pixel lit")
        drive(pl, t + 2 * self.EVERY, t + 2 * self.EVERY + 3)
        self.assertEqual((lit(bus), pl.panel.state), (2, "off"), "and again sweep_every later")

    def test_it_waits_while_a_session_or_a_scene_plays(self):
        pl, bus = player(self, saver="")
        t = 1000.0
        pl.tick(t)
        due = t + self.EVERY
        pl.session_open("s1", due - 5)
        drive(pl, due, due + 10)
        self.assertEqual(lit(bus), 0, "not during a game's session")
        pl.session_close("s1", due + 20)
        drive(pl, due + 20, due + 23)
        self.assertEqual((lit(bus), pl.panel.state), (1, "off"), "then, once it is over")

        pl, bus = player(self, saver="")
        pl.tick(t)
        pl.play("loading", "launch-1", due - 0.05, loops=100)   # 4 frames 100 times: 13.3 s
        playing = drive(pl, due - 0.05, due + 10)
        self.assertEqual((pl.content.kind, pl.sweep), ("scene", None), "not over a scene that plays")
        self.assertEqual(set(first_levels(playing)), {3, 5, 7, 9}, "the scene's own frames only")
        drive(pl, due + 10, due + 17)
        self.assertEqual((lit(bus), pl.panel.state), (2, "off"), "the scene, then care's sweep once it ended")

    def test_over_a_held_picture_it_comes_back_behind_the_sweep(self):
        pl, _ = player(self, saver="")
        t = 1000.0
        pl.tick(t)
        due = t + self.EVERY
        pl.hold("still", "dash", due - 10)
        frames = drive(pl, due - 10, due + 3)
        self.assertTrue(self.columns(frames), "swept")
        self.assertEqual((pl.content.kind, pl.content.name, pl.shown), ("hold", "still", solid(4)))

    def test_asleep_it_sweeps_and_returns_to_sleep_without_waking_the_console(self):
        pl, bus = player(self, saver="")
        t = 1000.0
        pl.tick(t)
        pl.hold("still", "dash", t + 1)
        drive(pl, t + 1, t + 1 + POLICY["off_after"])
        self.assertEqual(pl.panel.state, "off", "asleep")
        drive(pl, t + self.EVERY, t + self.EVERY + 3)
        self.assertEqual((lit(bus), pl.panel.state), (2, "off"))
        self.assertEqual(pl.play("loading", "s", t + self.EVERY + 4)["why"], "asleep", "still asleep")

    def test_never_under_the_players_off_nor_with_sweep_every_0(self):
        pl, bus = player(self, saver="")
        pl.tick(1000.0)
        pl.user_off(1001.0)
        drive(pl, 1000.0 + self.EVERY, 1000.0 + self.EVERY + 3)
        pl2, bus2 = player(self, saver="", sweep_every=0.0)
        drive(pl2, 1000.0, 1000.0 + 3600 * 3)
        self.assertEqual((lit(bus), lit(bus2)), (0, 0))

    def test_its_policy_key_half_an_hour_by_default_within_bounds(self):
        self.assertEqual(POLICY["sweep_every"], 30 * 60)
        self.assertEqual(parse_policy("sweep_every=0")["sweep_every"], 0.0)
        self.assertEqual(parse_policy("sweep_every=3600")["sweep_every"], 3600.0)
        # At least twice a sweep (panel.sweep_length of sweep_time 1.6 s is 1.71 s) and at most an hour.
        for bad in ("sweep_every=3601", "sweep_every=-1", "sweep_every=3", "sweep_every=nan", "sweep_every=x"):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    parse_policy(bad)


class GamePlayed(unittest.TestCase):
    """A game played (`game`, said by the launcher for every session, whatever the game may draw): care's sweep
    waits from the launch's acceptance to the session's end, also across a restart of the service, and a game
    that starts ends a sweep under way (player.py's docstring). Care begins to count on a dark panel at T, so
    its sweep is due at T + sweep_every, the deadline the game meets."""

    EVERY = POLICY["sweep_every"]
    T = 1000.0

    def marker(self):
        """The game's marker in a runtime directory of its own: a boot's."""
        run = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, run, True)
        return str(run / "game")

    def test_a_game_that_does_not_draw_keeps_the_panel_dark_past_the_deadline_until_it_ends(self):
        due = self.T + self.EVERY
        # A profile whose first picture the launcher sees: loading repeats until that picture clears it. One whose
        # first picture it cannot see: loading plays once and ends by itself (4 frames, 0.13 s).
        for loops, first_picture in ((100, True), (1, False)):
            with self.subTest(loops=loops):
                pl, bus = player(self, saver="")
                pl.tick(self.T)
                start = due - 3                       # the player's press launches a game just before the deadline
                pl.note_activity(start)
                self.assertEqual(pl.game("s1", True, start), {"game": "s1"})
                self.assertTrue(pl.play("loading", "s1", start, loops=loops)["shown"])
                drive(pl, start, due - 2)
                if first_picture:
                    self.assertTrue(pl.clear("s1", due - 2)["cleared"])
                self.assertEqual((pl.content, pl.panel.state), (None, "off"), "loading is over; the game runs")
                before = lit(bus)
                frames = drive(pl, due - 2, due + 60)
                self.assertEqual(lit(bus), before, "the deadline passes while it runs: no wake")
                self.assertEqual(frames, [], "and no frame of a sweep")
                self.assertEqual(pl.status(due + 60)["game"], "s1")
                self.assertEqual(pl.game("s1", False, due + 60), {"game": None}, "its session ends")
                drive(pl, due + 60, due + 64)
                self.assertEqual((lit(bus), pl.panel.state), (before + 1, "off"), "then care sweeps, as in the menu")

    def crossings(self, frames):
        """Sweeps seen from the left edge to the right one: the column (Care's columns) reaches both."""
        xs, seen, last = PanelCareSweep.columns(frames), 0, None
        step = (W + 40) / (POLICY["sweep_time"] * panel.FPS)
        for x in xs:
            if x > W - 1 - step - 1 and last is not None and last < x:
                seen += 1
            last = x
        return seen

    def test_the_farewell_of_a_long_game_is_not_delayed_and_the_sweep_it_cuts_short_is_still_seen_once(self):
        # The sweep came due three times over while the game ran. As it ends, care begins; the farewell takes the
        # panel 50 ms later.
        pl, bus = player(self, saver="")
        pl.tick(self.T)
        pl.game("s1", True, self.T + 10)
        end = self.T + 3 * self.EVERY + 100
        drive(pl, end - 1, end)
        pl.game("s1", False, end)
        begun = drive(pl, end, end + 0.05)
        self.assertEqual((pl.content.kind, self.crossings(begun)), ("care", 0), "care has begun, nothing has crossed")
        self.assertTrue(pl.play("loading", "s1", end + 0.05)["shown"])
        self.assertEqual((pl.content.kind, pl.shown), ("scene", pl.content.frame(0)), "the farewell's first frame, at once")
        after = drive(pl, end + 0.05, end + 10)
        self.assertEqual((self.crossings(after), pl.panel.state), (1, "off"), "once it is over, one sweep crosses whole")
        self.assertEqual(self.crossings(drive(pl, end + 10, end + 60)), 0, "one, however many were missed")
        self.assertEqual(self.crossings(drive(pl, end + self.EVERY - 60, end + self.EVERY)), 0)
        self.assertEqual(self.crossings(drive(pl, end + self.EVERY, end + self.EVERY + 10)), 1, "the next, sweep_every later")

    def test_one_cut_short_by_the_players_off_wakes_nothing_and_waits_for_on(self):
        pl, bus = player(self, saver="")
        pl.tick(self.T)
        due = self.T + self.EVERY
        drive(pl, due, due + 0.3)
        self.assertEqual(pl.content.kind, "care")
        pl.user_off(due + 0.3)
        before = lit(bus)
        drive(pl, due + 0.3, due + 30)
        self.assertEqual((lit(bus), pl.panel.state), (before, "off"), "the player's Off is never woken")
        pl.enable(due + 30)
        self.assertEqual(self.crossings(drive(pl, due + 30, due + 40)), 1)

    def test_a_sweep_asked_for_as_decoration_does_not_stand_for_cares(self):
        pl, _ = player(self, saver="")
        pl.tick(self.T)
        due = self.T + self.EVERY
        pl.hold("still", "dash", due - 6)
        drive(pl, due - 6, due - 5)
        self.assertEqual(pl.request_sweep(due - 5), {"swept": True})
        self.assertEqual(self.crossings(drive(pl, due - 5, due - 1)), 1)
        self.assertEqual(self.crossings(drive(pl, due - 1, due + 5)), 1, "care's own, at its time")

    def test_a_restart_of_the_service_during_the_game_still_knows_it(self):
        marker = self.marker()
        pl, _ = player(self, saver="", game_marker=marker)
        pl.tick(self.T)
        pl.game("s1", True, self.T + 10)
        self.assertEqual(Path(marker).read_text(), "s1\n")
        restart = self.T + 20
        again, bus = player(self, saver="", game_marker=marker)   # the same runtime directory
        self.assertEqual(again.status(restart)["game"], "s1", "read back as it starts")
        again.tick(restart)                                       # its care counts from its start
        over = restart + self.EVERY + 60
        self.assertEqual((drive(again, restart, over), lit(bus)), ([], 0), "its deadline passes in the game: dark")
        again.game("s1", False, over)
        self.assertFalse(os.path.exists(marker), "the end clears the marker")
        drive(again, over, over + 4)
        self.assertEqual((lit(bus), again.panel.state), (1, "off"), "and care sweeps again")
        later, _ = player(self, saver="", game_marker=marker)
        self.assertIsNone(later.status(over)["game"], "a later restart finds no game")
        boot, _ = player(self, saver="", game_marker=self.marker())
        self.assertIsNone(boot.status(over)["game"], "nor does the next boot, whose runtime directory is new")

    def test_an_end_the_service_did_not_hear_keeps_care_away_until_the_next_game_ends(self):
        marker = self.marker()
        pl, _ = player(self, saver="", game_marker=marker)
        pl.game("s1", True, self.T)
        # s1 ends while the service is down: the marker stays, and the service that comes back takes s1 as played.
        again, bus = player(self, saver="", game_marker=marker)
        again.tick(self.T)
        later = self.T + 2 * self.EVERY
        drive(again, self.T, later)
        self.assertEqual(lit(bus), 0, "the safe side: no sweep")
        again.game("s2", True, later)
        self.assertEqual(again.game("s1", False, later)["game"], "s2", "an earlier session's end leaves the later one")
        self.assertEqual(again.game("s2", False, later + 1)["game"], None)
        drive(again, later + 1, later + 5)
        self.assertEqual(lit(bus), 1, "care sweeps once the next game is over")
        # A marker that cannot be read still stands for a game; any end clears it, the next start replaces it.
        Path(marker).write_bytes(b"\xff not a session\n")
        odd, bus = player(self, saver="", game_marker=marker)
        odd.tick(self.T)
        drive(odd, self.T, self.T + self.EVERY + 5)
        self.assertEqual(lit(bus), 0)
        self.assertEqual(odd.game("s7", False, self.T + self.EVERY + 5), {"game": None})
        self.assertFalse(os.path.exists(marker))

    def test_a_game_that_starts_ends_a_sweep_under_way(self):
        due = self.T + self.EVERY
        pl, bus = player(self, saver="")
        pl.tick(self.T)
        drive(pl, due, due + 0.5)
        self.assertEqual((pl.content.kind, pl.panel.state), ("care", "on"), "care's sweep across the dark panel")
        pl.game("s1", True, due + 0.5)
        self.assertEqual((pl.content, pl.panel.state), (None, "off"), "it stops: the panel is dark again")
        self.assertTrue(pl.play("loading", "s1", due + 0.5, loops=100)["shown"])
        frames = drive(pl, due + 0.5, due + 2)
        self.assertEqual(set(first_levels(frames)), {3, 5, 7, 9}, "the loading scene takes over, no sweep in it")
        self.assertEqual(self.sweeps(frames), [])

        pl, _ = player(self, saver="")
        pl.tick(self.T)
        pl.hold("still", "dash", due - 10)
        frames = drive(pl, due - 10, due + 0.5)
        self.assertTrue(self.sweeps(frames), "care's sweep crosses the held picture")
        pl.game("s1", True, due + 0.5)
        self.assertEqual(drive(pl, due + 0.5, due + 1), [solid(4)], "it stops: the held picture is back as it was")
        self.assertTrue(pl.play("loading", "s1", due + 1, loops=100)["shown"], "and the loading scene takes over")

    sweeps = staticmethod(PanelCareSweep.columns)

    def test_only_the_launcher_says_a_game_is_played(self):
        pl, _ = player(self)
        run = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, run, True)
        loop = control.Loop(pl, None, str(run / "sessions"))   # its listener is not used here
        for fd in (loop.wake_r, loop.wake_w):
            self.addCleanup(os.close, fd)
        self.addCleanup(loop.selector.close)
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        loop.clients.add(theirs)
        self.addCleanup(loop.clients.close)

        def ask(uid, request):
            # The peer's uid as SO_PEERCRED would give it: root's or the service's own is the launcher's.
            with unittest.mock.patch.object(control, "peer_uid", return_value=uid):
                ours.sendall(json.dumps(request).encode() + b"\n")
                loop._answer(theirs)
            return json.loads(ours.recv(4096))

        shell = os.getuid() + 1 if os.getuid() else 1
        self.assertEqual(ask(shell, {"op": "game", "session": "s1", "active": True})["error"]["code"], "not_allowed")
        self.assertIsNone(pl.status(0.0)["game"])
        self.assertEqual(ask(os.getuid(), {"op": "game", "session": "s1", "active": True}), {"ok": True, "game": "s1"})
        self.assertEqual(ask(shell, {"op": "game", "session": "s1", "active": False})["error"]["code"], "not_allowed")
        for bad in ({"session": "game:s1", "active": True}, {"session": "", "active": False}, {"active": True},
                    {"session": "s1", "active": "no"}, {"session": "s1", "active": 0}, {"session": "s1"}):
            self.assertEqual(ask(os.getuid(), dict(bad, op="game"))["error"]["code"], "bad_value", bad)
        self.assertEqual(pl.status(0.0)["game"], "s1", "what was refused changed nothing")


class Goodbye(unittest.TestCase):
    """Turning off (player.py, control.py): the goodbye once, in the console's language, ending dark; only when
    systemd says the console is shutting down, and within GOODBYE_MAX seconds."""

    def goodbye_console(self, **options):
        pl, bus = console(self, have=("pleaseWait", "mark", "welcome", "powerOff"), **options)
        return pl, bus

    def test_it_plays_once_in_the_consoles_language_and_ends_dark(self):
        for language, name in ((None, "powerOff"), ("es", "powerOff.es")):
            with self.subTest(language=language):
                pl, _ = self.goodbye_console()
                Path(pl.scenes, "powerOff.es.bin").write_bytes(
                    scene(*(solid(level) for level in CONSOLE_LEVELS["powerOff.es"])))
                if language:
                    pl.set_language(language, 0.0)
                pl.start_up(1.0)
                self.assertEqual(pl.goodbye(2.0), {"shown": True})
                self.assertEqual((pl.content.name, pl.content.scope), (GOODBYE, GOODBYE_SCOPE))
                self.assertEqual(first_levels(drive(pl, 2.0, 4.0)), list(CONSOLE_LEVELS[name]), "each frame once")
                self.assertEqual((pl.content, pl.panel.state), (None, "off"), "then dark")

    def test_it_is_shown_on_a_panel_gone_to_sleep_but_not_when_the_player_turned_the_display_off(self):
        pl, _ = self.goodbye_console()
        pl.start_up(1.0)
        pl.dashboard(2.0)
        asleep = 2.0 + POLICY["off_after"] + 1
        drive(pl, 2.0, asleep)
        self.assertEqual(pl.play("powerOff", "x", asleep), {"shown": False, "why": "asleep"})
        self.assertEqual(pl.goodbye(asleep), {"shown": True}, "turning the console off is the player's own act")

        pl, bus = self.goodbye_console()
        pl.start_up(1.0)
        pl.user_off(2.0)
        before = lit(bus)
        self.assertEqual(pl.goodbye(3.0), {"shown": False, "why": "off"})
        self.assertEqual((lit(bus), pl.panel.state), (before, "off"))

    def test_a_console_without_it_stops_as_ever(self):
        pl, _ = console(self)
        pl.start_up(1.0)
        self.assertEqual(pl.goodbye(2.0), {"shown": False, "why": "missing"})

    def loop(self, pl, stopping):
        run = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, run, True)
        loop = control.Loop(pl, None, str(run / "sessions"), stopping=stopping)
        for fd in (loop.wake_r, loop.wake_w):
            self.addCleanup(os.close, fd)
        self.addCleanup(loop.selector.close)
        # Every frame the panel takes, the first of a scene (Panel.wake or Panel.frame) included.
        sent, frame, wake = [], pl.panel.frame, pl.panel.wake
        pl.panel.frame = lambda data: (sent.append(data), frame(data))[1]
        pl.panel.wake = lambda data, contrast: (sent.append(data), wake(data, contrast))[1]
        return loop, sent

    def test_the_service_plays_it_when_stopped_at_a_shutdown_and_only_then(self):
        for why, stopping, played in (("SIGTERM", True, True), ("SIGTERM", False, False), ("SIGINT", True, False)):
            with self.subTest(why=why, stopping=stopping):
                pl, bus = self.goodbye_console()
                pl.start_up(time.monotonic())
                loop, sent = self.loop(pl, lambda stopping=stopping: stopping)
                loop.stop.append(why)
                self.assertEqual(loop._finish(), 0)
                self.assertEqual(self.goodbye_played(sent), played, first_levels(sent))
                self.assertEqual((pl.content, pl.panel.state, bus.lit), (None, "off", False), "dark at the end")

    def goodbye_played(self, sent):
        """The goodbye was played: its first frame was up, and what followed in the loop was its own frames in its
        order. The loop runs on the real clock, so a late wake may skip a frame, as playback does on the console;
        every frame in order is the player's own test, on a clock it is given
        (test_it_plays_once_in_the_consoles_language_and_ends_dark)."""
        goodbye = [solid(level) for level in CONSOLE_LEVELS["powerOff"]]
        shown = [frame for frame in sent if frame in goodbye]
        if not shown or shown[0] != goodbye[0]:
            return False
        order = [goodbye.index(frame) for frame in shown]
        self.assertEqual(order, sorted(order), "its frames in their order, none twice out of turn")
        return True

    def test_late_wakes_skip_frames_never_the_start_or_the_dark_end(self):
        # Every wake of the loop a frame late: the goodbye still starts on its first frame and ends dark, in bound.
        pl, bus = self.goodbye_console()
        pl.start_up(time.monotonic())
        loop, sent = self.loop(pl, lambda: True)
        loop.stop.append("SIGTERM")
        real_sleep = time.sleep
        with unittest.mock.patch.object(control.time, "sleep", lambda seconds: real_sleep(seconds + 1 / panel.FPS)):
            t0 = time.monotonic()
            self.assertEqual(loop._finish(), 0)
            took = time.monotonic() - t0
        self.assertTrue(self.goodbye_played(sent), first_levels(sent))
        self.assertEqual((pl.content, pl.panel.state, bus.lit), (None, "off", False))
        self.assertLess(took, control.GOODBYE_MAX)

    def test_it_never_holds_up_the_stop_beyond_its_bound(self):
        pl, bus = self.goodbye_console()
        # A goodbye of a hundred frames (over three seconds at panel.FPS) against a bound of a fifth of a second.
        Path(pl.scenes, "powerOff.bin").write_bytes(scene(*(solid(1 + n % 15) for n in range(100))))
        pl.start_up(time.monotonic())
        loop, _ = self.loop(pl, lambda: True)
        loop.stop.append("SIGTERM")
        with unittest.mock.patch.object(control, "GOODBYE_MAX", 0.2):
            t0 = time.monotonic()
            self.assertEqual(loop._finish(), 0)
            took = time.monotonic() - t0
        self.assertLess(took, 0.2 + 0.5, "cut at its bound")
        self.assertEqual((pl.content, pl.panel.state, bus.lit), (None, "off", False))

    def test_shutting_down_is_what_systemd_says_and_nothing_else(self):
        tools = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tools, True)
        systemctl = tools / "systemctl"
        for state, expected in (("stopping", True), ("running", False), ("degraded", False), ("starting", False)):
            with self.subTest(state):
                systemctl.write_text('#!/bin/sh\n[ "$1" = is-system-running ] && echo %s\n' % state)
                systemctl.chmod(0o755)
                with unittest.mock.patch.dict(os.environ, {"PATH": str(tools)}):
                    self.assertEqual(control.system_stopping(), expected)
        systemctl.unlink()
        with unittest.mock.patch.dict(os.environ, {"PATH": str(tools)}):
            self.assertFalse(control.system_stopping(), "no systemctl: a stop as any other, without the goodbye")

    def test_the_unit_lets_it_ask_systemd_and_bounds_the_stop_above_it(self):
        unit = (SERVICE / "deploy" / "mun-displayd.service").read_text()
        self.assertIn("After=dbus.service", unit.splitlines(), "stopped before D-Bus, so systemd can be asked")
        self.assertNotRegex(unit, r"(?m)^(Wants|Requires)=.*dbus", "ordered after D-Bus, never pulling it in")
        timeout = float(re.search(r"(?m)^TimeoutStopSec=(\d+)$", unit).group(1))
        self.assertGreater(timeout, control.GOODBYE_MAX, "the goodbye's bound comes first")


class TheConsolesScenes(unittest.TestCase):
    """The scenes the repository carries (services/mun-displayd/scenes), which the image installs where the unit's
    --scenes looks: each one whole frames within the loader's bound, and every one the console asks for there."""

    def test_every_scene_loads_and_every_one_the_console_asks_for_is_there(self):
        directory = SERVICE / "scenes"
        # NAME.bin, or NAME.LANG.bin: a scene in a language, which needs NAME.bin beside it.
        found = [path.name[:-len(".bin")].split(".") for path in directory.glob("*.bin")]
        names = sorted(parts[0] for parts in found if len(parts) == 1)
        translated = sorted(tuple(parts) for parts in found if len(parts) == 2)
        self.assertTrue(names)
        self.assertEqual(len(names) + len(translated), len(found), "no other file name: %s" % found)
        for name in names:
            with self.subTest(name):
                self.assertLessEqual(len(load_scene(str(directory), name)), SCENE_MAX)
        for name, language in translated:
            with self.subTest(name=name, language=language):
                self.assertIn(name, names, "a scene in a language has its own file too")
                data = load_scene(str(directory), name, language)
                self.assertNotEqual(data, load_scene(str(directory), name), "the language's file was taken")
                self.assertEqual(len(data), len(load_scene(str(directory), name)), "the same length: only words differ")
        spec = importlib.util.spec_from_file_location("launcher_front", ROOT / "services/mun-launchd/front_display.py")
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        asked = set(BOOT_SCENES) | {name for _, name in GREETING} | {launcher.LOADING, launcher.FAREWELL, launcher.GOOD_GAME,
                                                                    GOODBYE}
        self.assertLessEqual(asked, set(names))
        # The scenes with words the console shows on its own are there in Spanish (README.md, its own scenes): of
        # BOOT_SCENES the first, which it carries; the mark has no words.
        shown = asked - set(BOOT_SCENES[1:]) - {"mark"}
        self.assertLessEqual({(name, "es") for name in shown}, set(translated))

    def test_a_scene_that_repeats_within_itself_ends_on_a_whole_cycle(self):
        # A scene played over and over (BOOT_SCENES, or `play` with loops) shows its last frame, then its first. If
        # its frames repeat every P frames and it stops part way through a cycle, that part shows at every seam:
        # the wait's dots ran two cycles, then one dot, then started again. P is read from the file itself: the
        # smallest step after which every frame equals the one P before it, counted as a cycle only when what
        # repeats moves (a scene that starts and ends on the same dark frames repeats nothing that shows).
        for path in sorted((SERVICE / "scenes").glob("*.bin")):
            data = path.read_bytes()
            frames = [data[i:i + panel.FRAME] for i in range(0, len(data), panel.FRAME)]
            period = next((p for p in range(1, len(frames))
                           if all(frames[i] == frames[i + p] for i in range(len(frames) - p))
                           and len(set(frames[:len(frames) - p])) > 1), None)
            with self.subTest(path.name):
                if period is not None:
                    self.assertEqual(len(frames) % period, 0, "%d frames, a cycle of %d" % (len(frames), period))

    def test_the_image_carries_them_where_the_unit_looks_and_records_each(self):
        unit = (SERVICE / "deploy" / "mun-displayd.service").read_text()
        where = re.search(r"--scenes (\S+)", unit).group(1)
        dest = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, dest, True)
        subprocess.run(["sh", str(SERVICE / "deploy" / "stage.sh"), str(SERVICE), str(dest)], check=True)
        carried = sorted((SERVICE / "scenes").glob("*.bin"))
        installed = dest / where.lstrip("/")
        self.assertEqual(sorted(p.name for p in installed.iterdir()), [p.name for p in carried])
        for path in carried:
            self.assertEqual((installed / path.name).read_bytes(), path.read_bytes(), path.name)
        record = (dest / "opt/mun/displayd/BUILD-INFO").read_text()
        for path in carried:
            data = path.read_bytes()
            self.assertIn("scene=%s %d %s\n" % (path.stem, len(data), hashlib.sha256(data).hexdigest()), record)


class Wire(unittest.TestCase):
    """`mun-display/1` datagrams (games.py's docstring)."""

    def test_a_frame_a_hello_and_a_clear_are_read_and_everything_else_is_refused(self):
        frame = bytes(range(256)) * 32
        self.assertEqual(games.parse(games.message(games.FRAME_KIND, frame, 250)), (games.FRAME_KIND, 250, frame))
        self.assertEqual(games.parse(games.message(games.HELLO)), (games.HELLO, 0, b""))
        self.assertEqual(games.parse(games.message(games.CLEAR)), (games.CLEAR, 0, b""))
        header = struct.Struct("<4sBBHII")
        refused = {
            "short": b"MUND",
            "magic": header.pack(b"MUNX", 1, 2, 0, 0, 0) + frame,
            "version": header.pack(b"MUND", 2, 2, 0, 0, 0) + frame,
            "reserved": header.pack(b"MUND", 1, 2, 1, 0, 0) + frame,
            "kind": header.pack(b"MUND", 1, 9, 0, 0, 0),
            "frame length": header.pack(b"MUND", 1, 2, 0, 0, 0) + frame[:-1],
            "expiry": header.pack(b"MUND", 1, 2, 0, 600_001, 0) + frame,
            "payload": header.pack(b"MUND", 1, 1, 0, 0, 0) + b"x",
        }
        for why, datagram in refused.items():
            with self.assertRaises(ValueError, msg=why) as caught:
                games.parse(datagram)
            self.assertEqual(str(caught.exception), why)

    def test_hello_answers_the_panels_geometry_and_rate(self):
        # the service's answer, read as a game reads it: the header, then the payload
        magic, version, kind, flags, expiry, spare = struct.unpack_from("<4sBBHII", games.HELLO_REPLY)
        self.assertEqual((magic, version, kind, flags, expiry, spare), (b"MUND", 1, games.HELLO, 0, 0, 0))
        self.assertEqual(struct.unpack("<HHBBH", games.HELLO_REPLY[16:]), (256, 64, 4, panel.FPS, 0))


class Service(unittest.TestCase):
    """The process: its arguments, the control socket, and a clean stop."""

    def setUp(self):
        # A short path: a Unix socket's path has a small limit.
        self.dir = Path(tempfile.mkdtemp(prefix="dd", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        for sub in ("scenes", "state", "run"):
            (self.dir / sub).mkdir()
        (self.dir / "scenes" / "loading.bin").write_bytes(scene(solid(3), solid(5)))
        (self.dir / "scenes" / "stars.bin").write_bytes(scene(solid(1), solid(2)))
        self.sock, self.log = str(self.dir / "s"), self.dir / "panel.log"

    def run_service(self, *extra):
        return subprocess.run([sys.executable, str(SERVICE / "displayd.py"), *extra],
                              capture_output=True, text=True, timeout=20)

    def test_the_laboratory_players_arguments_and_unsafe_policies_are_refused_before_opening_the_panel(self):
        old = self.run_service("serve", str(self.dir / "fifo"), str(self.dir / "scenes"),
                               "--policy", "region_after=100000")
        self.assertNotEqual(old.returncode, 0)
        self.assertIn("laboratory player", old.stderr)
        for policy in ("region_after=100000", "contrast=42", "off_after=86400", "dim_contrast=21"):
            run = self.run_service("--scenes", str(self.dir / "scenes"), "--fake", str(self.log),
                                   "--policy", policy)
            self.assertNotEqual(run.returncode, 0, policy)
            self.assertIn("refused before opening the panel", run.stderr)
        self.assertFalse(self.log.exists(), "nothing was written to the panel")

    def test_requests_over_the_socket_then_sigterm_leaves_the_panel_dark(self):
        proc = subprocess.Popen([sys.executable, str(SERVICE / "displayd.py"), "--scenes", str(self.dir / "scenes"),
                                 "--socket", self.sock, "--state", str(self.dir / "state"),
                                 "--run", str(self.dir / "run"), "--fake", str(self.log)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(proc.kill)
        conn = connect_control(proc, self.sock)
        self.addCleanup(conn.close)
        replies = conn.makefile("r")
        self.addCleanup(replies.close)

        def ask(request):
            conn.sendall((request if isinstance(request, str) else json.dumps(request)).encode() + b"\n")
            return json.loads(replies.readline())

        self.assertEqual(ask({"op": "play", "scene": "loading", "scope": "boot", "loops": 100}), {"ok": True, "shown": True})
        self.assertEqual(ask({"op": "level", "contrast": 42})["error"]["code"], "bad_value")
        self.assertEqual(ask("{oops")["error"]["code"], "bad_request")
        self.assertEqual(ask({"op": "reboot"})["error"]["code"], "unknown_op")
        status = ask({"op": "status"})
        self.assertEqual((status["display"], status["content"]["scope"], status["level"]), ("on", "boot", 12))
        self.assertEqual(ask({"op": "off"}), {"ok": True, "kept": "kept"})
        self.assertFalse(ask({"op": "play", "scene": "loading", "scope": "boot"})["shown"])
        conn.close()
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, out)
        lines = self.log.read_text().splitlines()
        self.assertTrue(lines[0].endswith("C fd 12 ae"), "the first thing sent unlocks and turns off: %s" % lines[0])
        self.assertTrue(any(line.endswith(" C af") for line in lines))
        self.assertTrue(lines[-1].endswith("C fd 12 ae"), lines[-1])
        self.assertTrue(json.loads((self.dir / "state" / "preferences.json").read_text())["off"])

    def test_the_start_up_scene_waits_for_the_dashboard_and_a_restart_in_the_same_boot_does_not_bring_it_back(self):
        for name in ("pleaseWait", "mark", "welcome"):
            (self.dir / "scenes" / (name + ".bin")).write_bytes(scene(*(solid(v) for v in CONSOLE_LEVELS[name])))

        def start():
            proc = subprocess.Popen([sys.executable, str(SERVICE / "displayd.py"), "--scenes", str(self.dir / "scenes"),
                                     "--socket", self.sock, "--state", str(self.dir / "state"),
                                     "--run", str(self.dir / "run"), "--fake", str(self.log)],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.addCleanup(proc.kill)
            conn = connect_control(proc, self.sock)
            self.addCleanup(conn.close)
            replies = conn.makefile("r")
            self.addCleanup(replies.close)

            def ask(request):
                conn.sendall(json.dumps(request).encode() + b"\n")
                return json.loads(replies.readline())

            def stop():
                conn.close()
                proc.send_signal(signal.SIGTERM)
                out, _ = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, out)
            return ask, stop

        ask, stop = start()
        content = ask({"op": "status"})["content"]
        self.assertEqual((content["scene"], content["scope"]), ("pleaseWait", "boot"), "held as soon as it is up")
        self.assertEqual(ask({"op": "dashboard"}), {"ok": True, "shown": True})
        content = ask({"op": "status"})["content"]
        self.assertEqual((content["scene"], content["scope"]), ("mark", "greeting"))
        self.assertEqual(ask({"op": "dashboard"}), {"ok": True, "shown": False, "why": "done"})
        stop()
        ask, stop = start()
        status = ask({"op": "status"})
        self.assertEqual((status["content"], status["display"]), (None, "off"), "the same boot: no start-up again")
        stop()

    def test_the_language_the_shell_says_is_kept_and_the_next_start_holds_please_wait_in_it(self):
        for name in ("pleaseWait", "pleaseWait.es"):
            (self.dir / "scenes" / (name + ".bin")).write_bytes(scene(*(solid(v) for v in CONSOLE_LEVELS[name])))

        def start(run):
            proc = subprocess.Popen([sys.executable, str(SERVICE / "displayd.py"), "--scenes", str(self.dir / "scenes"),
                                     "--socket", self.sock, "--state", str(self.dir / "state"),
                                     "--run", str(self.dir / run), "--fake", str(self.log)],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.addCleanup(proc.kill)
            conn = connect_control(proc, self.sock)
            replies = conn.makefile("r")

            def ask(request):
                conn.sendall(json.dumps(request).encode() + b"\n")
                return json.loads(replies.readline())

            def stop():
                replies.close()
                conn.close()
                proc.send_signal(signal.SIGTERM)
                out, _ = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, out)
            return ask, stop

        ask, stop = start("run")
        status = ask({"op": "status"})
        self.assertEqual((status["language"], status["content"]["frames"]), (None, 2), "the first start: English")
        self.assertEqual(ask({"op": "language", "language": "es"}), {"ok": True, "language": "es", "kept": "kept"})
        self.assertEqual(ask({"op": "language", "language": "Español"})["error"]["code"], "bad_value")
        stop()
        self.assertEqual((self.dir / "state" / "language").read_text(), "es\n")
        for run in ("run", "next-boot"):       # a restart of the service, then the next boot (a new runtime directory)
            (self.dir / run).mkdir(exist_ok=True)
            ask, stop = start(run)
            status = ask({"op": "status"})
            self.assertEqual((status["language"], status["content"]["scene"], status["content"]["frames"]),
                             ("es", "pleaseWait", 3), "%s: the start-up's scene in Spanish" % run)
            stop()

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(socket, "SO_PEERCRED"),
                         "SOCK_SEQPACKET endpoints and SO_PEERCRED are Linux")
    def test_a_sessions_endpoint_takes_its_game_user_shows_its_frames_and_goes_with_it(self):
        run = self.dir / "run"
        proc = subprocess.Popen([sys.executable, str(SERVICE / "displayd.py"), "--scenes", str(self.dir / "scenes"),
                                 "--socket", self.sock, "--state", str(self.dir / "state"),
                                 "--run", str(run), "--fake", str(self.log)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(proc.kill)
        control = connect_control(proc, self.sock)
        self.addCleanup(control.close)
        replies = control.makefile("r")
        self.addCleanup(replies.close)

        def ask(request):
            control.sendall(json.dumps(request).encode() + b"\n")
            return json.loads(replies.readline())

        def game(path):
            conn = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self.addCleanup(conn.close)
            conn.settimeout(5)
            conn.connect(path)
            return conn

        # Another uid's session: our connection is refused, closed by the service.
        other = ask({"op": "session_open", "session": "s0", "uid": os.getuid() + 1})
        refused = game(other["socket"])
        self.assertEqual(refused.recv(64), b"", "a peer with another uid is closed at once")
        refused.close()
        # Ours: hello answered, a frame shown, a second connection refused, and all gone with the session.
        opened = ask({"op": "session_open", "session": "s1", "uid": os.getuid()})
        self.assertTrue(opened["ok"])
        self.assertFalse(os.path.exists(other["socket"]), "opening a session closes the one before")
        conn = game(opened["socket"])
        conn.send(games.message(games.HELLO))
        self.assertEqual(conn.recv(64), games.HELLO_REPLY)
        conn.send(games.message(games.FRAME_KIND, picture(5)))
        conn.send(b"garbage")
        conn.send(games.message(games.HELLO))
        conn.recv(64)   # answered after the frame and the refused datagram: both were handled
        status = ask({"op": "status"})
        self.assertEqual((status["display"], status["content"]["kind"], status["session"]["received"]), ("on", "game", 1))
        second = game(opened["socket"])
        self.assertEqual(second.recv(64), b"", "one connection a session")
        second.close()
        self.assertEqual(ask({"op": "session_close", "session": "s1"}), {"ok": True, "closed": True})
        self.assertFalse(os.path.exists(opened["socket"]))
        status = ask({"op": "status"})
        self.assertEqual((status["content"], status["session"], status["display"]), (None, None, "off"))
        self.assertEqual(conn.recv(64), b"", "the game's connection goes with its session")
        control.close()
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("refusing a connection (uid", out)
        self.assertIn("refused a datagram (short)", out)


if __name__ == "__main__":
    unittest.main()
