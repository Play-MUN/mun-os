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
