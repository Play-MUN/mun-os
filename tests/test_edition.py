"""A card's edition (mun_card.edition): one name for one game content,
whatever holds it and whatever progress it carries."""

import resource
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

from mun_card import edition, image  # noqa: E402
from mun_card.errors import CardError  # noqa: E402
from test_card import have_e2fsprogs  # noqa: E402


class EditionTests(unittest.TestCase):
    def staged(self):
        tmp = Path(tempfile.mkdtemp(prefix="edition-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        staging = tmp / "card"; staging.mkdir()
        image.populate(staging, "valid")
        return staging

    def of(self, staging):
        return edition.of_mount(staging, "mun.toml", "content", None, "cover.png")

    def test_progress_and_what_lies_outside_the_content_do_not_change_it(self):
        staging = self.staged()
        before = self.of(staging)
        self.assertRegex(before, r"^[0-9a-f]{64}$")
        (staging / "saves" / "mun.testcard").mkdir(parents=True, exist_ok=True)
        (staging / "saves" / "mun.testcard" / "save.json").write_text("{}")
        (staging / "lost+found").mkdir(exist_ok=True)
        self.assertEqual(self.of(staging), before)

    def test_any_change_to_the_game_changes_it(self):
        staging = self.staged()
        seen = {self.of(staging)}
        (staging / "content" / "new.bin").write_bytes(b"x")
        seen.add(self.of(staging))
        (staging / "content" / "new.bin").chmod(0o755)
        seen.add(self.of(staging))
        (staging / "content" / "new.bin").write_bytes(b"y")
        seen.add(self.of(staging))
        (staging / "content" / "empty").mkdir()
        seen.add(self.of(staging))
        (staging / "content" / "link").symlink_to("new.bin")
        seen.add(self.of(staging))
        (staging / "mun.toml").write_text((staging / "mun.toml").read_text().replace('"0.1.0"', '"0.1.1"'))
        seen.add(self.of(staging))
        (staging / "cover.png").write_bytes((staging / "cover.png").read_bytes() + b"\0")
        seen.add(self.of(staging))
        self.assertEqual(len(seen), 8)

    def test_an_executable_outside_the_content_is_part_of_the_edition(self):
        # The manifest may name its entry anywhere on the card: a game whose
        # executable changed is another edition wherever that file is.
        staging = self.staged()
        (staging / "bin").mkdir()
        (staging / "bin" / "game").write_bytes(b"\x7fELF one")

        def of(entry):
            return edition.of_mount(staging, "mun.toml", "content", entry, "cover.png")
        without, first = of(None), of("bin/game")
        self.assertNotEqual(first, without, "an entry outside content.root is taken")
        (staging / "bin" / "game").write_bytes(b"\x7fELF two")
        self.assertNotEqual(of("bin/game"), first, "and its bytes decide")
        inside = of("content/README.txt") if (staging / "content" / "README.txt").exists() else None
        if inside is not None:
            self.assertEqual(inside, without, "one inside the content is already covered, once")

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_the_image_agrees_on_an_executable_outside_the_content(self):
        staging = self.staged()
        (staging / "bin").mkdir()
        (staging / "bin" / "game").write_bytes(b"\x7fELF one")
        target = staging.parent / "card.img"
        image.create_image(target, staging)
        self.assertEqual(edition.of_image(target, image.find_tool("debugfs"), "mun.toml", "content", "bin/game", "cover.png"),
                         edition.of_mount(staging, "mun.toml", "content", "bin/game", "cover.png"))

    def test_names_with_spaces_sort_by_their_whole_path_whatever_order_they_are_met_in(self):
        # Sorted on the path up to its first space, "a b" and "a c" were
        # equal keys and stayed in the order the reader met them: a sorted
        # listing and a directory's own order gave two editions for one tree.
        names = ["a c", "a b", "a", "a b c", "b a", "a  b"]
        seen = set()
        for order in (names, list(reversed(names)), sorted(names)):
            entries = [("content", "dir", False, 0, None, None)] + [
                (f"content/{name}", "file", False, 1, lambda name=name: iter([name.encode()]), None) for name in order]
            seen.add(edition._compose(b"manifest", "content", [], iter(entries), None, lambda: None))
        self.assertEqual(len(seen), 1)

    def test_a_name_cannot_pass_for_another_entrys_line(self):
        one = [("content", "dir", False, 0, None, None), ("content/a\nd 9:content/b", "dir", False, 0, None, None)]
        two = [("content", "dir", False, 0, None, None), ("content/a", "dir", False, 0, None, None),
               ("content/b", "dir", False, 0, None, None)]
        self.assertNotEqual(edition._compose(b"m", "content", [], iter(one), None, lambda: None),
                            edition._compose(b"m", "content", [], iter(two), None, lambda: None))

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_the_image_and_the_mount_agree_on_names_with_spaces(self):
        staging = self.staged()
        for name in ("a c", "a b", "a", "a b c", "b a", "dir with space/z y", "dir with space/z x"):
            target = staging / "content" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(name.encode())
        image_file = staging.parent / "card.img"
        image.create_image(image_file, staging)
        self.assertEqual(edition.of_image(image_file, image.find_tool("debugfs"), "mun.toml", "content", None, "cover.png"),
                         self.of(staging))

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_a_name_the_host_tool_cannot_read_exactly_is_said_not_guessed(self):
        staging = self.staged()
        (staging / "content" / "ends with space ").write_bytes(b"x")
        image_file = staging.parent / "card.img"
        image.create_image(image_file, staging)
        with self.assertRaises(CardError):
            edition.of_image(image_file, image.find_tool("debugfs"), "mun.toml", "content", None, "cover.png")
        self.assertRegex(self.of(staging), r"^[0-9a-f]{64}$", "the console, which mounts, reads it")

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs is not installed")
    def test_a_name_the_listing_escapes_or_trims_is_refused_never_hashed_as_another(self):
        # debugfs lists "été" as "\\xc3\\xa9t\\xc3\\xa9" and loses a leading space; a read of the name it printed
        # finds nothing, with status 0. Two images that differ only in such a file must not get one edition.
        for name in ("été", " leading"):
            editions = []
            for data in (b"one", b"two"):
                with self.subTest(name=name, data=data):
                    staging = self.staged()
                    (staging / "content" / name).write_bytes(data)
                    target = staging.parent / f"{len(editions)}.img"
                    image.create_image(target, staging)
                    with self.assertRaises(CardError) as ctx:
                        edition.of_image(target, image.find_tool("debugfs"), "mun.toml", "content", None, "cover.png")
                    self.assertEqual(ctx.exception.code, "source_unreadable")
                    editions.append(self.of(staging))
            self.assertNotEqual(editions[0], editions[1], "the console's reader tells them apart")

    def test_a_link_is_named_never_followed(self):
        staging = self.staged()
        (staging / "content" / "out").symlink_to("/etc")
        first = self.of(staging)
        (staging / "content" / "out").unlink()
        (staging / "content" / "out").symlink_to("/usr")
        self.assertNotEqual(self.of(staging), first)

    def test_a_tree_of_more_directories_than_open_files_allowed_is_walked(self):
        # The card service runs with the default limit of 1,024 open files. The walk holds one directory at a
        # time, so a content of more directories than the limit reads as it does without one.
        staging = self.staged()
        directories = 1100
        for n in range(directories):
            part = staging / "content" / f"d{n:04}"
            part.mkdir()
            (part / "f").write_bytes(b"%d" % n)
        unbounded = self.of(staging)
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        low = 256   # under the directories' number, well over what the test process holds open
        self.assertLess(low, directories)
        resource.setrlimit(resource.RLIMIT_NOFILE, (low, hard))
        try:
            bounded = self.of(staging)
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
        self.assertEqual(bounded, unbounded)

    def test_the_walk_can_be_stopped(self):
        staging = self.staged()

        def gone():
            raise CardError("card_removed", "La tarjeta se retiró")
        with self.assertRaises(CardError):
            edition.of_mount(staging, "mun.toml", "content", None, "cover.png", gone)

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_the_image_and_the_tree_it_was_made_from_have_the_same_edition(self):
        staging = self.staged()
        (staging / "content" / "tool").write_bytes(b"#!/bin/sh\n")
        (staging / "content" / "tool").chmod(0o755)
        (staging / "content" / "deep" / "er").mkdir(parents=True)
        (staging / "content" / "deep" / "er" / "data").write_bytes(b"d" * 70000)
        target = staging.parent / "card.img"
        image.create_image(target, staging)
        self.assertEqual(edition.of_image(target, image.find_tool("debugfs"), "mun.toml", "content", None, "cover.png"),
                         self.of(staging))


if __name__ == "__main__":
    unittest.main()
