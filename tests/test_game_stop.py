"""A game that the launcher runs and has to stop: the player held the system
button, its card is gone. `systemctl stop --no-block` is a request, and systemd
may refuse it or not answer. The game then goes on, and with it its session,
until systemd says that it is over; the request is made again meanwhile, and not
while the unit is stopping already. Then the session is closed, once, for the
reason it was stopped, and the dashboard comes back.

From Play on, with the launcher's own commands, over a systemd that stops a game
when the test says so (test_lost_games.py)."""

import sys
import tempfile
import unittest
import unittest.mock
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tests"))

import launchd  # noqa: E402
from launch_record import LaunchRecord  # noqa: E402
from test_launchd import Harness, game_card  # noqa: E402
from test_lost_games import CLOCKS, GAME, HOME, LONG, REQUEST, SID, STOP_GAME, Front, Runner, Systemd  # noqa: E402

SHELL = "mun-shell.service"
LOOK = 0.5      # between two looks of the launcher at a game (serve())


class Console(Systemd):
    """The same, and it starts games. The dashboard is there from its start to its stop."""

    def __call__(self, cmd, **options):
        if cmd[0] == "systemctl":
            if cmd[1] in ("start", "stop") and cmd[-1] == SHELL:
                self.units[SHELL] = {"ActiveState": "active" if cmd[1] == "start" else "inactive", "Job": "0"}
            told = super().__call__(cmd, **options)
            if "--value" in cmd:
                told.stdout = "".join(line.split("=", 1)[1] + "\n" for line in told.stdout.splitlines())
            return told
        self.units[cmd[cmd.index("--unit") + 1] + ".service"] = {"ActiveState": "active", "SubState": "running", "Job": "0"}
        return self.said("")


class GameStop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "launch"
        self.root.mkdir()
        self.lines, self.systemd = [], Console()
        for patched in (unittest.mock.patch.object(launchd, "log", self.lines.append),
                        unittest.mock.patch.object(launchd.os, "chown", lambda *a, **k: None),
                        unittest.mock.patch.object(launchd.uuid, "uuid4", lambda: uuid.UUID(SID[1:] + "0" * 22)),
                        unittest.mock.patch.object(launchd.subprocess, "run", self.systemd)):
            patched.start()
            self.addCleanup(patched.stop)
        self.h = Harness(game_card())
        self.h.m.runner, self.h.m.front = Runner(self.root), Front()
        self.h.m.shell, self.h.m.performance = launchd.ShellControl(), launchd.PerformanceHold()
        self.h.m.record = LaunchRecord(Path(tmp.name) / "launches.jsonl", boot="boot-1")

    def starting(self):
        self.assertTrue(self.h.m.launch(REQUEST)["accepted"])
        self.h.pump()
        self.assertEqual((self.h.m.state, self.systemd.units[GAME]["ActiveState"]), ("starting", "active"))

    def playing(self):
        self.starting()
        self.h.advance(LOOK)
        self.assertEqual(self.h.m.state, "running")
        (self.root / SID / "work" / "slot.sav").write_bytes(b"kept until the end")
        self.systemd.asked.clear()

    def looks(self, seconds):
        for _ in range(round(seconds / LOOK)):
            self.h.advance(LOOK)

    def all_kept(self):
        """The session as the game needs it, and no other let in."""
        self.assertEqual([line for line in self.systemd.asked if line != STOP_GAME], [])
        self.assertTrue((self.root / SID / "session.json").is_file())
        self.assertEqual((self.h.m.state, self.h.m.session["id"]), ("stopping", SID))
        self.assertEqual(self.h.m.front.over, [])
        self.assertIn(SID, self.h.m.record.unfinished())
        self.assertEqual(self.h.m.launch(REQUEST)["error"]["code"], "busy")

    def over_once(self, reason):
        """systemd sees the game go: everything given back, in order, once; and the next game opens."""
        self.systemd.ends()
        self.looks(20)
        self.assertEqual((self.h.m.state, self.h.result()["session"], self.h.result()["reason"]), ("idle", SID, reason))
        self.assertFalse((self.root / SID).exists())
        self.assertEqual((self.systemd.asked.count(CLOCKS), self.systemd.asked.count(HOME)), (1, 1))
        self.assertLess(self.systemd.asked.index(CLOCKS), self.systemd.asked.index(HOME))
        stages = [entry["stage"] for entry in self.h.m.record.entries()]
        self.assertEqual((stages.count("stopped"), stages.count("result")), (1, 1))
        self.assertEqual(self.h.m.record.unfinished(), {})
        self.assertTrue(self.h.m.launch(REQUEST)["accepted"])

    def test_a_request_that_was_taken_is_made_once(self):
        self.playing()
        self.h.m.system_button()
        self.looks(20)
        self.assertEqual(self.systemd.units[GAME]["ActiveState"], "deactivating", "the case itself")
        self.assertEqual(self.systemd.asked, [STOP_GAME])
        self.all_kept()
        self.over_once("closed_by_player")

    def not_taken(self, word):
        """The game goes on through 30 s of requests that systemd does not take, and ends by the first that it does."""
        self.systemd.takes = word
        self.h.m.system_button()
        self.looks(30)
        self.assertEqual(self.systemd.units[GAME]["ActiveState"], "active", "the case itself")
        self.all_kept()
        self.assertGreaterEqual(self.systemd.asked.count(STOP_GAME), 3)
        self.assertLessEqual(self.systemd.asked.count(STOP_GAME), 11, "with time between, not at every look")
        self.assertTrue([line for line in self.lines if SID in line and "did not take the request to stop" in line])
        self.systemd.takes = True
        self.looks(6)
        self.assertEqual(self.systemd.units[GAME]["ActiveState"], "deactivating")
        asked = self.systemd.asked.count(STOP_GAME)
        self.looks(20)
        self.assertEqual(self.systemd.asked.count(STOP_GAME), asked, "it is stopping")
        self.all_kept()

    def test_a_request_that_was_refused_is_made_again(self):
        self.playing()
        self.not_taken("refused")
        self.over_once("closed_by_player")

    def test_a_request_without_an_answer_is_made_again(self):
        self.playing()
        self.not_taken("lost")
        self.over_once("closed_by_player")

    def test_a_launch_that_was_cancelled_stays_so(self):
        self.starting()
        self.systemd.asked.clear()
        self.not_taken("refused")
        self.over_once("cancelled")

    def test_a_game_whose_card_is_gone_is_asked_again_too(self):
        self.playing()
        self.systemd.takes = "refused"
        self.h.cards.apply({"type": "snapshot", "cards": []})
        self.h.m.card_removed("c1", "ins-1")
        self.looks(LONG)
        self.all_kept()
        self.systemd.takes = True
        self.looks(6)
        self.h.cards.apply({"type": "snapshot", "cards": [game_card(insertion="ins-2")]})     # for the next game
        self.over_once("card_removed")

    def test_a_job_that_waits_is_let_be(self):
        self.playing()
        self.systemd.takes = "refused"
        self.h.m.system_button()
        for state in ("active", "inactive"):    # to be stopped, to be started
            self.systemd.units[GAME].update(ActiveState=state, Job="412")
            self.looks(20)
            self.assertEqual(self.systemd.asked, [STOP_GAME])
            self.all_kept()
        self.over_once("closed_by_player")

    def test_nothing_is_done_on_a_question_without_an_answer(self):
        self.playing()
        self.systemd.takes = "refused"
        self.h.m.system_button()
        for self.systemd.answers in ("fails", "hangs", "says nothing"):
            for _ in range(40):
                self.h.time += LOOK
                self.assertFalse(launchd.run_step(set(), "tick", self.h.m.tick))
            self.assertEqual(self.systemd.asked, [STOP_GAME])
            self.all_kept()
        self.systemd.answers = self.systemd.takes = True
        self.looks(1)
        self.assertEqual(self.systemd.units[GAME]["ActiveState"], "deactivating")
        self.over_once("closed_by_player")

    def test_a_game_that_ends_by_itself_meanwhile_is_closed_once(self):
        self.playing()
        self.systemd.takes = "refused"
        self.h.m.system_button()
        self.looks(LONG)
        self.over_once("closed_by_player")

    def test_the_save_that_was_confirmed_is_what_the_result_tells(self):
        self.playing()
        answers, card = [], []
        self.h.m.saver = lambda request, reply: (card.append(request["payload"]), reply({"ok": True}))
        self.h.m.save_request(SID, {"type": "save", "schema": 1, "data": {"level": 2}}, answers.append)
        self.h.pump()
        self.assertTrue(answers[0]["ok"], answers)
        self.not_taken("refused")
        self.h.m.save_request(SID, {"type": "save", "schema": 1, "data": {"level": 3}}, answers.append)
        self.h.pump()
        self.assertEqual(answers[1]["error"]["code"], "no_session", "it is told that this one is not kept")
        self.assertEqual(card, [{"level": 2}])
        self.over_once("closed_by_player")
        self.assertTrue(self.h.m.results.current()["saves"]["ok"])


if __name__ == "__main__":
    unittest.main()
