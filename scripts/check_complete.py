#!/usr/bin/env python3
"""The whole check, with nothing left out for a tool that is not installed.

    python3 scripts/check_complete.py tools    # every tool the check uses is there
    python3 scripts/check_complete.py tests    # every test module, and no test skipped for a tool

`make check` runs on whatever a contributor has: a test whose tool is not
installed is skipped and says so. That is right for a working copy and
wrong for a pull request or a release candidate, where a skipped test is
an unchecked claim. `make check-complete` is `make check` held to this:
it stops before anything runs if a tool is missing, naming it, and fails
if any test was skipped because something is "not installed", which is
what such a skip says in this repository. A test skipped for the platform
(a Linux interface on macOS) is still a skip.
"""
import re
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

from mun_card import image  # noqa: E402
from mun_card.errors import CardError  # noqa: E402

# What `make check` runs or its tests run: Git (the tests that make
# repositories), the two compilers and Node (the host tests of the example
# game and of the shell), the device tree compiler's dtc, fdtoverlay and
# fdtget (the Q6A image's overlay), mtools (the Q6A image's last build step,
# run on a boot partition made for the test), e2fsprogs (the card tools'
# images).
ON_PATH = ("git", "cc", "c++", "make", "node", "dtc", "fdtoverlay", "fdtget",
           "mformat", "mmd", "mcopy", "mdir", "mtype")
E2FSPROGS = ("mke2fs", "debugfs", "e2fsck", "dumpe2fs", "tune2fs")
NOT_INSTALLED = re.compile(r"\bnot installed\b", re.IGNORECASE)


def missing_tools() -> list:
    missing = [tool for tool in ON_PATH if shutil.which(tool) is None]
    for tool in E2FSPROGS:
        try:
            image.find_tool(tool)       # where the card tools themselves look
        except CardError:
            missing.append(f"{tool} (e2fsprogs)")
    return missing


def left_out(skipped: list) -> list:
    """The skips that are a missing tool's, as (test, reason)."""
    return [(str(test), reason) for test, reason in skipped if NOT_INSTALLED.search(reason)]


def tools() -> int:
    missing = missing_tools()
    if missing:
        print("the whole check needs tools that are not installed: " + ", ".join(missing), file=sys.stderr)
        return 1
    print("every tool of the whole check is installed:", *ON_PATH, *E2FSPROGS)
    return 0


def tests() -> int:
    sys.dont_write_bytecode = True
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner().run(suite)
    unchecked = left_out(result.skipped)
    for test, reason in unchecked:
        print(f"skipped for a tool, which the whole check does not allow: {test}: {reason}", file=sys.stderr)
    return 0 if result.wasSuccessful() and not unchecked else 1


def main(argv: list) -> int:
    if argv == ["tools"]:
        return tools()
    if argv == ["tests"]:
        return tests()
    print("usage: check_complete.py (tools | tests)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
