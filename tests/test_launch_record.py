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
        self.assertEqual(later.close_unfinished(keep=sid), {})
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
