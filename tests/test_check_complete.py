"""The whole check (scripts/check_complete.py, `make check-complete`): a
tool the check uses and is not installed stops it by name, and a test
skipped for one fails it. A test skipped for the platform does not."""
import io
import sys
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_complete  # noqa: E402


class ToolsTests(unittest.TestCase):
    def run_tools(self):
        said = io.StringIO()
        with redirect_stderr(said), redirect_stdout(io.StringIO()):
            return check_complete.tools(), said.getvalue()

    def test_a_tool_that_is_not_there_stops_the_check_by_name(self):
        with patch.object(check_complete.image, "find_tool", lambda tool: "/usr/sbin/" + tool), \
                patch.object(check_complete.shutil, "which", lambda tool: None if tool == "git" else "/usr/bin/" + tool):
            code, said = self.run_tools()
        self.assertEqual((code, said), (1, "the whole check needs tools that are not installed: git\n"))

    def test_so_does_a_tool_of_the_card_images(self):
        def find(tool):
            if tool == "e2fsck":
                raise check_complete.CardError("tool_missing", "no está")
            return "/usr/sbin/" + tool
        with patch.object(check_complete.image, "find_tool", find), \
                patch.object(check_complete.shutil, "which", lambda tool: "/usr/bin/" + tool):
            code, said = self.run_tools()
            self.assertEqual(check_complete.missing_tools(), ["e2fsck (e2fsprogs)"])
        self.assertEqual((code, "e2fsck (e2fsprogs)" in said), (1, True))

    def test_with_every_tool_there_it_goes_on(self):
        with patch.object(check_complete.image, "find_tool", lambda tool: "/usr/sbin/" + tool), \
                patch.object(check_complete.shutil, "which", lambda tool: "/usr/bin/" + tool):
            self.assertEqual(self.run_tools(), (0, ""))


class SkipsTests(unittest.TestCase):
    def test_a_skip_for_a_tool_is_left_out_and_one_for_the_platform_is_not(self):
        skipped = [("a", "Git is not installed"), ("b", "e2fsprogs (mke2fs, debugfs) not installed"),
                   ("c", "inotify and /proc are Linux"), ("d", "root writes a read-only file anyway")]
        self.assertEqual(check_complete.left_out(skipped), skipped[:2])

    def test_every_skip_for_a_tool_in_these_tests_says_so_in_those_words(self):
        # What a test says when it skips for Git or e2fsprogs is what the
        # whole check looks for: a new wording would pass unseen.
        reasons = []
        for path in sorted((ROOT / "tests").glob("*.py")):
            if path.name == Path(__file__).name:
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                if "skip" in line and any(word in line for word in ("e2fsprogs", "git", "Git")) and '"' in line:
                    reasons.append((path.name, line.strip()))
        self.assertGreaterEqual(len(reasons), 10)
        for name, line in reasons:
            self.assertRegex(line, check_complete.NOT_INSTALLED, name)


class WorkflowTests(unittest.TestCase):
    """The pull-request workflow against what the repository's branch
    rules ask of it. The rules of `dev` and `main` require two checks by
    name, `make check (ubuntu-24.04)` and `make check (macos-15)`: a job
    renamed would leave them waiting for ever, so the job keeps those
    names while it runs the whole check."""

    REQUIRED = ["make check (ubuntu-24.04)", "make check (macos-15)"]

    def job(self):
        text = (ROOT / ".github/workflows/checks.yml").read_text(encoding="utf-8")
        start = text.index("\n  check:\n")
        return text[start:text.index("\n  quality:\n", start)]

    def test_the_job_reports_under_the_names_the_branch_rules_require(self):
        job = self.job()
        self.assertIn("\n    name: make check (${{ matrix.runner }})\n", job)
        runners = re.search(r"\n        runner: \[([^\]]+)\]", job).group(1).split(", ")
        self.assertEqual([f"make check ({runner})" for runner in runners], self.REQUIRED)

    def test_and_runs_the_check_that_requires_its_tools(self):
        self.assertIn("\n        run: make check-complete\n", self.job())
        self.assertNotRegex(self.job(), r"run: make check\s")


if __name__ == "__main__":
    unittest.main()
