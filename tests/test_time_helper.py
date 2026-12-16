"""The shell's clock helper (services/mun-shell/deploy/mun-time): only its
words, only values it checked, reach timedatectl."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "services" / "mun-shell" / "deploy" / "mun-time"


class TimeHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mun-time-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.zoneinfo = self.tmp / "zoneinfo"
        for zone in ("UTC", "Europe/Madrid", "America/Mexico_City", "America/Argentina/Buenos_Aires"):
            path = self.zoneinfo / zone
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"TZif2" + bytes(40))
        (self.zoneinfo / "zone1970.tab").write_text("# a table, not a zone\n")
        (self.zoneinfo / "Etc").mkdir()
        self.calls = self.tmp / "calls"
        fake = self.tmp / "timedatectl"
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "' + str(self.calls) + '"\n'
                        'case "$*" in "set-time 2026-02-30 10:00:00") echo "Failed to parse" >&2; exit 1;; esac\n')
        fake.chmod(0o755)
        systemctl = self.tmp / "systemctl"
        systemctl.write_text('#!/bin/sh\nprintf "systemctl %s\\n" "$*" >> "' + str(self.calls) + '"\n')
        systemctl.chmod(0o755)
        self.env = dict(os.environ, MUN_TIME_TIMEDATECTL=str(fake), MUN_TIME_SYSTEMCTL=str(systemctl),
                        MUN_TIME_ZONEINFO=str(self.zoneinfo), MUN_TIME_CLOCK=str(self.tmp / "timesync" / "clock"))

    def run_helper(self, *args):
        return subprocess.run(["sh", str(HELPER), *args], env=self.env, capture_output=True, text=True)  # nosec B603 B607

    def called(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_a_zone_is_set_and_nothing_written_by_the_helper(self):
        # Run from the shell it is inside the shell's sandbox, where nothing
        # can be written: timedated, outside it, sets the zone.
        result = self.run_helper("zone", "America/Argentina/Buenos_Aires")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.called(), ["set-timezone America/Argentina/Buenos_Aires"])
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["calls", "systemctl", "timedatectl", "zoneinfo"])

    def test_names_that_are_not_zones_never_reach_timedatectl(self):
        for name in ("../../etc/passwd", "/etc/localtime", "Europe/../UTC", "Europe//Madrid", "Europe/", "-h",
                     "Europe/Madrid; reboot", "Europe/Madrid extra", "", "Nowhere/City", "zone1970.tab", "Etc",
                     "x" * 70, "Europe/Mädrid"):
            result = self.run_helper("zone", name)
            self.assertEqual(result.returncode, 64, (name, result.stderr))
        self.assertEqual(self.run_helper("zone").returncode, 64)
        self.assertEqual(self.run_helper("zone", "UTC", "UTC").returncode, 64)
        self.assertEqual(self.called(), [])

    def test_automatic_on_and_off_and_nothing_else(self):
        self.assertEqual(self.run_helper("automatic", "on").returncode, 0)
        self.assertEqual(self.run_helper("automatic", "off").returncode, 0)
        for word in ("yes", "true", "1", "on;off", ""):
            self.assertEqual(self.run_helper("automatic", word).returncode, 64, word)
        self.assertEqual(self.called(), ["set-ntp true", "set-ntp false", "systemctl start mun-time-save.service"],
                         "turned off, the floor is kept by the service, outside the caller's sandbox")

    def test_a_time_is_set_by_hand_and_kept_as_the_floor(self):
        result = self.run_helper("set", "2026-11-29T10:42")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.called(), ["set-time 2026-11-29 10:42:00", "systemctl start mun-time-save.service"])

    def test_times_that_are_not_times_never_reach_timedatectl(self):
        for value in ("2026-11-29 10:42", "2026-11-29T10:42:00", "26-11-29T10:42", "2026-1-29T10:42", "now",
                      "2026-11-29T10:42;reboot", "1999-01-01T00:00", "2100-01-01T00:00", ""):
            self.assertEqual(self.run_helper("set", value).returncode, 64, value)
        self.assertEqual(self.called(), [])

    def test_a_date_the_calendar_does_not_have_fails_as_timedatectl_says(self):
        result = self.run_helper("set", "2026-02-30T10:00")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("systemctl start mun-time-save.service", self.called(), "nothing kept when the time was not set")

    def test_other_words_are_refused(self):
        for args in (("reboot",), ("",), ("save", "extra"), ("zone",)):
            self.assertEqual(self.run_helper(*args).returncode, 64, args)
        self.assertEqual(self.run_helper("save").returncode, 0)
        self.assertTrue((self.tmp / "timesync" / "clock").exists(), "save, run by the service, writes the floor")


if __name__ == "__main__":
    unittest.main()
