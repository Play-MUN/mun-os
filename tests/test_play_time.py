"""How long each game has been played (services/mun-launchd/play_time.py)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))

import play_time  # noqa: E402
from test_launchd import Harness, game_card  # noqa: E402

REQUEST = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}


class Kept(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "play-time.json"
        self.wall, self.said = 5000.0, []

    def counter(self):
        return play_time.PlayTime(self.path, wall=lambda: self.wall, log=self.said.append)

    def written(self):
        return json.loads(self.path.read_text())["games"]


class ASession(Kept):
    def test_it_counts_from_the_game_s_start_to_its_end_and_adds_up(self):
        h = Harness(game_card(card_id="mun.collect"))
        h.m.play_time = self.counter()
        for played in (40, 25):
            sid = h.m.launch(REQUEST)["session"]
            h.advance(7)                    # its preparation is not play
            self.assertEqual(h.m.state, "preparing")
            h.pump()
            h.advance(0.5)
            h.m.tick()                      # the first one with the game running
            self.assertEqual(h.m.state, "running")
            for _ in range(played):
                h.advance(1)
            h.runner.finish(sid)
            h.advance(0.5)
            h.advance(600)                  # nor are the menus
        entry = self.written()["mun.collect"]
        self.assertEqual(entry["sessions"], 2)
        self.assertAlmostEqual(entry["seconds"], 40 + 25, delta=2 * 0.5 + 1)    # a tick at each end, whole seconds
        # Its result says how long the last one was, and the shell is told the whole.
        self.assertAlmostEqual(h.m.results.current()["played"], 25, delta=1.5)
        self.assertEqual(h.m.snapshot()["played"], [{"id": "mun.collect", **entry}])

    def test_one_that_never_ran_says_nothing_of_it(self):
        h = Harness(game_card(card_id="mun.collect"))
        h.m.play_time = self.counter()
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.runner.finish(sid, code=203)      # before a tick saw it running
        h.advance(0.5)
        self.assertNotIn("played", h.m.results.current())
        self.assertEqual(h.m.snapshot()["played"], [])


class TheCount(Kept):
    A, B = {"id": "s1", "card_id": "org.example.a"}, {"id": "s2", "card_id": "org.example.b"}

    def test_a_loss_of_power_takes_no_more_than_the_time_between_two_writes(self):
        counter = self.counter()
        for now in range(0, 1001):
            counter.follow(self.A, float(now))
        # Nothing is said of an end: the console went off here.
        after = self.counter().games["org.example.a"]
        self.assertEqual((after["seconds"], after["sessions"]), (900, 1))

    def test_a_launcher_that_starts_again_goes_on_with_the_count(self):
        counter = self.counter()
        counter.follow(self.A, 0.0)
        counter.follow(self.A, 100.0)
        counter.follow(None, 101.0)
        counter = self.counter()
        counter.follow(self.A, 7.0)
        counter.follow(self.A, 57.0)
        counter.follow(None, 58.0)
        self.assertEqual(self.written()["org.example.a"], {"seconds": 150, "sessions": 2, "last": 5000, "saved": 0})

    def test_each_game_has_its_own_and_one_after_another_loses_nothing(self):
        counter = self.counter()
        counter.follow(self.A, 0.0)
        counter.follow(self.A, 30.0)
        counter.follow(self.B, 40.0)
        counter.follow(self.B, 45.0)
        counter.follow(None, 50.0)
        self.assertEqual({game: entry["seconds"] for game, entry in self.written().items()},
                         {"org.example.a": 30, "org.example.b": 5})

    def test_between_games_nothing_is_written(self):
        counter = self.counter()
        for now in range(1000):
            counter.follow(None, float(now))
        self.assertFalse(self.path.exists())

    def test_the_game_played_longest_ago_gives_its_place(self):
        counter = self.counter()
        with patch.object(play_time, "MAX_GAMES", 2):
            for n, game in enumerate(("a", "b", "a", "c")):
                self.wall = 1000.0 + n
                counter.follow({"id": f"s{n}", "card_id": game}, float(n))
            counter.follow(None, 9.0)
        self.assertEqual(sorted(self.written()), ["a", "c"])


class TheFile(Kept):
    A = TheCount.A

    def test_one_that_cannot_be_read_is_put_aside_and_the_count_begins_again(self):
        whole = {"seconds": 5, "sessions": 1, "last": 1}
        for bad in ("{", "[]", '{"games": 3}', '{"games": {"a": {"seconds": 1}}}',
                    json.dumps({"games": {"a": dict(whole, seconds=float("nan"))}}),
                    json.dumps({"games": {"a": dict(whole, last=float("inf"))}})):
            with self.subTest(bad):
                self.path.write_text(bad)
                counter = self.counter()
                self.assertEqual(counter.games, {})
                self.assertEqual(self.path.with_suffix(".damaged").read_text(), bad)
                counter.follow(self.A, 0.0)
                counter.follow(self.A, 5.0)
                counter.follow(None, 6.0)
                self.assertEqual(self.written()["org.example.a"]["seconds"], 5)

    def test_one_that_cannot_be_written_is_said_once_and_the_last_one_stays(self):
        counter = self.counter()
        counter.follow(self.A, 0.0)
        counter.follow(None, 1.0)
        before = self.path.read_text()
        with patch.object(play_time.os, "fsync", side_effect=OSError(28, "No space left on device")):
            for n in range(3):
                counter.follow(dict(self.A, id=f"again{n}"), 10.0 * n)
                counter.follow(None, 10.0 * n + 5)
        self.assertEqual((self.path.read_text(), len(self.said)), (before, 1))

    def test_a_save_that_was_kept_marks_its_game_and_only_it(self):
        counter = self.counter()
        for game in (TheCount.A, TheCount.B):
            counter.follow(game, 0.0)
        counter.follow(None, 1.0)
        nothing = {"card_id": "org.example.b", "saves": {"ok": True, "notes": [{"code": "no_save_asked"}]}}
        failed = {"card_id": "org.example.b", "saves": {"ok": False, "synced_at": None, "notes": [{"code": "not_delivered"}]}}
        for result in (nothing, failed, {"card_id": "org.example.b"}, {"card_id": "org.example.unknown", "saves": {"synced_at": 1}}):
            counter.ended(result)
        self.assertEqual([entry["saved"] for entry in self.written().values()], [0, 0])
        for kept in ({"synced_at": 1797214000}, {"notes": [{"code": "saved", "saved_at": 1797214000}]},
                     {"notes": [{"code": "save_unconfirmed"}, {"code": "saved_earlier", "saved_at": 1797214000}]}):
            with self.subTest(kept):
                counter.games["org.example.a"]["saved"] = 0
                counter.ended({"card_id": "org.example.a", "saves": kept})
                self.assertEqual({game: entry["saved"] for game, entry in self.written().items()},
                                 {"org.example.a": 1, "org.example.b": 0})
        # It stays, whatever the next session comes to.
        counter.ended(dict(nothing, card_id="org.example.a"))
        self.assertEqual(self.counter().games["org.example.a"]["saved"], 1)

    def test_a_file_written_before_saves_were_noted_is_read(self):
        self.path.write_text(json.dumps({"v": 1, "games": {"org.example.a": {"seconds": 9, "sessions": 1, "last": 4}}}))
        self.assertEqual(self.counter().told(), [{"id": "org.example.a", "seconds": 9, "sessions": 1, "last": 4, "saved": 0}])

    def test_the_interface_is_told_of_the_ones_played_last(self):
        counter = self.counter()
        with patch.object(play_time, "MAX_TOLD", 2):
            for n, game in enumerate(("a", "b", "a", "c")):
                self.wall = 1000.0 + n
                counter.follow({"id": f"s{n}", "card_id": game}, float(n))
            self.assertEqual([entry["id"] for entry in counter.told()], ["c", "a"])

    def test_no_path_keeps_nothing(self):
        counter = play_time.PlayTime(None)
        counter.follow(self.A, 0.0)
        counter.follow(None, 1.0)


if __name__ == "__main__":
    unittest.main()
