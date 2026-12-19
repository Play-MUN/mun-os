"""How `mun-card create` publishes an image: built in a directory of its own beside the destination, published at
the end in one operation, never touching another file and never leaving an earlier image half replaced
(mun_card.image.private_workspace, build_image, publish)."""

import contextlib
import io
import shutil
import sys
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

from mun_card import cli, image  # noqa: E402
from mun_card.errors import CardError  # noqa: E402
from test_card import have_e2fsprogs  # noqa: E402

# Names a person or another tool may well have beside a package: the ones the tool once used for its own work.
NEIGHBOURS = ("demo.mun.part", "demo.mun.fit", "demo.mun.fit.part", "demo.mun.control")


@unittest.skipUnless(have_e2fsprogs(), "e2fsprogs is not installed")
class Publication(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="publish-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.dest = self.dir / "demo.mun"
        self.neighbours = {}
        for n, name in enumerate(NEIGHBOURS):
            (self.dir / name).write_bytes(b"not the tool's %d\n" % n)
            self.neighbours[name] = (self.dir / name).read_bytes()

    def create(self, *extra, title="Audit"):
        """`mun-card create` in this process, as the command line runs it: (status, what it said on stderr)."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            status = cli.main(["create", str(self.dest), "--title", title, *extra])
        return status, err.getvalue()

    def game(self):
        """A game-gl card's executable, outside the destination's directory, which holds only what the test
        put there."""
        elsewhere = Path(tempfile.mkdtemp(prefix="publish-game-"))
        self.addCleanup(shutil.rmtree, elsewhere, True)
        game = elsewhere / "sample"
        game.write_bytes(b"\x7fELF")
        return game

    def assertNeighboursUntouched(self):
        for name, data in self.neighbours.items():
            self.assertEqual((self.dir / name).read_bytes(), data, name)

    def assertNoLeftovers(self):
        expected = set(NEIGHBOURS) | ({self.dest.name} if self.dest.exists() else set())
        self.assertEqual({p.name for p in self.dir.iterdir()}, expected, "no workspace or partial file left")

    def test_creating_touches_no_other_file_whatever_its_name(self):
        for extra in ((), ("--size", "16")):
            with self.subTest(extra=extra):
                status, said = self.create(*extra, "--force")
                self.assertEqual(status, 0, said)
                self.assertTrue(self.dest.is_file())
                self.assertNeighboursUntouched()
                self.assertNoLeftovers()

    def test_without_force_a_file_that_appears_during_the_build_is_kept_and_the_run_refused(self):
        real = image._pin_inodes
        fired = []

        def then_someone_takes_the_name(path, env):
            real(path, env)
            if not self.dest.exists():
                self.dest.write_bytes(b"someone else's file\n")
                fired.append(path)
        for extra in ((), ("--size", "16")):
            with self.subTest(extra=extra):
                if self.dest.exists():
                    self.dest.unlink()
                with unittest.mock.patch.object(image, "_pin_inodes", then_someone_takes_the_name):
                    status, said = self.create(*extra)
                self.assertTrue(fired, "the name was taken during the build")
                self.assertEqual(status, 1)
                self.assertIn("image_exists", said)
                self.assertEqual(self.dest.read_bytes(), b"someone else's file\n")
                self.assertNeighboursUntouched()
                self.assertNoLeftovers()
                fired.clear()

    def test_with_force_a_failure_before_publishing_leaves_the_earlier_image(self):
        self.assertEqual(self.create()[0], 0)
        earlier = self.dest.read_bytes()
        failures = {
            "the digest cannot be read back": (image, "sha256_file", OSError(5, "Input/output error")),
            "the free space cannot be read": (image, "_free", CardError("mke2fs_failed", "injected")),
            "the laboratory fill fails": (image, "fill_to_capacity", CardError("mke2fs_failed", "injected")),
        }
        for what, (module, name, error) in failures.items():
            for extra in ((), ("--size", "64")):
                with self.subTest(what=what, extra=extra):
                    variant = ("--variant", "full") if name == "fill_to_capacity" else ()
                    with unittest.mock.patch.object(module, name, side_effect=error) as injected:
                        status, said = self.create("--force", *variant, *extra, title="Another")
                    if name == "_free" and extra:
                        # A given size reads no free space: nothing to inject, and the image is replaced.
                        self.assertEqual(status, 0, said)
                        self.dest.write_bytes(earlier)
                        continue
                    self.assertTrue(injected.called, "the failure happened")
                    self.assertEqual(status, 1, said)
                    self.assertIn("error [", said, "it says what went wrong")
                    self.assertEqual(self.dest.read_bytes(), earlier, "the earlier image as it was")
                    self.assertNeighboursUntouched()
                    self.assertNoLeftovers()

    def test_a_saves_declaration_the_console_would_refuse_never_becomes_or_replaces_a_package(self):
        game = self.game()
        gl = ("--variant", "game-gl", "--game", str(game))
        self.assertEqual(self.create(*gl)[0], 0)
        earlier = self.dest.read_bytes()
        # Each outside the rules of docs/saves.md (validate.directory_saves), or an option group left incomplete.
        refused = {
            "max_bytes under 1 KiB": ("--saves-directory", "slot", "--saves-unit", "*.sav:any", "--saves-max-bytes", "1023"),
            "max_bytes over 8 MiB": ("--saves-directory", "slot", "--saves-unit", "*.sav:any",
                                     "--saves-max-bytes", str(8 * 1024 * 1024 + 1)),
            "max_bytes zero": ("--saves-directory", "slot", "--saves-unit", "*.sav:any", "--saves-max-bytes", "0"),
            "nine folders": ("--saves-directory", "/".join("a" * 9), "--saves-unit", "*.sav:any",
                             "--saves-max-bytes", "4096"),
            "an empty directory": ("--saves-directory", "", "--saves-unit", "*.sav:any", "--saves-max-bytes", "4096"),
            "a unit without its check": ("--saves-directory", "slot", "--saves-unit", "*.sav", "--saves-max-bytes", "4096"),
            "an unknown check": ("--saves-directory", "slot", "--saves-unit", "*.sav:crc", "--saves-max-bytes", "4096"),
            "no directory": ("--saves-unit", "*.sav:any", "--saves-max-bytes", "4096"),
            "no unit": ("--saves-directory", "slot", "--saves-max-bytes", "4096"),
            "no max_bytes": ("--saves-directory", "slot", "--saves-unit", "*.sav:any"),
            "only the unit": ("--saves-unit", "*.sav:any"),
            "only max_bytes": ("--saves-max-bytes", "4096"),
        }
        for what, saves in refused.items():
            for extra in ((), ("--size", "16"), ("--front-display",)):
                with self.subTest(what=what, extra=extra):
                    status, said = self.create("--force", *gl, *saves, *extra, title="Another")
                    self.assertEqual(status, 1, said)
                    self.assertIn("error [", said, "it says why")
                    self.assertEqual(self.dest.read_bytes(), earlier, "the earlier package as it was")
                    self.assertNeighboursUntouched()
                    self.assertNoLeftovers()
        with self.subTest("a variant that is not a game-gl card"):
            status, said = self.create("--force", "--saves-directory", "slot", "--saves-unit", "*.sav:any",
                                       "--saves-max-bytes", "4096", title="Another")
            self.assertEqual(status, 1, said)
            self.assertEqual(self.dest.read_bytes(), earlier)
        with self.subTest("no package where there was none"):
            self.dest.unlink()
            status, said = self.create(*gl, *refused["max_bytes under 1 KiB"])
            self.assertEqual(status, 1, said)
            self.assertFalse(self.dest.exists())
            self.assertNoLeftovers()

    def test_directory_saves_at_their_bounds_are_made_with_their_room_kept_free(self):
        game = self.game()
        # The bounds of docs/saves.md: max_bytes from 1 KiB to 8 MiB, eight folders at most.
        for directory, max_bytes in (("slot", 1024), ("slot", 8 * 1024 * 1024), ("/".join("a" * 8), 4096)):
            with self.subTest(directory=directory, max_bytes=max_bytes):
                status, said = self.create("--force", "--variant", "game-gl", "--game", str(game),
                                           "--saves-directory", directory, "--saves-unit", "*.sav:zlib",
                                           "--saves-max-bytes", str(max_bytes))
                self.assertEqual(status, 0, said)
                free_bytes, free_inodes = image._free(self.dest)
                self.assertGreaterEqual(free_bytes, image.saves_room(max_bytes), "room for three of its saves")
                self.assertGreaterEqual(free_inodes, image.saves_inodes(directory_saves=True))
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cli.main(["inspect", "--json", str(self.dest)]), 0, "the console reads it")

    def test_a_run_after_a_failure_creates_the_image(self):
        with unittest.mock.patch.object(image, "_free", side_effect=CardError("mke2fs_failed", "injected")):
            self.assertEqual(self.create()[0], 1)
        self.assertFalse(self.dest.exists())
        self.assertNoLeftovers()
        status, said = self.create()
        self.assertEqual(status, 0, said)
        self.assertTrue(self.dest.is_file())
        self.assertNoLeftovers()

    def test_two_creators_at_once_without_force_one_wins_whole_and_the_other_is_refused(self):
        # The publication the command line ends with (create_image(..., replace=False)), from two threads that
        # both finish their build before either publishes; each builds a different card.
        stagings = {}
        for title in ("First", "Second"):
            staging = Path(tempfile.mkdtemp(prefix="staging-", dir=self.dir.parent))
            self.addCleanup(shutil.rmtree, staging, True)
            image.populate(staging, "valid", title=title)
            stagings[title] = staging
        both_built = threading.Barrier(2, timeout=120)
        real = image.publish

        def publish_together(built, destination, replace):
            both_built.wait()
            return real(built, destination, replace)
        results = {}

        def run(title):
            try:
                results[title] = image.create_image(self.dest, stagings[title], replace=False)["sha256"]
            except CardError as error:
                results[title] = error.code
        with unittest.mock.patch.object(image, "publish", publish_together):
            threads = [threading.Thread(target=run, args=(title,)) for title in stagings]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(300)
        self.assertEqual(sorted(len(value) for value in results.values()), [len("image_exists"), 64], results)
        winner = [title for title, value in results.items() if len(value) == 64][0]
        self.assertEqual(image.sha256_file(self.dest), results[winner], "the winner's image, whole")
        self.assertNeighboursUntouched()
        self.assertNoLeftovers()

    def test_an_image_written_inside_its_own_content_is_refused_before_anything_is_made(self):
        # The image would copy into itself the run's own work and an earlier image, and the edition would change
        # from one build to the next. However the directory is spelt, with or without --force, any size.
        content = self.dir / "assets"
        (content / "deeper").mkdir(parents=True)
        (content / "sprite").write_bytes(b"identical sprite")
        game = self.dir / "demo"
        game.write_bytes(b"example")
        alias = self.dir / "alias"
        alias.symlink_to(content, target_is_directory=True)
        earlier = content / "demo.mun"
        earlier.write_bytes(b"an earlier output, kept\n")
        before = {p.relative_to(self.dir): (p.read_bytes() if p.is_file() else None) for p in content.rglob("*")}
        inside = (content / "demo.mun", content / "deeper" / "demo.mun", alias / "demo.mun",
                  self.dir / "assets" / "deeper" / ".." / "demo.mun")
        for destination in inside:
            for extra in ((), ("--force",), ("--size", "16", "--force")):
                with self.subTest(destination=str(destination.relative_to(self.dir)), extra=extra):
                    err = io.StringIO()
                    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                        status = cli.main(["create", str(destination), "--title", "Audit", "--variant", "game-gl",
                                           "--game", str(game), "--content", str(content), *extra])
                    said = err.getvalue()
                    self.assertEqual(status, 1, said)
                    self.assertIn("image_in_content", said, "refused for that reason")
                    self.assertIn("build/demo.mun", said, "with a way that works")
                    self.assertEqual(earlier.read_bytes(), b"an earlier output, kept\n")
                    now = {p.relative_to(self.dir): p.read_bytes() for p in content.rglob("*") if p.is_file()}
                    self.assertEqual(set(p.relative_to(self.dir) for p in content.rglob("*")), set(before),
                                     "nothing made in the content, no workspace either")
                    self.assertEqual(now, {k: v for k, v in before.items() if v is not None})
        self.assertFalse((self.dir / "deeper").exists())
        alias.unlink()

    def test_an_image_beside_its_content_has_one_edition_build_after_build(self):
        content = self.dir / "assets"
        content.mkdir()
        (content / "sprite").write_bytes(b"identical sprite")
        game = self.dir / "demo"
        game.write_bytes(b"example")
        out = self.dir / "build"
        out.mkdir()
        editions = []
        for extra in ((), ("--force",), ("--size", "16", "--force"), ("--size", "16", "--force")):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["create", str(out / "demo.mun"), "--title", "Audit", "--variant", "game-gl",
                                           "--game", str(game), "--content", str(content), *extra]), 0)
            editions.append(image.sha256_file(out / "demo.mun"))
        self.assertEqual(editions[0], editions[1], "a rebuild at the computed size is the same image")
        self.assertEqual(editions[2], editions[3], "and at a given size")
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["demo.mun"])
        shutil.rmtree(out)
        shutil.rmtree(content)
        game.unlink()

    def test_a_destination_that_is_a_link_or_a_directory_is_never_written_through(self):
        target = self.dir / "elsewhere"
        target.write_bytes(b"the link's target\n")
        self.dest.symlink_to(target)
        status, said = self.create("--force")
        self.assertEqual(status, 1)
        self.assertIn("image_path", said)
        self.assertEqual(target.read_bytes(), b"the link's target\n")
        self.assertTrue(self.dest.is_symlink())
        self.dest.unlink()
        target.unlink()
        self.assertNoLeftovers()


if __name__ == "__main__":
    unittest.main()
