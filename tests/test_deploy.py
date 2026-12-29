"""The services' staging scripts (services/*/deploy/stage.sh), which the MUN OS
image build runs. Run for real into temporary directories; no root, packages
or systemd are needed."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class StagingTests(unittest.TestCase):
    """The staging scripts the image build runs."""

    def stage(self, *args):
        result = subprocess.run(["sh", *map(str, args)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_card_service_files_land_under_destdir_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            src = ROOT / "services" / "mun-cardd"
            self.stage(src / "deploy" / "stage.sh", src, ROOT / "tools" / "mun-card" / "mun_card", dest)
            self.assertTrue(os.access(dest / "opt/mun/cardd/cardd.py", os.X_OK))
            self.assertTrue((dest / "opt/mun/cardd/lib/mun_card/validate.py").is_file())
            self.assertTrue((dest / "etc/systemd/system/mun-cardd.service").is_file())
            self.assertIn("g mun-shell", (dest / "usr/lib/sysusers.d/mun-cardd.conf").read_text())
            record = (dest / "opt/mun/cardd/BUILD-INFO").read_text()
            self.assertRegex(record, r"source_sha256=[0-9a-f]{64}\n")
            self.assertNotIn("installed=", record, "a staged record does not depend on when it was staged")

    def test_launcher_files_and_users(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            src = ROOT / "services" / "mun-launchd"
            self.stage(src / "deploy" / "stage.sh", src, dest)
            for unit in ("run-mun-launch.mount", "mun-shell-restore.service",
                         "mun-launch-cleanup@.service", "mun-launchd.service"):
                self.assertTrue((dest / "etc/systemd/system" / unit).is_file(), unit)
            self.assertTrue(os.access(dest / "usr/local/libexec/mun-launch-cleanup", os.X_OK))
            # What every game's unit binds (runtime_profiles.py): with no such
            # file no game would start; empty, it would name nobody.
            self.assertTrue((dest / "opt/mun/launchd/container-manager").read_text().strip())
            users = (dest / "usr/lib/sysusers.d/mun-launchd.conf").read_text()
            self.assertIn('u mun-game - "MUN game sessions" /nonexistent /usr/sbin/nologin', users)
            # The groups exist; the game user is a member of none (each
            # runtime profile names its own in the game's unit).
            for group in ("video", "input", "render", "audio"):
                self.assertIn(f"g {group} -", users)
            self.assertNotIn("m mun-game", users)

    def test_installed_services_load_their_private_modules_without_a_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            for name in ("cardd", "launchd"):
                src = ROOT / "services" / ("mun-" + name)
                package = [ROOT / "tools/mun-card/mun_card"] if name == "cardd" else []
                self.stage(src / "deploy/stage.sh", src, *package, dest)
                script = dest / "opt/mun" / name / (name + ".py")
                result = subprocess.run([sys.executable, "-E", "-s", "-B", str(script), "--help"],
                                        cwd=tmp, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage:", result.stdout)

    def test_every_module_of_a_service_is_installed_and_in_its_record(self):
        # A module beside the service that the staging script does not name
        # would be missing from the console, or changed without its record
        # saying so. Asked of the script by running it, not by reading it.
        for name in ("cardd", "launchd"):
            src = ROOT / "services" / ("mun-" + name)
            package = [ROOT / "tools/mun-card/mun_card"] if name == "cardd" else []
            modules = sorted(path.name for path in src.glob("*.py"))
            self.assertIn(name + ".py", modules)
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                copy = tmp / src.name
                shutil.copytree(src, copy, ignore=shutil.ignore_patterns("__pycache__"))

                def record(dest, copy=copy, package=package, name=name):
                    self.stage(copy / "deploy/stage.sh", copy, *package, dest)
                    return (dest / "opt/mun" / name / "BUILD-INFO").read_text()
                unchanged = record(tmp / "first")
                for module in modules:
                    with self.subTest(service=name, module=module):
                        installed = tmp / "first/opt/mun" / name / module
                        self.assertTrue(installed.is_file(), "not installed")
                        self.assertEqual(installed.read_bytes(), (src / module).read_bytes())
                        original = (copy / module).read_bytes()
                        (copy / module).write_bytes(original + b"# changed\n")
                        self.assertNotEqual(record(tmp / ("after-" + module)), unchanged, "a change of it leaves the record as it was")
                        (copy / module).write_bytes(original)

    def test_a_service_module_never_imports_its_service(self):
        # The service imports its modules, not the other way round: a module
        # that reached back would bring the whole service with it.
        import ast
        for name in ("cardd", "launchd"):
            for path in sorted((ROOT / "services" / ("mun-" + name)).glob("*.py")):
                if path.stem == name:
                    continue
                imported = set()
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Import):
                        imported.update(alias.name.split(".")[0] for alias in node.names)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        imported.add(node.module.split(".")[0])
                self.assertNotIn(name, imported, path.name)

    def test_the_same_sources_give_the_same_staged_record(self):
        records = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as tmp:
                src = ROOT / "services" / "mun-launchd"
                self.stage(src / "deploy" / "stage.sh", src, tmp)
                records.append((Path(tmp) / "opt/mun/launchd/BUILD-INFO").read_text())
        self.assertEqual(records[0], records[1])

    def test_the_shell_record_covers_every_directory_compiled_into_it(self):
        # The binary embeds its QML, fonts, sounds, images and shaders: a
        # change in any of them is another shell, and its record says so.
        src = ROOT / "services" / "mun-shell"
        listed = re.findall(r"^\s+([a-z]+)/([\w./-]+)\s*$", (src / "CMakeLists.txt").read_text(), flags=re.MULTILINE)
        compiled = {}
        for directory, rest in listed:
            compiled.setdefault(directory, f"{directory}/{rest}")
        self.assertLessEqual({"src", "qml", "fonts", "sounds", "images", "shaders"}, set(compiled))
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            copy = tmp / "mun-shell"
            shutil.copytree(src, copy, ignore=shutil.ignore_patterns("tests"))
            build = tmp / "build"
            build.mkdir()
            (build / "CMakeCache.txt").write_text("MUN_BUILD_ID:STRING=test\n")
            # The compiled shell is not needed for its record: `cmake --install`
            # is replaced by what it leaves for the script, the prefix.
            tools = tmp / "bin"
            tools.mkdir()
            (tools / "cmake").write_text('#!/bin/sh\nmkdir -p "$DESTDIR/opt/mun/shell"\n')
            (tools / "cmake").chmod(0o755)
            environment = dict(os.environ, PATH=f"{tools}{os.pathsep}{os.environ['PATH']}")

            def record(name):
                dest = tmp / name
                result = subprocess.run(["sh", str(copy / "deploy" / "stage.sh"), str(copy), str(build), str(dest)],
                                        capture_output=True, text=True, env=environment)
                self.assertEqual(result.returncode, 0, result.stderr)
                text = (dest / "opt/mun/shell/BUILD-INFO").read_text()
                self.assertRegex(text, r"source_sha256=[0-9a-f]{64}\n")
                return text

            unchanged = record("first")
            self.assertEqual(record("again"), unchanged, "the same sources give the same record")
            for directory, file in sorted(compiled.items()):
                with self.subTest(directory=directory):
                    original = (copy / file).read_bytes()
                    (copy / file).write_bytes(original + b"\n")
                    try:
                        self.assertNotEqual(record(f"changed-{directory}"), unchanged, f"{file} changed")
                    finally:
                        (copy / file).write_bytes(original)

    def test_reset_files_land_under_destdir_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            src = ROOT / "services" / "mun-reset"
            self.stage(src / "deploy" / "stage.sh", src, dest)
            helper = dest / "usr/local/libexec/mun-reset"
            self.assertTrue(os.access(helper, os.X_OK))
            self.assertEqual(helper.read_bytes(), (src / "reset.py").read_bytes())
            self.assertTrue(helper.read_text().startswith("#!/usr/bin/python3\n"))
            self.assertTrue((dest / "etc/systemd/system/mun-reset.service").is_file())
            self.assertTrue((dest / "opt/mun/reset/README.md").is_file())
            self.assertIn("component=mun-reset", (dest / "opt/mun/reset/BUILD-INFO").read_text())
            self.assertEqual(sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file()),
                             ["etc/systemd/system/mun-reset-commit.service", "etc/systemd/system/mun-reset.service",
                              "opt/mun/reset/BUILD-INFO", "opt/mun/reset/README.md", "usr/local/libexec/mun-reset"])

    def test_shell_staging_needs_a_build_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = ROOT / "services" / "mun-shell"
            result = subprocess.run(["sh", str(src / "deploy" / "stage.sh"), str(src), str(Path(tmp) / "nobuild"), tmp],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("run deploy/build.sh first", result.stderr)

    def test_the_content_mount_keeps_its_earlier_name_as_a_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = ROOT / "services" / "mun-launchd"
            self.stage(src / "deploy" / "stage.sh", src, tmp)
            rules = (Path(tmp) / "usr/lib/tmpfiles.d/mun-launchd.conf").read_text().splitlines()
        rules = [line.split() for line in rules if line and not line.startswith("#")]
        self.assertIn(["L", "/run/neptune/card", "-", "-", "-", "-", "/run/mun/card"], rules)
        self.assertIn(["d", "/run/mun/card", "0755", "root", "root", "-"], rules)
        self.assertEqual({rule[1] for rule in rules if rule[1].startswith("/run/neptune")},
                         {"/run/neptune", "/run/neptune/card"}, "nothing else keeps the earlier name")

    def test_nothing_staged_carries_the_earlier_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            self.stage(ROOT / "services/mun-cardd/deploy/stage.sh", ROOT / "services/mun-cardd",
                       ROOT / "tools/mun-card/mun_card", dest)
            self.stage(ROOT / "services/mun-launchd/deploy/stage.sh", ROOT / "services/mun-launchd", dest)
            for path in dest.rglob("*"):
                self.assertNotIn("neptune", str(path.relative_to(dest)), path)
                if path.is_file() and path.suffix in ("", ".service", ".mount", ".conf"):
                    for number, line in enumerate(path.read_text().splitlines(), 1):
                        if line.startswith("#") or "/run/neptune" in line:
                            continue   # comments explain the earlier names; the content link is by design
                        self.assertNotIn("neptune", line, f"{path.relative_to(dest)}:{number}")


if __name__ == "__main__":
    unittest.main()
