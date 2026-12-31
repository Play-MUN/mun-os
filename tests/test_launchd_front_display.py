"""The launcher's loading scene on the front display (front_display.py and
its calls from launchd.py): asked for when a launch is accepted, cleared
when the game's first picture is up, when that picture cannot be told, and
when the session ends, then the farewell scene, unless the console is
shutting down; the game said played for every session from its acceptance
to its end, whatever its end, and again by a launcher that restarts; and
the same requests against the display service itself (services/mun-displayd),
through its recorder and through its player on the launcher's clock."""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tests"))

from display_fixture import connect_control  # noqa: E402
import display_hold  # noqa: E402
import launch_record  # noqa: E402
import launchd  # noqa: E402
import first_image  # noqa: E402
import runtime_profiles  # noqa: E402
from front_display import (FAREWELL, GOOD_ENDS, GOOD_GAME, LOADING, LOOPS_UNTIL_PICTURE, FrontDisplay,  # noqa: E402
                           system_stopping)
from test_launchd import FakeDRM, Harness, RecordedRunner, game_card  # noqa: E402
import test_displayd as display  # noqa: E402  (its player fixture, and the service's modules on the path)
from control import dispatch  # noqa: E402

REQUEST = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}
GAME = 77  # a buffer that is neither the launcher's black one (50) nor the shell's (40), as in FakeDRM


class Calls:
    """Stands for FrontDisplay in the session manager: what it was asked, in order; `endpoint` is the path
    open_session answers, None for a service that gives none."""

    def __init__(self, endpoint=None):
        self.calls, self.endpoint = [], endpoint

    def open_session(self, sid, uid):
        self.calls.append(("open_session", sid, uid))
        return self.endpoint

    def close_session(self, sid):
        self.calls.append(("close_session", sid))

    def game(self, sid, *, active):
        self.calls.append(("game", sid, active))

    def loading(self, sid, *, until_picture):
        self.calls.append(("loading", sid, until_picture))

    def done(self, sid):
        self.calls.append(("done", sid))

    def farewell(self, sid, reason=None):
        self.calls.append(("farewell", sid, reason))

    def activity(self):
        self.calls.append(("activity",))


class InTheLauncher(unittest.TestCase):
    def launch(self, profile=runtime_profiles.GL_PROFILE, display=True, api=None, endpoint=None, **harness):
        h = self.prepared(profile, display, api, endpoint, **harness)
        reply = h.m.launch(REQUEST)
        self.assertTrue(reply["accepted"])
        return h, reply["session"]

    @staticmethod
    def prepared(profile=runtime_profiles.GL_PROFILE, display=True, api=None, endpoint=None, **harness):
        """A launcher with a card of that profile and front display API, before the launch."""
        card = game_card()
        card["info"]["profile"] = profile
        if api is not None:
            card["info"]["front_display"] = api
        h = Harness(card, **harness)
        h.front = h.m.front = Calls(endpoint)
        if display:
            h.drm = FakeDRM()
            h.m.display = display_hold.DisplayHold(ioctl=h.drm, opener=h.drm.open, closer=h.drm.close, log=launchd.log)

            def stop():
                h.shell.log.append("stop")
                h.drm.master = None
            h.shell.stop = stop
        return h

    @staticmethod
    def until_idle(h):
        for _ in range(40):
            if h.m.state == "idle":
                return
            h.advance(0.5)
            h.pump()
        raise AssertionError("the session did not end: " + h.m.state)

    def test_a_gl_game_keeps_the_scene_until_its_first_picture(self):
        h, sid = self.launch()
        played = [("game", sid, True), ("loading", sid, True)]
        self.assertEqual(h.front.calls, played, "the game is played, then loading, as the launch is accepted")
        h.pump()
        h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        h.advance(0.5)
        self.assertEqual(h.front.calls, played, "the black picture is not the game's")
        h.drm.crtc_fb = GAME
        h.advance(0.5)
        self.assertEqual(h.front.calls, played + [("done", sid)])

    def test_every_end_clears_the_scene_of_its_own_session(self):
        h, sid = self.launch()
        h.pump()
        h.advance(0.5)
        h.runner.status[sid] = {"active": False, "finished": True, "code": 0, "signal": None}
        self.until_idle(h)
        self.assertEqual(h.front.calls[-3:], [("done", sid), ("game", sid, False), ("farewell", sid, "exited")],
                         "cleared, the game over, then the farewell, with how it ended")
        self.assertTrue(all(call[1] == sid for call in h.front.calls))

    def test_a_cancelled_launch_clears_it_too(self):
        h, sid = self.launch()
        h.m.system_button()
        self.until_idle(h)
        self.assertEqual(h.front.calls, [("game", sid, True), ("loading", sid, True), ("done", sid),
                                         ("game", sid, False), ("farewell", sid, "cancelled")],
                         "a session that ends, whatever its result, says goodbye")

    def test_a_framebuffer_game_plays_the_scene_once_and_it_is_not_cut_at_start(self):
        h, sid = self.launch(profile=runtime_profiles.FRAMEBUFFER_PROFILE)
        played = [("game", sid, True), ("loading", sid, False)]
        self.assertEqual(h.front.calls, played)
        h.pump()
        h.advance(0.5)
        h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        self.assertEqual(h.front.calls, played, "the start of a process is not a picture")

    def test_a_gl_game_whose_picture_cannot_be_told_clears_the_scene_at_start(self):
        h, sid = self.launch(display=False)
        h.pump()
        self.assertEqual(h.front.calls, [("game", sid, True), ("loading", sid, True), ("done", sid)])

    def test_a_refused_launch_asks_for_nothing(self):
        card = game_card()
        h = Harness(card)
        h.m.front = Calls()
        h.m.preflight = lambda: {"code": "too_hot", "message": "x"}
        self.assertFalse(h.m.launch(REQUEST)["accepted"])
        self.assertEqual(h.m.front.calls, [])

    def test_a_game_without_the_api_is_played_from_its_acceptance_to_its_end_whatever_its_end(self):
        def running(h, sid):
            h.pump()
            h.advance(0.5)
            self.assertEqual(h.m.state, "running")

        def shown(h, sid):
            running(h, sid)
            h.drm.crtc_fb = GAME
            h.advance(0.5)

        def reader_lost(h, sid):
            running(h, sid)
            h.cards.connected = False
            h.m.reader_disconnected()
            h.advance(launchd.READER_GRACE + 1)

        # (the end, the launch's options, what ends it, the result's reason launchd.py gives that end)
        ends = (("exits", {}, lambda h, sid: (running(h, sid), h.runner.finish(sid, code=0)), "exited"),
                ("crashes", {}, lambda h, sid: (running(h, sid), h.runner.finish(sid, signal=11)), "crashed"),
                ("closed by the player", {}, lambda h, sid: (shown(h, sid), h.m.system_button()), "closed_by_player"),
                ("cancelled while it loads", {}, lambda h, sid: (running(h, sid), h.m.system_button()), "cancelled"),
                ("cancelled while it is prepared", {}, lambda h, sid: h.m.system_button(), "cancelled"),
                ("its copy refused", {"stage_ok": False}, lambda h, sid: h.pump(), "entry_too_large"),
                ("its unit not started", {}, lambda h, sid: (setattr(h.runner, "fail_start", True), h.pump()),
                 "start_failed"),
                ("no first picture", {}, lambda h, sid: (running(h, sid), h.advance(first_image.FIRST_IMAGE_TIMEOUT + 1)),
                 "no_image"),
                ("the reader lost", {}, reader_lost, "reader_lost"))
        for name, options, end, reason in ends:
            with self.subTest(name):
                h, sid = self.launch(**options)
                self.assertEqual(h.front.calls[:2], [("game", sid, True), ("loading", sid, True)])
                end(h, sid)
                self.until_idle(h)
                self.assertEqual(h.result()["reason"], reason)
                said = [call for call in h.front.calls if call[0] == "game"]
                self.assertEqual(said, [("game", sid, True), ("game", sid, False)], "played once, over once")
                self.assertEqual(h.front.calls[-2:], [("game", sid, False), ("farewell", sid, reason)],
                                 "over before goodbye, which is told how it ended")

    def test_a_launcher_that_restarts_says_the_game_it_adopts_played_and_every_other_over(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner = RecordedRunner(root)
            for sid in ("s1", "s2", "s3", "s4"):
                (root / sid).mkdir()
                (root / sid / "session.json").write_text(json.dumps(game_card()))
            runner.units.start_unit("s1", {})            # still running: adopted
            runner.units.start_unit("s2", {})
            runner.units.finish("s2", code=0)            # ended while no launcher watched
            runner.units.start_unit("s3", {})
            (root / "s3" / "session.json").write_text("{")   # running, but cannot be adopted: ended
            # s4: files and no unit, a session that ended unwatched
            h = Harness(game_card())
            h.m.runner = runner
            h.front = h.m.front = Calls()
            self.assertTrue(launchd.reconcile_sessions(runner, h.m, root))
            said = [call for call in h.front.calls if call[0] == "game"]
            self.assertEqual([call for call in said if call[2]], [("game", "s1", True)])
            self.assertEqual({call[1] for call in said if not call[2]}, {"s2", "s3", "s4"})
            runner.units.finish("s1", code=0)
            self.until_idle(h)
            self.assertEqual(h.front.calls[-3:], [("done", "s1"), ("game", "s1", False), ("farewell", "s1", "exited")],
                             "the adopted game ends as any other")

    def test_a_launcher_that_restarts_says_over_a_session_of_this_boot_it_finds_only_in_the_record(self):
        # A launcher stopped in a session's cleanup, after its files went and before it told the front display:
        # only the launch record still names that session.
        for boot, told in (("boot-1", True), ("boot-2", False)):
            with self.subTest(boot), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "launches"
                h = Harness(game_card())
                h.m.record = launch_record.LaunchRecord(path, boot="boot-1")
                sid = h.m.launch(REQUEST)["session"]
                h.pump()
                h.advance(0.5)
                after = Harness(game_card())
                after.m.record = launch_record.LaunchRecord(path, boot=boot)
                after.m.front = Calls()
                launchd.close_lost_launches(after.m.record, after.m)
                # Another boot's display service started with a new runtime directory: nothing to tell it.
                self.assertEqual(after.m.front.calls, [("game", sid, False)] if told else [])


class Relay(FrontDisplay):
    """The launcher's requests, as FrontDisplay writes them, taken by a display service's player as its loop takes
    them (control.dispatch), on the launcher's clock: the player first runs up to the moment of each. No endpoint
    is asked for here (a game without the API). `markers` go to the player (test_displayd.player)."""

    def __init__(self, case, h, **markers):
        super().__init__(log=lambda line: None, stopping=lambda: False)
        self.case, self.h, self.markers = case, h, markers

    def start(self, since):
        """The display service starts at `since` (again in the same runtime directory, for a restart): a dark
        panel, its care counting from then, then running up to the launcher's present."""
        self.pl, self.bus = display.player(self.case, saver="", **self.markers)
        self.pl.tick(since)
        self.at, self.frames = since, []
        self.follow()

    def follow(self):
        self.frames += display.drive(self.pl, self.at, self.h.time)
        self.at = self.h.time

    def _send(self, request):
        self.follow()
        reply = dispatch(self.pl, request, self.h.time)
        self.case.assertTrue(reply["ok"], (request, reply))


class CareAndAGameOnOneTimeline(unittest.TestCase):
    """Panel care's sweep and a game that does not declare the front display API, on one clock: the display
    service starts on a dark panel, and the player's press launches the game 3 s before care's deadline
    (sweep_every later). Its first picture clears loading 1 s after the launch; the deadline passes while it runs."""

    EVERY = display.POLICY["sweep_every"]

    def launched_before_the_deadline(self, **markers):
        h = InTheLauncher.prepared()                   # a GL game: its first picture is seen
        relay = Relay(self, h, **markers)
        relay.start(h.time - (self.EVERY - 3))
        h.front = h.m.front = relay
        dispatch(relay.pl, {"op": "activity"}, h.time)   # the shell's word for the press that launches
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        h.drm.crtc_fb = GAME
        h.advance(0.5)
        relay.follow()
        self.assertEqual((relay.pl.content, relay.pl.panel.state), (None, "off"), "its first picture cleared loading")
        return h, sid, relay

    def test_the_deadline_passes_during_the_game_and_the_panel_stays_dark(self):
        h, sid, relay = self.launched_before_the_deadline()
        before, seen = display.lit(relay.bus), len(relay.frames)
        h.advance(60.0)
        relay.follow()
        self.assertEqual(h.m.state, "running")
        self.assertEqual(display.lit(relay.bus), before, "no wake at the deadline")
        self.assertEqual(relay.frames[seen:], [], "no frame of a sweep")
        h.runner.finish(sid, code=0)
        InTheLauncher.until_idle(h)
        h.advance(5.0)
        relay.follow()
        self.assertEqual((display.lit(relay.bus), relay.pl.panel.state), (before + 1, "off"),
                         "once the game is over, care sweeps the panel it kept dark")

    def test_a_restart_of_the_display_service_during_the_game_keeps_the_panel_dark(self):
        run = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, run, True)
        h, sid, relay = self.launched_before_the_deadline(game_marker=str(run / "game"))
        relay.start(h.time)                        # the service restarts in the same runtime directory
        h.advance(self.EVERY + 60.0)               # past the restarted service's own deadline
        relay.follow()
        self.assertEqual(h.m.state, "running")
        self.assertEqual((display.lit(relay.bus), relay.frames), (0, []), "the game read back: no sweep")
        h.runner.finish(sid, code=0)
        InTheLauncher.until_idle(h)
        self.assertFalse((run / "game").exists(), "the game's end cleared it")
        h.advance(5.0)
        relay.follow()
        self.assertEqual(display.lit(relay.bus), 1, "and care sweeps again")


class TheClient(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="fd", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.lines = []

    def answering(self, reply):
        """A control socket that answers every line with `reply`, for one connection at a time."""
        path = str(self.dir / "c.sock")
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(path)
        listener.listen()
        self.addCleanup(listener.close)

        def serve():
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                with conn:
                    conn.makefile("r").readline()
                    conn.sendall(json.dumps(reply).encode() + b"\n")
        __import__("threading").Thread(target=serve, daemon=True).start()
        return path

    def test_only_that_sessions_own_socket_is_taken_from_the_service(self):
        # The launcher binds what it takes as root (runtime_profiles.unit_properties); the service runs as its own user.
        sessions = self.dir / "sessions"
        sessions.mkdir()
        good = sessions / "s7.sock"
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(good))
        self.addCleanup(listener.close)
        (sessions / "s8.sock").write_text("not a socket")
        evil = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        evil.bind(str(sessions / "evil:x.sock"))
        self.addCleanup(evil.close)
        cases = {str(good): str(good), str(sessions / "s6.sock"): None, str(sessions / "s8.sock"): None,
                 "/var/lib/mun/launchd": None, str(sessions / "evil:x.sock"): None, 7: None}
        for answer, taken in cases.items():
            sid = {str(sessions / "s8.sock"): "s8", str(sessions / "evil:x.sock"): "evil:x"}.get(answer, "s7")
            said = []
            front = FrontDisplay(self.answering({"ok": True, "socket": answer}), log=said.append,
                                 sessions=str(sessions), timeout=2)
            self.assertEqual(front.open_session(sid, 1000), taken, answer)
            self.assertEqual(bool(said), taken is None, said)
            (self.dir / "c.sock").unlink()

    def listening(self):
        """A control socket that keeps every line it is sent, as JSON, one connection at a time."""
        path = str(self.dir / "l.sock")
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(path)
        listener.listen()
        self.addCleanup(listener.close)
        lines = []

        def serve():
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                with conn, conn.makefile("r") as reader:
                    lines.append(json.loads(reader.readline()))
        __import__("threading").Thread(target=serve, daemon=True).start()
        return path, lines

    def test_a_game_that_ended_well_gets_good_game_and_any_other_end_see_you(self):
        path, lines = self.listening()
        front = FrontDisplay(path, log=self.lines.append, stopping=lambda: False)
        ends = (("exited", GOOD_GAME), ("closed_by_player", GOOD_GAME), ("failed", FAREWELL), ("crashed", FAREWELL),
                ("start_failed", FAREWELL), ("cancelled", FAREWELL), ("no_image", FAREWELL), (None, FAREWELL))
        for reason, _ in ends:
            front.farewell("s1", reason)
        until = time.monotonic() + 5
        while len(lines) < len(ends) and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual([line["scene"] for line in lines], [scene for _, scene in ends])
        self.assertEqual({(line["scope"], line["loops"]) for line in lines}, {("farewell", 1)})
        self.assertEqual(set(GOOD_ENDS), {"exited", "closed_by_player"}, "a game ended well: exited, or closed")

    def test_the_farewell_is_one_play_of_see_you_and_none_while_the_console_shuts_down(self):
        path, lines = self.listening()
        stopping = [False]
        front = FrontDisplay(path, log=self.lines.append, stopping=lambda: stopping[0])
        front.farewell("s1")
        until = time.monotonic() + 5
        while not lines and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(lines, [{"op": "play", "scene": "seeYou", "scope": "farewell", "loops": 1}])
        stopping[0] = True
        front.farewell("s2")
        time.sleep(0.2)
        self.assertEqual(len(lines), 1, "nothing sent while the console shuts down")
        self.assertEqual(len(self.lines), 1)
        self.assertIn("shutting down", self.lines[0])

    def test_shutting_down_is_what_systemd_says_and_nothing_else(self):
        tools = self.dir / "bin"
        tools.mkdir()
        systemctl = tools / "systemctl"
        for state, expected in (("stopping", True), ("running", False), ("degraded", False), ("starting", False)):
            with self.subTest(state):
                systemctl.write_text('#!/bin/sh\n[ "$1" = is-system-running ] && echo %s\n' % state)
                systemctl.chmod(0o755)
                with unittest.mock.patch.dict(os.environ, {"PATH": str(tools)}):
                    self.assertEqual(system_stopping(), expected)
        systemctl.unlink()
        with unittest.mock.patch.dict(os.environ, {"PATH": str(tools)}):
            self.assertFalse(system_stopping(), "no systemctl: not shutting down, the farewell plays")

    def test_an_absent_service_is_said_once_and_costs_nothing(self):
        said = []
        front = FrontDisplay(str(self.dir / "none.sock"), log=said.append)
        t0 = time.monotonic()
        for _ in range(5):
            front.loading("s1", until_picture=True)
            front.done("s1")
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(len(said), 1)

    def test_against_the_display_service(self):
        service = ROOT / "services" / "mun-displayd" / "displayd.py"
        for sub in ("scenes", "state", "run"):
            (self.dir / sub).mkdir()
        frame = bytes([0x55]) * 8192
        (self.dir / "scenes" / (LOADING + ".bin")).write_bytes(frame * 3)
        (self.dir / "scenes" / "seeYou.bin").write_bytes(frame * 30)   # a second: seen by a status poll
        (self.dir / "scenes" / "stars.bin").write_bytes(frame)
        path, log = str(self.dir / "d.sock"), self.dir / "panel.log"
        proc = subprocess.Popen([sys.executable, str(service), "--scenes", str(self.dir / "scenes"), "--socket", path,
                                 "--state", str(self.dir / "state"), "--run", str(self.dir / "run"), "--fake", str(log)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(proc.kill)
        # The first real request must be possible before the one-shot loading message.
        with connect_control(proc, path) as ready:
            ready.sendall(b'{"op": "status"}\n')
            with ready.makefile("r") as reply:
                self.assertIn("display", json.loads(reply.readline()))

        def status():
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(5)
                conn.connect(path)
                conn.sendall(b'{"op": "status"}\n')
                with conn.makefile("r") as reply:
                    return json.loads(reply.readline())

        def settled(test):
            # The client writes and goes: the service acts on the line a moment later.
            until = time.monotonic() + 5
            while True:
                now = status()
                if test(now) or time.monotonic() > until:
                    return now

        front = FrontDisplay(path, log=self.lines.append, stopping=lambda: False)
        front.loading("s1", until_picture=True)
        shown = settled(lambda s: s["content"] is not None)
        self.assertEqual((shown["display"], shown["content"]["scope"], shown["content"]["scene"]), ("on", "s1", LOADING))
        front.loading("s2", until_picture=True)
        front.done("s1")  # a late clear from the earlier launch
        later = settled(lambda s: s["content"] and s["content"]["scope"] == "s2")
        time.sleep(0.2)
        later = status()
        self.assertEqual((later["display"], later["content"]["scope"]), ("on", "s2"))
        front.done("s2")
        dark = settled(lambda s: s["content"] is None)
        self.assertEqual(dark["display"], "off")
        self.assertFalse(dark["off"], "a cleared scene is not the player's Off")
        front.farewell("s2")
        farewell = settled(lambda s: s["content"] is not None)
        self.assertEqual((farewell["content"]["scene"], farewell["content"]["scope"]), ("seeYou", "farewell"))
        self.assertEqual(settled(lambda s: s["content"] is None)["display"], "off", "played once, then dark")
        self.assertEqual(self.lines, [])
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0)

    def test_the_launcher_never_asks_for_more_loops_than_the_service_takes(self):
        sys.path.insert(0, str(ROOT / "services" / "mun-displayd"))
        import player
        self.assertLessEqual(LOOPS_UNTIL_PICTURE, player.LOOPS_MAX)


class GamesEndpoint(InTheLauncher):
    """A game that declares `mun-display/1` gets its session's endpoint (front_display.py, launchd.py)."""

    PATH = "/run/mun-display/sessions/x.sock"

    def started(self, **launch):
        h, sid = self.launch(**launch)
        h.pump()
        h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        return h, sid

    def test_the_players_presses_during_a_game_keep_the_panel_awake_at_most_every_few_seconds(self):
        # The dashboard is stopped while the game runs; the launcher's reader of the controllers (system_button.py)
        # says when a key last went down, and the launcher passes it on, at most once every ACTIVITY_EVERY seconds.
        h, sid = self.launch(api="mun-display/1", endpoint=None)
        h.m.button = type("Presses", (), {"last_press": None, "held": lambda self: None, "watch": lambda self: None,
                                          "unwatch": lambda self: None})()
        h.pump()
        h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        told = lambda: h.front.calls.count(("activity",))
        h.advance(launchd.ACTIVITY_EVERY + 1)
        self.assertEqual(told(), 0, "no press, nothing said")
        h.m.button.last_press = h.m.clock()
        h.advance(0.5)
        self.assertEqual(told(), 1, "the first press is said at once")
        h.m.button.last_press = h.m.clock()
        h.advance(0.5)
        self.assertEqual(told(), 1, "another press within ACTIVITY_EVERY waits")
        h.advance(launchd.ACTIVITY_EVERY)
        self.assertEqual(told(), 2, "and is said once ACTIVITY_EVERY has passed")
        h.advance(launchd.ACTIVITY_EVERY * 2)
        self.assertEqual(told(), 2, "the same press is not said again")

    def test_a_declaring_game_gets_the_endpoint_in_its_unit_and_gives_it_back_at_the_end(self):
        h, sid = self.started(api="mun-display/1", endpoint=self.PATH)
        self.assertIn(("open_session", sid, h.m.runner.uid), h.front.calls)
        session = h.m.session
        self.assertEqual(session["display_socket"], self.PATH)
        props = runtime_profiles.unit_properties(runtime_profiles.GL_PROFILE, sid, Path("/x"), None, session["display_socket"])
        # "-" (systemd.exec, BindPaths=): a source that is gone when the unit starts is left out, not a failure.
        self.assertIn("BindPaths=-%s:%s" % (self.PATH, runtime_profiles.GAME_DISPLAY_SOCKET), props)
        env = runtime_profiles.unit_environment(runtime_profiles.GL_PROFILE, sid, session, Path("/x"))
        self.assertEqual(env["MUN_DISPLAY_SOCKET"], runtime_profiles.GAME_DISPLAY_SOCKET)
        h.runner.status[sid] = {"active": False, "finished": True, "code": 0, "signal": None}
        self.until_idle(h)
        self.assertEqual(h.front.calls[-4:], [("done", sid), ("close_session", sid), ("game", sid, False),
                                              ("farewell", sid, "exited")],
                         "the game's frame goes before the farewell is asked for")

    def test_a_game_that_does_not_declare_it_or_a_service_that_gives_none_changes_nothing(self):
        for launch in ({"api": None, "endpoint": self.PATH}, {"api": "mun-display/1", "endpoint": None}):
            h, sid = self.started(**launch)
            session = h.m.session
            self.assertFalse(session.get("display_socket"), launch)
            props = runtime_profiles.unit_properties(runtime_profiles.GL_PROFILE, sid, Path("/x"), None, session.get("display_socket"))
            self.assertFalse([p for p in props if p.startswith("BindPaths=")], launch)
            env = runtime_profiles.unit_environment(runtime_profiles.GL_PROFILE, sid, session, Path("/x"))
            self.assertNotIn("MUN_DISPLAY_SOCKET", env)
            h.runner.status[sid] = {"active": False, "finished": True, "code": 0, "signal": None}
            self.until_idle(h)
            # Asked for, an endpoint is given back even when no path came back: a reply too late for the launcher
            # still made one in the service, and closing a session it does not hold changes nothing there.
            asked = launch["api"] is not None
            self.assertEqual(("close_session", sid) in h.front.calls, asked, launch)
        self.assertNotIn("open_session", [c[0] for c in Calls().calls])


if __name__ == "__main__":
    unittest.main()
