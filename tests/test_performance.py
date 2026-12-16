"""mun-performance (services/mun-launchd/performance.py): the console's
governors at performance while a game runs, and back after, against a
stand-in /sys tree. Run as a process, as its unit runs it. Any host with
Python 3.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SWITCH = ROOT / "services" / "mun-launchd" / "performance.py"
CPU_GOVERNORS = "conservative ondemand userspace powersave performance schedutil"


class Switch(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.sys = self.dir / "sys"
        self.state = self.dir / "run" / "governors.json"
        for policy in ("policy0", "policy4", "policy7"):
            self.device(f"devices/system/cpu/cpufreq/{policy}", "scaling_governor", "schedutil",
                        "scaling_available_governors", CPU_GOVERNORS)
        self.device("class/devfreq/3d00000.gpu", "governor", "simple_ondemand",
                    "available_governors", "simple_ondemand performance powersave userspace")
        # A device whose driver offers no performance governor is left as it is.
        self.device("class/devfreq/bus", "governor", "bw_hwmon", "available_governors", "bw_hwmon")

    def device(self, where, governor, value, available, offered):
        d = self.sys / where
        d.mkdir(parents=True)
        (d / governor).write_text(value + "\n")
        (d / available).write_text(offered + "\n")

    def governor(self, where, name="scaling_governor"):
        return (self.sys / where / name).read_text().strip()

    def run_switch(self, *words):
        env = dict(os.environ, MUN_PERFORMANCE_SYSFS=str(self.sys), MUN_PERFORMANCE_STATE=str(self.state))
        return subprocess.run([sys.executable, str(SWITCH), *words], env=env, capture_output=True, text=True,
                              timeout=10)

    def everything(self):
        return ([self.governor(f"devices/system/cpu/cpufreq/{p}") for p in ("policy0", "policy4", "policy7")]
                + [self.governor("class/devfreq/3d00000.gpu", "governor"), self.governor("class/devfreq/bus", "governor")])

    def test_on_then_off_returns_every_governor(self):
        before = self.everything()
        self.assertEqual(self.run_switch("on").returncode, 0)
        self.assertEqual(self.everything(), ["performance"] * 4 + ["bw_hwmon"])
        kept = json.loads(self.state.read_text())
        self.assertEqual(len(kept), 4, "the four that were changed, not the one without performance")
        self.assertEqual(self.run_switch("off").returncode, 0)
        self.assertEqual(self.everything(), before)
        self.assertFalse(self.state.exists())

    def test_a_second_on_keeps_what_was_there_before_any_game(self):
        self.run_switch("on")
        self.run_switch("on")
        self.run_switch("off")
        self.assertEqual(self.everything()[:4], ["schedutil"] * 3 + ["simple_ondemand"])

    def test_off_without_on_does_nothing(self):
        done = self.run_switch("off")
        self.assertEqual(done.returncode, 0)
        self.assertIn("nothing to put back", done.stdout)
        self.assertEqual(self.everything(), ["schedutil"] * 3 + ["simple_ondemand", "bw_hwmon"])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root writes a read-only file anyway")
    def test_a_device_that_cannot_be_set_is_reported_and_the_rest_go_on(self):
        stuck = self.sys / "class/devfreq/3d00000.gpu/governor"
        stuck.chmod(0o444)
        done = self.run_switch("on")
        self.assertEqual(done.returncode, 0, "a game is never kept from starting for this")
        self.assertIn("3d00000.gpu", done.stdout)
        self.assertEqual(self.everything()[:3], ["performance"] * 3)

    def test_no_governor_changes_if_the_record_cannot_be_published(self):
        before = self.everything()
        self.state.parent.write_text("not a directory")
        self.assertNotEqual(self.run_switch("on").returncode, 0)
        self.assertEqual(self.everything(), before)

    def test_partial_restore_keeps_only_the_missing_device_for_a_retry(self):
        before = self.everything()
        self.assertEqual(self.run_switch("on").returncode, 0)
        gpu = self.sys / "class/devfreq/3d00000.gpu"
        missing = gpu.with_name("unplugged")
        gpu.rename(missing)
        self.assertNotEqual(self.run_switch("off").returncode, 0)
        self.assertEqual(list(json.loads(self.state.read_text())), [str(gpu / "governor")])
        cpu_path = self.sys / "devices/system/cpu/cpufreq/policy0/scaling_governor"
        cpu_path.write_text("powersave")
        missing.rename(gpu)
        self.assertEqual(self.run_switch("off").returncode, 0)
        self.assertEqual(self.everything(), ["powersave", *before[1:]])
        self.assertFalse(self.state.exists())

    def test_an_unrelated_file_in_the_saved_record_is_never_written(self):
        unrelated = self.dir / "unrelated"
        unrelated.write_text("unchanged")
        self.state.parent.mkdir(exist_ok=True)
        self.state.write_text(json.dumps({str(unrelated): "schedutil"}))
        self.assertNotEqual(self.run_switch("off").returncode, 0)
        self.assertEqual(unrelated.read_text(), "unchanged")

    def test_a_modular_gpu_governor_is_requested_before_it_is_listed(self):
        gpu = self.sys / "class/devfreq/3d00000.gpu"
        node = gpu / "device/of_node"
        node.mkdir(parents=True)
        (node / "name").write_bytes(b"gpu\x00")
        # The module loads on a governor write. Before that it is absent
        # from available_governors even though the board can use it.
        (gpu / "available_governors").write_text("userspace simple_ondemand")
        before = self.everything()
        self.assertEqual(self.run_switch("on").returncode, 0)
        self.assertEqual(self.everything()[3:], ["performance", "bw_hwmon"])
        self.assertEqual(self.run_switch("off").returncode, 0)
        self.assertEqual(self.everything(), before)

    def test_other_words_are_refused(self):
        for words in ((), ("faster",), ("on", "off")):
            with self.subTest(words=words):
                self.assertEqual(self.run_switch(*words).returncode, 64)


if __name__ == "__main__":
    unittest.main()
