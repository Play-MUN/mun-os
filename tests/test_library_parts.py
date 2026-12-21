"""The library on the card service's socket (docs/library.md): told in
parts, so that no library, however many packages it lists or whatever a
package says of itself, makes a line a reader refuses. The launcher loses a
game it cannot follow; these hold what it is told to the limit it reads with."""

import base64
import io
import json
import queue
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "services" / "mun-cardd"))
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

import cardd  # noqa: E402
import card_wire  # noqa: E402
import library  # noqa: E402
import test_launchd as launcher  # noqa: E402
from launch_frames import LineReader  # noqa: E402
from mun_card import validate  # noqa: E402
from mun_card.errors import CardError  # noqa: E402
from test_cardd import Harness, game_info  # noqa: E402

# The longest of each thing a row carries, by the rule that bounds it.
LONGEST_TITLE = "\U0001d11e" * validate.TITLE_MAX_CHARS           # four bytes a character
LONGEST_ID = "a" * 64                                             # validate._ID
LONGEST_VERSION = "9" * validate.VERSION_MAX_CHARS
LONGEST_NAME = "a" * 120 + max(library.SUFFIXES, key=len)          # mun_card.package: the longest stem, the longest suffix
LONG_DETAIL = "ñ" * 62000                                    # what a 64 KiB manifest can quote
LOCATIONS = ("console", "medium-00000001", "medium-00000002", "medium-00000003")


def frames_of(messages):
    return [card_wire.encode_frame(message, cardd.log) for message in messages]


def rows_told(parts):
    """What a reader shows after these parts, by the rule of Library.parts:
    the parts of one generation, in order, all of them."""
    generations = {part["generation"] for part in parts}
    assert len(generations) == 1, generations
    assert [part["part"] for part in parts] == list(range(parts[0]["parts"])), [part["part"] for part in parts]
    return [row for part in parts for row in part["packages"]]


class Told(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="parts-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        silenced = redirect_stdout(io.StringIO()); silenced.__enter__(); self.addCleanup(silenced.__exit__, None, None, None)
        self.said = []
        self.h = Harness(validator=lambda mount: game_info())
        self.steps = queue.Queue()

    def library_of(self, locations, read):
        for directory in locations.values():
            directory.mkdir(parents=True, exist_ok=True)
        lib = library.Library(locations, {}, self.tmp / "export", read, self.steps.put,
                              self.h.manager.publish_library, self.said.append)
        self.h.manager.library = lib
        return lib

    def read_all(self, lib):
        lib.scan()
        while any(package.state == "reading" for package in lib.packages.values()):
            self.steps.get(timeout=10)()


class LargestLibraryTests(Told):
    """Every location full, every row as long as its rules allow, and a
    card with the largest cover in the reader."""

    def setUp(self):
        super().setUp()
        self.locations = {name: self.tmp / name for name in LOCATIONS}

        def read(path):
            if path.name.startswith("b"):
                raise CardError("kind_unsupported", "El tipo de contenido no es compatible", LONG_DETAIL)
            return {"info": game_info(id=LONGEST_ID, title=LONGEST_TITLE, version=LONGEST_VERSION), "edition": "e" * 64}

        self.lib = self.library_of(self.locations, read)
        for directory in self.locations.values():
            for n in range(library.MAX_PACKAGES):
                # Half of them refused, with the longest detail there is.
                (directory / f"{'ab'[n % 2]}{n:03}{LONGEST_NAME[4:]}").write_bytes(b"image")
        # Not told after each of the 1,024 readings: the tests tell it.
        self.lib.changed = lambda: None
        self.read_all(self.lib)
        self.lib.changed = self.h.manager.publish_library
        cover = base64.b64encode(b"\x89" * validate.COVER_MAX_BYTES).decode("ascii")
        self.h.manager.validator = lambda mount: game_info(cover_data=cover)
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        self.h.pump()
        self.cover = cover

    def test_it_is_the_largest_the_console_lists(self):
        self.assertEqual(len(self.lib.packages), library.MAX_LIBRARY_PACKAGES)
        self.assertEqual(len(LOCATIONS) * library.MAX_PACKAGES, library.MAX_LIBRARY_PACKAGES,
                         "the four locations of this test fill the library exactly")
        self.assertEqual({p.state for p in self.lib.packages.values()}, {"valid", "invalid"})

    def test_every_line_a_client_is_sent_on_connecting_is_within_the_limit_and_keeps_the_cover(self):
        greeting = self.h.manager.greeting()
        frames = frames_of(greeting)
        self.assertGreater(len(frames), 2, "this library does not fit in one part")
        self.assertLessEqual(max(len(frame) for frame in frames), card_wire.MAX_FRAME_BYTES)
        snapshot = json.loads(frames[0])
        self.assertEqual(snapshot["cards"][0]["info"]["cover_data"], self.cover, "nothing was dropped to make room")
        self.assertEqual((snapshot["cards"][0]["active"], snapshot["cards"][0]["state"]), (True, "valid"))

    def test_the_parts_hold_every_row_once_whole_and_in_order(self):
        greeting = [json.loads(frame) for frame in frames_of(self.h.manager.greeting())]
        parts = [greeting[0]["library"]] + [message["library"] for message in greeting[1:]]
        self.assertEqual({message["type"] for message in greeting[1:]}, {"library"})
        told = rows_told(parts)
        self.assertEqual(told, json.loads(json.dumps(self.lib.to_dict()["packages"])))
        self.assertEqual([row["key"] for row in told], sorted(package.key for package in self.lib.packages.values()))
        self.assertEqual({tuple(part["locations"]) for part in parts}, {tuple(sorted(LOCATIONS))})
        valid = next(row for row in told if row["state"] == "valid")
        self.assertEqual((valid["id"], valid["title"], valid["version"], valid["edition"]),
                         (LONGEST_ID, LONGEST_TITLE, LONGEST_VERSION, "e" * 64), "identifiers are never shortened")

    def test_a_part_is_not_far_over_its_budget(self):
        for part in self.lib.parts():
            size = len(json.dumps(part["packages"], ensure_ascii=False).encode("utf-8"))
            self.assertLessEqual(size, library.LIBRARY_PART_MAX_BYTES + 16)

    def test_a_change_is_told_whole_again_under_a_new_generation(self):
        del self.h.events[:]
        self.lib.changed()
        self.lib.changed()
        parts = [event["library"] for event in self.h.events if event["type"] == "library"]
        generations = sorted({part["generation"] for part in parts})
        self.assertEqual(len(generations), 2)
        for generation in generations:
            self.assertEqual(len(rows_told([part for part in parts if part["generation"] == generation])),
                             library.MAX_LIBRARY_PACKAGES)
        self.assertLessEqual(max(len(frame) for frame in frames_of(self.h.events)), card_wire.MAX_FRAME_BYTES)

    def test_the_launcher_reads_it_all_and_the_game_goes_on(self):
        live, _ = launcher.LaunchTests().running_session()
        for _ in range(2):                     # connecting, and connecting again
            reader, accepted = LineReader(), 0
            for message in self.h.manager.greeting():
                if message["type"] == "snapshot":
                    message = dict(message, cards=[launcher.game_card()])
                frame = card_wire.encode_frame(message, cardd.log)
                for start in range(0, len(frame), 1 << 20):         # the launcher's own read size
                    for told in reader.feed(frame[start:start + (1 << 20)]):
                        live.cards.apply(told)
                        accepted += 1
            self.assertGreater(accepted, 2)
        live.advance(launcher.launchd.READER_GRACE + 0.1)
        self.assertEqual((live.m.state, live.result()), ("running", None))


class WhatACardSaysOfItselfTests(Told):
    """Read by the validator itself from a manifest inside its own bound."""

    def manifest(self, version="1.0.0", kind="game"):
        return (f'[card]\nschema=1\nid="demo.scan"\ntitle="Demo"\n[content]\nversion="{version}"\nkind="{kind}"\n'
                'arch="aarch64"\nprofile="linux-arm64-v0"\nroot="content"\nentry="content/demo"\n')

    def scanned(self, manifest, count=34):
        self.assertLess(len(manifest.encode()), validate.MANIFEST_MAX_BYTES)
        mounted = self.tmp / "mounted"
        (mounted / "content").mkdir(parents=True)
        (mounted / "content" / "demo").write_bytes(b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8
                                                    + (2).to_bytes(2, "little") + (183).to_bytes(2, "little") + b"\0" * 100)
        (mounted / "mun.toml").write_text(manifest, encoding="utf-8")

        def read(path):
            info = cardd.validate_mount(mounted)
            return {"info": info, "edition": cardd.card_edition.of_mount(mounted, "mun.toml", info["root"], info["entry"], None)}

        lib = self.library_of({"console": self.tmp / "console"}, read)
        for n in range(count):
            (self.tmp / "console" / f"copy{n:02}.mundisk").write_bytes(b"image")
        self.read_all(lib)
        return lib

    def test_the_fixture_is_a_card_the_validator_accepts(self):
        lib = self.scanned(self.manifest())
        self.assertEqual({p.state for p in lib.packages.values()}, {"valid"}, [p.error for p in lib.packages.values()][:1])

    def test_a_version_of_any_length_is_refused_and_its_row_stays_small(self):
        long = "9" * 62000
        lib = self.scanned(self.manifest(version=long))
        errors = {(p.state, p.error["code"], p.error["detail"]) for p in lib.packages.values()}
        self.assertEqual(errors, {("invalid", "version_too_long", "62000 caracteres; el máximo es 64")})
        self.assertLess(len(card_wire.encode_frame(self.h.manager.snapshot(), cardd.log)), 64 * 1024)

    def test_no_refusal_or_row_carries_a_version_cut_short(self):
        # A version an earlier reader accepted (65 characters, well formed):
        # refused whole, and neither the row nor the error names a shorter one.
        earlier = "1." + "9" * 63
        self.assertEqual(len(earlier), validate.VERSION_MAX_CHARS + 1)
        lib = self.scanned(self.manifest(version=earlier), count=1)
        (package,) = lib.packages.values()
        self.assertEqual((package.state, package.error["code"], package.info), ("invalid", "version_too_long", None))
        told = card_wire.encode_frame(self.h.manager.snapshot(), cardd.log).decode("utf-8")
        self.assertNotIn(earlier[:validate.VERSION_MAX_CHARS], told)
        self.assertNotIn("999", told)

    def test_a_version_that_is_not_well_formed_keeps_its_own_code(self):
        for malformed in ("one", "1..2", "v1.0", "1.0 ", "x" * 62000):
            with self.assertRaises(validate.CardError) as refused:
                validate.check_version(malformed)
            self.assertEqual(refused.exception.code, "version_invalid", malformed[:20])

    def test_a_refusal_that_quotes_the_card_is_told_cut_and_logged_whole(self):
        long = "k" * 62000
        lib = self.scanned(self.manifest(kind=long))
        snapshot = json.loads(card_wire.encode_frame(self.h.manager.snapshot(), cardd.log))
        rows = snapshot["library"]["packages"]
        self.assertEqual({(row["state"], row["error"]["code"]) for row in rows}, {("invalid", "kind_unsupported")})
        self.assertEqual({row["error"]["detail"] for row in rows}, {"k" * library.ERROR_DETAIL_MAX_BYTES + "…"})
        self.assertTrue(any(long in line for line in self.said), "the journal has it whole")
        self.assertEqual(len(lib.packages), 34)

    def test_the_longest_version_allowed_is_accepted_and_one_more_character_is_not(self):
        longest = "1." + "9" * (validate.VERSION_MAX_CHARS - 2)
        self.assertEqual({p.state for p in self.scanned(self.manifest(version=longest), count=1).packages.values()}, {"valid"})
        self.assertTrue(validate.valid_version(longest))
        self.assertFalse(validate.valid_version(longest + "9"))
        for ordinary in ("0.1.0", "1", "1.2.3.4", "2.0.0-rc.1", "1.0+build.7"):
            self.assertTrue(validate.valid_version(ordinary), ordinary)


class PublishedErrorTests(unittest.TestCase):
    def test_a_detail_within_the_bound_is_the_same_object(self):
        error = {"code": "edition_changed", "message": "m", "detail": "f" * 64, "title": "T", "version": "1"}
        self.assertIs(library.published_error(error), error)
        self.assertIsNone(library.published_error(None))
        exact = {"code": "c", "message": "m", "detail": "x" * library.ERROR_DETAIL_MAX_BYTES}
        self.assertIs(library.published_error(exact), exact)

    def test_a_longer_one_is_cut_between_characters_and_keeps_the_rest(self):
        error = {"code": "c", "message": "m", "detail": "x" + "ñ" * 4000, "title": "T"}
        told = library.published_error(error)
        self.assertEqual(told["detail"], "x" + "ñ" * ((library.ERROR_DETAIL_MAX_BYTES - 1) // 2) + "…")
        self.assertEqual({key: told[key] for key in ("code", "message", "title")}, {"code": "c", "message": "m", "title": "T"})
        self.assertEqual(len(error["detail"]), 4001, "the service's own record is not changed")

    def test_a_refused_card_is_told_the_same_way(self):
        def refuse(mount):
            raise CardError("kind_unsupported", "El tipo de contenido no es compatible", "k" * 5000)
        with redirect_stdout(io.StringIO()):
            h = Harness(validator=refuse)
            h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
            h.pump()
        card = json.loads(card_wire.encode_frame(h.manager.snapshot(), cardd.log))["cards"][0]
        self.assertEqual((card["state"], card["error"]["code"]), ("invalid", "kind_unsupported"))
        self.assertEqual(card["error"]["detail"], "k" * library.ERROR_DETAIL_MAX_BYTES + "…")


class MoreThanTheLibraryListsTests(Told):
    def test_past_the_bound_the_console_comes_first_and_the_rest_is_said_once(self):
        locations = {"console": self.tmp / "console", "medium-00000001": self.tmp / "medium"}
        lib = self.library_of(locations, lambda path: {"info": game_info(), "edition": "e" * 64})
        for directory in locations.values():
            for n in range(3):
                (directory / f"game{n}.mundisk").write_bytes(b"image")
        with patch.object(library, "MAX_LIBRARY_PACKAGES", 4):
            self.read_all(lib)
            self.read_all(lib)
        self.assertEqual(sorted(lib.packages), ["console/game0.mundisk", "console/game1.mundisk", "console/game2.mundisk",
                                                "medium-00000001/game0.mundisk"])
        self.assertEqual([line for line in self.said if "in all" in line],
                         ["library: more than 4 packages in all; medium-00000001/game1.mundisk and the rest are ignored"])


class ConnectingTests(Told):
    def test_a_client_that_connects_is_sent_the_snapshot_and_then_the_other_parts(self):
        import socket
        lib = self.library_of({"console": self.tmp / "console"}, lambda path: {"info": game_info(), "edition": "e" * 64})
        for n in range(5):
            (self.tmp / "console" / f"game{n}.mundisk").write_bytes(b"image")
        self.read_all(lib)
        directory = tempfile.TemporaryDirectory(prefix="cardd-", dir="/tmp")  # nosec B108 - a short path for AF_UNIX
        self.addCleanup(directory.cleanup)
        server = card_wire.Server(Path(directory.name) / "cardd.sock", "nobody", log=cardd.log)
        server.manager = self.h.manager
        listener = server.start()
        self.addCleanup(listener.close)
        peer = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(peer.close)
        peer.connect(str(server.path))
        row = len(json.dumps(lib.to_dict()["packages"][0]).encode()) + 2
        with patch.object(library, "LIBRARY_PART_MAX_BYTES", 2 * row):       # two rows to a part
            conn = server.accept()
        self.addCleanup(server.drop, conn)
        peer.settimeout(2)
        received = b""
        while received.count(b"\n") < 3:
            received += peer.recv(65536)
        told = [json.loads(line) for line in received.splitlines()]
        self.assertEqual([message["type"] for message in told], ["snapshot", "library", "library"])
        parts = [told[0]["library"], told[1]["library"], told[2]["library"]]
        self.assertEqual([len(part["packages"]) for part in parts], [2, 2, 1])
        self.assertEqual([row["file"] for row in rows_told(parts)], [f"game{n}.mundisk" for n in range(5)])


class UnsendableTests(unittest.TestCase):
    def test_a_line_over_the_limit_without_its_covers_is_not_made(self):
        with redirect_stdout(io.StringIO()) as said:
            with self.assertRaises(card_wire.FrameUnsendable):
                card_wire.encode_frame({"type": "card", "card": {"info": {"title": "t" * card_wire.MAX_FRAME_BYTES}}}, cardd.log)
        self.assertIn("cover omitted", said.getvalue())

    def test_one_that_fits_without_its_cover_is_still_sent_without_it(self):
        with redirect_stdout(io.StringIO()):
            frame = card_wire.encode_frame({"type": "card", "card": {"slot": "c1", "info": {"cover_data": "A" * card_wire.MAX_FRAME_BYTES}}}, cardd.log)
        self.assertEqual(json.loads(frame), {"type": "card", "card": {"slot": "c1", "info": {"cover_omitted": True}}})

    def test_clients_are_kept_and_told_nothing_when_a_message_cannot_be_sent(self):
        server = card_wire.Server(Path("/unused"), "nobody", log=cardd.log)
        ours, theirs = __import__("socket").socketpair()
        self.addCleanup(ours.close); self.addCleanup(theirs.close)
        ours.setblocking(False)
        server.clients.append(ours)
        with redirect_stdout(io.StringIO()) as said:
            server.broadcast({"type": "card", "card": {"info": {"title": "t" * card_wire.MAX_FRAME_BYTES}}})
            server.broadcast({"type": "removed", "slot": "c1"})
        self.assertIn("not told to any client", said.getvalue())
        self.assertEqual(server.clients, [ours])
        theirs.settimeout(2)
        self.assertEqual(json.loads(theirs.recv(65536)), {"type": "removed", "slot": "c1"})



class ContentBoundsTests(unittest.TestCase):
    """A whole medium plays before its edition is read (cardd's _start_edition): content no reader of the console
    names an edition of is refused when the medium is validated, as a package of the library is when its edition
    is read."""

    def test_a_medium_deeper_than_the_console_reads_is_refused_when_it_is_validated(self):
        from mun_card import edition, image
        from mun_card.errors import CardError
        for levels, refused in ((edition.MAX_DEPTH, False), (edition.MAX_DEPTH + 1, True)):
            with self.subTest(levels=levels):
                mounted = Path(tempfile.mkdtemp(prefix="medium-"))
                self.addCleanup(shutil.rmtree, mounted, True)
                image.populate(mounted, "valid")
                (mounted / "content").joinpath(*["a"] * levels).mkdir(parents=True)
                if not refused:
                    self.assertEqual(cardd.validate_mount(mounted)["root"], "content")
                    continue
                with self.assertRaises(CardError) as caught:
                    cardd.validate_mount(mounted)
                self.assertEqual(caught.exception.code, "edition_too_large")


if __name__ == "__main__":
    unittest.main()
