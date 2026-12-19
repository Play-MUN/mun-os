"""A card image's size when none is given (mun_card.image.create_image): its content, and room kept free for
its saves (docs/saves.md: the save, the previous one and the one being written)."""

import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

from mun_card import image, saves  # noqa: E402
from test_card import have_e2fsprogs  # noqa: E402

MIB = 1024 * 1024


@unittest.skipUnless(have_e2fsprogs(), "e2fsprogs is not installed")
class FittedSize(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="card-size-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def staged(self, content_bytes):
        staging = Path(tempfile.mkdtemp(prefix="card-", dir=self.tmp))
        image.populate(staging, "valid")
        # Incompressible bytes in files of 1 MiB at most: what a game's art is to the image.
        data = os.urandom(content_bytes)
        for n in range(0, content_bytes, MIB):
            (staging / "content" / f"asset-{n // MIB:03}.bin").write_bytes(data[n:n + MIB])
        return staging

    def test_a_card_with_no_size_holds_its_content_and_room_for_its_saves(self):
        for content, saves_max in ((40 * MIB, None), (40 * MIB, 8 * MIB), (0, None)):
            with self.subTest(content=content, saves_max=saves_max):
                staging = self.staged(content)
                target = self.tmp / f"fitted-{content}-{saves_max}.img"
                room = image.saves_room(saves_max)
                # The room: three envelopes of the size the card's saves allow, and the slack.
                _, envelope = saves.save_bounds({"saves_max_bytes": saves_max})
                self.assertEqual(room, image.SAVE_COPIES * envelope + image.SAVES_SLACK)
                info = image.create_image(target, staging, saves_room_bytes=room)
                size = int(info["size_mib"])
                self.assertEqual(target.stat().st_size, size * MIB)
                self.assertGreaterEqual(size, image.MIN_SIZE_MIB)
                self.assertGreaterEqual(image._available_bytes(target), room, "the saves' room is kept free")
                self.assertGreater(size * MIB, content + room, "the content and the room both fit")

    def test_it_is_the_size_the_content_needs_not_the_old_fixed_one(self):
        # 100 MiB of content did not fit the 64 MiB a card got when no size was given.
        staging = self.staged(100 * MIB)
        info = image.create_image(self.tmp / "big.img", staging)
        self.assertGreater(int(info["size_mib"]), 100)
        self.assertGreaterEqual(image._available_bytes(self.tmp / "big.img"), image.saves_room())

    def test_inodes_are_kept_free_too_not_only_bytes(self):
        # A content of many small files can leave the bytes and no inode: the size grows until both are there.
        staging = self.staged(0)
        target = self.tmp / "inodes.img"
        real, seen = image._free, []

        def no_inode_at_first(path):
            free_bytes, free_inodes = real(path)
            seen.append(free_inodes)
            return (free_bytes, 0 if len(seen) == 1 else free_inodes)
        with unittest.mock.patch.object(image, "_free", no_inode_at_first):
            info = image.create_image(target, staging)
        self.assertEqual(len(seen), 2, "a first size without inodes is not kept")
        self.assertGreaterEqual(image._free(target)[1], image.saves_inodes())
        self.assertGreater(int(info["size_mib"]), image.MIN_SIZE_MIB)
        self.assertEqual(image.saves_inodes(), image.SAVES_DIRECTORIES + image.SAVE_COPIES + 1)
        self.assertEqual(image.saves_inodes(directory_saves=True),
                         image.SAVES_DIRECTORIES + image.SAVE_COPIES * saves.FILES_PAYLOAD_MAX_FILES + 1)

    def test_a_failure_leaves_the_earlier_image_as_it_was(self):
        target = self.tmp / "kept.img"
        image.create_image(target, self.staged(0))
        before = target.read_bytes()
        failing = unittest.mock.patch.object(image, "_free", side_effect=image.CardError("mke2fs_failed", "x"))
        for name, destination in (("replaced", target), ("first", self.tmp / "absent.img")):
            with self.subTest(name), failing:
                with self.assertRaises(image.CardError):
                    image.create_image(destination, self.staged(1024 * 1024))
        self.assertEqual(target.read_bytes(), before, "the earlier image is not replaced")
        self.assertFalse((self.tmp / "absent.img").exists(), "no image where there was none")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.suffix in (".fit", ".part")), [])

    def test_dumpe2fs_failing_is_a_failure_even_with_its_fields(self):
        tool = self.tmp / "dumpe2fs"
        tool.write_text("#!/bin/sh\nprintf 'Free blocks: 999999\\nReserved block count: 0\\nBlock size: 4096\\n"
                        "Free inodes: 999999\\n'\nexit 1\n")
        tool.chmod(0o755)
        with unittest.mock.patch.object(image, "find_tool", lambda name: str(tool)):
            with self.assertRaises(image.CardError):
                image._free(self.tmp / "whatever.img")

    def test_a_failure_a_larger_size_cannot_mend_is_said_as_it_is(self):
        tried = []

        def failing(destination, staging, size, label):
            tried.append(size)
            raise image.CardError("mke2fs_failed", "mke2fs no pudo crear la imagen", "Input/output error")
        with unittest.mock.patch.object(image, "_make_image", failing):
            with self.assertRaises(image.CardError) as caught:
                image.create_image(self.tmp / "io.img", self.staged(0))
        self.assertEqual(len(tried), 1, "not retried at larger sizes")
        self.assertEqual((caught.exception.code, caught.exception.detail), ("mke2fs_failed", "Input/output error"))

    def test_running_out_of_room_at_every_size_names_the_last_size_tried_and_why(self):
        tried = []
        full = "Could not allocate block in ext2 filesystem while populating file system"

        def failing(destination, staging, size, label):
            tried.append(size)
            raise image.CardError("mke2fs_failed", "mke2fs no pudo crear la imagen", full)
        with unittest.mock.patch.object(image, "_make_image", failing):
            with self.assertRaises(image.CardError) as caught:
                image.create_image(self.tmp / "room.img", self.staged(0))
        self.assertEqual(len(tried), image.FIT_ATTEMPTS)
        # Each size FIT_GROWTH larger than the one before it.
        self.assertEqual(tried[1:], [int(size * image.FIT_GROWTH) + 1 for size in tried[:-1]])
        self.assertEqual(caught.exception.code, "image_size")
        self.assertIn(f"probado hasta {tried[-1]} MiB", caught.exception.detail)
        self.assertIn(full, caught.exception.detail)

    def test_a_given_size_is_kept(self):
        staging = self.staged(0)
        info = image.create_image(self.tmp / "given.img", staging, 32)
        self.assertEqual(((self.tmp / "given.img").stat().st_size, info["size_mib"]), (32 * MIB, "32"))

    def test_the_same_tree_gives_the_same_image(self):
        staging = self.staged(8 * MIB)
        first = image.create_image(self.tmp / "one.img", staging)
        second = image.create_image(self.tmp / "two.img", staging)
        self.assertEqual((first["size_mib"], first["sha256"]), (second["size_mib"], second["sha256"]))


if __name__ == "__main__":
    unittest.main()
