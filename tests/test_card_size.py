"""A card image's size when none is given (mun_card.image.create_image): its content, and room kept free for
its saves (docs/saves.md: the save, the previous one and the one being written)."""

import os
import shutil
import sys
import tempfile
import unittest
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
