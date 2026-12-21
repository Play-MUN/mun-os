"""A card's edition (mun_card.edition): one name for one game content,
whatever holds it and whatever progress it carries."""

import contextlib
import io
import json
import os
import re
import resource
import shutil
import sys
import tempfile
import unittest
import unittest.mock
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

    def image_of(self, staging):
        target = staging.parent / f"card-{len(list(staging.parent.glob('card-*.img')))}.img"
        image.create_image(target, staging)
        return edition.of_image(target, image.find_tool("debugfs"), "mun.toml", "content", None, "cover.png")

    # Names debugfs prints as they are, names it escapes (a byte outside printable ASCII, a backslash, which it
    # writes as \\x5c, so text that looks like an escape is told from one), spaces at their ends, a quote, a tab,
    # a line end, and a directory whose own name is escaped.
    NAMES = ("normal file", "música.ogg", "año.txt", "file\\path", "file\\x41", " leading ", "ends with space ",
             'say"hi', "tab\tin", "line\nend", "folder ñ/nested.ogg")

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_the_image_and_the_mount_agree_on_every_name_byte_for_byte(self):
        staging = self.staged()
        for name in self.NAMES:
            target = staging / "content" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(name.encode())
        self.assertEqual(self.image_of(staging), self.of(staging))

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_images_that_differ_only_in_an_escaped_name_have_different_editions(self):
        for name in ("été", " leading", "back\\slash"):
            editions = []
            for data in (b"one", b"two"):
                with self.subTest(name=name, data=data):
                    staging = self.staged()
                    (staging / "content" / name).write_bytes(data)
                    mounted = self.of(staging)
                    self.assertEqual(self.image_of(staging), mounted, "both readers name the same content")
                    editions.append(mounted)
            self.assertNotEqual(editions[0], editions[1])

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_the_image_and_the_mount_agree_on_links_whatever_their_target(self):
        staging = self.staged()
        # A target the inode holds (under 60 bytes), one kept in a block, and one with a quote and a line end.
        for name, target in (("short", "/etc"), ("long", "x/" * 50 + "end"), ("odd", 'a "b"\nc')):
            (staging / "content" / name).symlink_to(target)
        self.assertEqual(self.image_of(staging), self.of(staging))

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_what_debugfs_did_not_say_whole_gives_no_edition(self):
        staging = self.staged()
        (staging / "content" / "music.ogg").write_bytes(b"audio")
        (staging / "content" / "sub").mkdir()
        target = staging.parent / "card.img"
        image.create_image(target, staging)
        debugfs = image.find_tool("debugfs")
        self.assertEqual(edition.of_image(target, debugfs, "mun.toml", "content", None, "cover.png"), self.of(staging))
        run = edition.subprocess.run
        # One row of a real answer changed at a time, the image and every other byte left as they are.
        changes = {
            "a row that is no entry": (b"ls -l", lambda out: out.replace(b" music.ogg\n", b" music.ogg\nlisting row unreadable\n")),
            "an entry's row lost to noise": (b"ls -l", lambda out: re.sub(rb"(?m)^.* music\.ogg$", b"unreadable", out)),
            "no row for the directory itself": (b"ls -l", lambda out: re.sub(rb"(?m)^.* \.\n", b"", out, count=1)),
            "a byte debugfs never prints": (b"ls -l", lambda out: out.replace(b"music", b"m\xc3\xbasic")),
            "a backslash that begins no escape": (b"ls -l", lambda out: out.replace(b"music", b"mu\\sic")),
            "a file shorter than listed": (b"cat <", lambda out: out[:-1]),
        }
        for what, (request, change) in changes.items():
            with self.subTest(what):
                def answered(args, *rest, request=request, change=change, **options):
                    result = run(args, *rest, **options)
                    if args[2].encode().startswith(request) and (request != b"ls -l" or args[2] == 'ls -l "/content"'):
                        result.stdout = change(result.stdout)
                    return result
                with unittest.mock.patch.object(edition.subprocess, "run", answered):
                    with self.assertRaises(CardError) as caught:
                        edition.of_image(target, debugfs, "mun.toml", "content", None, "cover.png")
                self.assertEqual(caught.exception.code, "source_unreadable")

    def deep(self, levels, empty=False):
        """A staged card whose content holds a chain of `levels` directories below its root (level 0), a file in
        the last one unless `empty`."""
        staging = self.staged()
        last = (staging / "content").joinpath(*["a"] * levels)
        last.mkdir(parents=True, exist_ok=True)
        if not empty:
            (last / "asset").write_bytes(b"pixel")
        return staging

    # The bound: directory level 64 is read, files in it too; level 65 is refused, even empty.
    DEPTHS = ((63, False, True), (64, False, True), (64, True, True), (65, False, False), (65, True, False))

    def test_every_reader_reads_64_levels_of_directories_and_refuses_a_65th(self):
        self.assertEqual(edition.MAX_DEPTH, 64)
        for levels, empty, read in self.DEPTHS:
            with self.subTest(levels=levels, empty=empty):
                staging = self.deep(levels, empty)
                if read:
                    self.assertRegex(self.of(staging), r"^[0-9a-f]{64}$")
                    self.assertIsNone(edition.check_tree(staging, "content"))
                    if have_e2fsprogs():
                        self.assertEqual(self.image_of(staging), self.of(staging))
                    continue
                readers = {"mounted": lambda staging=staging: self.of(staging),
                           "checked": lambda staging=staging: edition.check_tree(staging, "content")}
                if have_e2fsprogs():
                    readers["image"] = lambda staging=staging: self.image_of(staging)
                for reader, read_it in readers.items():
                    with self.subTest(reader=reader), self.assertRaises(CardError) as caught:
                        read_it()
                    self.assertEqual(caught.exception.code, "edition_too_large")
                    self.assertIn("64 niveles", caught.exception.message)

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_the_tool_makes_and_inspects_64_levels_and_refuses_a_65th_before_making_anything(self):
        from mun_card import cli
        tmp = Path(tempfile.mkdtemp(prefix="edition-cli-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        game = tmp / "demo"
        game.write_bytes(b"\x7fELF")
        dest = tmp / "out" / "demo.mun"
        dest.parent.mkdir()

        def run(*command):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                status = cli.main([*command])
            return status, out.getvalue() + err.getvalue()
        for levels, empty, read in self.DEPTHS:
            with self.subTest(levels=levels, empty=empty):
                content = tmp / f"content-{levels}-{empty}"
                last = content.joinpath(*["a"] * levels)
                last.mkdir(parents=True)
                if not empty:
                    (last / "asset").write_bytes(b"pixel")
                earlier = dest.read_bytes() if dest.exists() else None
                status, said = run("create", str(dest), "--force", "--variant", "game-gl", "--game", str(game),
                                   "--content", str(content))
                if not read:
                    self.assertEqual(status, 1, said)
                    self.assertIn("edition_too_large", said)
                    self.assertEqual(dest.read_bytes() if dest.exists() else None, earlier, "the earlier package kept")
                    self.assertEqual(sorted(p.name for p in dest.parent.iterdir()), ["demo.mun"] if earlier else [])
                    continue
                self.assertEqual(status, 0, said)
                status, said = run("inspect", "--json", str(dest))
                self.assertEqual(status, 0, said)
                self.assertRegex(json.loads(said)["edition"], r"^[0-9a-f]{64}$")

    def test_the_walk_opens_each_directory_once_and_holds_only_those_above_it(self):
        def counted(staging):
            calls, live, peak = [0], set(), [0]
            real_open, real_close, real_dup = os.open, os.close, os.dup

            def keep(fd):
                live.add(fd)
                peak[0] = max(peak[0], len(live))
                return fd

            def opening(*args, **options):
                calls[0] += 1
                return keep(real_open(*args, **options))

            def closing(fd):
                live.discard(fd)
                return real_close(fd)
            with unittest.mock.patch.object(os, "open", opening), unittest.mock.patch.object(os, "close", closing), \
                    unittest.mock.patch.object(os, "dup", lambda fd: keep(real_dup(fd))):
                edition.of_mount(staging, "mun.toml", "content", None, None)
            self.assertEqual(live, set(), "every descriptor closed")
            return calls[0], peak[0]
        # Openings: the mount, the manifest, the root, then one per directory and one per file below the root.
        for shape, directories, depth in (("a chain", 64, 64), ("a wide tree", 1200, 1)):
            with self.subTest(shape):
                staging = self.staged()
                if depth > 1:
                    last = (staging / "content").joinpath(*["a"] * depth)
                    last.mkdir(parents=True)
                else:
                    for n in range(directories):
                        (staging / "content" / f"d{n:04}").mkdir()
                below = list((staging / "content").rglob("*"))
                files = sum(1 for path in below if path.is_file())
                directories = sum(1 for path in below if path.is_dir())
                opened, peak = counted(staging)
                self.assertEqual(opened, 3 + directories + files)
                # At most open at once: the mount, the root and the directories down to the deepest, and a file.
                self.assertLessEqual(peak, 1 + 1 + depth + 1)

    def test_a_directory_listing_stops_at_the_entry_bound(self):
        staging = self.staged()
        for n in range(40):
            (staging / "content" / f"f{n:02}").write_bytes(b"")
        listed = []     # every name the walk took from a directory, however it listed it
        real_scandir, real_listdir = os.scandir, os.listdir

        class Counted:
            def __init__(self, fd):
                self.found = real_scandir(fd)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.found.close()

            def __iter__(self):
                for item in self.found:
                    listed.append(item.name)
                    yield item

        def listing(*args):
            names = real_listdir(*args)
            listed.extend(names)
            return names
        with unittest.mock.patch.object(edition, "MAX_ENTRIES", 10), \
                unittest.mock.patch.object(os, "scandir", Counted), unittest.mock.patch.object(os, "listdir", listing):
            with self.assertRaises(CardError) as caught:
                self.of(staging)
        self.assertEqual(caught.exception.code, "edition_too_large")
        self.assertLessEqual(len(listed), 10, "the listing stops there, not after the whole directory")

    def test_the_paths_kept_to_sort_are_bounded_in_bytes(self):
        root = ("content", "dir", False, 0, None, None)
        # The root's path and one more: together exactly the bound, then one byte over it.
        for extra, kept in ((0, True), (1, False)):
            with self.subTest(over=extra):
                long_path = "content/" + "x" * (edition.MAX_PATH_BYTES - len("content") - len("content/") + extra)
                entries = iter([root, (long_path, "dir", False, 0, None, None)])
                if kept:
                    self.assertRegex(edition._compose(b"m", "content", [], entries, None, lambda: None),
                                     r"^[0-9a-f]{64}$")
                    continue
                with self.assertRaises(CardError) as caught:
                    edition._compose(b"m", "content", [], entries, None, lambda: None)
                self.assertEqual(caught.exception.code, "edition_too_large")

    def test_a_link_is_named_never_followed(self):
        staging = self.staged()
        (staging / "content" / "out").symlink_to("/etc")
        first = self.of(staging)
        (staging / "content" / "out").unlink()
        (staging / "content" / "out").symlink_to("/usr")
        self.assertNotEqual(self.of(staging), first)

    def test_a_tree_of_more_directories_than_open_files_allowed_is_walked(self):
        # The card service runs with the default limit of 1,024 open files. The walk holds open only the
        # directories above the one it lists, so a content of more directories than the limit reads as it does
        # without one.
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
