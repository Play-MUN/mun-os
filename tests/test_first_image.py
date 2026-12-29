"""A game's first picture: when the launcher can tell it, and the end of a
session that shows none (display_hold.py's replaced(), launchd.py's
FIRST_IMAGE_TIMEOUT)."""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tests"))

import display_hold  # noqa: E402
import launchd  # noqa: E402
import runtime_profiles  # noqa: E402
from launch_record import LaunchRecord  # noqa: E402
from first_image import FIRST_IMAGE_TIMEOUT  # noqa: E402
from test_launchd import FakeDRM, Harness, game_card  # noqa: E402

REQUEST = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}
# FakeDRM names the launcher's black buffer 50 (its DRM_ADDFB) and the shell's
# picture 40; a game's own is any other.
BLACK, GAME = 50, 77


class TheDisplay(unittest.TestCase):
    def setUp(self):
        self.drm = FakeDRM()
        self.display = display_hold.DisplayHold(ioctl=self.drm, opener=self.drm.open, closer=self.drm.close,
                                                log=launchd.log)

    def held(self):
        shown = self.display.current()
        self.drm.master = None              # the shell has stopped
        self.assertIsNotNone(self.display.hold(shown))
        self.assertEqual(self.drm.crtc_fb, BLACK)

    def test_nothing_held_nothing_told(self):
        self.assertIsNone(self.display.replaced())
        self.display.current()
        self.assertIsNone(self.display.replaced(), "the shell's picture is not a game's")

    def test_the_black_picture_is_not_a_first_picture(self):
        self.held()
        self.assertIs(self.display.replaced(), False)

    def test_the_games_own_buffer_is(self):
        self.held()
        self.drm.crtc_fb = GAME
        self.assertIs(self.display.replaced(), True)

    def test_a_display_turned_off_shows_no_picture(self):
        self.held()
        self.drm.crtc_fb = 0
        self.assertIs(self.display.replaced(), False)

    def test_a_card_that_does_not_answer_tells_nothing(self):
        self.held()
        self.drm.crtc_fb = GAME
        self.drm.fail = {"DRM_GETCRTC"}
        self.assertIsNone(self.display.replaced())

    def test_once_released_nothing_is_told(self):
        self.held()
        self.display.release()
        self.drm.crtc_fb = GAME
        self.assertIsNone(self.display.replaced())

    def test_it_only_reads(self):
        self.held()
        before = len(self.drm.calls)
        self.display.replaced()
        self.assertEqual(self.drm.calls[before:], ["DRM_GETCRTC"])
        self.assertIsNone(self.drm.master, "the launcher is not the display's master for asking")


class InTheLauncher(unittest.TestCase):
    def launch(self, profile=runtime_profiles.GL_PROFILE, master_after_stop=None):
        """A game of `profile` just started (state: starting), at t = 100."""
        card = game_card()
        card["info"]["profile"] = profile
        h = Harness(card)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        h.m.record = LaunchRecord(Path(tmp.name) / "launches.jsonl")
        h.drm = FakeDRM()
        h.m.display = display_hold.DisplayHold(ioctl=h.drm, opener=h.drm.open, closer=h.drm.close, log=launchd.log)

        def stop():
            h.shell.log.append("stop")
            h.drm.master = master_after_stop
        h.shell.stop = stop
        self.assertTrue(h.m.launch(REQUEST)["accepted"])
        h.pump()
        self.assertEqual(h.m.state, "starting")
        return h

    @staticmethod
    def stages(h):
        return [entry["stage"] for entry in h.m.record.entries()]

    @staticmethod
    def until_idle(h):
        for _ in range(20):
            if h.m.state == "idle":
                return
            h.advance(0.5)
            h.pump()
        raise AssertionError("the session did not end: " + h.m.state)

    def test_the_first_picture_is_noted_once_with_its_time(self):
        h = self.launch()
        h.advance(0.5)                      # t = 100.5: the unit is active
        self.assertEqual(h.m.state, "running")
        h.advance(0.5)                      # t = 101.0: still the black picture
        self.assertNotIn("first_image", self.stages(h))
        h.drm.crtc_fb = GAME
        h.advance(0.5)                      # t = 101.5
        entry, = [e for e in h.m.record.entries() if e["stage"] == "first_image"]
        self.assertEqual(entry["seconds"], 1.5, "from the launch's acceptance at t = 100")
        h.advance(0.5)
        h.advance(FIRST_IMAGE_TIMEOUT)
        self.assertEqual(self.stages(h).count("first_image"), 1)
        self.assertEqual(h.m.state, "running", "a game that has shown a picture is left alone")

    def test_a_game_that_shows_nothing_is_ended_as_no_image(self):
        h = self.launch()
        h.advance(0.5)
        h.advance(FIRST_IMAGE_TIMEOUT - 0.5)    # t = 100 + the timeout: the deadline itself
        self.assertEqual(h.m.state, "running", "not before the deadline has passed")
        h.advance(0.5)
        self.assertNotEqual(h.m.state, "running")
        self.assertEqual(h.runner.stopped, h.runner.started, "the game's unit is stopped")
        self.until_idle(h)
        self.assertEqual(h.result()["reason"], "no_image")
        self.assertEqual(h.shell.log[-1], "start", "and the dashboard is back")
        self.assertNotIn("first_image", self.stages(h))

    def test_the_system_button_cancels_until_the_first_picture_and_closes_after_it(self):
        for picture, reason in ((False, "cancelled"), (True, "closed_by_player")):
            with self.subTest(picture=picture):
                h = self.launch()
                h.advance(0.5)
                self.assertEqual(h.m.state, "running")
                if picture:
                    h.drm.crtc_fb = GAME
                    h.advance(0.5)
                h.m.system_button()
                self.assertEqual(h.runner.stopped, h.runner.started, "the unit is stopped either way")
                self.until_idle(h)
                self.assertEqual(h.result()["reason"], reason)
                self.assertEqual(h.shell.log[-1], "start")

    def test_a_picture_just_before_the_deadline_keeps_the_game(self):
        h = self.launch()
        h.advance(0.5)
        h.advance(FIRST_IMAGE_TIMEOUT - 1.0)
        h.drm.crtc_fb = GAME
        h.advance(0.5)
        h.advance(60.0)
        self.assertEqual(h.m.state, "running")
        self.assertIsNone(h.result())

    def test_a_game_that_ends_first_is_told_as_it_ended(self):
        h = self.launch()
        h.advance(0.5)
        h.runner.finish(h.runner.started[0], code=3, result="exit-code")
        h.advance(FIRST_IMAGE_TIMEOUT + 1)
        self.until_idle(h)
        self.assertEqual(h.result()["reason"], "failed")

    def test_a_framebuffer_game_is_never_bounded(self):
        h = self.launch(runtime_profiles.FRAMEBUFFER_PROFILE)
        h.advance(0.5)
        self.assertIsNone(h.m.session.get("image_deadline"))
        h.advance(FIRST_IMAGE_TIMEOUT * 10)
        self.assertEqual(h.m.state, "running")
        self.assertNotIn("DRM_GETCRTC", h.drm.calls, "its display is not even asked")

    def test_a_game_that_names_no_profile_is_never_bounded(self):
        # An earlier card names none and runs as a framebuffer game: the
        # lookup finds no profile, and a first picture is not waited for.
        h = self.launch(None)
        h.advance(0.5)
        self.assertIsNone(h.m.session.get("image_deadline"))
        h.advance(FIRST_IMAGE_TIMEOUT * 10)
        self.assertEqual(h.m.state, "running")

    def test_without_the_black_picture_up_nothing_is_bounded(self):
        # The shell did not let go of the display: hold() holds nothing.
        h = self.launch(master_after_stop="shell")
        self.assertIsNone(h.m.session.get("display"))
        h.advance(0.5)
        h.advance(FIRST_IMAGE_TIMEOUT * 2)
        self.assertEqual(h.m.state, "running")

    def test_a_display_that_stops_answering_ends_no_game(self):
        h = self.launch()
        h.advance(0.5)
        h.drm.fail = {"DRM_GETCRTC"}
        h.advance(0.5)
        h.drm.fail = set()
        h.advance(FIRST_IMAGE_TIMEOUT * 2)
        self.assertEqual(h.m.state, "running", "what cannot be told is not bounded, for the rest of the session")

    def test_the_timeout_is_longer_than_the_start_it_is_reasoned_from(self):
        # launchd.py: three times the longest start to a first picture measured, 40 s.
        self.assertEqual(FIRST_IMAGE_TIMEOUT, 3 * 40.0)

    def test_each_profile_says_whether_its_first_picture_can_be_told(self):
        self.assertEqual({name: runtime_profiles.sees_first_image(name) for name in runtime_profiles.PROFILES},
                         {"linux-arm64-v0": False, "linux-arm64-gl-v0": True, "linux-arm64-wayland-v0": True})
        self.assertFalse(runtime_profiles.sees_first_image(None), "a card that names none is a framebuffer game")


if __name__ == "__main__":
    unittest.main()
