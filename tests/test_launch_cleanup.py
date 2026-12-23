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

from session_compositor import CompositorUnit  # noqa: E402

# FAKE_COMPOSITORS is what it says of them ("fails": no answer) until it was
# asked FAKE_ENDS_AT times, and then that they ended.
FAKE_SYSTEMCTL = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$1" in
    is-active) [ "$FAKE_LAUNCHD" = active ] && exit 0 || exit 3 ;;
    list-units) [ "$FAKE_GAMES" != fails ] || exit 1
        [ -n "$FAKE_GAMES" ] && echo "$FAKE_GAMES loaded active running Game session"; exit 0 ;;
    show) if [ "$(grep -c "^show" "$FAKE_LOG")" -ge "${FAKE_ENDS_AT:-1000}" ]; then
              printf 'ActiveState=inactive\\nJob=0\\n'
          else
              [ "$FAKE_COMPOSITORS" != fails ] || exit 1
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


# coreutils' timeout, which the console has and a host may lack (the macOS
# 15 runners of CI): the limit is not what these tests check, so the command runs
# as given, and the fake systemctl records it.
FAKE_TIMEOUT = """#!/bin/sh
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
        self.log = base / "systemctl.log"
        self.env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", MUN_LAUNCH_ROOT=str(self.root),
                        FAKE_LOG=str(self.log), FAKE_LAUNCHD="inactive", FAKE_GAMES="", FAKE_COMPOSITORS="")

    def session(self, sid, directory_saves=True):
        dest = self.root / sid
        (dest / "work" / ".Sample" / "save").mkdir(parents=True)
        (dest / "work" / ".Sample" / "save" / "save-0000.sav").write_bytes(b"slot")
        (dest / "session.json").write_text('{"card_id": "sample.lab"}')
        (dest / "game").write_bytes(b"\x7fELF copy")
        if directory_saves:
            (dest / "sync").mkdir()
        return dest

    def run_helper(self, arg, **env):
        self.log.write_text("")
        result = subprocess.run(["sh", str(HELPER), arg], env=dict(self.env, **env), capture_output=True, text=True,
                                timeout=60, check=False)
        self.said = result.stderr
        return result.returncode, self.log.read_text().splitlines()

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

    def test_restore_only_starts_the_shell_when_no_game_runs(self):
        code, calls = self.run_helper("--restore-only", FAKE_LAUNCHD="active")
        self.assertEqual(code, 0)
        self.assertTrue(self.started_shell(calls), "the launcher failed: that is why the restore unit runs")

    def test_the_shell_is_not_started_over_a_compositor_that_is_still_there(self):
        for said in (UP, "ActiveState=deactivating\\n", "ActiveState=inactive\\n\\n" + UP, "fails"):
            with self.subTest(said=said):
                code, calls = self.run_helper("--restore-only", FAKE_COMPOSITORS=said)
                self.assertEqual((code, self.started_shell(calls)), (0, False))
                self.assertNotIn(RESTORE, calls, "it is the restore unit")
                code, calls = self.run_helper(self.session("sone" + str(len(said))).name, FAKE_COMPOSITORS=said)
                self.assertEqual((code, self.started_shell(calls)), (0, False))
                self.assertEqual(calls[-1], RESTORE, "a session's cleanup has a limit of its own: another unit waits")

    def test_the_restore_unit_ends_the_compositor_and_waits_for_it(self):
        code, calls = self.run_helper("--free-display", FAKE_COMPOSITORS=UP, FAKE_ENDS_AT="30")
        self.assertEqual((code, calls.count(STOP), calls[-1]), (0, 29, ASKED))
        self.assertEqual(self.said.count("still there"), 1, "said once")
        self.assertFalse(self.started_shell(calls), "that is the unit's next step")
        code, calls = self.run_helper("--free-display")
        self.assertEqual((code, calls), (0, [ASKED]), "with none there is nothing to wait for")
        code, calls = self.run_helper("--free-display", FAKE_COMPOSITORS="fails", FAKE_ENDS_AT="5")
        self.assertEqual((code, calls.count(ASKED)), (0, 5), "no answer is waited out too")

    def test_it_leaves_the_display_to_a_game_that_goes_on_and_to_a_launcher_that_is_back(self):
        for how in ({"FAKE_GAMES": "mun-game-running.service"}, {"FAKE_LAUNCHD": "active"}):
            with self.subTest(**how):
                code, calls = self.run_helper("--free-display", FAKE_COMPOSITORS=UP, **how)
                self.assertEqual((code, STOP in calls), (0, False))
        code, calls = self.run_helper("--free-display", FAKE_COMPOSITORS=UP, FAKE_GAMES="fails", FAKE_ENDS_AT="5")
        self.assertEqual((code, STOP in calls), (0, False), "nor is it taken from one that may be running")

    def test_the_restore_unit_waits_before_it_starts_the_shell_and_without_a_limit(self):
        unit = (HELPER.parent / "mun-shell-restore.service").read_text()
        steps = [line for line in unit.splitlines() if line.startswith("Exec")]
        self.assertEqual(steps, [f"ExecStartPre=/usr/local/libexec/{HELPER.name} --free-display",
                                 f"ExecStart=/usr/local/libexec/{HELPER.name} --restore-only"])
        self.assertIn("Type=oneshot", unit.splitlines(), "of all types, the one systemd gives no time to start")
        self.assertNotIn("Timeout", unit)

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
                        _, calls = self.run_helper("--restore-only",
                                                   FAKE_COMPOSITORS="fails" if code else said.replace("\n", "\\n"))
                        self.assertEqual(self.started_shell(calls), self.launchers_word(said, code))


if __name__ == "__main__":
    unittest.main()
