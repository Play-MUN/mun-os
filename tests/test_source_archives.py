"""The upstream archives an image is built from (os/builder/source_archives.py):
what a declaration may say, what is kept of a download and what the build,
its record and `./mun dev sources` do with them."""

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OS = ROOT / "os"
sys.path.insert(0, str(OS / "builder"))
import source_archives  # noqa: E402
from profiles import ProfileError  # noqa: E402

CONTENT = b"an archive"


def entry(**changes):
    found = {"name": "example", "version": "1.0", "url": "https://example.invalid/example-1.0.tar.xz",
             "sha256": hashlib.sha256(CONTENT).hexdigest(), "license": "MIT"}
    found.update(changes)
    return {key: value for key, value in found.items() if value is not None}


class DeclarationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.mkosi = Path(directory.name) / "mkosi"
        self.profile = self.mkosi / "mkosi.profiles" / "example-dev"
        self.profile.mkdir(parents=True)

    def declare(self, folder, *entries, **changes):
        document = {"format": "mun-pinned-sources/1", "sources": list(entries), **changes}
        (folder / "pinned-sources.json").write_text(json.dumps(document))

    def refused(self, message, *entries, **changes):
        self.declare(self.profile, *entries, **changes)
        with self.assertRaises(ProfileError) as refused:
            source_archives.declared(self.profile)
        self.assertIn(message, str(refused.exception))

    def test_an_image_takes_the_common_archives_and_its_profiles_own(self):
        self.assertEqual(source_archives.declared(self.profile), [], "nothing declared, nothing built")
        self.declare(self.mkosi, entry())
        self.assertEqual([one["name"] for one in source_archives.declared(self.profile)], ["example"])
        self.declare(self.profile, entry(name="driver"))
        self.assertEqual([one["name"] for one in source_archives.declared(self.profile)], ["example", "driver"])
        self.refused("given twice: example", entry())

    def test_what_a_declaration_may_not_say(self):
        self.refused("exactly", entry(license=None))
        self.refused("exactly", entry(mirror="https://example.invalid/"))
        self.refused("is text", entry(version=1))
        self.refused("name not allowed", entry(name="../example"))
        self.refused("version not allowed", entry(version="latest"))
        self.refused("https", entry(url="http://example.invalid/example-1.0.tar.xz"))
        self.refused("credentials", entry(url="https://user:secret@example.invalid/example-1.0.tar.xz"))
        self.refused(".tar.xz", entry(url="https://example.invalid/example-1.0.zip"))
        self.refused("sha256", entry(sha256="ab" * 20))
        self.refused("licence", entry(license=" "))
        self.refused("at least one")
        self.refused("not a mun-pinned-sources/1", entry(), format="mun-pinned-sources/2")
        self.refused("unknown extra", entry(), extra=True)

    def test_a_document_that_is_not_json_is_refused_by_its_name(self):
        (self.profile / "pinned-sources.json").write_text("{not json")
        with self.assertRaises(ProfileError) as refused:
            source_archives.declared(self.profile)
        self.assertIn("pinned-sources.json", str(refused.exception))


class FetchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name) / "sources"
        self.asked = []

    def fetch(self, content=CONTENT):
        def opener(url, timeout):
            self.asked.append(url)
            return contextlib.closing(io.BytesIO(content))
        with contextlib.redirect_stderr(io.StringIO()):
            return source_archives.fetch([entry()], self.out, opener=opener)

    def test_an_archive_is_kept_under_its_name_and_recorded_with_its_size(self):
        self.assertEqual(self.fetch(), [{**entry(), "size": len(CONTENT)}])
        self.assertEqual((self.out / "example.tar.xz").read_bytes(), CONTENT)
        self.fetch()
        self.assertEqual(len(self.asked), 1, "one that is there and matches is not fetched again")
        (self.out / "example.tar.xz").write_bytes(b"cut")
        self.fetch()
        self.assertEqual((self.out / "example.tar.xz").read_bytes(), CONTENT, "one that does not match is")

    def test_another_file_than_the_pinned_one_is_never_kept(self):
        with self.assertRaises(ProfileError):
            self.fetch(b"something else")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_what_a_build_info_names_is_checked_as_a_declaration_is(self):
        self.assertEqual(source_archives.recorded({}), [], "a build from before they were recorded")
        self.assertEqual(source_archives.recorded({"pinned_sources": [{**entry(), "size": 10}]}), [entry()])
        with self.assertRaises(ProfileError):
            source_archives.recorded({"pinned_sources": [entry(name="../../example")]})


class ImageTests(unittest.TestCase):
    """This repository's declarations and who builds from them."""

    PROFILES = sorted((OS / "mkosi" / "mkosi.profiles").iterdir())

    def test_every_image_builds_the_compositor_and_only_the_board_its_driver(self):
        self.assertEqual({profile.name: [one["name"] for one in source_archives.declared(profile)] for profile in self.PROFILES},
                         {"q6a-dev": ["weston", "mesa"], "qemu-dev": ["weston"]})

    def test_the_compositors_source_comes_from_the_snapshot_the_image_is_made_of(self):
        [weston] = source_archives.read(OS / "mkosi" / "pinned-sources.json")
        snapshot = json.loads((OS / "inputs.json").read_text())["debian"]["snapshot"]
        self.assertIn(f"/{snapshot}/", weston["url"])

    def test_the_build_verifies_them_before_mkosi_reads_them_and_records_them(self):
        script = (OS / "builder" / "build.sh").read_text()
        fetched = script.index('source_archives.py" fetch "$PROFILE_DIR" "$WORK/sources" > "$WORK/sources.json"')
        self.assertLess(fetched, script.index("{ mkosi --profile"))
        self.assertIn('SOURCES="$SRC:mun,$WORK/sources:sources"', script)
        self.assertIn('--sources "$WORK/sources.json"', script)

    def test_each_archive_is_read_by_the_step_that_builds_it(self):
        common = (OS / "mkosi" / "mkosi.build.chroot").read_text()
        board = (OS / "mkosi" / "mkosi.profiles" / "q6a-dev" / "mkosi.build.chroot").read_text()
        self.assertIn('"$SRCDIR/sources/weston.tar.xz"', common)
        self.assertNotIn("mesa.tar.xz", common)
        self.assertIn('"$SRCDIR/sources/mesa.tar.xz"', board)


if __name__ == "__main__":
    unittest.main()
