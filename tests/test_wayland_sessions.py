"""Sessions of the Wayland profile in the launcher: the compositor before the
game and after it, the first picture by the compositor's own report, the
cache, the GPU's faults, and the way back to the dashboard. systemd, the
compositor and the kernel are doubles; docs/runtime.md is the contract."""
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tests"))

import display_hold  # noqa: E402
import launchd  # noqa: E402
import runtime_profiles  # noqa: E402
import session_compositor  # noqa: E402
from first_image import FIRST_IMAGE_TIMEOUT, REPORT_GRACE, FirstImage  # noqa: E402
from gpu_fault import GpuFaults, KernelLine  # noqa: E402
from launch_record import LaunchRecord  # noqa: E402
from session_compositor import OPEN_TIMEOUT, STOP_RETRY, STOP_TRIES, Leftovers, Report  # noqa: E402
from session_display import LOOK_EVERY  # noqa: E402
from shell_control import START_RETRY, START_TRIES  # noqa: E402
from test_launchd import FakeDRM, FakePerformance, Harness, game_card  # noqa: E402
from test_session_compositor import FakeUnit  # noqa: E402

REQUEST = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}
WAYLAND = "linux-arm64-wayland-v0"
EDITION = "ab" * 16


class Shell:
    """The shell's unit, its calls in the console's log; it runs once it is asked for, unless told otherwise."""

    def __init__(self, log):
        self.log, self.comes, self.up = log, True, True

    def stop(self):
        self.log.append("shell stops"); self.up = False

    def start(self):
        self.log.append("shell starts"); self.up = self.comes

    def running(self):
        return self.up


class Compositor(FakeUnit):
    """Its calls in the same log."""

    def __init__(self, log):
        super().__init__()
        self.log = log

    def start(self, sid):
        super().start(sid); self.log.append("compositor starts")

    def stop(self, sid, wait=0.0, kill=False):
        super().stop(sid, wait, kill); self.log.append("compositor stops" if not kill else "compositor killed")


class Caches:
    """The preparer, its answer the test's to give."""

    def __init__(self):
        self.asked = []

    def ask(self, key, done):
        self.asked.append((key, done))


class Console(Harness):
    def __init__(self, case, profile=WAYLAND, **harness):
        card = dict(game_card(), edition=EDITION)
        card["info"]["profile"] = profile
        super().__init__(card, **harness)
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.tmp, self.log = Path(tmp.name), self.shell.log
        self.m.record = LaunchRecord(self.tmp / "launches.jsonl")
        self.m.shell = self.shell = Shell(self.log)
        self.m.compositor = self.compositor = Compositor(self.log)
        self.m.performance = FakePerformance(self.log)
        self.kernel = []
        self.m.aside = lambda work: work()
        self.m.gpu_faults = GpuFaults(self.tmp / "gpu-faults", lambda text: None, lambda since: self.kernel)
        start, stop = self.runner.start_unit, self.runner.stop_unit
        self.runner.start_unit = lambda sid, session: (self.log.append("game starts"), start(sid, session))
        self.runner.stop_unit = lambda sid: (self.log.append("game stops"), stop(sid))

    def launch(self):
        answer = self.m.launch(REQUEST)
        assert answer["accepted"], answer
        self.sid = answer["session"]
        self.pump()
        return self

    def opened(self):
        """The compositor has its loading picture up."""
        self.compositor.reports["ready"] = Report(self.time, 1e-6, self.time, 1920, 1080)
        self.advance(0.1)
        return self

    def running(self):
        """A game of its own unit, started now, still without a picture."""
        self.launch().opened()
        self.started = self.time
        self.runner.status[self.sid].update(started_at=int(self.started * 1e6))
        self.advance(0.5)
        assert self.m.state == "running", self.m.state
        return self

    def picture(self, at, published=None):
        self.compositor.reports["first_image"] = Report(at, 1e-6, at if published is None else published, 1920, 1080)

    def ends(self, at=None, **how):
        self.runner.finish(self.sid, **how)
        self.runner.status[self.sid].update(started_at=int(self.started * 1e6),
                                            exited_at=int((self.time if at is None else at) * 1e6))

    def until_idle(self, seconds=60):
        for _ in range(int(seconds * 10)):
            if self.m.state == "idle":
                return self
            self.advance(0.1); self.pump()
        raise AssertionError("the session did not end: " + self.m.state)

    def stages(self):
        return [entry["stage"] for entry in self.m.record.entries()]

    def stage(self, name):
        entry, = [entry for entry in self.m.record.entries() if entry["stage"] == name]
        return entry


class Order(unittest.TestCase):
    def test_the_compositor_is_up_before_the_game_and_gone_before_the_dashboard(self):
        h = Console(self).running()
        h.picture(h.time); h.advance(0.5)
        h.ends(); h.until_idle()
        self.assertEqual(h.log, ["shell stops", "compositor starts", "performance on", "game starts",
                                 "compositor stops", "performance off", "shell starts"])
        self.assertEqual(h.result()["reason"], "exited")
        self.assertEqual(h.stages(), ["accepted", "staged", "shell_stopped", "compositor_started", "compositor_ready",
                                      "unit_started", "running", "first_image", "result", "compositor_closed", "shell_restored"])
        self.assertIn("forget", h.compositor.calls)

    def test_the_game_is_told_the_size_on_the_display_and_not_the_one_asked_for(self):
        h = Console(self)
        h.launch()
        h.compositor.reports["ready"] = Report(h.time, 0.0, h.time, 1280, 720)
        h.advance(0.1)
        self.assertEqual(h.m.session["display"], "1280x720")

    def test_the_consoles_mode_is_kept_from_the_shell_to_the_compositor(self):
        h = Console(self)
        drm = FakeDRM()
        h.m.display = display_hold.DisplayHold(ioctl=drm, opener=drm.open, closer=drm.close, log=lambda text: None)
        stop = h.shell.stop
        h.shell.stop = lambda: (stop(), setattr(drm, "master", None))
        h.launch()
        self.assertEqual(drm.crtc_fb, 50, "the black picture is on the display the compositor opens on")
        self.assertIsNone(drm.master, "and nobody holds it")
        h.opened(); h.started = h.time
        h.ends(); h.until_idle()
        self.assertIn("DRM_RMFB", drm.calls)

    def test_nothing_of_the_game_starts_while_the_compositor_opens(self):
        h = Console(self).launch()
        self.assertTrue(h.m.hurried, "the player looks at a black display")
        for _ in range(20):
            h.advance(0.1)
        self.assertEqual((h.m.state, h.runner.started), ("starting", []))
        h.opened()
        self.assertEqual(h.runner.started, [h.sid])
        self.assertFalse(h.m.hurried)

    def test_the_games_own_time_to_start_counts_from_the_compositor(self):
        h = Console(self).launch()
        h.advance(OPEN_TIMEOUT - 1); h.opened()
        h.runner.status[h.sid]["active"] = False
        h.advance(launchd.START_TIMEOUT - 0.5)
        self.assertEqual(h.m.state, "starting")

    def test_the_other_profiles_open_no_compositor(self):
        for profile in ("linux-arm64-v0", "linux-arm64-gl-v0"):
            with self.subTest(profile):
                h = Console(self, profile).launch()
                self.assertEqual((h.runner.started, h.compositor.calls), ([h.sid], []))


class Refused(unittest.TestCase):
    def test_a_console_without_the_profile_refuses_it_with_the_dashboard_on_screen(self):
        h = Console(self)
        h.m.unavailable = lambda profile: "no compositor at /x" if profile == WAYLAND else None
        answer = h.m.launch(REQUEST)
        self.assertEqual((answer["accepted"], answer["error"]["code"], answer["error"]["detail"]),
                         (False, "profile_unavailable", "no compositor at /x"))
        self.assertEqual((h.log, h.stage_requests, h.runner.dirs, h.m.state), ([], [], set(), "idle"))
        self.assertTrue(Console(self, "linux-arm64-gl-v0").m.launch(REQUEST)["accepted"])

    def test_each_piece_the_profile_needs(self):
        with tempfile.TemporaryDirectory() as tmp:
            dri, drivers = Path(tmp) / "dri", Path(tmp) / "icd.d"
            dri.mkdir(); drivers.mkdir()
            self.assertIn("no render node", runtime_profiles.missing(WAYLAND, dri, drivers))
            (dri / "card0").touch(); (dri / "renderD128").touch()
            self.assertIn("no Vulkan driver", runtime_profiles.missing(WAYLAND, dri, drivers))
            (drivers / "a.json").touch()
            self.assertIn("compositor", runtime_profiles.missing(WAYLAND, dri, drivers), "none on the machine of the tests")
            for profile in (None, "linux-arm64-v0", "linux-arm64-gl-v0"):
                self.assertIsNone(runtime_profiles.missing(profile, Path(tmp) / "none", Path(tmp) / "none"))


class Opening(unittest.TestCase):
    def lost(self, h):
        h.until_idle()
        self.assertEqual((h.result()["reason"], h.runner.started), ("display_lost", []))
        self.assertEqual(h.log[-1], "shell starts")
        self.assertNotIn("game starts", h.log)

    def test_one_that_is_refused_ends_or_takes_too_long_is_a_lost_display(self):
        h = Console(self)
        h.compositor.start = lambda sid: (_ for _ in ()).throw(session_compositor.DisplayLost("refused"))
        self.lost(h.launch())
        h = Console(self).launch()
        h.compositor.state = "ended"
        self.lost(h)
        h = Console(self).launch()
        h.advance(OPEN_TIMEOUT)
        self.assertEqual(h.m.state, "starting", "the bound itself is in time")
        self.lost(h)

    def test_one_that_answers_no_client_starts_no_game(self):
        h = Console(self).launch()
        connect, h.compositor.line = h.compositor.line, lambda sid: None
        h.opened()
        self.assertEqual((h.m.state, h.runner.started), ("starting", []), "reported and up, and nobody there")
        h.advance(OPEN_TIMEOUT - 1)
        self.assertEqual(h.m.state, "starting")
        self.lost(h)
        self.assertNotIn("compositor_ready", h.stages())
        h.compositor.line, h.compositor.state, h.compositor.reports = connect, "up", {}
        self.assertEqual(h.running().runner.started, [h.sid], "and the next launch is a launch")

    def test_one_that_falls_as_the_game_is_about_to_start_starts_no_game(self):
        h = Console(self).launch()
        # Between its being ready and the unit's start there is work to do: here, the clocks.
        h.m.performance.hold = lambda: setattr(h.compositor.lines[-1], "fell_at", h.time)
        h.opened()
        self.lost(h)
        self.assertNotIn("unit_started", h.stages())

    def test_the_player_or_the_card_can_end_it_meanwhile(self):
        for how, reason in ((lambda h: h.m.system_button(), "cancelled"), (lambda h: h.m.card_removed("c1", "ins-1"), "card_removed")):
            with self.subTest(reason):
                h = Console(self).launch()
                how(h)
                h.until_idle()
                self.assertEqual((h.result()["reason"], h.runner.started, h.compositor.state), (reason, [], "ended"))

    def test_a_game_that_cannot_be_started_is_not_a_lost_display(self):
        h = Console(self).launch()
        h.runner.fail_start = True
        h.opened(); h.until_idle()
        self.assertEqual((h.result()["reason"], h.compositor.state), ("start_failed", "ended"))


class FirstPicture(unittest.TestCase):
    def test_its_time_is_the_pictures_and_not_the_looks(self):
        h = Console(self).running()
        h.picture(h.started + 0.25, published=h.started + 0.26)
        h.advance(0.5)
        entry = h.stage("first_image")
        self.assertAlmostEqual(entry["game_seconds"], 0.25)
        self.assertAlmostEqual(entry["seconds"], h.started + 0.25 - 100.0)
        self.assertEqual((entry["presented"], entry["error"], entry["published"], entry["read"]),
                         (h.started + 0.25, 1e-6, h.started + 0.26, h.time))
        h.advance(FIRST_IMAGE_TIMEOUT * 2)
        self.assertEqual((h.m.state, h.stages().count("first_image")), ("running", 1))

    def test_its_report_is_read_after_it_was_written_however_long_the_tick_takes(self):
        h = Console(self).running()
        asked = h.runner.unit_status

        def slow(sid):                       # 40 ms for systemd's answer, and the picture comes meanwhile
            h.picture(h.time + 0.010, published=h.time + 0.020)
            h.time += 0.040
            return asked(sid)
        h.runner.unit_status = slow
        h.advance(0.1)
        noted = h.stage("first_image")
        self.assertEqual((round(noted["published"] - noted["presented"], 6), round(noted["read"] - noted["published"], 6)),
                         (0.010, 0.020), "on one clock, in the order it happened")

    def test_the_compositors_loading_picture_is_not_one(self):
        h = Console(self).running()
        h.advance(1.0)
        self.assertNotIn("first_image", h.stages())

    def test_one_whose_time_cannot_be_told_is_a_picture(self):
        h = Console(self).running()
        h.compositor.reports["first_image"] = Report(None, 0.0, h.time, 1920, 1080)
        h.advance(0.5)
        self.assertNotIn("seconds", h.stage("first_image"))
        h.advance(FIRST_IMAGE_TIMEOUT * 2)
        self.assertEqual(h.m.state, "running")

    def wait(self, presented=None, published=None, error=1e-6):
        """A game whose picture is presented and reported so long after its unit started; how it ends, or None."""
        since = 1000.0
        reports = []
        image = FirstImage(since, report=lambda: reports[0] if reports else None)
        now = since
        while image.waiting and now < since + FIRST_IMAGE_TIMEOUT + 10:
            now += 0.25
            if presented is not None and now >= since + published and not reports:
                reports.append(Report(since + presented, error, since + published, 1920, 1080))
            image.check(now)
        return image.state, now - since

    def test_the_deadline_is_of_the_picture_and_never_of_its_report(self):
        T = FIRST_IMAGE_TIMEOUT
        self.assertEqual(self.wait(T, T, error=0.0)[0], "shown", "at the deadline itself is in time")
        self.assertEqual(self.wait(T + 0.01, T + 0.02, error=0.02)[0], "shown", "it may have been, within its error")
        self.assertEqual(self.wait(T, T + 0.75)[0], "shown", "in time, told late")
        self.assertEqual(self.wait(T + 0.01, T + 0.02)[0], "absent", "late, told at once")
        self.assertEqual(self.wait(T - 1, T + REPORT_GRACE + 0.5)[0], "absent", "told later than is waited for")
        state, at = self.wait()
        self.assertEqual((state, at), ("absent", T + REPORT_GRACE + 0.25), "the first look past the grace")

    def test_a_game_with_no_picture_ends_as_no_image_and_a_late_one_says_when_it_was(self):
        for late in (None, 0.4):
            with self.subTest(late=late):
                h = Console(self).running()
                h.advance(h.started + FIRST_IMAGE_TIMEOUT - h.time)
                self.assertEqual(h.m.state, "running")
                if late is not None:
                    h.picture(h.started + FIRST_IMAGE_TIMEOUT + late)
                h.advance(REPORT_GRACE + 0.1)
                h.until_idle()
                self.assertEqual(h.result()["reason"], "no_image")
                self.assertEqual("120.400 s" in h.result()["detail"], late is not None)

    def test_the_units_own_start_is_what_counts(self):
        # systemd started the game 3 s after the launcher noted it: the deadline moves with it.
        h = Console(self).running()
        h.runner.status[h.sid]["started_at"] = int((h.started + 3) * 1e6)
        h.advance(h.started + 3 + FIRST_IMAGE_TIMEOUT + REPORT_GRACE - h.time)
        self.assertEqual(h.m.state, "running")
        h.advance(0.1)
        self.assertEqual(h.m.state, "stopping")

    def test_a_picture_shown_just_before_the_game_ended_is_noted(self):
        h = Console(self).running()
        h.picture(h.time + 0.1)
        h.ends(at=h.time + 0.2)
        h.advance(0.5); h.until_idle()
        self.assertIn("first_image", h.stages())
        self.assertEqual(h.result()["reason"], "exited")


class SystemButton(unittest.TestCase):
    """Cancelled or closed: whether the game was on the display when the hold was complete."""

    def pressed(self, picture=None, told=None):
        """The button's hold complete at 10 s of the game; its picture presented at `picture` s, told at `told`."""
        h = Console(self).running()
        h.advance(h.started + 9.9 - h.time)
        if picture is not None and told < 10.0:
            h.picture(h.started + picture); h.advance(0.0)
        h.advance(h.started + 10.3 - h.time)
        h.m.system_button(h.started + 10.0)
        self.assertEqual(h.log[-1], "game stops", "whatever it was, the game is stopped at once")
        if picture is not None and told >= 10.0:
            h.picture(h.started + picture)
        h.advance(0.1); h.until_idle()
        return h.result()["reason"]

    def test_by_the_instants_and_not_by_the_order_they_were_learned_in(self):
        self.assertEqual(self.pressed(), "cancelled", "no picture")
        self.assertEqual(self.pressed(picture=9.0, told=9.0), "closed_by_player")
        self.assertEqual(self.pressed(picture=9.99, told=10.4), "closed_by_player", "on the display, told after the stop")
        self.assertEqual(self.pressed(picture=10.0, told=10.4), "closed_by_player", "the same instant")
        self.assertEqual(self.pressed(picture=10.01, told=10.4), "cancelled", "the hold came first")

    def test_the_result_waits_for_the_game_and_says_it_was_stopped(self):
        h = Console(self).running()
        h.runner.stop_unit = lambda sid: None          # it takes its time
        h.m.system_button(h.time)
        h.advance(0.5)
        self.assertIsNone(h.result(), "not yet told")
        h.ends(code=0)
        h.until_idle()
        self.assertEqual((h.result()["reason"], h.stage("stopped")["code"]), ("cancelled", 0))


class Losing(unittest.TestCase):
    def test_a_compositor_that_falls_under_a_running_game_ends_the_session(self):
        h = Console(self).running()
        h.picture(h.time); h.advance(0.5)
        h.compositor.state, h.compositor.exited_at = "ended", int(h.time * 1e6)
        h.advance(2.0); h.until_idle()
        self.assertEqual((h.result()["reason"], h.runner.stopped), ("display_lost", [h.sid]))
        self.assertEqual(h.log[-1], "shell starts")

    def test_a_game_that_went_with_its_compositor_lost_its_display_and_keeps_its_own_end(self):
        h = Console(self).running()
        h.compositor.state, h.compositor.exited_at = "ended", int(h.time * 1e6)
        h.ends(at=h.time + 0.002, signal=6, result="core-dump")
        h.until_idle()
        self.assertEqual((h.result()["reason"], h.result()["signal"]), ("display_lost", 6))

    def test_a_compositor_whose_process_outlives_the_game_fell_first_all_the_same(self):
        # The order measured on a real one: cut, the game gone, and only then the process.
        for how in ({"code": 4}, {"signal": 5, "result": "core-dump"}):
            with self.subTest(**how):
                h = Console(self).running()
                h.compositor.lines[-1].fell_at = h.time
                h.compositor.state, h.compositor.exited_at = "ended", int((h.time + 0.090) * 1e6)
                h.ends(at=h.time + 0.008, **how)
                h.until_idle()
                result = h.result()
                self.assertEqual((result["reason"], result.get("code"), result.get("signal")),
                                 ("display_lost", how.get("code"), how.get("signal")))

    def both_end_while_asked(self, apart):
        """The game was running at the tick's start. While the launcher asks for the compositor the game ends
        by itself and the compositor falls `apart` seconds after it (None: when the game ended is not known)."""
        h = Console(self).running()
        h.picture(h.time); h.advance(0.5)
        asked = h.compositor.status

        def answer(sid):
            h.compositor.status = asked
            h.time += 0.010
            h.ends(at=h.time, code=4)
            h.compositor.lines[-1].fell_at = h.time + (apart or 0.0)
            if apart is None:
                h.runner.status[sid].update(exited_at=None)
            h.compositor.state, h.compositor.exited_at = "ended", int((h.time + 0.090) * 1e6)
            h.time += 0.100
            return asked(sid)
        h.compositor.status = answer
        h.advance(2.1)
        return h.until_idle()

    def test_a_game_that_ends_while_the_launcher_looks_is_told_by_the_instants(self):
        for apart, reason in ((-0.003, "display_lost"), (0.003, "failed"), (0.0, "failed"), (None, "failed")):
            with self.subTest(compositor_after=apart):
                h = self.both_end_while_asked(apart)
                self.assertEqual((h.result()["reason"], h.result()["code"]), (reason, 4), h.result())
                self.assertEqual(h.runner.stopped, [], "it had ended: it is not asked to")
                self.assertIn("compositor: ", h.result()["detail"], "the other end is said, whichever it was")

    def test_a_game_that_crashes_under_a_compositor_that_is_up_crashed(self):
        h = Console(self).running()
        h.ends(signal=11, result="core-dump")
        h.until_idle()
        self.assertEqual((h.result()["reason"], h.result()["signal"]), ("crashed", 11))
        self.assertTrue(h.compositor.lines[-1].closed)

    def crash(self, kernel, compositor_fell=None):
        h = Console(self).running()
        h.picture(h.time); h.advance(0.5)
        h.kernel = [KernelLine(h.time, text) for text in kernel(h)]
        if compositor_fell is not None:
            h.compositor.state, h.compositor.exited_at = "ended", int((h.time + compositor_fell) * 1e6)
        h.ends(signal=6, result="core-dump")
        h.until_idle()
        return h

    @staticmethod
    def offender(h, sid=None):
        return [f"msm_dpu x: [drm:recover_worker [msm]] *ERROR* 6.3.5.0: offending task: game (/run/mun/launch/{sid or h.sid}/game)"]

    def test_the_gpu_is_blamed_only_when_the_kernel_names_this_game(self):
        h = self.crash(self.offender)
        self.assertEqual((h.result()["reason"], h.result()["signal"]), ("gpu_lost", 6))
        kept = json.loads((h.tmp / "gpu-faults" / f"{h.sid}.json").read_text())
        self.assertEqual((kept["card_id"], kept["signal"], kept["gpu"]), ("mun.collect", 6, "6.3.5.0"))
        self.assertEqual(self.crash(lambda h: []).result()["reason"], "crashed")
        self.assertEqual(self.crash(lambda h: self.offender(h, "s9999999999")).result()["reason"], "crashed")

    def test_a_compositor_that_fell_before_is_the_cause_whatever_the_gpu(self):
        h = self.crash(self.offender, compositor_fell=-0.01)
        self.assertEqual(h.result()["reason"], "display_lost")
        self.assertIn("GPU 6.3.5.0", h.result()["detail"], "and it is said all the same")
        self.assertTrue((h.tmp / "gpu-faults" / f"{h.sid}.json").exists())

    def test_a_fault_a_game_got_over_is_kept_and_changes_nothing(self):
        h = Console(self).running()
        h.kernel = [KernelLine(h.time, text) for text in self.offender(h)]
        h.runner.finish(h.sid, code=0)
        h.until_idle()
        self.assertEqual((h.result()["reason"], h.result().get("detail", "")), ("exited", ""))
        self.assertTrue((h.tmp / "gpu-faults" / f"{h.sid}.json").exists())

    def test_a_game_the_console_stopped_did_not_lose_the_gpu(self):
        h = Console(self).running()
        h.kernel = [KernelLine(h.time, text) for text in self.offender(h)]
        h.m.system_button(h.time)
        h.advance(0.1); h.until_idle()
        self.assertEqual(h.result()["reason"], "cancelled")
        self.assertTrue((h.tmp / "gpu-faults" / f"{h.sid}.json").exists(), "but what hung it is kept")

    def test_nor_is_the_kernel_asked_of_a_game_of_another_profile(self):
        h = Console(self, "linux-arm64-gl-v0").launch()
        h.kernel = [KernelLine(h.time, text) for text in self.offender(h)]
        h.advance(0.5)
        h.runner.finish(h.sid, signal=6)
        h.until_idle()
        self.assertEqual(h.result()["reason"], "crashed")


class Closing(unittest.TestCase):
    def test_the_dashboard_waits_for_a_display_that_is_slow_to_be_free(self):
        h = Console(self).running()
        h.compositor.ends_on = ("kill",)
        h.ends(); h.advance(0.5)
        self.assertEqual((h.m.state, h.m.session["id"], h.m.hurried), ("stopping", h.sid, True), "the session keeps its identity")
        self.assertFalse(h.m.launch(REQUEST)["accepted"])
        self.assertNotIn("shell starts", h.log)
        h.until_idle(STOP_RETRY + 2)
        self.assertEqual(h.log[-3:], ["compositor killed", "performance off", "shell starts"])
        self.assertNotIn("platform", h.result())

    def test_one_that_never_ends_is_said_and_the_dashboard_is_not_started_over_it(self):
        h = Console(self).running()
        h.compositor.ends_on = ()
        h.ends()
        for _ in range(int(STOP_RETRY * (STOP_TRIES + 2) * 2)):
            h.advance(0.5)
        self.assertEqual((h.m.state, h.stages().count("display_stuck")), ("stopping", 1))
        self.assertNotIn("shell starts", h.log)
        self.assertEqual((h.result()["reason"], h.result()["platform"]["code"]), ("exited", "display_stuck"))
        h.compositor.state = "ended"
        h.until_idle(1)
        self.assertEqual(h.log[-1], "shell starts")

    def test_the_session_is_over_when_the_dashboard_runs_and_not_when_it_is_asked_for(self):
        h = Console(self).running()
        h.shell.comes = False
        h.ends(); h.until_idle()
        self.assertNotIn("shell_restored", h.stages())
        for _ in range(int(START_RETRY * (START_TRIES + 2) * 2)):
            h.advance(0.5)
        self.assertEqual(h.log.count("shell starts"), START_TRIES, "asked for again, a bounded number of times")
        self.assertNotIn("shell_restored", h.stages())
        h.shell.up = True
        h.advance(0.5)
        self.assertEqual(h.stages()[-1], "shell_restored")
        self.assertFalse(h.m.hurried)

    def test_another_game_starts_after_any_end(self):
        h = Console(self).running()
        h.compositor.state, h.compositor.exited_at = "ended", int(h.time * 1e6)
        h.ends(at=h.time + 1, signal=6); h.until_idle()
        first = h.sid
        h.compositor.state, h.compositor.reports = "up", {}
        h.running()
        self.assertNotEqual(h.sid, first)


class Cache(unittest.TestCase):
    def asked(self, **console):
        h = Console(self, **console)
        h.m.caches = Caches()
        h.launch()
        return h

    def test_the_game_waits_for_its_cache_with_the_dashboard_still_on_screen(self):
        h = self.asked()
        self.assertEqual((h.m.state, h.log), ("preparing", []))
        (key, done), = h.m.caches.asked
        self.assertEqual(key, "mun.collect@" + EDITION)
        done(Path("/var/lib/mun/cache") / key / "data"); h.pump()
        self.assertEqual((h.m.state, h.m.session["cache"]), ("starting", f"/var/lib/mun/cache/{key}/data"))
        self.assertTrue(h.stage("cache")["kept"])

    def test_without_one_or_without_an_answer_in_time_it_starts_all_the_same(self):
        h = self.asked()
        h.m.caches.asked[0][1](None); h.pump()
        self.assertEqual((h.m.state, h.m.session["cache"]), ("starting", None))
        h = self.asked()
        h.advance(launchd.CACHE_TIMEOUT)
        self.assertEqual(h.m.state, "preparing")
        h.advance(0.1)
        self.assertEqual((h.m.state, h.m.session["cache"]), ("starting", None))
        h.m.caches.asked[0][1](Path("/late")); h.pump()
        self.assertIsNone(h.m.session["cache"], "one that comes later is not used")

    def test_the_player_and_the_card_are_heard_meanwhile_and_a_late_answer_starts_nothing(self):
        for how, reason in ((lambda h: h.m.system_button(), "cancelled"), (lambda h: h.m.card_removed("c1", "ins-1"), "card_removed")):
            with self.subTest(reason):
                h = self.asked()
                how(h)
                self.assertEqual((h.m.state, h.result()["reason"]), ("idle", reason))
                h.m.caches.asked[0][1](Path("/late")); h.pump()
                self.assertEqual((h.m.state, h.runner.started), ("idle", []))
                self.assertNotIn("shell stops", h.log)

    def test_a_card_lost_while_the_cache_was_made_starts_nothing(self):
        h = self.asked()
        h.cards.connected = False; h.m.reader_disconnected()
        h.m.caches.asked[0][1](None); h.pump()
        self.assertEqual((h.result()["reason"], h.runner.started), ("card_removed", []))

    def test_only_a_known_edition_of_this_profile_has_one(self):
        for profile in ("linux-arm64-v0", "linux-arm64-gl-v0"):
            h = self.asked(profile=profile)
            self.assertEqual((h.m.caches.asked, h.runner.started), ([], [h.sid]))
        h = Console(self)
        h.m.caches = Caches()
        h.cards.active().pop("edition")
        h.launch()
        self.assertEqual((h.m.caches.asked, h.m.state), ([], "starting"))


class TheUnit(unittest.TestCase):
    """What the game's unit is given (runtime_profiles.py)."""
    DEST = Path("/run/mun/launch/s1")

    def made(self, cache=None, nodes=("/dev/dri/renderD128",)):
        with unittest.mock.patch.object(runtime_profiles, "render_nodes", lambda: list(nodes)):
            properties = runtime_profiles.unit_properties(WAYLAND, "s1", self.DEST, cache=cache)
        return properties, runtime_profiles.unit_environment(WAYLAND, "s1", {"display": "1280x720"}, self.DEST, cache=cache is not None)

    def test_the_render_node_sound_and_input_and_never_the_displays_card(self):
        properties, _ = self.made()
        self.assertEqual([entry for entry in properties if entry.startswith("DeviceAllow=")],
                         ["DeviceAllow=char-alsa rw", "DeviceAllow=char-input r", "DeviceAllow=/dev/dri/renderD128 rw"])
        self.assertEqual([entry for entry in properties if entry.startswith("SupplementaryGroups=")],
                         ["SupplementaryGroups=render", "SupplementaryGroups=audio", "SupplementaryGroups=input"])
        for limit in ("TasksMax=128", "MemoryMax=2G", "PrivateNetwork=yes", "ProtectSystem=strict", "NoNewPrivileges=yes"):
            self.assertIn(limit, properties)

    def test_the_other_profiles_limits_are_as_they_were(self):
        for profile, tasks, memory in (("linux-arm64-v0", "32", "512M"), ("linux-arm64-gl-v0", "64", "2G")):
            properties = runtime_profiles.unit_properties(profile, "s1", self.DEST)
            self.assertIn(f"TasksMax={tasks}", properties); self.assertIn(f"MemoryMax={memory}", properties)
            environment = runtime_profiles.unit_environment(profile, "s1", {}, self.DEST)
            self.assertFalse({"WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME", "MESA_SHADER_CACHE_DISABLE"} & set(environment))

    def test_its_environment(self):
        _, environment = self.made()
        self.assertEqual({name: environment.get(name) for name in (
            "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "MUN_DISPLAY_MODE", "MUN_RUNTIME_PROFILE", "SDL_VIDEODRIVER", "SDL_AUDIODRIVER",
            "SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS")},
            {"WAYLAND_DISPLAY": "/run/mun-compositor/s1/wayland-0", "XDG_RUNTIME_DIR": "/run/mun/launch/s1/work",
             "MUN_DISPLAY_MODE": "1280x720", "MUN_RUNTIME_PROFILE": WAYLAND, "SDL_VIDEODRIVER": "wayland", "SDL_AUDIODRIVER": "alsa",
             "SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS": "1"})

    def test_its_cache_or_none_and_then_mesa_keeps_nothing_in_memory(self):
        properties, environment = self.made(cache=Path("/var/lib/mun/cache/k/data"))
        self.assertIn("BindPaths=/var/lib/mun/cache/k/data:/run/mun/launch/s1/cache", properties)
        self.assertEqual((environment["XDG_CACHE_HOME"], "MESA_SHADER_CACHE_DISABLE" in environment), ("/run/mun/launch/s1/cache", False))
        properties, environment = self.made()
        self.assertFalse([entry for entry in properties if "cache" in entry])
        self.assertEqual(("XDG_CACHE_HOME" in environment, environment["MESA_SHADER_CACHE_DISABLE"]), (False, "true"))


class Restart(unittest.TestCase):
    """The launcher restarts under a game, whose compositor goes on."""

    def adopted(self, h):
        record = dict(h.runner.records[h.sid]) if getattr(h.runner, "records", None) else dict(h.m.session)
        again = Console(self)
        again.sid, again.started, again.time = h.sid, h.started, h.time
        again.m.compositor = again.compositor = h.compositor
        again.compositor.log = again.log
        again.runner.status = h.runner.status
        again.m.adopt(h.sid, json.loads(json.dumps(record)))
        return again

    def test_a_picture_still_waited_for_is_waited_for_from_the_same_start(self):
        h = self.adopted(Console(self).running())
        h.advance(h.started + FIRST_IMAGE_TIMEOUT + REPORT_GRACE - h.time)
        self.assertEqual(h.m.state, "running")
        h.advance(0.1); h.until_idle()
        self.assertEqual((h.result()["reason"], h.compositor.state), ("no_image", "ended"))

    def test_a_picture_already_noted_is_not_noted_again(self):
        first = Console(self).running()
        first.picture(first.time); first.advance(0.5)
        h = self.adopted(first)
        h.advance(FIRST_IMAGE_TIMEOUT * 2)
        self.assertEqual((h.m.state, "first_image" in h.stages()), ("running", False))
        h.m.system_button()
        h.until_idle()
        self.assertEqual(h.result()["reason"], "closed_by_player")

    def test_a_fall_after_the_restart_is_dated_as_one_before_it(self):
        h = self.adopted(Console(self).running())
        self.assertEqual(len(h.compositor.lines), 2, "a connection of the new launcher's own")
        h.compositor.lines[-1].fell_at = h.time
        h.compositor.state, h.compositor.exited_at = "ended", int((h.time + 0.090) * 1e6)
        h.ends(at=h.time + 0.008, code=4); h.until_idle()
        self.assertEqual(h.result()["reason"], "display_lost")

    def test_a_connection_that_is_not_there_is_asked_for_again_and_the_game_goes_on(self):
        first = Console(self).running()
        connect, first.compositor.line = first.compositor.line, lambda sid: None
        h = self.adopted(first)
        h.advance(LOOK_EVERY + 0.1)
        self.assertEqual((h.m.state, len(h.compositor.lines)), ("running", 1), "the earlier launcher's, and none of this one")
        h.compositor.line = connect
        for _ in range(3):
            h.advance(LOOK_EVERY + 0.1)
        self.assertEqual((h.m.state, len(h.compositor.lines)), ("running", 2), "one, and once")

    def with_leftover(self, h, state):
        """An earlier session's compositor, which does not end."""
        orphan = FakeUnit()
        orphan.state, orphan.ends_on, orphan.sessions = state, (), lambda: ["s9999999999"]
        h.m.leftovers = Leftovers(orphan, h.m.session["id"] if h.m.session else None, h.m.clock, lambda text: None)
        return orphan

    def test_the_dashboard_waits_for_what_an_earlier_launcher_left(self):
        for state in ("up", "unknown"):
            with self.subTest(state=state):
                h = Console(self)
                orphan = self.with_leftover(h, state)
                h.m.clear_display()
                for _ in range(int(STOP_RETRY * (STOP_TRIES + 2))):
                    h.advance(1.0)
                self.assertEqual((h.log, h.m.hurried), ([], True))
                answer = h.m.launch(REQUEST)
                self.assertEqual((answer["accepted"], answer["error"]["code"]), (False, "busy"))
                orphan.state = "ended"
                for _ in range(20):
                    h.advance(0.1)
                self.assertEqual((h.log, h.m.hurried), (["shell starts"], False), "once")
                h.running()

    def test_nor_does_it_come_back_over_it_when_the_game_taken_up_ends_first(self):
        h = self.adopted(Console(self).running())
        orphan = self.with_leftover(h, "up")
        h.advance(0.1)
        h.ends()
        for _ in range(50):
            h.advance(0.1)
        self.assertEqual((h.m.state, h.log.count("shell starts")), ("stopping", 0))
        orphan.state = "ended"
        h.until_idle(1)
        self.assertEqual((h.log.count("shell starts"), h.result()["reason"]), (1, "exited"))


if __name__ == "__main__":
    unittest.main()
