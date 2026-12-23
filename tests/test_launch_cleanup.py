"""The game-unit cleanup helper (deploy/mun-launch-cleanup), run for real
with a fake `systemctl` on PATH and a temporary launch root."""

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "services" / "mun-launchd" / "deploy" / "mun-launch-cleanup"
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))

from launchd import parse_unit_status  # noqa: E402
from session_compositor import CompositorUnit  # noqa: E402

# FAKE_COMPOSITORS is what it says of them until it was asked FAKE_ENDS_AT
# times, and then that they ended. It does not answer (FAKE_SILENCE: how it
# exits then) FAKE_LOST, one call by its number, nor the verb FAKE_SILENT until it
# was asked FAKE_ANSWERS_AT times.
FAKE_SYSTEMCTL = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
[ "$(grep -c "" "$FAKE_LOG")" != "$FAKE_LOST" ] || exit "$FAKE_SILENCE"
[ "$1" != "$FAKE_SILENT" ] || [ "$(grep -c "^$1" "$FAKE_LOG")" -ge "${FAKE_ANSWERS_AT:-1000}" ] || exit "$FAKE_SILENCE"
case "$1" in
    is-active) [ "$FAKE_LAUNCHD" = active ] && exit 0 || exit 3 ;;
    list-units) [ -n "$FAKE_GAMES" ] && echo "$FAKE_GAMES loaded ${FAKE_GAME_IS:-active running} Game session"; exit 0 ;;
    show) if [ "$(grep -c "^show" "$FAKE_LOG")" -ge "${FAKE_ENDS_AT:-1000}" ]; then
              printf 'ActiveState=inactive\\nJob=0\\n'
          else
              printf "$FAKE_COMPOSITORS"
          fi ;;
    start) exit "${FAKE_START_STATUS:-0}" ;;
esac
exit 0
"""
UP = "ActiveState=active\\nJob=0\\n"
ASKED = "show mun-compositor@*.service -p ActiveState,Job"
STOP = "stop --no-block mun-compositor@*.service"
HOME = "start --no-block mun-shell.service"
RESTORE = "start --no-block mun-shell-restore.service"
AGAIN = "restart --no-block mun-shell-restore.service"
CLOCKS = "stop mun-performance.service"
QUESTIONS = ("is-active", "list-units", "show")

# coreutils' timeout, which the console has and a host may lack (the macOS
# 15 runners of CI): the command runs as given, and the limit is written down.
FAKE_TIMEOUT = """#!/bin/sh
echo "$1" >> "$FAKE_LIMITS"
shift
exec "$@"
"""


class CleanupHelperTests(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp())
        self.root = base / "launch"
        self.root.mkdir()
        bin_dir = base / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "systemctl"
        fake.write_text(FAKE_SYSTEMCTL)
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        for name, text in (("timeout", FAKE_TIMEOUT), ("sleep", "#!/bin/sh\nexit 0\n")):
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        self.log, self.limits = base / "systemctl.log", base / "limits.log"
        self.env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", MUN_LAUNCH_ROOT=str(self.root),
                        FAKE_LOG=str(self.log), FAKE_LIMITS=str(self.limits), FAKE_LAUNCHD="inactive", FAKE_GAMES="",
                        FAKE_COMPOSITORS="", FAKE_LOST="", FAKE_SILENT="", FAKE_SILENCE="1")

    def session(self, sid, directory_saves=True):
        dest = self.root / sid
        (dest / "work" / ".Sample" / "save").mkdir(parents=True)
        (dest / "work" / ".Sample" / "save" / "save-0000.sav").write_bytes(b"slot")
        (dest / "session.json").write_text('{"card_id": "sample.lab"}')
        (dest / "game").write_bytes(b"\x7fELF copy")
        if directory_saves:
            (dest / "sync").mkdir()
        return dest

    def run_helper(self, arg, *more, **env):
        """One run, or one after the other as a unit's commands: the next one only if the one before did not fail."""
        self.log.write_text(""); self.limits.write_text("")
        self.said, code = "", 0
        for step in (arg, *more):
            result = subprocess.run(["sh", str(HELPER), step], env=dict(self.env, **env), capture_output=True, text=True,
                                    timeout=60, check=False)
            self.said, code = self.said + result.stderr, code or result.returncode
            if code:
                break
        return code, self.log.read_text().splitlines()

    def restore_unit(self, **env):
        return self.run_helper("--free-display", "--restore-only", **env)

    def started_shell(self, calls):
        return any(c.startswith("start") and "mun-shell.service" in c for c in calls)

    def test_only_the_copy_goes_and_the_session_record_stays(self):
        for directory_saves in (True, False):
            dest = self.session(f"s{int(directory_saves)}", directory_saves)
            code, _ = self.run_helper(dest.name)
            self.assertEqual(code, 0)
            self.assertFalse((dest / "game").exists(), "the staged copy is removed")
            self.assertTrue((dest / "session.json").exists(), "the record the next launcher reports from stays")
            self.assertEqual((dest / "work" / ".Sample" / "save" / "save-0000.sav").read_bytes(), b"slot")

    def test_restore_releases_performance_before_home_unless_a_game_survived(self):
        code, calls = self.run_helper("--restore-only", FAKE_GAMES="mun-game-running.service")
        self.assertEqual(code, 0)
        self.assertFalse(any("mun-performance" in x for x in calls))
        code, calls = self.run_helper("--restore-only")
        self.assertEqual(code, 0)
        self.assertEqual(calls[-3:], ["stop mun-performance.service", ASKED, HOME])

    def test_with_a_launcher_running_the_shell_is_left_to_it(self):
        dest = self.session("slive")
        code, calls = self.run_helper(dest.name, FAKE_LAUNCHD="active")
        self.assertEqual(code, 0)
        self.assertFalse(self.started_shell(calls), "the launcher restores it after the session's last save")

    def test_without_a_launcher_the_shell_comes_back(self):
        dest = self.session("sgone")
        code, calls = self.run_helper(dest.name)
        self.assertEqual(code, 0)
        self.assertTrue(self.started_shell(calls))

    def test_another_running_game_keeps_the_shell_down(self):
        dest = self.session("sone")
        code, calls = self.run_helper(dest.name, FAKE_GAMES="mun-game-sother.service")
        self.assertEqual(code, 0)
        self.assertFalse(self.started_shell(calls))

    def test_a_failed_removal_still_brings_the_shell_back_and_is_reported(self):
        dest = self.session("sstuck")
        (dest / "game").unlink()
        (dest / "game").mkdir()          # rm -f cannot remove a directory
        code, calls = self.run_helper(dest.name)
        self.assertEqual(code, 1, "the unit ends failed: the failure stays visible")
        self.assertTrue(self.started_shell(calls))

    def test_a_bad_session_id_touches_nothing(self):
        dest = self.session("skeep")
        for bad in ("", "../skeep", ".hidden", "a/b"):
            code, calls = self.run_helper(bad)
            self.assertEqual(code, 64, bad)
            self.assertFalse(self.started_shell(calls))
        self.assertTrue((dest / "game").exists())

    def test_a_launcher_that_is_back_brings_the_shell_itself(self):
        for step in ("--free-display", "--restore-only"):
            code, calls = self.run_helper(step, FAKE_LAUNCHD="active", FAKE_COMPOSITORS=UP)
            self.assertEqual((code, calls), (0, ["is-active --quiet mun-launchd.service"]), step)

    def test_the_shell_is_not_started_over_a_compositor_that_is_still_there(self):
        for said in (UP, "ActiveState=deactivating\\n", "ActiveState=inactive\\n\\n" + UP):
            with self.subTest(said=said):
                code, calls = self.run_helper("--restore-only", FAKE_COMPOSITORS=said)
                self.assertEqual((code, self.started_shell(calls)), (0, False))
                self.assertEqual(calls[-1], AGAIN, "it is the restore unit, and a start of it is under way: that one would be taken for it")
                code, calls = self.run_helper(self.session("sone" + str(len(said))).name, FAKE_COMPOSITORS=said)
                self.assertEqual((code, self.started_shell(calls)), (0, False))
                self.assertEqual(calls[-1], RESTORE, "a session's cleanup has a limit of its own: another unit waits")

    def test_no_answer_is_neither_a_yes_nor_a_no(self):
        """Whichever question it is, whether systemd fails or the time for it runs out: the shell stays down and
        the clocks up until there is an answer, and then the shell comes, once."""
        for verb in QUESTIONS:
            for silence in ("1", "124"):
                with self.subTest(verb=verb, silence=silence):
                    code, calls = self.run_helper("sgone", FAKE_SILENT=verb, FAKE_SILENCE=silence)
                    self.assertEqual((code, calls[-1]), (0, RESTORE), "a session's cleanup leaves it to who can wait")
                    self.assertFalse({HOME, CLOCKS} & set(calls))
                    code, calls = self.restore_unit(FAKE_SILENT=verb, FAKE_SILENCE=silence, FAKE_ANSWERS_AT="20")
                    answered = [i for i, call in enumerate(calls) if call.startswith(verb)][19]
                    self.assertFalse({HOME, CLOCKS, STOP} & set(calls[:answered]))
                    self.assertEqual((code, calls.count(HOME), calls.count(CLOCKS), calls[-3:]), (0, 1, 1, [CLOCKS, ASKED, HOME]))

    def test_a_question_lost_anywhere_delays_the_shell_and_no_more(self):
        """Every call of the two steps lost in its turn, the last look and the shell's own start included."""
        _, whole = self.restore_unit()
        self.assertEqual(whole.count(HOME), 1)
        for lost in range(1, len(whole) + 1):
            with self.subTest(lost=whole[lost - 1], number=lost):
                code, calls = self.restore_unit(FAKE_LOST=str(lost))
                taken = [call for number, call in enumerate(calls, 1) if number != lost]
                self.assertEqual((taken.count(HOME), calls[-1]), (1, HOME))
                self.assertEqual(code, int(whole[lost - 1] == CLOCKS), "clocks that were not released stay visible as a failure")

    def test_a_session_s_cleanup_always_leaves_someone_to_bring_the_shell_back(self):
        _, whole = self.run_helper("sgone")
        self.assertEqual(whole[-1], HOME)
        for lost in range(1, len(whole) + 1):
            with self.subTest(lost=whole[lost - 1], number=lost):
                _, calls = self.run_helper("sgone", FAKE_LOST=str(lost))
                taken = [call for number, call in enumerate(calls, 1) if number != lost]
                self.assertEqual((taken.count(HOME), taken.count(RESTORE)), (1, 0) if whole[lost - 1] == CLOCKS else (0, 1))
        code, calls = self.run_helper("sgone", FAKE_START_STATUS="1")
        self.assertEqual((code, calls[-2:]), (1, [HOME, RESTORE]), "it fails, and systemd asks for the restore unit")
        unit = (HELPER.parent / "mun-launch-cleanup@.service").read_text().splitlines()
        self.assertIn("OnFailure=mun-shell-restore.service", unit)

    def test_every_question_is_bounded_and_a_session_s_cleanup_fits_in_its_time(self):
        given = next(int(line[len("TimeoutStartSec="):-1]) for line in (HELPER.parent / "mun-launch-cleanup@.service").read_text().splitlines()
                     if line.startswith("TimeoutStartSec="))
        for env in ({}, {"FAKE_START_STATUS": "1"}, {"FAKE_COMPOSITORS": UP}, *({"FAKE_SILENT": verb} for verb in QUESTIONS)):
            _, calls = self.run_helper("sgone", **env)
            limits = [float(x) for x in self.limits.read_text().split()]
            self.assertEqual(len(limits), len(calls), "each through timeout(1)")
            self.assertLess(sum(limits), given, f"{env}: with every one taking all of its time")
        _, calls = self.restore_unit(FAKE_COMPOSITORS=UP, FAKE_ENDS_AT="3")
        self.assertEqual(len(self.limits.read_text().split()), len(calls))

    def test_only_a_game_that_is_over_is_not_there(self):
        for state in ("active running", "activating start", "deactivating stop-sigterm", "reloading reload", "inactive dead"):
            # inactive, and listed: its start is waiting for its turn
            with self.subTest(state):
                for run in (lambda **env: self.run_helper("sgone", **env), self.restore_unit):
                    code, calls = run(FAKE_GAMES="mun-game-sother.service", FAKE_GAME_IS=state)
                    self.assertEqual((code, {HOME, CLOCKS, RESTORE} & set(calls)), (0, set()), "its own cleanup comes after it")
        _, calls = self.restore_unit(FAKE_GAMES="mun-game-sother.service", FAKE_GAME_IS="failed failed")
        self.assertEqual(calls.count(HOME), 1, "one that is kept for its result")

    def test_a_wait_says_what_for_at_once_when_it_changes_and_now_and_then(self):
        self.restore_unit(FAKE_SILENT="list-units", FAKE_ANSWERS_AT="62")
        self.assertEqual([line.split("(")[1] for line in self.said.splitlines()], ["look 1)", "look 61)"])
        self.assertEqual(self.said.count("systemd does not say whether a game is left; the shell waits"), 2)
        self.restore_unit(FAKE_SILENT="is-active", FAKE_ANSWERS_AT="3", FAKE_COMPOSITORS=UP, FAKE_ENDS_AT="4")
        self.assertEqual([line.split(": ")[1].split(";")[0] for line in self.said.splitlines()],
                         ["systemd does not say whether a launcher is there", "a compositor is still there"])

    def test_the_restore_unit_ends_the_compositor_and_waits_for_it(self):
        code, calls = self.run_helper("--free-display", FAKE_COMPOSITORS=UP, FAKE_ENDS_AT="30")
        self.assertEqual((code, calls.count(STOP), calls[-1]), (0, 29, ASKED))
        self.assertEqual(self.said.count("still there"), 1, "said once")
        self.assertFalse(self.started_shell(calls), "that is the unit's next step")
        self.assertEqual(calls.count(CLOCKS), 1, "no game is left to need them, however long that takes")
        code, calls = self.run_helper("--free-display")
        self.assertEqual((code, calls.count(ASKED), STOP in calls), (0, 1, False), "with none there is nothing to wait for")

    def test_it_leaves_the_display_to_a_game_that_goes_on_or_that_may(self):
        code, calls = self.restore_unit(FAKE_COMPOSITORS=UP, FAKE_GAMES="mun-game-running.service")
        self.assertEqual((code, {STOP, CLOCKS, HOME} & set(calls)), (0, set()))
        code, calls = self.restore_unit(FAKE_COMPOSITORS=UP, FAKE_GAMES="mun-game-running.service", FAKE_SILENT="list-units", FAKE_ANSWERS_AT="5")
        self.assertEqual((code, {STOP, CLOCKS, HOME} & set(calls)), (0, set()), "nor is it taken from one that systemd says nothing of")

    def test_the_restore_unit_waits_before_it_starts_the_shell_and_without_a_limit(self):
        unit = (HELPER.parent / "mun-shell-restore.service").read_text()
        steps = [line for line in unit.splitlines() if line.startswith("Exec")]
        self.assertEqual(steps, [f"ExecStartPre=/usr/local/libexec/{HELPER.name} --free-display",
                                 f"ExecStart=/usr/local/libexec/{HELPER.name} --restore-only"])
        self.assertIn("Type=oneshot", unit.splitlines(), "of all types, the one systemd gives no time to start")
        self.assertNotIn("Timeout", unit)
        self.assertIn("StartLimitIntervalSec=0", unit.splitlines(), "asked for as often as the launcher fails")

    @staticmethod
    def launchers_word(said, code):
        unit = CompositorUnit(systemctl=lambda arguments, timeout: subprocess.CompletedProcess(arguments, code, said, ""))
        return unit.status("s1").state == "ended"

    def test_free_is_the_same_for_the_launcher_and_without_it(self):
        for active in ("active", "activating", "deactivating", "reloading", "inactive", "failed", "maintenance", ""):
            for job in ("", "Job=\n", "Job=0\n", "Job=412\n"):
                for code in (0, 1):
                    said = (f"ActiveState={active}\n" if active else "") + job
                    if not said:
                        continue            # of all of them at once, no line is none; of one, it is no answer
                    with self.subTest(said=said, code=code):
                        _, calls = self.run_helper("sgone", FAKE_SILENT="show" if code else "", FAKE_COMPOSITORS=said.replace("\n", "\\n"))
                        self.assertEqual(self.started_shell(calls), self.launchers_word(said, code))

    def test_a_game_is_over_is_the_same_for_the_launcher_and_without_it(self):
        # What systemd can say of a game's unit. The helper asks for the list of them, where one that is inactive and
        # waits for nothing is not; the launcher asks about each. Nothing starts a failed one again: no job goes with it.
        for active, job in (("active", "0"), ("activating", "412"), ("deactivating", "0"), ("deactivating", "412"),
                            ("reloading", "0"), ("inactive", "412"), ("inactive", "0"), ("failed", "0")):
            with self.subTest(active=active, job=job):
                listed = (active, job) != ("inactive", "0")
                _, calls = self.run_helper("sgone", FAKE_GAMES="mun-game-sother.service" if listed else "", FAKE_GAME_IS=f"{active} x")
                over = parse_unit_status(f"LoadState=loaded\nActiveState={active}\nSubState=x\nJob={job}\n")["over"]
                self.assertEqual(self.started_shell(calls), over)


if __name__ == "__main__":
    unittest.main()
