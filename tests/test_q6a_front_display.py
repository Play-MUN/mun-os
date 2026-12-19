"""The Q6A image's front display: the device tree overlay its last build step applies
(os/mkosi/mkosi.profiles/q6a-dev/mkosi.postoutput, front-display.dts)."""

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "os" / "mkosi" / "mkosi.profiles" / "q6a-dev"
TOOLS = ("dtc", "fdtoverlay", "fdtget")
MTOOLS = ("mformat", "mmd", "mcopy", "mdir", "mtype")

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
        for node, prop, kind, want in postoutput.FRONT_DISPLAY_CHECKS:
            self.assertEqual(run("fdtget", "-t", kind, str(work / "merged.dtb"), node, prop), want, (node, prop))
        display = postoutput.FRONT_DISPLAY_BUS + "/display@0"
        self.assertEqual(run("fdtget", str(work / "merged.dtb"), display, "reg"), "0", "chip select 0: spidev12.0")
        # The udev rule and the unit name the device that bus and chip select make.
        rule = (ROOT / "services" / "mun-displayd" / "deploy" / "70-mun-display.rules").read_text()
        self.assertIn('KERNEL=="spidev12.0"', rule)
        # The board's tree is untouched: only the merged one has the device.
        failed = subprocess.run(["fdtget", str(work / "board.dtb"), display, "compatible"], capture_output=True)
        self.assertNotEqual(failed.returncode, 0)


@unittest.skipUnless(all(shutil.which(t) for t in TOOLS), "the device tree compiler's tools are not installed")
class TheBuildRefusesAWrongTree(unittest.TestCase):
    """front_display_tree itself, on a board tree reduced to its target: the right overlay gives a tree beside the
    board's; an overlay that would leave the bus off, or put another device, chip select or clock on it, stops the
    build (die: exit 1) before anything is written to the boot partition."""

    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        (self.work / "board.dts").write_text(BOARD)
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(self.work / "board.dtb"),
                        str(self.work / "board.dts")], check=True)
        self.written = []

        def mtools(tool, esp, *args):
            # The boot partition stands in as a directory: mcopy ::board -> work file, work file -> ::path.
            source, target = args[-2], args[-1]
            if source.startswith("::"):
                shutil.copy(self.work / "board.dtb", target)
            else:
                self.written.append(target)
            return ""
        patcher = unittest.mock.patch.object(postoutput, "mtools", mtools)
        patcher.start()
        self.addCleanup(patcher.stop)

    def build(self, replace=None):
        source = (PROFILE / postoutput.FRONT_DISPLAY).read_text()
        if replace:
            assert source.count(replace[0]) == 1, replace
            source = source.replace(*replace)
        dts = self.work / f"overlay-{len(self.written)}-{abs(hash(replace))}.dts"
        dts.write_text(source)
        out = self.work / f"out-{abs(hash(replace))}"
        out.mkdir()
        return postoutput.front_display_tree("esp", out, "/mun-os/7/qcom/board.dtb", dts)

    def test_the_right_overlay_is_written_beside_the_boards_tree(self):
        self.assertEqual(self.build(), "/mun-os/7/qcom/board-front-display.dtb")
        self.assertEqual(self.written, ["::/mun-os/7/qcom/board-front-display.dtb"])

    def test_a_wrong_tree_stops_the_build_before_anything_is_written(self):
        for wrong in (('status = "okay";', 'status = "disabled";'),
                      ('compatible = "rohm,dh2228fv";', 'compatible = "spidev";'),
                      ("reg = <0>;", "reg = <1>;"),
                      ("spi-max-frequency = <10000000>;", "spi-max-frequency = <5000000>;")):
            with self.subTest(wrong[1]):
                with self.assertRaises(SystemExit) as ctx, unittest.mock.patch("sys.stderr"):
                    self.build(wrong)
                self.assertEqual(ctx.exception.code, 1)
                self.assertEqual(self.written, [], "nothing on the boot partition")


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


@unittest.skipUnless(all(shutil.which(t) for t in TOOLS + MTOOLS), "the device tree compiler or mtools is not installed")
class TheStepOnABootPartition(unittest.TestCase):
    """The step itself (main()) on a disk image made for the test: a GPT that names one EFI system partition, a FAT
    file system on it holding the one entry mkosi writes, a kernel that starts as an EFI executable and the board's
    tree (the reduced one above). Nothing is booted."""

    def test_every_entry_points_at_the_merged_tree_and_keeps_the_rest(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        disk, lba = root / "mun-os.raw", 2048
        with disk.open("wb") as f:
            f.truncate(lba * 512 + (128 << 20))
            f.seek(512)
            f.write(b"EFI PART")
            f.seek(512 + 72)
            f.write(struct.pack("<QII", 2, 1, 128))      # the entries' table at LBA 2: one entry of 128 bytes
            f.seek(1024)
            f.write(postoutput.ESP_TYPE)
            f.seek(1024 + 32)
            f.write(struct.pack("<Q", lba))              # its first LBA
        esp = f"{disk}@@{lba * 512}"
        postoutput.mtools("mformat", esp, "-F", "-T", str(128 << 11), "::")
        for folder in ("loader", "loader/entries", "boot"):
            postoutput.mtools("mmd", esp, f"::/{folder}")
        (root / "board.dts").write_text(BOARD)
        postoutput.tool("dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(root / "board.dtb"), str(root / "board.dts"))
        (root / "kernel").write_bytes(b"MZ" + bytes(62))
        options = ["rw", postoutput.DEFAULT_ARG, *postoutput.QUIET]
        base = "mun-os-7.0.11-7-qcom.conf"
        (root / base).write_text("title Base\nlinux /boot/kernel\ninitrd /boot/initrd\ndevicetree /boot/board.dtb\n"
                                 f"options {' '.join(options)}\n")
        for name, folder in ((base, "loader/entries"), ("kernel", "boot"), ("board.dtb", "boot")):
            postoutput.mtools("mcopy", esp, str(root / name), f"::/{folder}/{name}")
        (root / "mun").symlink_to(ROOT, target_is_directory=True)   # as the builder mounts the repository
        with unittest.mock.patch.dict(os.environ, {"OUTPUTDIR": str(root), "SRCDIR": str(root)}), \
                unittest.mock.patch("sys.stdout"):
            postoutput.main()

        listed = {name.rsplit("/", 1)[-1] for name in postoutput.mtools("mdir", esp, "-b", "::/loader/entries").split()}
        expected = {base[:-len(".conf")] + suffix + ".conf": variant
                    for variant in postoutput.VARIANTS for suffix in (variant[0],)}
        # GNU mtools on some hosts lists a "+" of a long name as the "_" of its short one; the image's own names
        # are read from the built image, not from this host's tools.
        as_listed = {name.replace("+", "_"): name for name in listed}
        self.assertEqual(set(as_listed), {name.replace("+", "_") for name in expected})
        for order, (name, (suffix, title, taken, added)) in enumerate(expected.items(), start=1):
            with self.subTest(title):
                body = postoutput.mtools("mtype", esp, f"::/loader/entries/{as_listed[name.replace('+', '_')]}")
                self.assertEqual(re.findall(r"(?m)^title (.*)$", body), [title])
                self.assertEqual(re.findall(r"(?m)^sort-key (.*)$", body), [f"mun-{order}"])
                self.assertEqual(re.findall(r"(?m)^devicetree (.*)$", body), ["/boot/board-front-display.dtb"])
                self.assertEqual(re.findall(r"(?m)^linux (.*)$", body), ["/boot/kernel"])
                self.assertEqual(re.findall(r"(?m)^initrd (.*)$", body), ["/boot/initrd"])
                # The base entry's arguments without those the variant takes out, then those it adds.
                self.assertEqual(re.findall(r"(?m)^options (.*)$", body),
                                 [" ".join([a for a in options if a not in taken] + list(added))])
        loader = postoutput.mtools("mtype", esp, "::/loader/loader.conf")
        self.assertEqual(loader.split("\n")[:3], ["timeout 0", f"default {base}", "console-mode keep"])
        postoutput.mtools("mcopy", esp, "::/boot/board.dtb", str(root / "kept.dtb"))
        self.assertEqual((root / "kept.dtb").read_bytes(), (root / "board.dtb").read_bytes(), "the board's tree kept")
        postoutput.mtools("mcopy", esp, "::/boot/board-front-display.dtb", str(root / "merged.dtb"))
        for node, prop, kind, want in postoutput.FRONT_DISPLAY_CHECKS:
            self.assertEqual(postoutput.tool("fdtget", "-t", kind, str(root / "merged.dtb"), node, prop).strip(), want)


if __name__ == "__main__":
    unittest.main()
