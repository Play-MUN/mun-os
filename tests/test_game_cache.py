"""A game's cache on the console (services/mun-launchd/game_cache.py, docs/runtime.md: Cache)."""
import errno
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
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
        mounted = patch.object(game_cache, "volume_fault",
                               lambda root: None if root == self.root else f"no cache volume at {root}")
        mounted.start()
        self.addCleanup(mounted.stop)
        # Empty unless a test says otherwise: how full this computer's own disk is decides nothing here.
        self.used = lambda which: 0
        measured = self.volume()
        measured.start()
        self.addCleanup(measured.stop)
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

    def volume(self, blocks=1000, files=1000):
        """statvfs of the volume as if it had `blocks` blocks and `files` inodes, `self.used` of each taken."""
        class Stat:
            f_blocks, f_files = blocks, files
            f_bfree = property(lambda _: blocks - self.used(0))
            f_ffree = property(lambda _: files - self.used(1))
        return patch.object(game_cache.os, "statvfs", lambda path: Stat())

    def caches(self, *ages):
        """A cache for each age, its last launch that long ago in seconds from the epoch."""
        keys = []
        for number, age in enumerate(ages):
            keys.append(f"game{number}@{EDITION}")
            fill(self.prepare(keys[-1]) / "data", 4 * KIB)
            os.utime(self.root / keys[-1], (age, age))
        return keys

    def left(self):
        return sorted(path.name for path in self.root.iterdir())

    def test_the_volume_is_pressed_over_three_quarters_of_its_blocks_or_of_its_files(self):
        for used, pressed in (((750, 750), False), ((751, 0), True), ((0, 751), True)):
            with self.subTest(used=used):
                self.used = used.__getitem__
                with self.volume():
                    self.assertEqual(game_cache.pressed(self.root), pressed)

    def test_with_room_to_spare_no_other_games_cache_is_looked_at(self):
        keys = self.caches(1000, 2000)
        self.used = lambda which: 750
        measured = []
        walk = os.walk
        with self.volume(), patch.object(game_cache.os, "walk", lambda top, **o: measured.append(Path(top)) or walk(top, **o)):
            self.prepare(keys[1])
        self.assertEqual(measured, [self.root / keys[1] / "data"], "its own, and nothing else")
        self.assertEqual(self.left(), keys)

    def test_without_room_the_least_recently_launched_go_one_by_one_until_there_is(self):
        keys = self.caches(3000, 1000, 2000)      # launched longest ago: the second, then the third
        for each, left in ((100, [keys[0], keys[2]]), (30, [keys[0]]), (0, [keys[0]])):
            # 850 taken; each cache removed gives back `each`: 100 is enough with one, 30 not with two.
            for key in keys[1:]:
                (self.root / key / "data").mkdir(parents=True, exist_ok=True)
            os.utime(self.root / keys[1], (1000, 1000)); os.utime(self.root / keys[2], (2000, 2000))
            self.used = lambda which, each=each: 850 - each * (3 - len(self.left()))
            with self.subTest(each=each), self.volume():
                self.assertIsNotNone(self.prepare(keys[0]), "the game being launched always stays")
                self.assertEqual(self.left(), sorted(left))

    def test_a_volume_that_cannot_be_measured_gives_no_cache(self):
        keys = self.caches(1000, 2000)
        with patch.object(game_cache.os, "statvfs", side_effect=OSError(5, "Input/output error")):
            self.assertIsNone(self.prepare(keys[1]))
        self.assertEqual(self.left(), keys, "and nothing is removed on a guess")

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
        with patch.object(game_cache, "volume_fault", lambda root: None):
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

    def test_what_is_not_a_cache_on_the_volume_is_never_removed(self):
        found = self.root / "lost+found"
        found.mkdir()
        fill(found / "recovered", 64 * KIB)
        self.used = lambda which: 1000
        with self.volume():
            self.prepare("game@" + EDITION)
        self.assertTrue((found / "recovered").exists())


class Preparing(unittest.TestCase):
    """Preparer: away from the launcher's loop, one at a time."""

    def test_the_answer_comes_from_another_thread_and_the_asker_goes_on(self):
        go, answers, answered = threading.Event(), [], threading.Event()

        def slow(key):
            go.wait(10)
            return Path("/cache") / key
        game_cache.Preparer(slow).ask("a", lambda found: (answers.append((found, threading.current_thread())), answered.set()))
        self.assertEqual(answers, [], "asked, not waited for")
        go.set()
        self.assertTrue(answered.wait(10))
        self.assertEqual(answers[0][0], Path("/cache/a"))
        self.assertIsNot(answers[0][1], threading.current_thread())

    def test_the_second_waits_for_the_first_even_when_no_one_waits_for_the_first(self):
        go, order, done = threading.Event(), [], threading.Event()

        def work(key):
            order.append("begins " + key)
            if key == "a":
                go.wait(10)
            order.append("ends " + key)
        preparer = game_cache.Preparer(work)
        started = threading.Event()
        preparer._prepare_one = lambda key: (started.set(), work(key))[1]
        preparer.ask("a", lambda found: None)
        self.assertTrue(started.wait(10))
        preparer.ask("b", lambda found: done.set())
        go.set()
        self.assertTrue(done.wait(10))
        self.assertEqual(order, ["begins a", "ends a", "begins b", "ends b"])

    def test_one_that_fails_unforeseen_is_answered_as_none(self):
        answers, answered = [], threading.Event()

        def broken(key):
            raise ValueError("unforeseen")
        with patch.object(threading, "excepthook", lambda args: None):
            game_cache.Preparer(broken).ask("a", lambda found: (answers.append(found), answered.set()))
            self.assertTrue(answered.wait(10))
        self.assertEqual(answers, [None])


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
            return game_cache.ensure_volume(self.image, self.mount, run=self.run_tool, log=self.logged.append,
                                            **{"total": 4 * self.MIB, "minimum": self.MIB, **kw})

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

    HOLED = 32 * MIB        # a shorter file has no holes on the Mac's file system

    def holed(self):
        """The image as a trim leaves it: of its size, sound, and only its first MiB with blocks."""
        with open(self.image, "wb") as image:
            image.truncate(self.HOLED)
            image.write(b"kept" * (self.MIB // 4))
        self.assertLess(self.image.stat().st_blocks * 512, self.HOLED, "the holes this test is about")
        return self.image.stat()

    def test_an_image_with_holes_gets_its_blocks_back_and_keeps_what_it_holds(self):
        before = self.holed()
        lacking = self.HOLED - before.st_blocks * 512
        self.fs = FakeFs(6144 * self.MIB, 1024 * self.MIB + lacking)        # just enough: the reserve stays whole
        self.assertTrue(self.ensure(total=self.HOLED))
        self.assertGreaterEqual(self.image.stat().st_blocks * 512, self.HOLED)
        self.assertEqual((self.calls, self.image.stat().st_ino), (["e2fsck"], before.st_ino), "the same file")
        self.assertEqual(self.image.read_bytes(), b"kept" * (self.MIB // 4) + bytes(self.HOLED - self.MIB))
        self.assertIn("allocated again", self.logged[-1])

    def test_an_image_with_holes_goes_when_its_blocks_would_eat_the_reserve(self):
        lacking = self.HOLED - self.holed().st_blocks * 512
        self.fs = FakeFs(6144 * self.MIB, 1024 * self.MIB + lacking - 4096)     # one block short
        self.assertFalse(self.ensure(total=self.HOLED))
        self.assertFalse(self.image.exists())
        self.assertIn("games run without caches", self.logged[-1])

    def test_a_whole_image_is_kept_however_little_is_free(self):
        self.ensure()
        inode, self.fs = self.image.stat().st_ino, FakeFs(6144 * self.MIB, 0)
        self.assertTrue(self.ensure())
        self.assertEqual(self.image.stat().st_ino, inode)
        self.fsck = 4                           # but a damaged one is not made again there
        self.assertFalse(self.ensure())
        self.assertFalse(self.image.exists())

    def test_one_left_half_made_by_a_power_cut_goes_before_the_space_is_counted(self):
        part = self.image.with_name("cache.img.part")
        part.write_bytes(bytes(self.MIB))
        counted = []

        def statvfs(path):
            counted.append(part.exists())
            return FakeFs(6144 * self.MIB, 0)

        with patch.object(game_cache.os, "statvfs", statvfs):
            self.assertFalse(game_cache.ensure_volume(self.image, self.mount, total=4 * self.MIB, minimum=self.MIB,
                                                      run=self.run_tool, log=self.logged.append))
        self.assertEqual((counted, part.exists()), ([False], False))

    def test_none_is_left_on_a_file_system_too_small_for_one(self):
        self.ensure()
        self.fs = FakeFs(2 * self.MIB, 2 * self.MIB)
        self.assertFalse(self.ensure())
        self.assertFalse(self.image.exists())

    @unittest.skipUnless(hasattr(os, "posix_fallocate") and shutil.which("mkfs.ext4") and shutil.which("e2fsck"),
                         "needs Linux with e2fsprogs")
    def test_the_real_tools_leave_every_block_allocated(self):
        # A stand-in for mkfs.ext4 cannot show this: the real one discards by default what was just allocated.
        self.fs = FakeFs(256 * self.MIB, 4096 * self.MIB)

        def ensure():
            with patch.object(game_cache.os, "statvfs", lambda path: self.fs):
                return game_cache.ensure_volume(self.image, self.mount, log=self.logged.append)

        for _ in ("made", "checked at the next boot"):
            self.assertTrue(ensure(), self.logged)
            self.assertEqual(self.image.stat().st_size, 64 * self.MIB)
            self.assertGreaterEqual(self.image.stat().st_blocks * 512, 64 * self.MIB)

    def test_a_failed_mkfs_leaves_no_image(self):
        self.run_tool = lambda cmd: subprocess.CompletedProcess(cmd, 1, "", "no space")
        self.assertFalse(self.ensure())
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()), [])

    def test_one_already_mounted_is_in_use_and_left_alone(self):
        self.assertTrue(game_cache.ensure_volume(self.image, Path("/"), run=self.run_tool))
        self.assertEqual(self.calls, [])
        self.assertFalse(self.image.exists())


class Mounted(unittest.TestCase):
    """A volume mounted at `self.mount`, its device as /sys/dev/block shows it: as a fresh mount leaves it, not held."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.mount, self.logged = Path(self.tmp.name), []
        number = os.stat(self.mount).st_dev
        self.device = self.mount / "dev-block" / f"{os.major(number)}:{os.minor(number)}"
        for name in ("loop", "queue"):
            (self.device / name).mkdir(parents=True)
        self.behind, self.discard = self.device / "loop" / "backing_file", self.device / "queue" / "discard_max_bytes"
        self.behind.write_text("/var/lib/mun/cache.img\n")
        self.discard.write_text("4294966784\n")


class Hold(Mounted):
    """The mounted volume's device takes no discard (hold_volume), told by the file behind it."""

    def hold(self):
        return game_cache.hold_volume(mount=self.mount, devices=self.device.parent, log=self.logged.append)

    def test_the_device_of_the_mounted_image_takes_no_discard(self):
        self.assertTrue(self.hold())
        self.assertEqual((self.discard.read_text(), self.logged), ("0", []))

    def test_a_device_with_another_file_behind_is_left_alone(self):
        self.behind.write_text("/var/lib/mun/other.img\n")
        self.assertFalse(self.hold())
        self.assertEqual(self.discard.read_text(), "4294966784\n")

    def test_what_is_not_a_loop_device_is_left_alone(self):
        self.behind.unlink()
        self.assertFalse(self.hold())
        self.assertEqual(self.discard.read_text(), "4294966784\n")

    def test_a_setting_that_does_not_take_is_a_failure(self):
        self.discard.unlink()
        self.discard.symlink_to(os.devnull)
        self.assertFalse(self.hold())
        self.assertIn("did not take 0", self.logged[-1])


class Granted(Mounted):
    """A launch gets a cache only on a volume whose blocks are its own, whatever became of the units that see to it."""
    SIZE = 1024 * KIB
    WRITTEN, UNWRITTEN, PROMISED = 0, 0x800, 0x2 | 0x4      # fiemap.h: UNWRITTEN; UNKNOWN with DELALLOC

    def setUp(self):
        super().setUp()
        self.image = self.mount / "cache.img"
        self.image.write_bytes(b"\0" * self.SIZE)
        self.behind.write_text(f"{self.image}\n")
        self.discard.write_text("0\n")
        self.extents = [(0, self.SIZE, self.UNWRITTEN)]
        for patched in (patch.object(game_cache, "VOLUME_IMAGE", self.image),
                        patch.object(game_cache, "BLOCK_DEVICES", self.device.parent),
                        patch.object(game_cache.os.path, "ismount", lambda path: path == self.mount),
                        patch("fcntl.ioctl", self.fiemap)):
            patched.start()
            self.addCleanup(patched.stop)

    def fiemap(self, fd, request, answer):
        """FS_IOC_FIEMAP over `self.extents`, laid out as linux/fiemap.h has it."""
        self.assertEqual(request, 0xC020660B)
        start, length, _, _, room, _ = struct.unpack_from("=QQIIII", answer)
        found = [e for e in self.extents if e[0] + e[1] > start and e[0] < start + length][:room]
        struct.pack_into("=I", answer, 20, len(found))
        for at, (logical, size, flags) in enumerate(found):
            last = 0x1 if (logical, size, flags) == self.extents[-1] else 0
            struct.pack_into("=QQQQQIIII", answer, 32 + 56 * at, logical, 4096, size, 0, 0, flags | last, 0, 0, 0)
        return 0

    def granted(self):
        return game_cache.prepare(self.mount, "game@" + EDITION, "b1", os.getuid(), os.getgid(),
                                  log=self.logged.append) is not None

    def refused(self, why):
        self.assertFalse(self.granted())
        self.assertIn(why, self.logged[-1])
        self.assertFalse((self.mount / ("game@" + EDITION)).exists(), "nothing is made for it either")

    def test_a_held_volume_with_every_block_grants(self):
        self.assertTrue(self.granted())
        self.assertEqual(self.logged, [])

    def test_a_mount_whose_hold_failed_does_not(self):
        self.discard.write_text("4294966784\n")
        self.refused("takes discards")

    def test_a_hold_that_came_after_a_trim_does_not_until_the_blocks_are_back(self):
        self.extents = [(0, 256 * KIB, self.WRITTEN), (512 * KIB, 512 * KIB, self.UNWRITTEN)]
        self.refused(f"256 KiB of {self.image} have no block")
        self.extents = [(0, 256 * KIB, self.WRITTEN), (256 * KIB, 768 * KIB, self.UNWRITTEN)]
        self.assertTrue(self.granted())

    def test_one_missing_block_is_enough_wherever_it_is(self):
        block, whole = 4 * KIB, self.SIZE
        for extents in ([(block, whole - block, 0)], [(0, whole - block, 0)],
                        [(0, block, 0), (2 * block, whole - 2 * block, 0)],
                        [(0, block, self.PROMISED), (block, whole - block, 0)]):
            with self.subTest(extents=extents):
                self.extents = extents
                self.refused("4 KiB of")
        self.extents = []
        self.refused("1024 KiB of")

    def test_a_map_longer_than_one_answer_is_read_to_its_end(self):
        block = 512
        self.extents = [(at, block, self.UNWRITTEN) for at in range(0, self.SIZE, block)]
        self.assertTrue(self.granted())
        del self.extents[-2]
        self.assertEqual(game_cache.unallocated(self.image), block)

    def test_a_device_that_cannot_be_read_or_is_another_does_not(self):
        self.behind.write_text("/var/lib/mun/other.img\n")
        self.refused("not in")
        self.behind.write_text(f"{self.image} (deleted)\n")
        self.refused("not in")
        self.behind.write_text(f"{self.image}\n")
        self.discard.unlink()
        self.refused("cannot be checked")

    def test_a_file_system_that_cannot_tell_does_not(self):
        with patch("fcntl.ioctl", side_effect=OSError(errno.EOPNOTSUPP, "Operation not supported")):
            self.refused("cannot be checked")


class Blocks(unittest.TestCase):
    """unallocated() against the kernel itself."""

    @unittest.skipUnless(hasattr(os, "posix_fallocate") and shutil.which("fallocate"), "needs Linux with util-linux")
    def test_a_hole_of_one_block_is_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "image"
            with image.open("wb") as file:
                os.posix_fallocate(file.fileno(), 0, 8192 * KIB)
            try:
                self.assertEqual(game_cache.unallocated(image), 0, "allocated, though never written")
            except OSError as exc:
                if exc.errno in (errno.EOPNOTSUPP, errno.ENOTTY):
                    self.skipTest("this file system gives no map of a file's blocks")
                raise
            punch = ["fallocate", "--punch-hole", "--offset", str(1024 * KIB), "--length", str(4 * KIB), str(image)]
            subprocess.run(punch, check=True)
            self.assertEqual(game_cache.unallocated(image), 4 * KIB)


if __name__ == "__main__":
    unittest.main()
