"""The Q6A image's front display: the device tree overlay its last build step applies
(os/mkosi/mkosi.profiles/q6a-dev/mkosi.postoutput, front-display.dts)."""

import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "os" / "mkosi" / "mkosi.profiles" / "q6a-dev"
TOOLS = ("dtc", "fdtoverlay", "fdtget")

loader = importlib.machinery.SourceFileLoader("q6a_postoutput", str(PROFILE / "mkosi.postoutput"))
spec = importlib.util.spec_from_loader(loader.name, loader)
postoutput = importlib.util.module_from_spec(spec)
loader.exec_module(postoutput)

# A board tree reduced to the path the overlay targets, as the Q6A's has it: the QUP's SPI controller, disabled.
BOARD = """/dts-v1/;
/ {
    #address-cells = <2>;
    #size-cells = <2>;
    soc@0 {
        #address-cells = <2>;
        #size-cells = <2>;
        geniqup@ac0000 {
            #address-cells = <2>;
            #size-cells = <2>;
            spi@a90000 {
                reg = <0 0xa90000 0 0x4000>;
                status = "disabled";
            };
        };
    };
};
"""


class Overlay(unittest.TestCase):
    @unittest.skipUnless(all(shutil.which(t) for t in TOOLS), "the device tree compiler's tools are not installed")
    def test_it_applies_and_the_merged_tree_says_what_the_build_checks(self):
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        (work / "board.dts").write_text(BOARD)
        run = lambda *args: subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
        run("dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(work / "board.dtb"), str(work / "board.dts"))
        run("dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(work / "fd.dtbo"), str(PROFILE / postoutput.FRONT_DISPLAY))
        run("fdtoverlay", "-i", str(work / "board.dtb"), "-o", str(work / "merged.dtb"), str(work / "fd.dtbo"))
        for node, prop, want in postoutput.FRONT_DISPLAY_CHECKS:
            self.assertEqual(run("fdtget", "-t", "s", str(work / "merged.dtb"), node, prop), want, (node, prop))
        display = postoutput.FRONT_DISPLAY_BUS + "/display@0"
        self.assertEqual(run("fdtget", str(work / "merged.dtb"), display, "reg"), "0", "chip select 0: spidev12.0")
        # The udev rule and the unit name the device that bus and chip select make.
        rule = (ROOT / "services" / "mun-displayd" / "deploy" / "70-mun-display.rules").read_text()
        self.assertIn('KERNEL=="spidev12.0"', rule)
        # The board's tree is untouched: only the merged one has the device.
        failed = subprocess.run(["fdtget", str(work / "board.dtb"), display, "compatible"], capture_output=True)
        self.assertNotEqual(failed.returncode, 0)


class Entries(unittest.TestCase):
    def test_every_entry_points_at_the_merged_tree_and_keeps_the_rest(self):
        entry = ("title MUN OS\nversion 7\nlinux /mun-os/7/vmlinuz\ninitrd /mun-os/initrd\n"
                 "devicetree /mun-os/7/qcom/board.dtb\noptions rw quiet\n")
        merged = postoutput.with_devicetree(entry, "/mun-os/7/qcom/board-front-display.dtb")
        self.assertEqual(merged, entry.replace("/qcom/board.dtb", "/qcom/board-front-display.dtb"))

    def test_the_overlay_is_in_the_repository_mounted_under_mun(self):
        # mkosi binds the script separately. The profile directory is not a child of SRCDIR.
        self.assertIn('SOURCES="$SRC:mun"', (ROOT / "os" / "builder" / "build.sh").read_text())
        with tempfile.TemporaryDirectory() as directory:
            srcdir = Path(directory)
            (srcdir / "mun").symlink_to(ROOT, target_is_directory=True)
            self.assertTrue(postoutput.front_display_source(srcdir).samefile(PROFILE / "front-display.dts"))

    def test_the_builder_has_the_tools_the_step_runs(self):
        inputs = json.loads((ROOT / "os" / "inputs.json").read_text())
        self.assertIn("device-tree-compiler", inputs["builder"]["packages"], "dtc, fdtoverlay and fdtget")
        source = (PROFILE / "mkosi.postoutput").read_text()
        for tool in TOOLS:
            self.assertIn(f'"{tool}"', source)


if __name__ == "__main__":
    unittest.main()
