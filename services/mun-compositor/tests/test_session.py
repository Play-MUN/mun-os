"""The module in a real Weston, without a display (headless backend): what it
reports against what the compositor tells the game itself (tests/client.c).

    test_session.py WESTON MODULE CLIENT

It needs the console's Weston and runs where it is built (deploy/build.sh).
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

WESTON, MODULE, CLIENT = "weston", "", ""
SESSION = "s0123456789"
SECOND = 1_000_000_000


class Session:
    """A compositor for one game, as the console's unit runs it."""

    def __init__(self, session=SESSION):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.games = []
        env = {"PATH": "/usr/bin:/bin", "HOME": self.tmp.name, "XDG_RUNTIME_DIR": self.tmp.name}
        if session is not None:
            env["MUN_SESSION"] = session
        self.log = open(self.dir / "log", "wb")
        self.process = subprocess.Popen(
            [WESTON, "--backend=headless", "--renderer=pixman", "--shell=kiosk", "--socket=wayland-0", "--no-config",
             "--idle-time=0", "--width=1280", "--height=720", "--refresh-rate=60000", f"--modules={MODULE}"],
            env=env, stdout=self.log, stderr=self.log)

    def game(self, *how):
        env = {"XDG_RUNTIME_DIR": str(self.dir), "WAYLAND_DISPLAY": str(self.dir / "wayland-0")}
        game = subprocess.Popen([CLIENT, *how], env=env, stdout=subprocess.PIPE, text=True)
        self.games.append(game)
        return game

    def report(self, name, wait=5.0):
        """The report `name`, waited for up to `wait` seconds; None without it."""
        deadline = time.monotonic() + wait
        while True:
            try:
                return json.loads((self.dir / name).read_text())
            except FileNotFoundError:
                if time.monotonic() > deadline:
                    return None
            time.sleep(0.005)

    def output(self):
        self.log.flush()
        return (self.dir / "log").read_text()

    def close(self):
        for process in [*self.games, self.process]:
            process.terminate()
            process.wait(5)
        for game in self.games:
            game.stdout.close()
        self.log.close()
        self.tmp.cleanup()


def told(game, name):
    """When the compositor told the game its picture `name` was presented, converted here to CLOCK_MONOTONIC, and
    how far off that can be; with another clock's times, read now, after the picture."""
    clock = None
    for line in game.stdout:
        word, *rest = line.split()
        if word == "clock":
            clock = int(rest[0])
        elif word == "presented" and rest[0] == name:
            stamp = int(rest[1])
            break
    else:
        raise AssertionError(f"the game was never told of {name}")
    readings = []
    for _ in range(20):
        before, other, after = (time.clock_gettime_ns(c) for c in (time.CLOCK_MONOTONIC, clock, time.CLOCK_MONOTONIC))
        readings.append((after - before, before - other))
    width, offset = min(readings)
    # 500 ppm: the most NTP makes the two clocks differ (adjtimex(2)), over a second at most.
    return stamp + offset, width + SECOND // 2000


class Reports(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.addCleanup(self.session.close)
        self.ready = self.session.report("ready")
        self.assertIsNotNone(self.ready, "the loading picture was never presented")

    def presented_as_told(self, game, name):
        report = self.session.report("first_image")
        self.assertIsNotNone(report)
        at, margin = told(game, name)
        self.assertLessEqual(abs(report["presented_ns"] - at), report["error_ns"] + margin)
        return report

    def test_ready_once_the_socket_listens(self):
        self.assertEqual((self.ready["format"], self.ready["session"], self.ready["clock"]), (1, SESSION, "monotonic"))
        self.assertEqual((self.ready["width"], self.ready["height"]), (1280, 720))
        self.assertTrue((self.session.dir / "wayland-0").is_socket())

    def test_a_window_is_reported_with_the_time_the_game_was_told(self):
        started = time.monotonic_ns()
        report = self.presented_as_told(self.session.game("window"), "picture")
        self.assertGreater(report["presented_ns"], started)
        self.assertGreaterEqual(report["published_ns"], report["presented_ns"] - report["error_ns"])
        # The report follows its frame by one refresh and the scheduler: three refreshes of 60 Hz.
        self.assertLess(report["published_ns"] - report["presented_ns"], 3 * SECOND // 60)

    def test_a_late_picture_has_its_own_time_not_the_windows(self):
        started = time.monotonic_ns()
        report = self.presented_as_told(self.session.game("window", "700"), "picture")
        self.assertGreaterEqual(report["presented_ns"] - started, 700_000_000)

    def test_a_transparent_first_picture_counts(self):
        self.presented_as_told(self.session.game("transparent", "300"), "transparent")

    def test_no_window_and_a_window_without_a_picture_are_not_images(self):
        for how in ("none", "bufferless"):
            with self.subTest(how):
                self.session.game(how)
                self.assertIsNone(self.session.report("first_image", wait=1.0))

    def test_only_the_first_image_is_reported(self):
        self.session.game("window")
        first = self.session.report("first_image")
        game = self.session.game("window")
        told(game, "picture")
        self.assertEqual(self.session.report("first_image"), first)

    def test_a_game_that_dies_leaves_the_compositor_up(self):
        for how in (("window",), ("bufferless",), ("transparent", "10000")):
            game = self.session.game(*how)
            time.sleep(0.05)
            game.kill()
            game.wait(5)
        time.sleep(0.2)
        self.assertIsNone(self.session.process.poll())


class Refusals(unittest.TestCase):
    def test_a_compositor_without_a_session_does_not_start(self):
        for name in (None, "../other"):
            session = Session(name)
            self.addCleanup(session.close)
            self.assertNotEqual(session.process.wait(10), 0)
            self.assertIn("mun-session:", session.output())
            self.assertFalse((session.dir / "ready").exists())


if __name__ == "__main__":
    WESTON, MODULE, CLIENT = (os.path.abspath(path) for path in sys.argv[1:4])
    unittest.main(argv=[sys.argv[0], *sys.argv[4:]])
