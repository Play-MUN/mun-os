"""The game package's file name (tools/mun-card/mun_card/package.py): the one rule the console's library,
the card tool and the developer kit share.

Expected values come from the rule as the module states it: a base name `STEM.mun`, or `STEM.mundisk` (the
earlier name, still read); a stem of 1 to 120 ASCII letters, digits, spaces, dots, dashes and underscores,
beginning with a letter or a digit; the suffix in lowercase."""
import sys
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))
sys.path.insert(0, str(ROOT / "services" / "mun-cardd"))

from mun_card import package  # noqa: E402
import library  # noqa: E402


class Rule(unittest.TestCase):
    def test_both_suffixes_are_read_and_mun_is_the_one_written(self):
        self.assertEqual(package.SUFFIXES, (".mun", ".mundisk"))
        self.assertEqual(package.WRITTEN, ".mun")
        self.assertIs(library.SUFFIXES, package.SUFFIXES, "the console's library reads by the same rule")

    def test_names_a_person_gives_are_accepted(self):
        for name in ("hello.mun", "hello.mundisk", "My Game 2.mun", "tower-of-chaos_v1.2.mun", "a" * 120 + ".mun",
                     "A.mundisk", "9lives.mun"):
            self.assertIsNone(package.problem(name), name)
            self.assertIn(package.suffix(name), package.SUFFIXES)

    def test_names_the_library_would_skip_are_refused_with_a_reason(self):
        for name in ("_demo.mun", "-demo.mun", ".mun", "._hello.mun", "niño.mun", "a" * 121 + ".mun",
                     "hello.MUN", "hello.img", "hello.mun.img", "dir/hello.mun", "hello", " hello.mun"):
            self.assertIsNotNone(package.problem(name), name)
        self.assertIn("lowercase", package.problem("hello.MUN"))
        self.assertEqual((package.ending("Tower.MunDisk"), package.suffix("Tower.MunDisk")), (".MunDisk", None))
        self.assertIsNone(package.suffix("hello.img"))
        self.assertEqual(package.suffix("x.mundisk"), ".mundisk", "the longer ending is not read as .mun")

    def test_both_interfaces_put_first_the_copy_named_as_tools_write_it(self):
        # One edition under both names in one place (services/mun-shell/qml, copyOrder, written twice: the stage
        # and the earlier designs): the copy chosen is the one ending as a tool writes a package.
        for qml in ("services/mun-shell/qml/stage/GamesScreen.qml", "services/mun-shell/qml/Panels.qml"):
            text = (ROOT / qml).read_text()
            body = text[text.index("function copyOrder("):]
            body = body[:body.index("\n    }\n")]
            self.assertEqual(re.findall(r'endsWith\("([^"]+)"\)', body), [package.WRITTEN], qml)

    def test_a_refused_name_gets_a_suggestion_the_rule_accepts(self):
        cases = {"_demo.mun": "demo.mun", "niño.mun": "nino.mun", "hello.img": "hello.mun",
                 "Tower of Chaos.mundisk": "Tower of Chaos.mun", "build/x?y.mun": "x-y.mun", "___": "game.mun",
                 "a" * 130 + ".mun": "a" * 120 + ".mun", "TOWER.MUN": "TOWER.mun"}
        for given, expected in cases.items():
            self.assertEqual(package.suggested(given), expected, given)
            self.assertIsNone(package.problem(package.suggested(given)), given)


if __name__ == "__main__":
    unittest.main()
