"""The launcher's durable record of launch stages (launch_record.py)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tests"))

import launch_record  # noqa: E402
import launchd  # noqa: E402
from test_launchd import Harness, game_card, unit_file  # noqa: E402

REQUEST = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}
# The game the fixture card holds.
CARD_ID = game_card()["info"]["id"]
# The order docs/runtime.md gives for a session that runs and ends.
WHOLE_SESSION = ["accepted", "staged", "shell_stopped", "unit_started", "running", "result", "shell_restored"]


class Recorded(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "launches.jsonl"
        self.messages = []

    def record(self, boot="boot-1", **options):
        return launch_record.LaunchRecord(self.path, boot=boot, log=self.messages.append, **options)

    def harness(self, boot="boot-1", **options):
        h = Harness(game_card(), **options)
        h.m.record = self.record(boot)
        return h

    def stages(self, sid=None):
        return [e["stage"] for e in launch_record.read(self.path) if sid is None or e["session"] == sid]


class TheStagesOfASession(Recorded):
    def test_a_session_that_runs_and_ends_leaves_every_stage_in_order(self):
        h = self.harness()
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.advance(0.5)
        h.runner.finish(sid)
        h.advance(0.5)
        self.assertEqual(h.m.state, "idle")
        self.assertEqual(self.stages(sid), WHOLE_SESSION)

    def test_each_stage_names_its_session_its_boot_and_the_time_since_boot(self):
        h = self.harness(boot="boot-7")
        h.m.record.uptime = lambda: 93.4567
        sid = h.m.launch(REQUEST)["session"]
        entry = launch_record.read(self.path)[0]
        self.assertEqual((entry["v"], entry["session"], entry["stage"], entry["boot"], entry["up"]),
                         (launch_record.VERSION, sid, "accepted", "boot-7", 93.457))
        self.assertEqual((entry["card_id"], entry["version"], entry["where"]), (CARD_ID, "0.1.0", "card"))

    def test_the_result_stage_says_how_the_game_ended(self):
        h = self.harness()
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.advance(0.5)
        h.runner.finish(sid, code=70, result="exit-code")
        h.advance(0.5)
        result = next(e for e in launch_record.read(self.path) if e["stage"] == "result")
        self.assertEqual((result["reason"], result["code"]), ("failed", 70))
        self.assertNotIn("signal", result, "a field with nothing to say is left out")

    def test_a_game_the_launcher_ends_leaves_how_it_went_down(self):
        # What systemd says of a unit it stopped: ended by SIGTERM or by an
        # exit of its own (success), killed past TimeoutStopSec (timeout), or
        # with a fault of its own on the way out.
        ends = ((None, 15, "success", False), (0, None, "success", False), (None, 9, "timeout", True),
                (None, 11, "core-dump", False), (3, None, "exit-code", False))
        for code, signal, unit, forced in ends:
            with self.subTest(code=code, signal=signal, unit=unit):
                h = self.harness()
                sid = h.m.launch(REQUEST)["session"]
                h.pump()
                h.advance(0.5)
                h.m.system_button()
                h.runner.finish(sid, code=code, signal=signal, result=unit)
                h.advance(0.5)
                self.assertEqual(self.stages(sid), WHOLE_SESSION[:-1] + ["stopped", "shell_restored"])
                stopped = next(e for e in launch_record.read(self.path) if e["session"] == sid and e["stage"] == "stopped")
                self.assertEqual((stopped.get("code"), stopped.get("signal"), stopped["unit"], stopped["forced"]),
                                 (code, signal, unit, forced))
                self.assertEqual(h.result()["reason"], "closed_by_player", "the player closed it, however it went down")

    def test_a_launch_that_fails_to_stage_never_claims_the_shell_was_stopped(self):
        h = self.harness(stage_ok=False)
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        self.assertEqual(self.stages(sid), ["accepted", "result", "shell_restored"])

    def test_a_unit_that_cannot_start_is_recorded_after_the_shell_stopped(self):
        h = self.harness()
        h.runner.fail_start = True
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        self.assertEqual(self.stages(sid), ["accepted", "staged", "shell_stopped", "result", "shell_restored"])

    def test_the_stage_is_on_disk_before_the_launcher_goes_on(self):
        h = self.harness()
        synced = []
        real = os.fsync

        def fsync(fd):
            synced.append(self.stages())
            return real(fd)

        with patch.object(os, "fsync", fsync):
            h.m.launch(REQUEST)
            seen_when_the_shell_stopped = []
            h.shell.stop = lambda: seen_when_the_shell_stopped.extend(self.stages())
            h.pump()
        self.assertIn(["accepted"], synced, "the accepted stage was written, then synced")
        self.assertEqual(seen_when_the_shell_stopped, ["accepted", "staged"],
                         "what came before the shell stopped was already in the file")


class TheFile(Recorded):
    def test_a_line_cut_short_by_a_loss_of_power_is_skipped(self):
        record = self.record()
        record.stage("s1", "accepted")
        with open(self.path, "a") as handle:
            handle.write('{"v": 1, "session": "s1", "sta')
        self.assertEqual(self.stages(), ["accepted"])
        record.stage("s2", "accepted")
        self.assertIn("s1", record.unfinished())

    def test_the_stage_after_a_line_cut_short_is_kept_whole(self):
        record = self.record()
        record.stage("s1", "accepted")
        with open(self.path, "a") as handle:
            handle.write('{"v": 1, "session": "s1", "sta')
        record.stage("s2", "accepted")
        record.stage("s2", "staged")
        self.assertEqual([(e["session"], e["stage"]) for e in record.entries()],
                         [("s1", "accepted"), ("s2", "accepted"), ("s2", "staged")])

    def test_a_line_cut_short_before_the_file_is_set_aside_stays_in_the_old_one(self):
        record = self.record(max_bytes=200)
        record.stage("s1", "accepted", title="x" * 120)
        with open(self.path, "a") as handle:
            handle.write('{"v": 1, "session": "s1", "sta' + "y" * 80)
        record.stage("s2", "accepted")
        self.assertEqual(launch_record.read(self.path)[0]["session"], "s2")
        self.assertFalse(self.path.read_text().startswith("\n"), "a new file needs no separator")
        self.assertEqual([e["session"] for e in record.entries()], ["s1", "s2"])

    def test_a_write_that_takes_part_of_a_stage_is_finished(self):
        write = os.write
        with patch.object(launch_record.os, "write", side_effect=lambda fd, data: write(fd, bytes(data[:9]))):
            self.record().stage("s1", "accepted", title="Northline")
        self.assertEqual([(e["stage"], e["title"]) for e in launch_record.read(self.path)], [("accepted", "Northline")])
        self.assertEqual(self.messages, [])

    def test_a_write_that_takes_nothing_is_a_failure_reported_once(self):
        record = self.record()
        with patch.object(launch_record.os, "write", return_value=0):
            record.stage("s1", "accepted")
            record.stage("s1", "staged")
        self.assertEqual(launch_record.read(self.path), [])
        self.assertEqual(len(self.messages), 1, self.messages)

    def test_a_title_holding_a_line_separator_stays_on_its_line(self):
        # U+2028 and U+2029 are line boundaries to str.splitlines(), and JSON
        # written with ensure_ascii=False keeps them as they are.
        title = "North\u2028line\u2029"
        self.record().stage("s1", "accepted", title=title)
        self.assertEqual([e["title"] for e in launch_record.read(self.path)], [title])

    def test_lines_that_are_not_stages_are_skipped(self):
        self.path.write_text('[1, 2]\n"text"\n{"session": 3, "stage": "accepted"}\n{"session": "s1"}\n'
                             '{"session": "s1", "stage": "accepted"}\n')
        self.assertEqual(self.stages(), ["accepted"])

    def test_the_record_never_holds_more_than_two_files_of_the_limit(self):
        limit = 2000
        record = self.record(max_bytes=limit)
        for number in range(400):
            record.stage(f"s{number}", "accepted", title="x" * 40)
        files = sorted(p.name for p in self.path.parent.iterdir())
        self.assertEqual(files, ["launches.jsonl", "launches.jsonl.1"])
        longest = len(json.dumps(launch_record.read(self.path)[-1])) + 1
        for name in files:
            self.assertLess((self.path.parent / name).stat().st_size, limit + longest)
        self.assertEqual(record.entries()[-1]["session"], "s399", "the newest stage is always kept")

    def test_a_record_that_cannot_be_written_does_not_stop_a_launch_and_is_reported_once(self):
        h = self.harness()
        h.m.record.path = self.path.parent / "missing" / "launches.jsonl"
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        self.assertEqual(h.runner.started, [sid])
        self.assertEqual(len(self.messages), 1, self.messages)

    def test_without_a_path_nothing_is_kept(self):
        record = launch_record.LaunchRecord(None)
        record.stage("s1", "accepted")
        self.assertEqual((record.entries(), record.unfinished(), record.close_unfinished()), ([], {}, {}))


class WhatALaterLauncherFinds(Recorded):
    def cut_short(self, boot="boot-1"):
        """A session that reached `running` and was never brought back."""
        h = self.harness(boot)
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.advance(0.5)
        return sid

    def test_a_session_the_console_cut_short_is_closed_as_such(self):
        sid = self.cut_short("boot-1")
        later = self.record("boot-2")
        self.assertEqual(list(later.unfinished()), [sid])
        closed = later.close_unfinished()
        self.assertEqual(closed[sid]["stage"], "running")
        last = launch_record.read(self.path)[-1]
        self.assertEqual((last["stage"], last["last_stage"], last["cause"], last["boot"]),
                         ("not_finished", "running", "console_restarted", "boot-2"))
        self.assertEqual(later.unfinished(), {}, "closed once, never again")

    def test_a_session_only_the_launcher_left_is_told_apart(self):
        self.cut_short("boot-1")
        self.record("boot-1").close_unfinished()
        self.assertEqual(launch_record.read(self.path)[-1]["cause"], "launcher_restarted")

    def test_the_session_this_launcher_took_over_stays_open(self):
        sid = self.cut_short("boot-1")
        later = self.record("boot-1")
        self.assertEqual(later.close_unfinished(keep={sid}), {})
        self.assertEqual(list(later.unfinished()), [sid])

    def test_a_finished_session_is_not_touched(self):
        h = self.harness()
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.advance(0.5)
        h.runner.finish(sid)
        h.advance(0.5)
        self.assertEqual(self.record("boot-2").close_unfinished(), {})

    def test_the_player_is_told_about_the_session_the_console_cut_short(self):
        sid = self.cut_short("boot-1")
        after = Harness(game_card())
        after.m.record = self.record("boot-2")
        launchd.close_lost_launches(after.m.record, after.m)
        result = after.result()
        self.assertEqual((result["session"], result["reason"], result["card_id"], result["version"]),
                         (sid, "interrupted", CARD_ID, "0.1.0"))
        self.assertIn("running", result["detail"])
        self.assertFalse(result["acknowledged"])

    def test_the_session_the_console_cut_short_says_where_it_saves_and_its_edition(self):
        h = Harness(dict(game_card(), edition="e" * 64, library={"location": "console", "key": "console/collect.mun"}))
        h.m.record = self.record("boot-1")
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.advance(0.5)
        after = Harness(game_card())
        after.m.record = self.record("boot-2")
        launchd.close_lost_launches(after.m.record, after.m)
        result = after.result()
        self.assertEqual((result["session"], result["where"], result["edition"]), (sid, "console", "e" * 64))

    def test_a_record_written_before_says_neither(self):
        self.path.write_text('{"v": 1, "boot": "boot-1", "up": 1, "at": 1, "session": "s1", "stage": "accepted", '
                             '"card_id": "mun.collect", "title": "MUN Collect", "version": "0.1.0"}\n')
        after = Harness(game_card())
        after.m.record = self.record("boot-2")
        launchd.close_lost_launches(after.m.record, after.m)
        self.assertEqual(after.result()["reason"], "interrupted")
        self.assertFalse({"where", "edition"} & set(after.result()))

    def test_a_session_closed_after_a_line_cut_short_is_told_once(self):
        # Power lost while the stage after `running` was being written: the
        # next boot closes the session and tells the player; every boot
        # after finds it closed.
        sid = self.cut_short("boot-1")
        with open(self.path, "a") as handle:
            handle.write('{"v": 1, "session": "%s", "stage": "res' % sid)
        told = []
        for boot in ("boot-2", "boot-3"):
            after = Harness(game_card())
            after.m.record = self.record(boot)
            launchd.close_lost_launches(after.m.record, after.m)
            result = after.result()
            told.append(result and (result["session"], result["reason"]))
        self.assertEqual(told, [(sid, "interrupted"), None])
        self.assertEqual(self.record("boot-4").unfinished(), {})

    def test_a_launcher_restart_leaves_the_result_to_the_session_files(self):
        self.cut_short("boot-1")
        after = Harness(game_card())
        after.m.record = self.record("boot-1")
        launchd.close_lost_launches(after.m.record, after.m)
        self.assertIsNone(after.result(), "reconcile_sessions() stores that one from what is under the launch root")
        self.assertEqual(launch_record.read(self.path)[-1]["stage"], "not_finished")

    def test_a_result_already_stored_is_not_replaced(self):
        self.cut_short("boot-1")
        after = Harness(game_card())
        after.m.record = self.record("boot-2")
        after.m.results.store({"session": "sother", "reason": "exited"})
        launchd.close_lost_launches(after.m.record, after.m)
        self.assertEqual(after.result()["session"], "sother")

    def test_an_adopted_session_is_recorded_and_left_open(self):
        sid = self.cut_short("boot-1")
        after = Harness(game_card())
        after.m.record = self.record("boot-1")
        after.m.adopt(sid, {"slot": "c1", "serial": "NPT-game", "card_id": CARD_ID, "version": "0.1.0",
                            "dest": "/run/mun/launch/" + sid})
        launchd.close_lost_launches(after.m.record, after.m)
        self.assertEqual(self.stages(sid)[-1], "adopted")
        self.assertIsNone(after.result())


# The two refusals preflight.refusal() answers with (docs/runtime.md, Before
# the dashboard stops): one without detail, one with.
NO_DISPLAY = {"code": "no_display", "message": "No hay ninguna pantalla conectada a la consola"}
TOO_HOT = {"code": "too_hot", "message": "La consola está demasiado caliente para arrancar un juego",
           "detail": "cpu0-thermal: 104.0 °C, límite 100.0 °C"}
# A record an earlier launcher left: one session brought back to the shell,
# one cut short at `running`, and a last line cut short by a loss of power.
EARLIER = [
    '{"v":1,"boot":"boot-1","up":10.5,"at":1797214700.5,"session":"s1","stage":"accepted","card_id":"mun.collect",'
    '"title":"MUN Collect","version":"0.1.0","where":"card"}',
    '{"v":1,"boot":"boot-1","up":11.5,"at":1797214701.5,"session":"s1","stage":"result","reason":"exited","code":0}',
    '{"v":1,"boot":"boot-1","up":12.5,"at":1797214702.5,"session":"s1","stage":"shell_restored"}',
    '{"v":1,"boot":"boot-1","up":20.5,"at":1797214710.5,"session":"s2","stage":"accepted","card_id":"mun.collect",'
    '"title":"MUN Collect","version":"0.1.0","where":"card"}',
    '{"v":1,"boot":"boot-1","up":21.5,"at":1797214711.5,"session":"s2","stage":"running"}',
]
EARLIER_TORN = '{"v":1,"boot":"boot-1","up":22.5,"session":"s2","stage":"res'


class RefusedLaunches(Recorded):
    """A launch refused before the dashboard stops is kept as an attempt,
    apart from the sessions, and changes nothing else."""

    def refuse(self, refusal, boot="boot-1", card=None):
        h = Harness(card or game_card())
        h.m.record = self.record(boot)
        h.m.preflight = lambda: dict(refusal)
        return h, h.m.launch(REQUEST)

    def lines(self):
        return [json.loads(line) for line in self.path.read_text().split("\n") if line]

    def test_a_refusal_is_kept_with_its_cause_and_time_and_no_session(self):
        info = game_card()["info"]
        for refusal in (NO_DISPLAY, TOO_HOT):
            with self.subTest(refusal["code"]):
                if self.path.exists():
                    self.path.unlink()
                h = Harness(game_card())
                h.m.record = self.record("boot-3")
                h.m.record.uptime, h.m.record.wall = (lambda: 41.25), (lambda: 1797214790.5)
                h.m.preflight = lambda refusal=refusal: dict(refusal)
                self.assertEqual(h.m.launch(REQUEST), {"accepted": False, "error": refusal})
                expected = {"code": refusal["code"]}
                if "detail" in refusal:
                    expected["detail"] = refusal["detail"]
                expected = {"v": launch_record.VERSION, "boot": "boot-3", "up": 41.25, "at": 1797214790.5,
                            "event": "refused", "refusal": expected,
                            # What the `accepted` stage would have said of the game; the
                            # fixture holds no profile and its edition is not known yet.
                            "attempt": {"card_id": info["id"], "title": info["title"], "version": info["version"],
                                        "where": "card"}}
                self.assertEqual(self.lines(), [expected])
                self.assertEqual(h.m.record.refusals(), [expected])
                self.assertEqual(launch_record.read(self.path), [], "no stage, no session")

    def test_a_refusal_names_the_place_and_edition_when_they_are_known(self):
        card = dict(game_card(), edition="e" * 64, library={"location": "console", "key": "console/collect.mun"})
        self.refuse(TOO_HOT, card=card)
        attempt, = [entry["attempt"] for entry in self.record().refusals()]
        self.assertEqual((attempt["where"], attempt["edition"]), ("console", "e" * 64))

    def test_a_refusal_makes_no_session_result_or_event(self):
        for refusal in (NO_DISPLAY, TOO_HOT):
            with self.subTest(refusal["code"]):
                h, answer = self.refuse(refusal)
                h.pump()
                self.assertFalse(answer["accepted"])
                self.assertEqual((h.m.state, h.m.session, h.result()), ("idle", None, None))
                self.assertEqual((h.events, h.stage_requests, h.shell.log, h.runner.dirs), ([], [], [], set()))

    def test_a_launcher_restart_after_a_refusal_closes_nothing_and_tells_nothing(self):
        self.after_a_refusal_the_next_start_finds_nothing("boot-1")

    def test_a_console_restart_after_a_refusal_closes_nothing_and_tells_nothing(self):
        self.after_a_refusal_the_next_start_finds_nothing("boot-2")

    def after_a_refusal_the_next_start_finds_nothing(self, next_boot):
        for refusal in (NO_DISPLAY, TOO_HOT):
            with self.subTest(refusal["code"]):
                self.refuse(refusal, boot="boot-1")
                kept = self.lines()
                after = Harness(game_card())
                after.m.record = self.record(next_boot)
                self.assertEqual(after.m.record.unfinished(), {})
                launchd.close_lost_launches(after.m.record, after.m)
                self.assertIsNone(after.result(), "nothing was interrupted")
                self.assertEqual(self.lines(), kept, "no not_finished, nothing written")
        self.assertEqual([entry["refusal"]["code"] for entry in self.record().refusals()], ["no_display", "too_hot"])

    def test_a_later_launch_is_recorded_as_before(self):
        h, _ = self.refuse(TOO_HOT)
        h.m.preflight = lambda: None
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.advance(0.5)
        h.runner.finish(sid)
        h.advance(0.5)
        self.assertEqual(h.m.state, "idle")
        self.assertEqual(self.stages(), WHOLE_SESSION, "the refusal is no stage of it")
        self.assertEqual(self.record("boot-2").close_unfinished(), {})
        self.assertEqual(len(self.record().refusals()), 1)

    def test_a_later_launch_the_console_cut_short_is_told_as_before(self):
        h, _ = self.refuse(NO_DISPLAY)
        h.m.preflight = lambda: None
        sid = h.m.launch(REQUEST)["session"]
        h.pump()
        h.advance(0.5)
        after = Harness(game_card())
        after.m.record = self.record("boot-2")
        launchd.close_lost_launches(after.m.record, after.m)
        result = after.result()
        self.assertEqual((result["session"], result["reason"], result["card_id"]), (sid, "interrupted", CARD_ID))
        self.assertEqual(list(self.record("boot-3").unfinished()), [])

    def test_a_record_that_cannot_be_written_changes_nothing_of_the_refusal(self):
        def missing(h):
            h.m.record.path = self.path.parent / "missing" / "launches.jsonl"

        def refused_by_storage(h):
            write = patch.object(launch_record, "_append", side_effect=OSError(30, "Read-only file system"))
            write.start()
            self.addCleanup(write.stop)

        for name, unwritable in (("missing directory", missing), ("read-only storage", refused_by_storage)):
            with self.subTest(name):
                self.messages.clear()
                h = Harness(game_card())
                h.m.record = self.record()
                unwritable(h)
                h.m.preflight = lambda: dict(TOO_HOT)
                self.assertEqual(h.m.launch(REQUEST), {"accepted": False, "error": TOO_HOT})
                h.pump()
                self.assertEqual((h.m.state, h.m.session, h.result(), h.events, h.shell.log),
                                 ("idle", None, None, [], []))
                self.assertEqual(len(self.messages), 1, self.messages)
                self.assertIn("could not be written", self.messages[0])
                self.assertFalse(self.path.exists())
                h.m.preflight = lambda: None
                sid = h.m.launch(REQUEST)["session"]
                h.pump()
                h.advance(0.5)
                self.assertEqual(h.runner.started, [sid], "and the next launch starts all the same")

    def test_a_refusal_cut_short_by_a_loss_of_power_leaves_the_next_line_whole(self):
        self.refuse(NO_DISPLAY)
        torn = self.path.read_bytes()
        self.path.write_bytes(torn[:len(torn) // 2])
        h = Harness(game_card())
        h.m.record = self.record()
        sid = h.m.launch(REQUEST)["session"]
        self.assertEqual(self.stages(sid), ["accepted"])
        self.assertEqual(self.record().refusals(), [])

    def test_refusals_are_bounded_with_the_stages(self):
        limit = 2000
        record = self.record(max_bytes=limit)
        for number in range(200):
            record.refused({"card_id": f"game.{number}", "title": "x" * 40}, "too_hot", "cpu0-thermal")
            record.stage(f"s{number}", "accepted", title="x" * 40)
        files = sorted(p.name for p in self.path.parent.iterdir())
        self.assertEqual(files, ["launches.jsonl", "launches.jsonl.1"])
        longest = max(len(line.encode()) for line in self.path.read_text().split("\n")) + 1
        for name in files:
            self.assertLess((self.path.parent / name).stat().st_size, limit + longest)
        self.assertEqual(record.refusals()[-1]["attempt"]["card_id"], "game.199", "the newest is always kept")
        self.assertEqual(record.entries()[-1]["session"], "s199")

    def test_a_record_written_before_reads_as_it_did(self):
        self.path.write_text("\n".join(EARLIER + [EARLIER_TORN]))
        record = self.record("boot-2")
        written = [json.loads(line) for line in EARLIER]
        self.assertEqual(record.entries(), written)
        self.assertEqual(record.unfinished(), {"s2": written[-1]})
        self.assertEqual(record.refusals(), [])

    def test_a_record_holding_refusals_reads_its_sessions_as_one_without_them(self):
        refusal = ('{"v":1,"boot":"boot-1","up":%s,"at":1797214705.5,"event":"refused",'
                   '"attempt":{"card_id":"mun.collect","version":"0.1.0","where":"card"},"refusal":{"code":"no_display"}}')
        mixed = [refusal % 5.5] + EARLIER[:3] + [refusal % 15.5] + EARLIER[3:] + [EARLIER_TORN]
        without = self.path.parent / "without.jsonl"
        without.write_text("\n".join(EARLIER + [EARLIER_TORN]))
        self.path.write_text("\n".join(mixed))
        self.assertEqual(launch_record.read(self.path), launch_record.read(without))
        self.assertEqual(self.record("boot-2").unfinished(), launch_record.LaunchRecord(without, boot="boot-2").unfinished())
        self.assertEqual([entry["up"] for entry in self.record().refusals()], [5.5, 15.5])
        after = Harness(game_card())
        after.m.record = self.record("boot-2")
        launchd.close_lost_launches(after.m.record, after.m)
        self.assertEqual((after.result()["session"], after.result()["reason"]), ("s2", "interrupted"))
        self.assertEqual(after.m.record.unfinished(), {})


class Installed(unittest.TestCase):
    def test_the_unit_may_write_where_the_record_is_kept_and_it_is_permanent(self):
        service = dict(unit_file("mun-launchd.service")["Service"])
        state = Path("/var/lib") / service["StateDirectory"]
        self.assertEqual(launchd.RECORD_FILE.parent, state)
        self.assertEqual(service["ProtectSystem"], "strict", "which is why the directory must be granted")
        self.assertFalse(str(state).startswith("/run"), "what is under /run does not survive a loss of power")

    def test_the_module_is_installed_beside_the_launcher(self):
        with tempfile.TemporaryDirectory() as dest:
            source = ROOT / "services" / "mun-launchd"
            subprocess.run(["sh", str(source / "deploy" / "stage.sh"), str(source), dest], check=True,
                           capture_output=True)
            self.assertTrue((Path(dest) / "opt/mun/launchd/launch_record.py").is_file())


if __name__ == "__main__":
    unittest.main()
