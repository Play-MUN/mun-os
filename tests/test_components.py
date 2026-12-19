"""tests/components.json against the test modules: every module belongs to
one component, so that the components' quick checks together run what
`make check` runs, no more and no less."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = json.loads((ROOT / "tests/components.json").read_text(encoding="utf-8"))["components"]


class ComponentTests(unittest.TestCase):
    def test_every_module_is_in_exactly_one_component(self):
        on_disk = sorted(path.stem for path in (ROOT / "tests").glob("test_*.py"))
        listed = sorted(module for modules in COMPONENTS.values() for module in modules)
        self.assertEqual(listed, on_disk)

    def test_a_component_lists_its_modules_in_order_and_is_not_empty(self):
        for name, modules in COMPONENTS.items():
            self.assertTrue(modules, name)
            self.assertEqual(modules, sorted(modules), name)

    def test_the_makefile_has_a_target_for_every_component(self):
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        for name in COMPONENTS:
            self.assertIn(f"\ncheck-{name}:", makefile)
            self.assertIn(f"scripts/check_component.py {name}\n", makefile)

    def test_the_readme_counts_the_modules_this_file_lists(self):
        # tests/README.md's table gives each target's number of modules: the one this file holds, not a figure
        # copied once and left behind.
        table = (ROOT / "tests" / "README.md").read_text(encoding="utf-8")
        for name, modules in COMPONENTS.items():
            row = next((line for line in table.splitlines() if line.startswith(f"| `make check-{name}` |")), None)
            self.assertIsNotNone(row, name)
            self.assertEqual(row.split("|")[2].strip().split(",")[0], str(len(modules)), row)

    def test_the_runner_refuses_a_component_it_does_not_know(self):
        runner = [sys.executable, "-B", str(ROOT / "scripts/check_component.py")]
        unknown = subprocess.run([*runner, "no-such-component"], capture_output=True, text=True)
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("usage:", unknown.stderr)
        listed = subprocess.run([*runner, "--list"], capture_output=True, text=True)
        self.assertEqual(listed.returncode, 0)
        self.assertEqual([line.split(":")[0] for line in listed.stdout.splitlines()], list(COMPONENTS))


if __name__ == "__main__":
    unittest.main()
