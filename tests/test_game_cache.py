"""A game's cache on the console (services/mun-launchd/game_cache.py, docs/runtime.md: Cache)."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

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
    """On the volume: the temporary root stands for the mounted cache volume."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "cache"
        self.root.mkdir()
        mounted = patch.object(game_cache, "volume_ready", lambda root: root == self.root)
        mounted.start()
        self.addCleanup(mounted.stop)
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
        self.assertEqual(list(self.root.iterdir()), [], "nothing made for nothing")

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
        with patch.object(game_cache, "volume_ready", lambda root: True):
            self.assertIsNone(game_cache.prepare(blocked / "cache", "game@" + EDITION, "b1", os.getuid(),
                                                 os.getgid(), log=self.logged.append))
        self.assertIn("this session has none", self.logged[-1])

    def test_nothing_is_granted_on_the_consoles_own_storage(self):
        # A directory that is not the mounted volume: nothing would bound what the game writes there.
        plain = Path(self.tmp.name) / "plain"
        plain.mkdir()
        self.assertIsNone(game_cache.prepare(plain, "game@" + EDITION, "b1", os.getuid(), os.getgid(),
                                             log=self.logged.append))
        self.assertEqual(list(plain.iterdir()), [])
        self.assertIn("no cache volume", self.logged[-1])

    def test_what_is_not_a_cache_on_the_volume_is_never_measured_or_removed(self):
        found = self.root / "lost+found"
        found.mkdir()
        fill(found / "recovered", 64 * KIB)
        self.prepare("game@" + EDITION, total=1)
        self.assertTrue((found / "recovered").exists())

    def test_at_a_launch_all_together_keep_three_quarters_of_the_volume_at_most(self):
        class Volume:
            f_frsize = 4096
            f_blocks = 1000         # 4,096,000 bytes; 3/4 of it is 3,072,000
        with patch.object(game_cache.os, "statvfs", lambda path: Volume):
            self.assertEqual(game_cache.budget(self.root), 3072000)
            self.assertEqual(game_cache.budget(self.root, total=1000), 1000, "TOTAL when that is less")


class FakeFs:
    """statvfs of a file system of `size` bytes with `free` of them available."""

    def __init__(self, size, free):
        self.f_frsize, self.f_blocks, self.f_bavail = 4096, size // 4096, free // 4096


class Volume(unittest.TestCase):
    """The volume the caches live on (ensure_volume): checked and kept, or made again empty, or not made."""

    MIB = 1024 * 1024

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.image = Path(self.tmp.name) / "cache.img"
        self.mount = Path(self.tmp.name) / "cache"
        self.calls, self.logged = [], []
        self.fsck = 0
        self.fs = FakeFs(6144 * self.MIB, 4096 * self.MIB)

    def run_tool(self, cmd):
        self.calls.append(cmd[0])
        return subprocess.CompletedProcess(cmd, self.fsck if cmd[0] == "e2fsck" else 0, "", "")

    def ensure(self, **kw):
        with patch.object(game_cache.os, "statvfs", lambda path: self.fs):
            return game_cache.ensure_volume(self.image, self.mount, total=4 * self.MIB, minimum=self.MIB,
                                            run=self.run_tool, log=self.logged.append, **kw)

    def test_its_size_is_two_gib_or_a_quarter_of_the_file_system(self):
        gib = 1024 * self.MIB
        self.assertEqual(game_cache.volume_size(6 * gib), 1536 * self.MIB, "the console's 6 GiB root")
        self.assertEqual(game_cache.volume_size(100 * gib), 2 * gib)
        self.assertEqual(game_cache.volume_size(6 * gib + 3), 1536 * self.MIB, "whole MiB")

    def test_made_with_every_block_allocated(self):
        self.assertTrue(self.ensure())
        self.assertEqual(self.image.stat().st_size, 4 * self.MIB)
        self.assertGreaterEqual(self.image.stat().st_blocks * 512, 4 * self.MIB, "allocated, not sparse")
        self.assertEqual(self.calls, ["mkfs.ext4"])
        self.assertFalse(self.image.with_name("cache.img.part").exists())

    def test_a_sound_image_of_its_size_is_checked_and_kept(self):
        self.ensure()
        inode, self.calls = self.image.stat().st_ino, []
        self.assertTrue(self.ensure())
        self.assertEqual(self.calls, ["e2fsck"])
        self.assertEqual(self.image.stat().st_ino, inode)

    def test_a_damaged_image_or_one_of_another_size_is_made_again_empty(self):
        self.ensure()
        self.fsck, self.calls = 4, []           # e2fsck: errors left uncorrected
        self.assertTrue(self.ensure())
        self.assertEqual(self.calls, ["e2fsck", "mkfs.ext4"])
        self.fsck, self.calls = 0, []
        with open(self.image, "r+b") as image:
            image.truncate(3 * self.MIB)
        self.assertTrue(self.ensure())
        self.assertEqual(self.calls, ["mkfs.ext4"])
        self.assertEqual(self.image.stat().st_size, 4 * self.MIB)

    def test_a_link_in_its_place_is_replaced_and_what_it_names_left_alone(self):
        target = Path(self.tmp.name) / "elsewhere"
        target.write_bytes(b"keep")
        self.image.symlink_to(target)
        self.assertTrue(self.ensure())
        self.assertFalse(self.image.is_symlink())
        self.assertEqual(target.read_bytes(), b"keep")

    def test_not_made_when_the_reserve_would_not_stay_free(self):
        self.fs = FakeFs(6144 * self.MIB, 4 * self.MIB + 1023 * self.MIB)   # 1 MiB short of volume + reserve
        self.assertFalse(self.ensure())
        self.assertFalse(self.image.exists())
        self.assertIn("games run without caches", self.logged[-1])
        self.fs = FakeFs(6144 * self.MIB, 4 * self.MIB + 1024 * self.MIB)
        self.assertTrue(self.ensure())

    def test_a_failed_mkfs_leaves_no_image(self):
        self.run_tool = lambda cmd: subprocess.CompletedProcess(cmd, 1, "", "no space")
        self.assertFalse(self.ensure())
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()), [])

    def test_one_already_mounted_is_in_use_and_left_alone(self):
        self.assertTrue(game_cache.ensure_volume(self.image, Path("/"), run=self.run_tool))
        self.assertEqual(self.calls, [])
        self.assertFalse(self.image.exists())


if __name__ == "__main__":
    unittest.main()
