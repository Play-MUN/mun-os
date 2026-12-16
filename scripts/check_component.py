#!/usr/bin/env python3
"""Run the test modules of one component (tests/components.json).

    python3 scripts/check_component.py services
    python3 scripts/check_component.py --list

The quick check while working on one component. `make check` runs every
module, and is what a change is held to before it is committed.
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"


def components() -> dict:
    return json.loads((TESTS / "components.json").read_text(encoding="utf-8"))["components"]


def main(argv: list) -> int:
    groups = components()
    if argv == ["--list"]:
        for name, modules in groups.items():
            print(f"{name}: {len(modules)} modules")
        return 0
    if len(argv) != 1 or argv[0] not in groups:
        print(f"usage: check_component.py ({' | '.join(groups)}) | --list", file=sys.stderr)
        return 2
    # As `unittest discover -s tests` loads them: by name, from tests/.
    sys.path.insert(0, str(TESTS))
    sys.dont_write_bytecode = True
    suite = unittest.defaultTestLoader.loadTestsFromNames(groups[argv[0]])
    result = unittest.TextTestRunner().run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
