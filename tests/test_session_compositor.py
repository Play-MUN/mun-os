"""The compositor of one session: its unit, its reports and its life (services/mun-launchd/session_compositor.py)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))

import session_compositor  # noqa: E402
from session_compositor import (OPEN_TIMEOUT, STOP_RETRY, STOP_TRIES, CompositorStatus, CompositorUnit,  # noqa: E402
                                DisplayLost, Leftovers, Report, SessionScreen, parse_report)

SID = "s0123456789"
# What the module writes (services/mun-compositor/src/report.h).
WRITTEN = {"format": 1, "session": SID, "clock": "monotonic", "presented_ns": 5_000_000_000, "error_ns": 2_000,
           "published_ns": 5_000_400_000, "width": 1920, "height": 1080}


class Reports(unittest.TestCase):
    def test_a_report_gives_the_picture_its_instants_and_their_error(self):
        self.assertEqual(parse_report(json.dumps(WRITTEN), SID), Report(5.0, 2e-6, 5.0004, 1920, 1080))

    def test_a_picture_whose_time_is_not_known_is_a_picture_all_the_same(self):
        self.assertEqual(parse_report(json.dumps(dict(WRITTEN, presented_ns=None, error_ns=None)), SID),
                         Report(None, 0.0, 5.0004, 1920, 1080))

    def test_what_is_not_this_sessions_report_as_agreed_is_none(self):
        changed = {"another session": {"session": "s9999999999"}, "another clock": {"clock": "realtime"},
                   "another format": {"format": 2}, "a format that is true": {"format": True},
                   "a format that is a fraction": {"format": 1.0}, "a time that is a word": {"presented_ns": "5"},
                   "a time that is true": {"presented_ns": True}, "a time and no error": {"error_ns": None},
                   "an error and no time": {"presented_ns": None}, "a negative error": {"error_ns": -1},
                   "no size": {"width": 0}, "a size that is a fraction": {"height": 10.5},
                   "no publication": {"published_ns": None}, "a time no clock reaches": {"presented_ns": 2**63}}
        for why, fields in changed.items():
            with self.subTest(why):
                self.assertIsNone(parse_report(json.dumps(dict(WRITTEN, **fields)), SID))
        for left_out in (*((field,) for field in WRITTEN), ("presented_ns", "error_ns")):
            for known in (WRITTEN, dict(WRITTEN, presented_ns=None, error_ns=None)):
                with self.subTest(left_out=left_out, presented=known["presented_ns"]):
                    text = json.dumps({key: value for key, value in known.items() if key not in left_out})
                    self.assertIsNone(parse_report(text, SID), "a time that is not known is said, not left out")
        for text in ("", "{", "[]", "null", "[" * 5000, json.dumps(WRITTEN)[:-10]):
            self.assertIsNone(parse_report(text, SID), text[:20])


class Unit(unittest.TestCase):
    """CompositorUnit over a systemctl that says what each test wants."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name)
        self.asked, self.said, self.code, self.error = [], "", 0, None
        self.unit = CompositorUnit(self.run_dir, self.systemctl)

    def systemctl(self, arguments, timeout):
        self.asked.append((arguments, timeout))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(arguments, self.code, self.said, "refused")

    def test_its_state_is_what_systemd_says(self):
        cases = {"ActiveState=active\nJob=0\nExecMainExitTimestampMonotonic=0\n": CompositorStatus("up"),
                 "ActiveState=active\n": CompositorStatus("up"),
                 "ActiveState=activating\n": CompositorStatus("up"),
                 "ActiveState=deactivating\nExecMainExitTimestampMonotonic=0\n": CompositorStatus("up"),
                 "ActiveState=inactive\nJob=412\n": CompositorStatus("up"),
                 "ActiveState=inactive\nJob=0\nExecMainExitTimestampMonotonic=0\n": CompositorStatus("ended"),
                 "ActiveState=inactive\nExecMainExitTimestampMonotonic=77\n": CompositorStatus("ended", 77),
                 "ActiveState=failed\nExecMainExitTimestampMonotonic=77\n": CompositorStatus("ended", 77),
                 "": CompositorStatus("unknown"), "nonsense\n": CompositorStatus("unknown")}
        for self.said, status in cases.items():
            with self.subTest(self.said):
                self.assertEqual(self.unit.status(SID), status)

    def test_a_systemd_that_does_not_answer_confirms_nothing(self):
        self.said = "ActiveState=inactive\n"
        for self.code, self.error in ((1, None), (0, subprocess.TimeoutExpired("systemctl", 5)), (0, OSError("none"))):
            with self.subTest(code=self.code, error=self.error):
                self.assertEqual(self.unit.status(SID).state, "unknown")
        self.unit.stop(SID, wait=1.5); self.unit.forget(SID)      # not raised: status() says what came of it
        self.assertIsNone(self.unit.sessions(), "which are left is not known, and that is not none")
        with self.assertRaises(DisplayLost):
            self.unit.start(SID)

    def test_every_question_is_bounded(self):
        self.said = "ActiveState=active\n"
        self.unit.start(SID); self.unit.status(SID); self.unit.stop(SID, wait=1.5); self.unit.stop(SID, kill=True)
        self.unit.forget(SID); self.unit.sessions()
        self.assertTrue(all(0 < timeout <= session_compositor.QUERY_TIMEOUT for _, timeout in self.asked))

    def test_a_start_that_is_refused_says_why(self):
        self.code = 1
        with self.assertRaisesRegex(DisplayLost, "refused"):
            self.unit.start(SID)

    def test_only_a_plain_file_of_the_sessions_directory_is_a_report(self):
        directory = self.run_dir / SID
        self.assertIsNone(self.unit.report(SID, "ready"), "no directory yet")
        directory.mkdir()
        self.assertIsNone(self.unit.report(SID, "ready"))
        (self.run_dir / "elsewhere").write_text(json.dumps(WRITTEN))
        (directory / "ready").symlink_to(self.run_dir / "elsewhere")
        self.assertIsNone(self.unit.report(SID, "ready"), "a link is not followed")
        (directory / "ready").unlink()
        os.mkfifo(directory / "ready")
        self.assertIsNone(self.unit.report(SID, "ready"), "nor is a pipe waited on")
        (directory / "ready").unlink()
        (directory / "ready").write_text(json.dumps(WRITTEN))
        self.assertEqual(self.unit.report(SID, "ready").at, 5.0)
        (directory / "ready").write_text(json.dumps(dict(WRITTEN, more="x" * session_compositor.REPORT_MAX)))
        self.assertIsNone(self.unit.report(SID, "ready"), "longer than any report is")

    def test_a_report_that_is_not_as_agreed_is_said_once_and_the_next_one_counts(self):
        directory, told = self.run_dir / SID, []
        directory.mkdir()
        unit = CompositorUnit(self.run_dir, self.systemctl, told.append)
        self.assertIsNone(unit.report(SID, "first_image"))
        self.assertEqual(told, [], "none yet is nothing to say")
        (directory / "first_image").write_text(json.dumps({**WRITTEN, "format": True}))
        for _ in range(3):
            self.assertIsNone(unit.report(SID, "first_image"))
        self.assertEqual(len(told), 1)
        self.assertIn(SID, told[0])
        (directory / "first_image").write_text(json.dumps(WRITTEN))
        self.assertEqual(unit.report(SID, "first_image").at, 5.0)
        self.assertEqual(len(told), 1)

    def test_the_sessions_left_are_those_of_systemd_and_those_of_the_directory(self):
        (self.run_dir / "s2").mkdir()
        self.said = ("mun-compositor@s1.service loaded failed failed MUN compositor\n"
                     "mun-compositor@s2.service loaded active running MUN compositor\nmun-compositor-other.service x\n")
        self.assertEqual(self.unit.sessions(), ["s1", "s2"])

    def test_what_the_console_lacks_is_named_in_turn(self):
        prefix, units = self.run_dir / "weston", self.run_dir / "units"
        self.assertIn("no compositor", session_compositor.missing(prefix, units))
        (prefix / "bin").mkdir(parents=True); (prefix / "lib" / "weston").mkdir(parents=True); units.mkdir()
        (prefix / "bin" / "weston").write_text("")
        self.assertIn("no compositor", session_compositor.missing(prefix, units), "there, and not a program")
        (prefix / "bin" / "weston").chmod(0o755)
        for needed in (prefix / "lib" / "weston" / "mun-session.so", prefix / "weston.ini", units / "mun-compositor@.service"):
            self.assertEqual(session_compositor.missing(prefix, units), f"no {needed}")
            needed.write_text("")
        self.assertIsNone(session_compositor.missing(prefix, units))


class FakeLine:
    """The launcher's connection to a compositor: `fell_at` is the test's."""

    def __init__(self):
        self.fell_at, self.closed = None, False

    def close(self):
        self.closed = True


class FakeUnit:
    """A compositor's unit as a session sees it: `state` and `reports` are the test's."""

    def __init__(self):
        self.state, self.exited_at, self.reports, self.calls, self.lines = "up", None, {}, [], []
        self.ends_on = ("stop",)                 # which requests end it: "stop", "kill"

    def start(self, sid):
        self.calls.append("start")

    def status(self, sid):
        return CompositorStatus(self.state, self.exited_at)

    def report(self, sid, name):
        return self.reports.get(name)

    def stop(self, sid, wait=0.0, kill=False):
        self.calls.append("kill" if kill else "stop")
        if self.calls[-1] in self.ends_on:
            self.state = "ended"

    def line(self, sid):
        self.lines.append(FakeLine())
        return self.lines[-1]

    def forget(self, sid):
        self.calls.append("forget")

    def sessions(self):
        return [SID] if self.state == "up" else []


READY = Report(100.2, 1e-6, 100.2, 1920, 1080)


class Life(unittest.TestCase):
    def setUp(self):
        self.now, self.unit = 100.0, FakeUnit()
        self.screen = SessionScreen(self.unit, SID, lambda: self.now)

    def test_it_is_open_when_its_loading_picture_is_up_and_not_before(self):
        self.screen.open()
        self.assertIsNone(self.screen.opened(), "asked for, and up: no picture yet")
        self.unit.reports["ready"] = READY
        self.unit.state = "unknown"
        self.assertIsNone(self.screen.opened(), "a file is not enough while systemd does not say it is up")
        self.unit.state = "up"
        self.assertEqual(self.screen.opened(), READY)

    def test_one_that_ends_first_is_lost_at_once_whatever_it_had_reported(self):
        self.screen.open()
        self.unit.reports["ready"], self.unit.state = READY, "ended"
        with self.assertRaisesRegex(DisplayLost, "ended before"):
            self.screen.opened()

    def test_the_bound_is_kept_to_the_instant(self):
        self.screen.open()
        self.now = 100.0 + OPEN_TIMEOUT
        self.assertIsNone(self.screen.opened(), "the bound itself is in time")
        self.now += 0.001
        with self.assertRaisesRegex(DisplayLost, "not ready in 10 s"):
            self.screen.opened()

    def test_an_ordinary_close_is_one_request(self):
        self.assertTrue(self.screen.close())
        self.assertEqual(self.unit.calls, ["stop", "forget"])

    def test_one_that_does_not_end_is_killed_a_bounded_number_of_times_and_then_only_watched(self):
        self.unit.ends_on = ()
        for _ in range(int(STOP_RETRY * (STOP_TRIES + 3) * 10)):
            self.assertFalse(self.screen.close())
            self.now += 0.1
        self.assertEqual(self.unit.calls, ["stop"] + ["kill"] * (STOP_TRIES - 1))
        self.assertTrue(self.screen.stuck)
        self.unit.state = "ended"
        self.assertTrue(self.screen.close(), "its end is seen whenever it comes")

    def test_one_that_ends_when_killed(self):
        self.unit.ends_on = ("kill",)
        self.assertFalse(self.screen.close())
        self.now += STOP_RETRY + 0.1
        self.screen.close()
        self.assertTrue(self.screen.close())
        self.assertFalse(self.screen.stuck)

    def opened(self):
        self.unit.reports["ready"] = READY
        self.screen.open()
        self.assertEqual(self.screen.opened(), READY)
        return self.unit.lines[-1]

    def test_it_is_ended_for_its_game_from_the_instant_its_connection_was_cut(self):
        line = self.opened()
        self.assertEqual(self.screen.status(), CompositorStatus("up"))
        line.fell_at = 101.5
        self.assertEqual(self.screen.status(), CompositorStatus("ended", 101_500_000), "its process is still there")
        self.unit.state, self.unit.exited_at = "ended", 101_590_000
        self.assertEqual(self.screen.status(), CompositorStatus("ended", 101_500_000))
        self.unit.exited_at = 101_499_000
        self.assertEqual(self.screen.status(), CompositorStatus("ended", 101_499_000), "the earlier of the two")

    def test_the_display_is_free_when_its_process_ended_and_not_when_it_fell(self):
        self.opened().fell_at = 101.5
        self.unit.ends_on = ()
        self.assertFalse(self.screen.close())
        self.unit.state = "ended"
        self.assertTrue(self.screen.close())

    def test_its_connection_is_closed_before_it_is_asked_to_end(self):
        line = self.opened()
        stop = self.unit.stop
        self.unit.stop = lambda *a, **k: (self.assertTrue(line.closed), stop(*a, **k))
        self.screen.close()
        self.assertEqual(self.unit.calls[1], "stop")

    def test_a_picture_with_no_connection_is_no_open_display(self):
        # Reported and up, and it answers no client: looked for until the bound, which is the same one.
        connect, self.unit.line = self.unit.line, lambda sid: None
        self.unit.reports["ready"] = READY
        self.screen.open()
        self.assertIsNone(self.screen.opened())
        self.now = 100.0 + OPEN_TIMEOUT
        self.assertIsNone(self.screen.opened())
        self.now += 0.001
        with self.assertRaisesRegex(DisplayLost, "answered no client in 10 s"):
            self.screen.opened()
        self.now, self.unit.line = 100.0 + OPEN_TIMEOUT, connect
        self.assertEqual(self.screen.opened(), READY, "one that comes late, and in time, is a connection")

    def test_the_bound_is_judged_once_the_connection_was_tried(self):
        def slow(sid):
            self.now = 100.0 + OPEN_TIMEOUT + 0.001
        self.unit.line, self.unit.reports["ready"] = slow, READY
        self.screen.open()
        self.now = 100.0 + OPEN_TIMEOUT
        with self.assertRaises(DisplayLost):
            self.screen.opened()

    def test_a_connection_that_is_cut_at_once_is_a_lost_display(self):
        cut = FakeLine()
        cut.fell_at = self.now
        self.unit.line, self.unit.reports["ready"] = lambda sid: cut, READY
        self.screen.open()
        with self.assertRaisesRegex(DisplayLost, "ended before"):
            self.screen.opened()

    def test_it_has_one_connection_however_often_it_is_asked_for(self):
        self.opened(); self.screen.opened(); self.screen.watch()
        self.assertEqual(len(self.unit.lines), 1)

    def test_a_game_taken_up_without_a_connection_has_systemds_word(self):
        self.unit.line = lambda sid: None
        self.screen.watch()
        self.assertEqual(self.screen.status(), CompositorStatus("up"))
        self.unit.state, self.unit.exited_at = "ended", 77
        self.assertEqual(self.screen.status(), CompositorStatus("ended", 77))

    def test_a_first_picture_says_when_it_was_read(self):
        self.assertIsNone(self.screen.first_image())
        report = self.unit.report

        def slow(sid, name):
            self.now += 0.040
            return report(sid, name)
        self.unit.report, self.unit.reports["first_image"] = slow, READY
        self.assertEqual(self.screen.first_image(), replace(READY, read=100.040))

    def test_no_answer_is_not_an_end(self):
        self.unit.ends_on, self.unit.state = (), "unknown"
        self.assertFalse(self.screen.close())
        self.assertNotIn("forget", self.unit.calls)


class Units:
    """The compositors an earlier launcher left, each a FakeUnit by its session; `left` None: systemd does not say."""

    def __init__(self, *sids):
        self.left, self.units = list(sids), {sid: FakeUnit() for sid in sids}

    def sessions(self):
        return self.left

    def __getattr__(self, name):
        return lambda sid, *args, **how: getattr(self.units[sid], name)(sid, *args, **how)


class Left(unittest.TestCase):
    def setUp(self):
        self.now, self.told = 100.0, []

    def leftovers(self, units, keep=None):
        return Leftovers(units, keep, lambda: self.now, self.told.append)

    def test_with_none_the_display_is_free_at_once(self):
        self.assertTrue(self.leftovers(Units()).gone())
        self.assertEqual(self.told, [])

    def test_all_are_ended_but_the_one_of_the_session_taken_up(self):
        units = Units("s1", "s2", "s3")
        self.assertTrue(self.leftovers(units, keep="s1").gone())
        self.assertEqual([units.units[sid].calls for sid in ("s1", "s2", "s3")], [[], ["stop", "forget"], ["stop", "forget"]])

    def test_one_that_does_not_end_keeps_the_display_and_is_said_once(self):
        for state in ("up", "unknown"):
            with self.subTest(state=state):
                self.told, units = [], Units("s1", "s2")
                units.units["s2"].ends_on, units.units["s2"].state = (), state
                leftovers = self.leftovers(units)
                for _ in range(int(STOP_RETRY * (STOP_TRIES + 2) * 10)):
                    self.assertFalse(leftovers.gone())
                    self.now += 0.1
                self.assertEqual(units.units["s2"].calls, ["stop"] + ["kill"] * (STOP_TRIES - 1), "as at a session's own end")
                self.assertEqual(len([text for text in self.told if "s2" in text]), 1)
                units.units["s2"].state = "ended"
                self.assertTrue(leftovers.gone())

    def test_which_are_left_is_asked_until_systemd_says(self):
        units = Units("s1")
        units.left = None
        leftovers = self.leftovers(units)
        self.assertEqual([leftovers.gone(), leftovers.gone(), len(self.told)], [False, False, 1])
        units.left = ["s1"]
        self.assertTrue(leftovers.gone())
        self.assertEqual(units.units["s1"].calls, ["stop", "forget"])


if __name__ == "__main__":
    unittest.main()
