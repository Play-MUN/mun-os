"""docs/development/settings.md against the code: every MUN_* variable a
service reads from its environment is on the page, every one on the page is
read, and what a board's profile sets is listed as the board's."""
import os
import re
import shlex
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs/development/settings.md"
NAME = r"MUN_[A-Z0-9_]+"
# How a service reads its environment: Python, Qt, a shell script's
# ${NAME:-default} (a bare ${NAME} is also how CMake spells its own
# variables, so that form is not taken for a read) and a unit's command line.
READS = (rf"environ(?:\.get\(|\[)\s*[\"']({NAME})[\"']",
         rf"[\"']({NAME})[\"']\s+in\s+os\.environ",
         rf"(?:qEnvironmentVariable\w*|qgetenv|getenv)\(\s*[\"']({NAME})[\"']",
         rf"\$\{{({NAME}):-",
         rf"(?m)^Exec\w+=.*\$\{{({NAME})\}}")
# What the launcher gives a game is the runtime contract (docs/runtime.md);
# the page names two of them as an example and sends the reader there.
GAME_CONTRACT = {"MUN_SAVE_SOCKET", "MUN_CONTENT_DIR"}


# Directories that hold no source of the product: checks, build output and
# anything hidden. The tree is walked as it is on disk, so the page is
# checked the same way in a checkout, in an exported archive and under a
# commit hook, and no Git command (with whatever the user configured for
# it) runs.
NOT_SOURCE = {"tests", "build", "__pycache__", "node_modules"}


def sources(*paths, root=ROOT):
    found = []
    for top in paths:
        for directory, names, files in os.walk(root / top):
            names[:] = sorted(n for n in names if n not in NOT_SOURCE and not n.startswith("."))
            found.extend(Path(directory) / name for name in sorted(files) if not name.startswith("."))
    return found


class UnsupportedAssignment(ValueError):
    """An Environment= line this reader does not claim to understand."""


def assignments(text):
    """The names every `Environment=` line of a unit sets, as systemd reads
    it: several assignments on a line, each bare or quoted whole
    (`"NAME=a value"`), spaces around the key and its `=`. A form this
    does not read (a line continued with a backslash, a word that is not
    an assignment, quotes left open) is refused, never skipped: a variable
    could hide in it. `EnvironmentFile=` and `PassEnvironment=` are other
    settings and are not read here."""
    names = []
    for line in text.splitlines():
        found = re.match(r"\s*Environment\s*=(.*)$", line)
        if not found:
            continue
        value = found.group(1)
        if value.rstrip().endswith("\\"):
            raise UnsupportedAssignment(line)
        try:
            words = shlex.split(value)
        except ValueError as error:
            raise UnsupportedAssignment(line) from error
        for word in words:
            name, equals, _ = word.partition("=")
            if not equals or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise UnsupportedAssignment(line)
            names.append(name)
    return names


def set_by_units(paths):
    """{path: the MUN_* names it sets} for the units and drop-ins in `paths`."""
    return {path: {name for name in assignments(path.read_text(encoding="utf-8")) if re.fullmatch(NAME, name)}
            for path in paths if path.suffix in (".conf", ".service")}


def read_by_services():
    found = set()
    for path in sources("services"):
        if path.suffix in (".md", ".png", ".wav", ".ttf", ".otf"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for pattern in READS:
            found.update(re.findall(pattern, text))
    return found


def section(title):
    text = PAGE.read_text(encoding="utf-8")
    body = re.search(rf"^## {title}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return set(re.findall(rf"`({NAME})`", body.group(1)))


class SettingsPageTests(unittest.TestCase):
    def test_the_page_names_what_the_services_read_and_nothing_else(self):
        on_page = set(re.findall(rf"`({NAME})`", PAGE.read_text(encoding="utf-8"))) - GAME_CONTRACT
        self.assertEqual(on_page, read_by_services())

    def test_a_variable_has_one_kind(self):
        kinds = {title: section(title) for title in ("Board", "Product", "Laboratory")}
        titles = list(kinds)
        for n, first in enumerate(titles):
            for second in titles[n + 1:]:
                self.assertEqual(kinds[first] & kinds[second], set(), f"{first} and {second}")

    def test_what_a_profile_sets_is_listed_as_the_boards(self):
        drop_ins = [path for path in sources("os/mkosi/mkosi.profiles") if ".service.d" in str(path)]
        set_by_profiles = set().union(*set_by_units(drop_ins).values())
        self.assertTrue(set_by_profiles, "no profile sets a variable: the search is wrong")
        self.assertEqual(set_by_profiles - section("Board"), set())

    def test_no_unit_of_the_product_sets_a_laboratory_hook(self):
        units = set_by_units(sources("os", "services"))
        self.assertTrue(any(units.values()), "no unit sets a variable: the search is wrong")
        for path, named in units.items():
            self.assertEqual(named & section("Laboratory"), set(), str(path.relative_to(ROOT)))


class AssignmentTests(unittest.TestCase):
    """The reader of `Environment=` lines, against systemd.exec(5)'s forms."""

    def test_every_form_systemd_takes_names_its_variables(self):
        for line, names in (("Environment=MUN_A=1", ["MUN_A"]),
                            ('Environment="MUN_A=a value"', ["MUN_A"]),
                            ("Environment='MUN_A=a value'", ["MUN_A"]),
                            ("Environment=OTHER=1 MUN_B=2", ["OTHER", "MUN_B"]),
                            ('Environment="OTHER=a b" MUN_B=2 \'MUN_C=3\'', ["OTHER", "MUN_B", "MUN_C"]),
                            ("  Environment = MUN_A=1", ["MUN_A"]),
                            ("Environment=", []),
                            ("#Environment=MUN_A=1", []),
                            ("EnvironmentFile=/etc/mun/env", []),
                            ("ExecStart=/usr/bin/env MUN_A=1 true", [])):
            with self.subTest(line=line):
                self.assertEqual(assignments(f"[Service]\n{line}\n"), names)

    def test_a_form_it_does_not_read_is_refused(self):
        for line in ("Environment=MUN_A=1 \\", 'Environment="MUN_A=1', "Environment=MUN_A", "Environment=1A=2"):
            with self.subTest(line=line), self.assertRaises(UnsupportedAssignment):
                assignments(f"[Service]\n{line}\n MUN_B=2\n")

    def test_a_laboratory_hook_is_found_however_the_unit_writes_it(self):
        hook = sorted(section("Laboratory"))[0]
        for line in (f"Environment={hook}=1", f'Environment="{hook}=1"', f"Environment=MUN_DISPLAY_MAX=1 {hook}=1"):
            with self.subTest(line=line):
                self.assertIn(hook, assignments(line))


class SourcesTests(unittest.TestCase):
    def test_the_tree_is_read_from_disk_and_checks_and_hidden_files_are_left_out(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("services/a/a.py", "services/a/tests/t.py", "services/a/.cache/c.py",
                         "services/a/build/b.py", "services/.hidden.py", "services/b/unit.service"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text("", encoding="utf-8")
            found = [str(path.relative_to(root)) for path in sources("services", root=root)]
        self.assertEqual(found, ["services/a/a.py", "services/b/unit.service"])


if __name__ == "__main__":
    unittest.main()
