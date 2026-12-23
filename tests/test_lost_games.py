"""A launcher that starts while a game runs that it cannot take up: its record
is missing, cut short, or does not say which game it is of. Asking systemd to stop it is not its end. Until systemd
says that it is over nothing of it is given back, and nothing else starts; then
it is closed, once, and the dashboard comes back.

The launcher's own commands and its reading of the answers, over a systemd that
stops a game when the test says so."""

import functools
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tests"))

import launchd  # noqa: E402
from launch_record import LaunchRecord  # noqa: E402
from test_launchd import Harness, game_card  # noqa: E402

SID = "s0123456789"
GAME, COMPOSITOR = f"mun-game-{SID}.service", f"mun-compositor@{SID}.service"
CLEANUP = launchd.CLEANUP_UNIT.format(sid=SID)
REQUEST = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}
WHOLE = {"slot": "c1", "insertion": "ins-1", "serial": "NPT-game", "card_id": "mun.collect", "title": "MUN Collect",
         "version": "0.1.0", "profile": "linux-arm64-gl-v0", "started_at": 1.0, "saves": None}
STOP_GAME = f"stop --no-block {GAME}"
STOP_COMPOSITOR = f"stop --no-block {COMPOSITOR}"
CLOCKS = f"stop {launchd.PERFORMANCE_UNIT}"
HOME = "start --no-block mun-shell.service"
# The launcher's step while it waits for a screen (HURRY_INTERVAL), and more
# than its unit gives a game between SIGTERM and SIGKILL (TimeoutStopSec=3s).
TICK, LONG = 0.1, 4.0


class Systemd:
    """What the launcher's units are, and what was asked of them, in order."""

    def __init__(self, **units):
        self.units = {name: {"ActiveState": state, "Job": "0"} for name, state in units.items()}
        self.asked = []             # every request, as one line; questions are counted apart
        self.questions = 0          # about the game
        self.takes = True           # the stop of a game: True, "refused" or "lost"
        self.answers = True         # questions about a game: True, "fails", "hangs" or "says nothing"

    def __call__(self, cmd, check=False, timeout=None, **_):
        assert cmd[0] == "systemctl", cmd
        verb, line = cmd[1], " ".join(cmd[1:])
        if verb == "list-units":
            named = cmd[-1].rstrip("*")
            return self.said("".join(f"{name} loaded {unit['ActiveState']} x a unit\n"
                                     for name, unit in self.units.items() if name.startswith(named)))
        if verb == "show":
            return self.show(cmd[2], cmd[cmd.index("-p") + 1].split(","), check, timeout)
        self.asked.append(line)
        if line == STOP_GAME and self.takes != True:  # noqa: E712 - a word otherwise
            if self.takes == "lost":
                assert timeout is not None, "asked without a limit, the launcher would wait for ever"
                raise subprocess.TimeoutExpired(cmd, timeout)
            return self.said("", 1, "Failed to stop: Transaction is destructive.")
        if verb == "stop" and self.units.get(cmd[-1], {}).get("ActiveState") in ("active", "activating"):
            self.units[cmd[-1]]["ActiveState"] = "deactivating"
        return self.said("")

    def show(self, name, wanted, check, timeout):
        if name == GAME:
            self.questions += 1
            if self.answers == "hangs":
                raise subprocess.TimeoutExpired("systemctl", timeout)
            if self.answers == "fails":
                if check:
                    raise subprocess.CalledProcessError(1, "systemctl")
                return self.said("", 1)
            if self.answers == "says nothing":
                return self.said("")
        unit = self.units.get(name, {"ActiveState": "inactive", "Job": "0"})
        # Only what was asked for is said.
        return self.said("".join(f"{key}={value}\n" for key, value in {
            # Every unit but a game's has its file in the image.
            "LoadState": "loaded" if name in self.units or not name.startswith("mun-game-") else "not-found",
            "SubState": "x", "Result": "success",
            "ExecMainStartTimestampMonotonic": "123" if name in self.units else "0", **unit}.items() if key in wanted))

    @staticmethod
    def said(out, code=0, error=""):
        return subprocess.CompletedProcess([], code, out, error)

    def ends(self, name=GAME):
        """systemd has seen the unit's last process go; after a game, its cleanup unit runs."""
        self.units[name].update(ActiveState="inactive", Job="0")
        if name == GAME:
            self.units[CLEANUP] = {"ActiveState": "active", "SubState": "exited"}


class Runner(launchd.Runner):
    """The launcher's, without the console's user."""

    def __init__(self, root):
        self.root, self.uid, self.gid = root, os.getuid(), os.getgid()


class Front:
    """The front display, told that a game is over."""

    def __init__(self):
        self.over = []

    def game(self, sid, active):
        if not active:
            self.over.append(sid)

    def __getattr__(self, name):
        return lambda *arguments, **named: None


RECORDS = (("missing", None), ("cut short", json.dumps(WHOLE)[:40]), ("empty", ""),
           # Whole, and not the record of any game.
           ("null", "null"), ("a list", "[]"), ("nothing in it", "{}"),
           ("no game named", json.dumps({**WHOLE, "serial": "", "card_id": None})))


def for_each_record(test):
    """`test(self, systemd)` of a running game whose record cannot be used, for each way in which it cannot."""
    @functools.wraps(test)
    def run(self):
        for name, record in RECORDS:
            with self.subTest(record=name):
                self.setUp()
                self.left(record)
                test(self, Systemd(**{GAME: "active"}))
    return run


class LostGame(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "launch"
        self.root.mkdir()
        self.record_file = Path(tmp.name) / "launches.jsonl"
        self.lines = []
        for patched in (unittest.mock.patch.object(launchd, "log", self.lines.append),
                        unittest.mock.patch.object(launchd.os, "chown", lambda *a, **k: None)):
            patched.start()
            self.addCleanup(patched.stop)

    def left(self, record, sid=SID):
        """What the launcher before leaves of its running game: `record` is
        the text of session.json, None when there is none."""
        self.record = record
        LaunchRecord(self.record_file, boot="boot-1").stage(sid, "accepted", title="MUN Collect")
        (self.root / sid / "work").mkdir(parents=True)
        (self.root / sid / "work" / "slot.sav").write_bytes(b"kept until the end")
        if record is not None:
            (self.root / sid / "session.json").write_text(record)

    def starts(self, systemd, result=None):
        """The launcher's own start (serve()), from the sessions it finds on."""
        run = unittest.mock.patch.object(launchd.subprocess, "run", systemd)
        run.start()
        self.addCleanup(run.stop)
        h = Harness(game_card())
        h.m.runner = Runner(self.root)
        h.m.shell, h.m.performance = launchd.ShellControl(), launchd.PerformanceHold()
        h.m.compositor = launchd.CompositorUnit(self.root.parent / "compositors")
        h.m.record = LaunchRecord(self.record_file, boot="boot-1")
        h.m.front = Front()
        if result:
            h.m.results.store(result)
        self.adopted = launchd.reconcile_sessions(h.m.runner, h.m, self.root, launchd.sweep_cleanups(h.m.runner, h.m))
        launchd.close_lost_launches(h.m.record, h.m)
        h.m.leftovers = launchd.Leftovers(h.m.compositor, h.m.session["id"] if h.m.session else None, h.m.clock, launchd.log)
        h.m.clear_display()
        return h

    def ticks(self, h, seconds):
        for _ in range(round(seconds / TICK)):
            h.advance(TICK)

    def nothing_given_back(self, h, systemd):
        """The session as the game needs it, and no other let in."""
        self.assertEqual([line for line in systemd.asked if line != STOP_GAME], [])
        self.assertEqual((self.root / SID / "work" / "slot.sav").read_bytes(), b"kept until the end")
        self.assertNotEqual((h.result() or {}).get("session"), SID, "it has not ended: no result says so")
        self.assertEqual(h.m.front.over, [])
        self.assertIn(SID, h.m.record.unfinished())
        self.assertEqual(h.m.launch(REQUEST)["error"]["code"], "busy")
        self.assertEqual(h.m.release_request("NPT-game")["error"]["code"], "in_use")
        self.assertEqual(h.m.snapshot()["state"], "stopping", "nobody is told that the console is free")
        self.assertTrue(h.m.hurried)

    def closed_once(self, h, systemd):
        """Everything given back, in order, once; and the next game opens."""
        self.assertFalse((self.root / SID).exists())
        self.assertEqual((h.result()["session"], h.result()["reason"]), (SID, "interrupted"))
        self.assertEqual(set(h.m.front.over), {SID})
        self.assertEqual(h.m.record.unfinished(), {})
        self.assertEqual([entry["last_stage"] for entry in h.m.record.entries() if entry["stage"] == "not_finished"],
                         ["accepted"])
        self.assertEqual((systemd.asked.count(CLOCKS), systemd.asked.count(HOME)), (1, 1))
        self.assertLess(systemd.asked.index(CLOCKS), systemd.asked.index(HOME))
        before = list(systemd.asked)
        self.ticks(h, 20)
        self.assertEqual([line for line in systemd.asked[len(before):] if SID not in line], [], "and it is over with")
        self.assertEqual((h.m.state, h.m.hurried), ("idle", False))
        self.assertTrue(h.m.launch(REQUEST)["accepted"])

    @for_each_record
    def test_nothing_is_given_back_until_systemd_says_that_it_is_over(self, systemd):
        h = self.starts(systemd)
        self.assertFalse(self.adopted)
        self.assertEqual(systemd.asked, [STOP_GAME])
        self.nothing_given_back(h, systemd)
        self.ticks(h, LONG)
        self.nothing_given_back(h, systemd)
        self.assertEqual(systemd.asked, [STOP_GAME], "it takes its time, and was asked already")
        systemd.ends()
        h.advance(TICK)
        self.closed_once(h, systemd)

    @for_each_record
    def test_a_unit_with_a_job_is_not_over(self, systemd):
        # Inactive and asked for: it is about to run.
        h = self.starts(systemd)
        systemd.units[GAME].update(ActiveState="inactive", Job="412")
        self.ticks(h, LONG)
        self.nothing_given_back(h, systemd)
        systemd.ends()
        h.advance(TICK)
        self.closed_once(h, systemd)

    @for_each_record
    def test_a_game_that_was_already_stopping_is_waited_for_too(self, systemd):
        systemd.units[GAME].update(ActiveState="deactivating", Job="77")
        h = self.starts(systemd)
        self.ticks(h, LONG)
        self.nothing_given_back(h, systemd)
        systemd.ends()
        h.advance(TICK)
        self.closed_once(h, systemd)

    @for_each_record
    def test_a_game_systemd_forgot_is_over(self, systemd):
        h = self.starts(systemd)
        systemd.ends()
        del systemd.units[GAME]
        h.advance(TICK)
        self.closed_once(h, systemd)

    @for_each_record
    def test_a_question_without_an_answer_ends_nothing_and_is_asked_again_with_pauses(self, systemd):
        h = self.starts(systemd)
        for systemd.answers in ("fails", "hangs", "says nothing"):
            before = systemd.questions
            self.ticks(h, 20)
            self.nothing_given_back(h, systemd)
            asked = systemd.questions - before
            self.assertGreaterEqual(asked, 4, "it is asked again")
            self.assertLessEqual(asked, 21, "once a second, not at every look")
        self.assertTrue([line for line in self.lines if "systemd does not say" in line])
        self.assertLess(len([line for line in self.lines if "systemd does not say" in line]), 10, "said, not repeated")
        systemd.answers = True
        systemd.ends()
        self.ticks(h, 2)
        self.closed_once(h, systemd)

    def request_not_taken(self, systemd, word):
        systemd.takes = word
        h = self.starts(systemd)
        self.ticks(h, 30)
        self.nothing_given_back(h, systemd)
        self.assertEqual(systemd.units[GAME]["ActiveState"], "active", "the case itself")
        self.assertGreaterEqual(systemd.asked.count(STOP_GAME), 3)
        self.assertLessEqual(systemd.asked.count(STOP_GAME), 11, "with time between, not at every look")
        self.assertTrue([line for line in self.lines if SID in line and "did not take the request to stop" in line])
        systemd.takes = True
        self.ticks(h, 6)
        self.assertEqual(systemd.units[GAME]["ActiveState"], "deactivating")
        self.nothing_given_back(h, systemd)
        systemd.ends()
        h.advance(TICK)
        self.closed_once(h, systemd)

    @for_each_record
    def test_a_request_that_was_refused_is_made_again(self, systemd):
        self.request_not_taken(systemd, "refused")

    @for_each_record
    def test_a_request_without_an_answer_is_made_again(self, systemd):
        self.request_not_taken(systemd, "lost")

    @for_each_record
    def test_the_game_then_its_compositor_then_the_dashboard(self, systemd):
        systemd.units[COMPOSITOR] = {"ActiveState": "active", "Job": "0"}
        h = self.starts(systemd)
        self.ticks(h, LONG)
        self.nothing_given_back(h, systemd)
        systemd.ends()
        h.advance(TICK)
        self.assertIn(STOP_COMPOSITOR, systemd.asked)
        self.ticks(h, LONG)
        self.assertNotIn(HOME, systemd.asked, "its compositor still has the display")
        self.assertEqual(h.m.launch(REQUEST)["error"]["code"], "busy")
        systemd.ends(COMPOSITOR)
        h.advance(TICK)
        order = [systemd.asked.index(line) for line in (STOP_GAME, STOP_COMPOSITOR, HOME)]
        self.assertEqual(order, sorted(order))
        self.closed_once(h, systemd)

    def test_a_game_with_its_record_is_taken_up(self):
        self.left(json.dumps(WHOLE))
        systemd = Systemd(**{GAME: "active"})
        h = self.starts(systemd)
        self.ticks(h, LONG)
        self.assertEqual((self.adopted, h.m.state, h.m.session["id"], systemd.asked), (True, "running", SID, []))
        self.assertIn(SID, h.m.record.unfinished())

    def test_a_record_that_names_its_game_in_one_way_is_enough(self):
        # An earlier launcher's may have no serial.
        for other in ("serial", "card_id"):
            with self.subTest(without=other):
                self.setUp()
                self.left(json.dumps({key: value for key, value in WHOLE.items() if key != other}))
                systemd = Systemd(**{GAME: "active"})
                h = self.starts(systemd)
                self.ticks(h, LONG)
                self.assertEqual((self.adopted, h.m.state, h.m.session["id"], systemd.asked), (True, "running", SID, []))

    @for_each_record
    def test_one_that_ended_before_the_launcher_looked_is_closed_at_once(self, systemd):
        # Its unit, kept for its result, then nothing but its directory.
        for left in ({"ActiveState": "failed", "Job": "0", "Result": "signal"}, None):
            if left is None:
                self.setUp()
                self.left(self.record)
                systemd = Systemd()
            else:
                systemd.units[GAME] = left
            h = self.starts(systemd)
            self.assertFalse(self.adopted)
            self.assertNotIn(STOP_GAME, systemd.asked)
            self.closed_once(h, systemd)

    @for_each_record
    def test_what_was_confirmed_of_its_saves_stays(self, systemd):
        # Its result was already stored, by a launcher that ended before it cleaned up.
        confirmed = {"session": SID, "reason": "exited", "message": "La sesión terminó", "acknowledged": True,
                     "saves": {"ok": True, "message": "Partida guardada", "notes": [{"code": "saved"}]}}
        h = self.starts(systemd, result=dict(confirmed))
        replies = []
        h.m.save_request(SID, {"type": "save", "schema": 1, "data": {"n": 1}}, replies.append)
        self.ticks(h, LONG)
        self.assertEqual(h.result(), confirmed)
        systemd.ends()
        h.advance(TICK)
        self.assertEqual(h.result(), confirmed)
        self.assertFalse((self.root / SID).exists())
        self.assertEqual((replies[0]["error"]["code"], h.stage_requests), ("no_session", []), "nothing reached the card")
        self.assertEqual(systemd.asked.count(HOME), 1)

    def test_one_that_is_taken_up_is_not_disturbed_by_one_that_is_not(self):
        other = "s9876543210"
        self.left(json.dumps(WHOLE), other)
        self.left(None)
        systemd = Systemd(**{f"mun-game-{other}.service": "active", GAME: "active"})
        h = self.starts(systemd)
        self.ticks(h, LONG)
        self.assertEqual((self.adopted, h.m.state, h.m.session["id"], systemd.asked), (True, "running", other, [STOP_GAME]))
        self.assertTrue((self.root / SID).exists())
        self.assertEqual(h.m.release_request("NPT-another")["error"]["code"], "in_use", "it may be the lost game's")
        systemd.ends()
        self.ticks(h, 1)
        self.assertFalse((self.root / SID).exists())
        self.assertEqual((h.m.state, h.m.session["id"], set(h.m.record.unfinished())), ("running", other, {other}))
        self.assertFalse({CLOCKS, HOME} & set(systemd.asked))
        self.assertIsNone(h.m.release_request("NPT-another"))
        systemd.ends(f"mun-game-{other}.service")
        self.ticks(h, 1)
        self.assertEqual((systemd.asked.count(CLOCKS), systemd.asked.count(HOME)), (1, 1))

    def test_the_session_taken_up_ends_after_the_game_that_was_not(self):
        other = "s9876543210"
        self.left(json.dumps(WHOLE), other)
        self.left(None)
        systemd = Systemd(**{f"mun-game-{other}.service": "active", GAME: "active"})
        h = self.starts(systemd)
        systemd.ends(f"mun-game-{other}.service")
        self.ticks(h, LONG)
        self.assertFalse({CLOCKS, HOME} & set(systemd.asked), "the other one still has the display")
        systemd.ends()
        self.ticks(h, 1)
        self.assertEqual((systemd.asked.count(CLOCKS), systemd.asked.count(HOME)), (1, 1))
        self.assertFalse((self.root / SID).exists() or (self.root / other).exists())

    @for_each_record
    def test_the_directories_of_sessions_that_are_over_are_swept_meanwhile(self, systemd):
        over = "s1111111111"
        self.left(json.dumps(WHOLE), over)
        (self.root / over).mkdir(exist_ok=True)
        h = self.starts(systemd)
        self.assertFalse((self.root / over).exists())
        self.assertEqual(h.m.front.over[:1], [over])
        self.assertTrue((self.root / SID).exists())
        self.assertNotIn(over, h.m.record.unfinished())
        self.assertIn(SID, h.m.record.unfinished())

    @for_each_record
    def test_the_next_launcher_goes_on_where_one_that_ended_meanwhile_left_it(self, systemd):
        self.nothing_given_back(self.starts(systemd), systemd)
        h = self.starts(systemd)
        self.ticks(h, LONG)
        self.nothing_given_back(h, systemd)
        systemd.ends()
        h.advance(TICK)
        self.closed_once(h, systemd)

    @for_each_record
    def test_its_cleanup_unit_is_watched_and_a_failure_is_told_with_its_result(self, systemd):
        h = self.starts(systemd)
        systemd.ends()
        systemd.units[CLEANUP] = {"ActiveState": "activating", "SubState": "start"}
        h.advance(TICK)
        self.assertNotIn("platform", h.result())
        systemd.units[CLEANUP].update(ActiveState="failed", SubState="failed", Result="exit-code")
        h.advance(TICK)
        self.assertIn("La limpieza de la sesión falló", h.result()["platform"]["message"])
        self.assertIn(f"reset-failed {CLEANUP}", systemd.asked)


if __name__ == "__main__":
    unittest.main()
