"""A game's cache on the console (services/mun-launchd/game_cache.py, docs/runtime.md: Cache)."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "mun-launchd"))
import game_cache  # noqa: E402

KIB = 1024
EDITION = "0123456789abcdef"


def fill(path: Path, size: int) -> None:
    """A file of `size` bytes that takes them on disk (not sparse)."""
    path.write_bytes(os.urandom(size))


class Keys(unittest.TestCase):
    def test_a_key_is_one_path_component_of_a_known_edition(self):
        self.assertEqual(game_cache.cache_key("mun.collect", EDITION), "mun.collect@" + EDITION)
        refused = [("../x", EDITION), ("a/b", EDITION), ("", EDITION), (".hidden", EDITION), ("a..b", EDITION),
                   ("x" * 129, EDITION), (5, EDITION), ("mun.collect", None), ("mun.collect", "ABCDEF0123456789"),
                   ("mun.collect", "abc"), ("mun.collect", EDITION + "/x"), ("mun.collect", "f" * 65)]
        for card_id, edition in refused:
            self.assertIsNone(game_cache.cache_key(card_id, edition), (card_id, edition))

    def test_the_build_is_read_from_the_images_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "release"
            release.write_text('name = "MUN OS"\nbuild_id = "20261220T013255Z-b46e0f634c8b"\n')
            self.assertEqual(game_cache.build_id(release), "20261220T013255Z-b46e0f634c8b")
            for text in ('name = "MUN OS"\n', 'build_id = 5\n', 'build_id = ""\n', "not toml ["):
                release.write_text(text)
                self.assertIsNone(game_cache.build_id(release), text)
            self.assertIsNone(game_cache.build_id(Path(tmp) / "absent"))


class Prepare(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "cache"
        self.logged = []

    def prepare(self, key, build="b1", **bounds):
        return game_cache.prepare(self.root, key, build, os.getuid(), os.getgid(), log=self.logged.append, **bounds)

    def test_kept_between_launches_of_one_build_and_dropped_under_another(self):
        key = "game@" + EDITION
        data = self.prepare(key)
        self.assertEqual(data, self.root / key / "data")
        self.assertEqual(oct(self.root.stat().st_mode & 0o777), "0o700", "no game lists the others")
        self.assertEqual(oct(data.stat().st_mode & 0o777), "0o700")
        fill(data / "pipelines", 4 * KIB)
        self.assertEqual(self.prepare(key), data)
        self.assertTrue((data / "pipelines").exists(), "the same build keeps what the game wrote")
        self.assertEqual(self.prepare(key, build="b2"), data)
        self.assertFalse((data / "pipelines").exists(), "another OS build starts it again")
        self.assertIn("another OS build", self.logged[-1])

    def test_nothing_is_kept_without_an_edition_or_a_known_build(self):
        self.assertIsNone(self.prepare(None))
        self.assertIsNone(self.prepare("game@" + EDITION, build=None))
        self.assertFalse(self.root.exists(), "nothing made for nothing")

    def test_a_cache_over_its_bound_is_emptied(self):
        key = "game@" + EDITION
        data = self.prepare(key, per_game=64 * KIB)
        fill(data / "big", 80 * KIB)
        self.prepare(key, per_game=64 * KIB)
        self.assertEqual(list(data.iterdir()), [], "past its bound it is emptied")
        fill(data / "small", 16 * KIB)
        self.prepare(key, per_game=64 * KIB)
        self.assertTrue((data / "small").exists(), "within it, kept")

    def test_the_least_recently_launched_go_first_when_all_together_exceed_the_total(self):
        # Each cache holds 40 KiB of data plus its build file and directories (a few KiB at most): three come to
        # more than 110 KiB, two to less.
        keys = [name + "@" + EDITION for name in ("a", "b", "c")]
        for key in keys:
            fill(self.prepare(key) / "data", 40 * KIB)
        os.utime(self.root / keys[0], (1000, 1000))     # a launched longest ago, then b; c is launched now
        os.utime(self.root / keys[1], (2000, 2000))
        self.prepare(keys[2], total=110 * KIB)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), keys[1:])
        self.assertIn("a@" + EDITION + " removed", self.logged[-1])
        self.prepare(keys[2], total=1)
        self.assertEqual([p.name for p in self.root.iterdir()], [keys[2]], "the game being launched always stays")

    def test_a_link_the_game_left_is_neither_measured_through_nor_followed_on_removal(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        fill(outside / "precious", 200 * KIB)
        key = "game@" + EDITION
        data = self.prepare(key, per_game=64 * KIB)
        (data / "link").symlink_to(outside)
        self.assertEqual(self.prepare(key, per_game=64 * KIB), data)
        self.assertTrue((data / "link").is_symlink(), "a link is a few bytes, not what it points at")
        self.prepare(key, build="b2")
        self.assertTrue((outside / "precious").exists(), "removal does not follow it")

    def test_a_data_directory_turned_into_a_link_is_made_again(self):
        key = "game@" + EDITION
        data = self.prepare(key)
        data.rmdir()
        data.symlink_to(Path(self.tmp.name))
        self.assertEqual(self.prepare(key), data)
        self.assertTrue(data.is_dir() and not data.is_symlink())

    def test_without_a_place_for_it_the_game_starts_without_one(self):
        blocked = Path(self.tmp.name) / "file"
        blocked.write_text("")
        self.assertIsNone(game_cache.prepare(blocked / "cache", "game@" + EDITION, "b1", os.getuid(), os.getgid(),
                                             log=self.logged.append))
        self.assertIn("this session has none", self.logged[-1])


if __name__ == "__main__":
    unittest.main()
