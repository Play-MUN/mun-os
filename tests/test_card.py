"""Host-side tests for the Game Card v0 format: parser, validator, images."""

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import zlib
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

from mun_card import ext4, image, minitoml  # noqa: E402
from mun_card.errors import CardError, ERROR_CODES  # noqa: E402
from mun_card.source import DebugfsSource, DirectorySource  # noqa: E402
from mun_card.validate import MANIFEST_NAMES, MAX_SAVE_DIRECTORY_SEGMENTS, validate_card  # noqa: E402
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
import save_units  # noqa: E402

# The manifest a new card carries (docs/game-cards.md); the earlier name is tested apart.
MANIFEST = MANIFEST_NAMES["mun"]


def have_e2fsprogs() -> bool:
    try:
        image.find_tool("mke2fs")
        image.find_tool("debugfs")
        return True
    except CardError:
        return False


class MiniTomlTests(unittest.TestCase):
    def test_subset_round_trip(self):
        data = minitoml.loads('# c\n[card]\nschema = 1\nid = "a.b"  # x\nflag = true\n[content]\nlist = ["a", "b"]\nlit = \'raw "q"\'\n')
        self.assertEqual(data["card"]["schema"], 1)
        self.assertEqual(data["card"]["id"], "a.b")
        self.assertTrue(data["card"]["flag"])
        self.assertEqual(data["content"]["list"], ["a", "b"])
        self.assertEqual(data["content"]["lit"], 'raw "q"')

    def test_rejects_unsupported_syntax(self):
        for text in ("[[arr]]\n", "key = 1.5\n", "key = {a = 1}\n", 'key = "open\n', "key\n", "a = 1\na = 2\n",
                     'k = "\\x41"\n', "k = [1, 2]\n"):
            with self.assertRaises(minitoml.TomlSyntaxError, msg=text):
                minitoml.loads(text)

    @unittest.skipIf(sys.version_info < (3, 11), "tomllib needs Python 3.11")
    def test_agrees_with_tomllib_on_valid_manifest(self):
        import tomllib
        self.assertEqual(minitoml.loads(image.VALID_MANIFEST), tomllib.loads(image.VALID_MANIFEST))


class ValidatorTests(unittest.TestCase):
    """Validation against staged directories: no e2fsprogs needed."""

    def staged(self, variant: str) -> Path:
        tmp = Path(tempfile.mkdtemp(prefix="card-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        staging = tmp / "card"
        staging.mkdir()
        image.populate(staging, variant)
        return staging

    def test_structured_and_positional_inputs_stage_the_same_card(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old, new, data = root / "old", root / "new", root / "files"
            for directory in (old, new, data):
                directory.mkdir()
            (data / "scene").write_bytes(b"data")
            entry = root / "probe"
            entry.write_bytes(b"\x7fELF sample")
            cover = root / "picture.png"
            image.write_cover(cover, 32, 32)
            image.populate(old, "game-gl", "Probe", entry, data, None, cover, "#112233", "#445566",
                           None, "earlier", "org.example.probe", "2.0.1")
            spec = image.CardSpec("game-gl", "Probe", "earlier", "org.example.probe", "2.0.1")
            image.stage_card(new, spec, image.GameFiles(entry, data),
                             image.Presentation(cover, "#112233", "#445566"))
            def files(folder):
                return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
            self.assertEqual(files(new), files(old))
            manifest = minitoml.loads((new / "neptune.toml").read_text())
            self.assertEqual(manifest["card"]["id"], "org.example.probe")
            self.assertEqual(manifest["content"]["access"], "mount")
            self.assertEqual(manifest["presentation"], {"accent": "#112233", "background": "#445566"})

    def test_valid_card(self):
        info = validate_card(DirectorySource(self.staged("valid")))
        self.assertEqual((info.id, info.title, info.version, info.kind), ("mun.testcard", "MUN Test Card", "0.1.0", "test"))
        self.assertEqual(info.cover, "cover.png")
        self.assertFalse(info.runnable)
        self.assertEqual(info.saves, "saves")

    def test_each_defect_maps_to_its_code(self):
        expected = {
            "missing-manifest": "manifest_missing", "ambiguous-manifest": "manifest_ambiguous",
            "bad-toml": "manifest_syntax",
            "missing-fields": "manifest_field", "bad-schema": "schema_unsupported",
            "bad-arch": "arch_unsupported", "bad-profile": "profile_unsupported",
            "unsafe-path": "path_unsafe", "absolute-path": "path_unsafe",
            "missing-file": "path_missing", "symlink": "path_symlink",
            "cover-too-big": "cover_too_large", "cover-not-png": "cover_invalid",
            "game-without-entry": "manifest_field",
        }
        self.assertEqual(set(expected) | {"valid", "game", "game-bad-entry", "game-gl", "game-wayland", "cover-near-limit", "full"}, set(image.VARIANTS))
        for variant, code in expected.items():
            with self.assertRaises(CardError, msg=variant) as ctx:
                validate_card(DirectorySource(self.staged(variant)))
            self.assertEqual(ctx.exception.code, code, variant)
            self.assertIn(code, ERROR_CODES)

    def test_manifest_size_limit_and_symlinked_manifest(self):
        staging = self.staged("valid")
        (staging / MANIFEST).write_text("# " + "x" * (64 * 1024) + "\n")
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(staging))
        self.assertEqual(ctx.exception.code, "manifest_too_large")
        (staging / MANIFEST).unlink()
        os.symlink("/etc/hostname", staging / MANIFEST)
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(staging))
        self.assertEqual(ctx.exception.code, "path_symlink")

    def test_symlink_in_middle_of_path_is_rejected(self):
        staging = self.staged("valid")
        os.rename(staging / "content", staging / "real")
        os.symlink("real", staging / "content")
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(staging))
        self.assertEqual(ctx.exception.code, "path_symlink")

    def test_dotdot_and_backslash_paths(self):
        for bad in ("content/../x", "./content", "a\\b", "content/", "content//x", 'con"tent', "con tent", "-x/y", "ñ"):
            staging = self.staged("valid")
            # Literal strings so a backslash reaches the validator instead of the TOML parser.
            text = (staging / MANIFEST).read_text().replace('root = "content"', f"root = '{bad}'")
            (staging / MANIFEST).write_text(text)
            with self.assertRaises(CardError, msg=bad) as ctx:
                validate_card(DirectorySource(staging))
            self.assertEqual(ctx.exception.code, "path_unsafe", bad)

    def test_cover_near_limit_is_valid_and_incompressible(self):
        from mun_card.validate import COVER_MAX_BYTES
        staging = self.staged("cover-near-limit")
        size = (staging / "cover.png").stat().st_size
        self.assertTrue(COVER_MAX_BYTES - 8192 < size <= COVER_MAX_BYTES, size)
        info = validate_card(DirectorySource(staging))
        self.assertEqual(info.cover, "cover.png")
        import base64
        self.assertGreater(len(base64.b64encode((staging / "cover.png").read_bytes())), 1 << 20,
                           "the wire frame for a legal cover exceeds 1 MiB: consumers must accept more")

    def titled(self, title: str) -> Path:
        staging = self.staged("valid")
        text = (staging / MANIFEST).read_text(encoding="utf-8")
        self.assertIn('title = "MUN Test Card"', text)
        # A literal string: the bytes reach the validator as they are.
        (staging / MANIFEST).write_text(text.replace('title = "MUN Test Card"', f"title = '{title}'"), encoding="utf-8")
        return staging

    def test_a_title_is_text_to_show_and_nothing_that_steers_what_shows_it(self):
        # The console, the tools and the journal print a card's title: an
        # escape sequence, a bell, a line break or a character that reorders
        # the text round it would act on whatever prints it.
        refused = {
            "an escape sequence": "Red \x1b[31m alert", "a bell": "Ding\x07", "a tab": "Two\tcolumns",
            "a carriage return": "Over\rwritten", "DEL": "Gone\x7f", "a C1 control": "Next\u0085line",
            "a line separator": "Two\u2028lines", "a paragraph separator": "Two\u2029paragraphs",
            "a right-to-left override": "Safe\u202egnp.exe", "a left-to-right override": "A\u202dB",
            "an embedding": "A\u202bB\u202c", "an isolate": "A\u2067B\u2069", "a first-strong isolate": "A\u2068B",
            "a right-to-left mark": "A\u200fB", "a left-to-right mark": "A\u200eB", "an Arabic letter mark": "A\u061cB",
        }
        # The manifest's reader ends a line at these four: the title is cut
        # there and the manifest is not TOML.
        breaks = ("a carriage return", "a C1 control", "a line separator", "a paragraph separator")
        for what, title in refused.items():
            with self.subTest(what):
                with self.assertRaises(CardError) as ctx:
                    validate_card(DirectorySource(self.titled(title)))
                if what in breaks:
                    self.assertEqual(ctx.exception.code, "manifest_syntax")
                else:
                    self.assertEqual(ctx.exception.code, "manifest_field")
                    self.assertRegex(ctx.exception.detail, r"^U\+[0-9A-F]{4}$")
        # a line break written as TOML's escape is one all the same
        staging = self.staged("valid")
        text = (staging / MANIFEST).read_text(encoding="utf-8")
        (staging / MANIFEST).write_text(text.replace('title = "MUN Test Card"', 'title = "Two\\nlines"'),
                                        encoding="utf-8")
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(staging))
        self.assertEqual((ctx.exception.code, ctx.exception.detail), ("manifest_field", "U+000A"))

    def test_a_title_in_any_script_stays_valid(self):
        # Scripts other than Latin are written by their code points: the
        # source stays readable whatever shows it.
        titles = {
            "Spanish and French": "Señor Ñandú: édition spéciale",
            "German, punctuation": "Straße der Könige — «Œuvre» ½",
            "Chinese": "\u585e\u5c14\u8fbe\u4f20\u8bf4",
            "Japanese": "\u30bc\u30eb\u30c0\u306e\u4f1d\u8aac",
            "Korean": "\uc824\ub2e4\uc758 \uc804\uc124",
            "Russian": "\u0401\u0436\u0438\u043a \u0432 \u0442\u0443\u043c\u0430\u043d\u0435",
            "Arabic": "\u0645\u063a\u0627\u0645\u0631\u0629 \u0641\u064a \u0627\u0644\u0635\u062d\u0631\u0627\u0621",
            "Hebrew": "\u05d4\u05e8\u05e4\u05ea\u05e7\u05d4 \u05d1\u05de\u05d3\u05d1\u05e8",
            "Thai": "\u0e44\u0e17\u0e22 \u0e40\u0e01\u0e21",
            "emoji": "Play \U0001f3ae",
            "emoji joined by zero-width joiners": "\U0001f469\u200d\U0001f680 and \U0001f3f3\ufe0f\u200d\U0001f308",
            "a no-break space": "Café\u00a0Noir",
            "a combining accent": "e\u0301 combining",
            "quotation marks": "It is \"quoted\"",
        }
        for what, title in titles.items():
            with self.subTest(what):
                self.assertEqual(validate_card(DirectorySource(self.titled(title))).title, title)
        # White space round a title is not part of it, as before.
        self.assertEqual(validate_card(DirectorySource(self.titled("  Spaced out \t"))).title, "Spaced out")

    def test_a_cover_is_bounded_in_what_it_carries_besides_its_pixels(self):
        # Whatever reads a PNG's header keeps its text and inflates the
        # compressed one: a cover within its size and its sides could make
        # its reader hold a gigabyte before a pixel is decoded.
        import struct
        from mun_card import validate

        def chunk(kind, body):
            return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

        def with_chunks(staging, *chunks):
            cover = (staging / "cover.png").read_bytes()
            (staging / "cover.png").write_bytes(cover[:33] + b"".join(chunks) + cover[33:])
            return staging

        text = chunk(b"zTXt", b"Comment\0\0" + zlib.compress(b"A" * 7_999_000, 9))
        bomb = with_chunks(self.staged("valid"), *[text] * 120)
        self.assertLess((bomb / "cover.png").stat().st_size, validate.COVER_MAX_BYTES)
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(bomb))
        self.assertEqual(ctx.exception.code, "cover_invalid")
        self.assertIn("auxiliares", ctx.exception.detail)
        # one small chunk that inflates past the bound is enough
        deep = with_chunks(self.staged("valid"), chunk(b"zTXt", b"k\0\0" + zlib.compress(
            bytes(validate.PNG_EXPANDED_MAX_BYTES + 1), 9)))
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(deep))
        self.assertEqual(ctx.exception.code, "cover_invalid")
        # A cover as common tools write it stays valid: a profile, the
        # program's name, an XMP packet, the resolution.
        usual = with_chunks(self.staged("valid"),
                            chunk(b"pHYs", struct.pack(">IIB", 2835, 2835, 1)),
                            chunk(b"iCCP", b"sRGB\0\0" + zlib.compress(bytes(range(256)) * 12, 9)),
                            chunk(b"tEXt", b"Software\0An ordinary image editor 1.0"),
                            chunk(b"iTXt", b"XML:com.adobe.xmp\0\0\0\0\0" + b"<x:xmpmeta/>" * 300))
        self.assertEqual(validate_card(DirectorySource(usual)).cover, "cover.png")
        # and so does the largest cover this tool writes
        self.assertEqual(validate_card(DirectorySource(self.staged("cover-near-limit"))).cover, "cover.png")

    def test_game_gl_variant_names_the_entry_after_the_binary_and_carries_the_provisional_profile(self):
        tmp = Path(tempfile.mkdtemp(prefix="mun-gl-")); self.addCleanup(shutil.rmtree, tmp, True)
        fake = tmp / "mun-gl-probe"; fake.write_bytes(b"\x7fELF fake"); fake.chmod(0o755)
        staging = tmp / "gl"; staging.mkdir()
        image.populate(staging, "game-gl", game_binary=fake)
        info = validate_card(DirectorySource(staging))
        self.assertEqual((info.id, info.kind, info.entry, info.profile, info.title),
                         ("mun.munglprobe", "game", "content/mun-gl-probe", "linux-arm64-gl-v0", "mun-gl-probe"))
        with self.assertRaises(CardError):
            image.populate(tmp / "nogl", "game-gl")
        self.assertEqual(info.access, "copy", "no access field: the default")

    def test_the_wayland_variant_differs_from_the_gl_one_in_its_profile_alone(self):
        # docs/runtime.md: the profile decides how a game is run, never what its package may carry.
        tmp = Path(tempfile.mkdtemp(prefix="mun-wl-")); self.addCleanup(shutil.rmtree, tmp, True)
        fake = tmp / "engine"; fake.write_bytes(b"\x7fELF fake"); fake.chmod(0o755)
        data = tmp / "data"; data.mkdir(); (data / "game.pck").write_bytes(b"pck")
        saves = {"directory": "saves", "units": ["*.sav"], "checks": ["any"], "max_bytes": 65536}
        for extra in ({}, {"access": "mount"}, {"content_dir": data}, {"content_dir": data, "saves": saves}):
            with self.subTest(**extra):
                manifests = {}
                for variant in ("game-gl", "game-wayland"):
                    staging = Path(tempfile.mkdtemp(dir=tmp))
                    image.populate(staging, variant, game_binary=fake, **extra)
                    manifests[variant] = (staging / MANIFEST).read_text()
                    info = validate_card(DirectorySource(staging))
                    self.assertEqual(info.access, "mount" if extra else "copy")
                    self.assertEqual((staging / "content" / "game.pck").exists(), "content_dir" in extra)
                self.assertEqual(info.profile, "linux-arm64-wayland-v0")
                self.assertEqual(manifests["game-gl"].replace('"linux-arm64-gl-v0"', '"linux-arm64-wayland-v0"'),
                                 manifests["game-wayland"])
        with self.assertRaises(CardError) as refused:
            image.populate(Path(tempfile.mkdtemp(dir=tmp)), "game-wayland")
        self.assertEqual((refused.exception.code, "game-wayland" in str(refused.exception)), ("game_binary_missing", True))

    def test_a_card_can_have_its_own_identifier_and_version(self):
        # What the Game Card guide asks an author to choose; the console's own
        # rules are applied when the card is made, not only when it is read.
        tmp = Path(tempfile.mkdtemp(prefix="mun-id-")); self.addCleanup(shutil.rmtree, tmp, True)
        fake = tmp / "mun-collect"; fake.write_bytes(b"\x7fELF fake"); fake.chmod(0o755)
        staging = tmp / "mine"; staging.mkdir()
        image.populate(staging, "game", "My Collect", game_binary=fake, card_id="org.example.mycollect", version="1.2.0")
        info = validate_card(DirectorySource(staging))
        self.assertEqual((info.id, info.version, info.title), ("org.example.mycollect", "1.2.0", "My Collect"))
        for name, field, value, code in (("id", "card_id", "Bad ID", "id_invalid"), ("word", "version", "one", "version_invalid"),
                                         ("long", "version", "1." + "9" * 63, "version_too_long")):
            (tmp / name).mkdir()
            with self.assertRaises(CardError) as refused:
                image.populate(tmp / name, "game", game_binary=fake, **{field: value})
            self.assertEqual(refused.exception.code, code)
        # The longest version allowed is written whole, never shortened.
        longest = "1." + "9" * 62
        (tmp / "longest").mkdir()
        image.populate(tmp / "longest", "game", game_binary=fake, version=longest)
        self.assertEqual(validate_card(DirectorySource(tmp / "longest")).version, longest)

    def test_game_gl_content_directory_is_copied_and_declares_mount_access(self):
        tmp = Path(tempfile.mkdtemp(prefix="mun-glc-")); self.addCleanup(shutil.rmtree, tmp, True)
        fake = tmp / "game"; fake.write_bytes(b"\x7fELF fake"); fake.chmod(0o755)
        data = tmp / "data"; (data / "gfx" / "deep").mkdir(parents=True)
        (data / "gfx" / "deep" / "a.png").write_bytes(b"png"); (data / "readme.txt").write_text("hi")
        staging = tmp / "gl"; staging.mkdir()
        image.populate(staging, "game-gl", game_binary=fake, content_dir=data)
        info = validate_card(DirectorySource(staging))
        self.assertEqual(info.access, "mount")
        self.assertEqual((staging / "content" / "gfx" / "deep" / "a.png").read_bytes(), b"png")
        self.assertEqual((staging / "content" / "readme.txt").read_text(), "hi")
        (data / "link").symlink_to(data / "readme.txt")
        with self.assertRaises(CardError) as ctx:
            image.populate(tmp / "gl2", "game-gl", game_binary=fake, content_dir=data)
        self.assertEqual(ctx.exception.code, "content_symlink")
        bad = tmp / "bad"; bad.mkdir()
        image.populate(bad, "game-gl", game_binary=fake)
        text = (bad / MANIFEST).read_text().replace('kind = "game"', 'kind = "game"\naccess = "stream"')
        (bad / MANIFEST).write_text(text)
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(bad))
        self.assertEqual(ctx.exception.code, "manifest_field")

    def test_the_games_menu_travels_in_the_manifest_in_its_order(self):
        # docs/game-cards.md, The game's menu: [menu.ID] tables, at most 4, in the file's order.
        tmp = Path(tempfile.mkdtemp(prefix="mun-menu-")); self.addCleanup(shutil.rmtree, tmp, True)
        fake = tmp / "game"; fake.write_bytes(b"\x7fELF fake"); fake.chmod(0o755)
        plain = tmp / "plain"; plain.mkdir()
        image.populate(plain, "game-gl", game_binary=fake)
        self.assertEqual(validate_card(DirectorySource(plain)).menu, [], "no menu: Play alone")
        staging = tmp / "menu"; staging.mkdir()
        image.populate(staging, "game-gl", game_binary=fake,
                       menu=(("gallery", 'Gal "lery"', "gallery"), ("extras", "Extras", None)))
        info = validate_card(DirectorySource(staging))
        self.assertEqual(info.menu, [{"id": "gallery", "label": 'Gal "lery"', "icon": "gallery"},
                                     {"id": "extras", "label": "Extras", "icon": None}])
        self.assertEqual(info.to_dict()["menu"], info.menu)
        defects = {
            "an id of the console's": '[menu.play]\nlabel = "Play"\n',
            "an id with a capital": '[menu.Gallery]\nlabel = "Gallery"\n',
            "no label": '[menu.gallery]\nicon = "gallery"\n',
            "an empty label": '[menu.gallery]\nlabel = " "\n',
            "a label too long": '[menu.gallery]\nlabel = "' + "g" * 25 + '"\n',
            "an icon the console lacks": '[menu.gallery]\nlabel = "Gallery"\nicon = "heart"\n',
            "five options": "".join(f'[menu.o{i}]\nlabel = "O{i}"\n' for i in range(5)),
            # A key before every table is the manifest's own, not a table's.
            "a menu key that is not a table": ('menu = "gallery"\n', "first"),
        }
        for why, extra in defects.items():
            broken = tmp / ("bad" + str(abs(hash(why)))); broken.mkdir()
            image.populate(broken, "game-gl", game_binary=fake)
            text = (broken / MANIFEST).read_text()
            (broken / MANIFEST).write_text(extra[0] + text if isinstance(extra, tuple) else text + "\n" + extra)
            with self.assertRaises(CardError, msg=why) as ctx:
                validate_card(DirectorySource(broken))
            self.assertEqual(ctx.exception.code, "manifest_field", why)
        described = tmp / "test-kind"; described.mkdir()
        image.populate(described, "valid")
        (described / MANIFEST).write_text((described / MANIFEST).read_text() + '\n[menu.gallery]\nlabel = "Gallery"\n')
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(described))
        self.assertEqual(ctx.exception.code, "manifest_field", "only a game offers a menu")

    def test_a_game_declares_the_front_displays_api_and_an_unknown_version_is_not_granted(self):
        # docs/front-display.md: [front_display] api; only mun-display/1 is known; an unknown version plays as
        # without the panel, a malformed table or a non-game card is refused.
        tmp = Path(tempfile.mkdtemp(prefix="mun-front-")); self.addCleanup(shutil.rmtree, tmp, True)
        fake = tmp / "game"; fake.write_bytes(b"\x7fELF fake"); fake.chmod(0o755)
        plain = tmp / "plain"; plain.mkdir()
        image.populate(plain, "game-gl", game_binary=fake)
        self.assertIsNone(validate_card(DirectorySource(plain)).front_display, "no table: nothing granted")
        declared = tmp / "declared"; declared.mkdir()
        image.stage_card(declared, image.CardSpec("game-gl"), image.GameFiles(binary=fake),
                         image.Presentation(front_display="mun-display/1"))
        self.assertIn('[front_display]\napi = "mun-display/1"\n', (declared / MANIFEST).read_text())
        info = validate_card(DirectorySource(declared))
        self.assertEqual((info.front_display, info.to_dict()["front_display"]), ("mun-display/1", "mun-display/1"))
        cases = {
            "a later version": ('[front_display]\napi = "mun-display/2"\n', None),
            "not a table": (('front_display = "mun-display/1"\n', "first"), "manifest_field"),
            "no api": ('[front_display]\nversion = 1\n', "manifest_field"),
            "an api that is not text": ('[front_display]\napi = 1\n', "manifest_field"),
        }
        for why, (extra, refused) in cases.items():
            card = tmp / ("c" + str(abs(hash(why)))); card.mkdir()
            image.populate(card, "game-gl", game_binary=fake)
            text = (card / MANIFEST).read_text()
            (card / MANIFEST).write_text(extra[0] + text if isinstance(extra, tuple) else text + "\n" + extra)
            if refused is None:
                self.assertIsNone(validate_card(DirectorySource(card)).front_display, why)
                continue
            with self.assertRaises(CardError, msg=why) as ctx:
                validate_card(DirectorySource(card))
            self.assertEqual(ctx.exception.code, refused, why)
        described = tmp / "test-kind"; described.mkdir()
        image.populate(described, "valid")
        (described / MANIFEST).write_text((described / MANIFEST).read_text() + '\n[front_display]\napi = "mun-display/1"\n')
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(described))
        self.assertEqual(ctx.exception.code, "manifest_field", "only a game uses the front display")

    def test_presentation_colours_and_a_supplied_cover_travel_in_the_manifest(self):
        tmp = Path(tempfile.mkdtemp(prefix="mun-pres-")); self.addCleanup(shutil.rmtree, tmp, True)
        staging = tmp / "plain"; staging.mkdir()
        image.populate(staging, "valid")
        info = validate_card(DirectorySource(staging))
        self.assertEqual((info.accent, info.background), (None, None), "no table: the shell keeps its own identity")
        cover = tmp / "art.png"; image.write_cover(cover, 300, 400)
        themed = tmp / "themed"; themed.mkdir()
        image.populate(themed, "valid", cover=cover, accent="#2e7ec5", background="#C9E1F5")
        info = validate_card(DirectorySource(themed))
        self.assertEqual((info.accent, info.background), ("#2E7EC5", "#C9E1F5"))
        self.assertEqual((themed / "cover.png").read_bytes(), cover.read_bytes())
        self.assertIn("accent", info.to_dict())
        for bad in ('accent = "blue"', 'accent = "#12345"', 'accent = 7', 'background = "#GGGGGG"'):
            broken = tmp / ("bad" + str(abs(hash(bad)))); broken.mkdir()
            image.populate(broken, "valid")
            text = (broken / MANIFEST).read_text() + "\n[presentation]\n" + bad + "\n"
            (broken / MANIFEST).write_text(text)
            with self.assertRaises(CardError, msg=bad) as ctx:
                validate_card(DirectorySource(broken))
            self.assertEqual(ctx.exception.code, "manifest_field", bad)
        notpng = tmp / "cover.txt"; notpng.write_text("nope")
        with self.assertRaises(CardError) as ctx:
            image.populate(tmp / "np", "valid", cover=notpng)
        self.assertEqual(ctx.exception.code, "cover_invalid")

    def test_a_data_tree_that_claims_the_entry_path_is_refused_not_merged(self):
        # An installed game's directory often carries its own engine
        # under the name of the one being packaged.
        tmp = Path(tempfile.mkdtemp(prefix="mun-entry-")); self.addCleanup(shutil.rmtree, tmp, True)
        selected = tmp / "sample"; selected.write_bytes(b"ARM64-selected-engine"); selected.chmod(0o700)
        with_file = tmp / "data-file"; (with_file / "gfx").mkdir(parents=True)
        (with_file / "sample").write_bytes(b"OTHER-engine-from-data-tree")
        with_dir = tmp / "data-dir"; (with_dir / "sample" / "bin").mkdir(parents=True)
        for data in (with_file, with_dir):
            staging = tmp / ("staging-" + data.name); staging.mkdir()
            with self.assertRaises(CardError, msg=data.name) as ctx:
                image.populate(staging, "game-gl", game_binary=selected, content_dir=data)
            self.assertEqual(ctx.exception.code, "content_entry_conflict", data.name)
            self.assertIn("sample", ctx.exception.detail)
        clean = tmp / "data-clean"; (clean / "gfx").mkdir(parents=True); (clean / "gfx" / "a.png").write_bytes(b"png")
        (clean / "sample.png").write_bytes(b"icon")   # a similar name is not a collision
        staging = tmp / "staging-clean"; staging.mkdir()
        image.populate(staging, "game-gl", game_binary=selected, content_dir=clean)
        entry = staging / "content" / "sample"
        self.assertEqual(image.sha256_file(entry), image.sha256_file(selected), "the packaged entry is the selected file")
        self.assertEqual(entry.stat().st_mode & 0o777, 0o755)
        self.assertEqual((staging / "content" / "sample.png").read_bytes(), b"icon")
        self.assertEqual(validate_card(DirectorySource(staging)).entry, "content/sample")

    def test_game_variant_embeds_binary_and_bad_entry_validates_as_file(self):
        tmp = Path(tempfile.mkdtemp(prefix="card-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        fake = tmp / "fake-game"
        fake.write_bytes(b"\x7fELF fake")
        staging = tmp / "game"; staging.mkdir()
        image.populate(staging, "game", game_binary=fake)
        info = validate_card(DirectorySource(staging))
        self.assertEqual((info.id, info.kind, info.entry, info.title), ("mun.collect", "game", "content/mun-collect", "MUN Collect"))
        bad = tmp / "bad"; bad.mkdir()
        image.populate(bad, "game-bad-entry")
        info = validate_card(DirectorySource(bad))   # validity is about the manifest; exec failure is the launcher's job
        self.assertEqual(info.entry, "content/not-a-binary")
        with self.assertRaises(CardError):
            image.populate(tmp / "nogame", "game")

    def test_game_kind_with_entry_is_described_not_runnable(self):
        staging = self.staged("valid")
        (staging / "content" / "game.bin").write_bytes(b"\x7fELF not really")
        text = (staging / MANIFEST).read_text().replace('kind = "test"', 'kind = "game"\nentry = "content/game.bin"')
        (staging / MANIFEST).write_text(text)
        info = validate_card(DirectorySource(staging))
        self.assertEqual(info.kind, "game")
        self.assertEqual(info.entry, "content/game.bin")
        self.assertTrue(info.runnable, "declares an entry; launching is the launcher's call")


@unittest.skipUnless(have_e2fsprogs(), "e2fsprogs not installed")
class DirectorySavesManifestTests(unittest.TestCase):
    """[saves] directory declarations (docs/saves.md): all or nothing, games only, bounded."""

    SAVES = {"directory": ".Sample/save", "units": ["*.sav", "screen-*.zsc"], "checks": ["zlib-xml", "zlib"],
             "max_bytes": 8 * 1024 * 1024}

    def staged(self, saves=None, variant="game-gl"):
        tmp = Path(tempfile.mkdtemp(prefix="card-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        game = tmp / "sample"
        game.write_bytes(b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8 + (2).to_bytes(2, "little") + (183).to_bytes(2, "little") + b"\0" * 100)
        staging = tmp / "card"
        staging.mkdir()
        image.populate(staging, variant, game_binary=game, saves=saves if saves is not None else dict(self.SAVES))
        return staging

    def edit(self, staging, old, new):
        path = staging / MANIFEST
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1))

    def test_declared_directory_saves_reach_the_card_info(self):
        info = validate_card(DirectorySource(self.staged()))
        self.assertEqual((info.saves_directory, info.saves_units, info.saves_checks, info.saves_max_bytes),
                         (".Sample/save", ["*.sav", "screen-*.zsc"], ["zlib-xml", "zlib"], 8 * 1024 * 1024))
        self.assertEqual(info.saves, "saves")
        plain = validate_card(DirectorySource(self.staged(saves={})))
        self.assertIsNone(plain.saves_directory)

    def test_bad_declarations_are_refused(self):
        cases = {
            'directory = ".Sample/save"': ['directory = "../save"', 'directory = "/root"', 'directory = "a//b"', 'directory = "a b"'],
            'units = ["*.sav", "screen-*.zsc"]': ['units = ["save/*.sav", "x"]', 'units = ["*", "*.zsc"]', 'units = []', 'units = ["[ab]", "x"]'],
            'checks = ["zlib-xml", "zlib"]': ['checks = ["zlib-xml"]', 'checks = ["zlib-xml", "exec"]'],
            "max_bytes = 8388608": ["max_bytes = 8388609", "max_bytes = 10", "max_bytes = true"],
        }
        for old, replacements in cases.items():
            for new in replacements:
                with self.subTest(new):
                    staging = self.staged()
                    self.edit(staging, old, new)
                    with self.assertRaises(CardError):
                        validate_card(DirectorySource(staging))

    def test_a_save_directory_the_launcher_would_refuse_is_refused_here(self):
        # Eight folders are what the launcher takes (save_units.SAVE_DIRECTORY_SEGMENTS); a ninth would pass this
        # validator and be refused at launch as not runnable.
        for depth, accepted in ((8, True), (9, False)):
            with self.subTest(depth=depth):
                staging = self.staged()
                self.edit(staging, 'directory = ".Sample/save"', 'directory = "%s"' % "/".join("abcdefghi"[:depth]))
                if accepted:
                    self.assertEqual(validate_card(DirectorySource(staging)).saves_directory.count("/"), depth - 1)
                    self.assertIsNotNone(save_units.directory_saves_spec({
                        "saves_directory": "/".join("abcdefghi"[:depth]), "saves_units": ["*.sav"],
                        "saves_checks": ["zlib"], "saves_max_bytes": 1024}))
                else:
                    with self.assertRaises(CardError) as ctx:
                        validate_card(DirectorySource(staging))
                    self.assertEqual(ctx.exception.code, "path_unsafe")
        self.assertEqual(MAX_SAVE_DIRECTORY_SEGMENTS, save_units.SAVE_DIRECTORY_SEGMENTS, "one rule, both sides")

    def test_all_or_nothing(self):
        staging = self.staged()
        self.edit(staging, "max_bytes = 8388608\n", "")
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(staging))
        self.assertIn("saves.max_bytes", ctx.exception.detail)

    def test_cli_requires_an_explicit_check(self):
        from mun_card import cli
        tmp = Path(tempfile.mkdtemp(prefix="cardcli-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        game = tmp / "sample"; game.write_bytes(b"\x7fELF")
        with contextlib_quiet():
            code = cli.main(["create", str(tmp / "x.img"), "--variant", "game-gl", "--game", str(game),
                             "--saves-directory", ".Sample/save", "--saves-unit", "*.sav", "--saves-max-bytes", "4096"])
        self.assertNotEqual(code, 0)
        self.assertFalse((tmp / "x.img").exists())


class ShownWordsTests(unittest.TestCase):
    """What the tools print for a person says games and game packages, never the retired product names; the
    technical names games and tools depend on (mun-card, [card], card variants) stay."""
    RETIRED = re.compile(r"\bGame\s+Cards?\b|\bMUN\s+Disks?\b", re.IGNORECASE)

    def helps(self, parser):
        """The help of `parser` and of every command under it, as argparse renders them."""
        found = [parser.format_help()]
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for child in action.choices.values():
                    found += self.helps(child)
        return found

    def test_no_help_of_the_tools_names_a_retired_product(self):
        from mun_card import cli
        sys.path.insert(0, str(ROOT / "vm"))
        self.addCleanup(sys.path.remove, str(ROOT / "vm"))
        import mundev
        import munvm
        parsers = {"mun-card": cli.build_parser(), "./mun dev": mundev.build_parser(), "./mun get": mundev.get_parser(),
                   "./mun play": mundev.play_parser(), "./mun vm": munvm.build_parser()}
        for name, parser in parsers.items():
            for text in self.helps(parser):
                with self.subTest(name, help=text.splitlines()[0]):
                    self.assertIsNone(self.RETIRED.search(text), text)
        # The entry point's own usage, and mun-card's help through it and through its own launcher.
        for command in (["./mun", "--help"], ["./mun", "card", "--help"], ["tools/mun-card/mun-card", "--help"]):
            with self.subTest(" ".join(command)):
                shown = subprocess.run([sys.executable, "-B", *command], cwd=ROOT, capture_output=True, text=True)
                self.assertEqual(shown.returncode, 0, shown.stderr)
                self.assertIsNone(self.RETIRED.search(shown.stdout + shown.stderr), shown.stdout)


class MenuOptionTests(unittest.TestCase):
    """`mun-card create --menu ID:LABEL[:ICON]` (docs/game-cards.md, The game's menu)."""

    def setUp(self):
        from mun_card import cli
        self.cli = cli
        self.tmp = Path(tempfile.mkdtemp(prefix="cardmenu-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.game = self.tmp / "sample"
        self.game.write_bytes(b"\x7fELF sample")

    def create(self, *menu):
        args = ["create", str(self.tmp / "m.img"), "--variant", "game-gl", "--game", str(self.game), "--size", "8"]
        for value in menu:
            args += ["--menu", value]
        with contextlib_quiet():
            return self.cli.main(args)

    def test_a_label_may_hold_a_colon_and_a_last_known_icon_is_the_icon(self):
        self.assertEqual(self.create("hard:Modo: difícil", "gallery:Galería:gallery", "notes:Notas:"), 0)
        from mun_card.source import DebugfsSource
        from mun_card import image
        menu = validate_card(DebugfsSource(self.tmp / "m.img", image.find_tool("debugfs"))).menu
        self.assertEqual(menu, [{"id": "hard", "label": "Modo: difícil", "icon": None},
                                {"id": "gallery", "label": "Galería", "icon": "gallery"},
                                {"id": "notes", "label": "Notas", "icon": None}])

    def test_a_menu_the_console_would_refuse_writes_no_image(self):
        # An id with a blank, and one the console keeps for Play (validate.py): refused before writing.
        for value in ("Hard Mode:Difícil", "play:Ir"):
            self.assertNotEqual(self.create(value), 0, value)
            self.assertFalse((self.tmp / "m.img").exists(), value)


def contextlib_quiet():
    import contextlib, io
    stack = contextlib.ExitStack()
    stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
    stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
    return stack


class TemplateEditTests(unittest.TestCase):
    """The variants rewrite the template's lines. An edit to the template, a comment or spacing, never turns the
    package asked for into another one: a game stays a game, a deliberately broken variant stays broken, or
    nothing is written (template_drift). Expected manifests: the same writer with the template as it is."""

    COMMENT = 'kind = "test"          # a test card: described by the console, never executed\n'

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="card template "))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.game = self.tmp / "sample"
        self.game.write_bytes(b"\x7fELF sample")

    def stage(self, variant, template=None, **options):
        staging = Path(tempfile.mkdtemp(dir=self.tmp))
        with unittest.mock.patch.object(image, "VALID_MANIFEST", template or image.VALID_MANIFEST):
            image.populate(staging, variant, **options)
        return staging

    def games(self):
        """Every way the writer makes a game, with the options it is asked for."""
        saves = dict(directory="slot", units=["a.sav"], checks=["sha256"], max_bytes=4096)
        return (("game", dict(game_binary=self.game)), ("game-bad-entry", {}),
                ("full", dict(game_binary=self.game)), ("game-gl", dict(game_binary=self.game, access="mount")),
                ("game-gl", dict(game_binary=self.game, saves=saves, card_id="mun.asked", version="2.0.0")))

    def test_a_full_game_keeps_the_title_chosen_just_as_the_ordinary_game_does(self):
        # The filler changes the free space, never the game's manifest.
        with unittest.mock.patch.object(image, "FULL_FILLER_BYTES", 128):
            for title, expected in (("MUN Test Card", "MUN Collect"), ("Cueva de Luna", "Cueva de Luna")):
                for naming in ("mun", "earlier"):
                    with self.subTest(title=title, naming=naming):
                        options = dict(title=title, naming=naming, game_binary=self.game)
                        full = self.stage("full", **options)
                        ordinary = self.stage("game", **options)
                        manifest = MANIFEST_NAMES[naming]
                        self.assertEqual((full / manifest).read_bytes(), (ordinary / manifest).read_bytes())
                        self.assertEqual(validate_card(DirectorySource(full)).title, expected)

    def test_the_template_has_the_line_these_edits_start_from(self):
        self.assertEqual(image.VALID_MANIFEST.count(self.COMMENT), 1)

    def test_a_changed_comment_or_spacing_leaves_every_game_byte_for_byte_the_same(self):
        edits = (self.COMMENT.replace("# a test card:", "# a test package:"),
                 'kind = "test"\t# a test card\n', 'kind = "test"\n', 'kind = "test"   \n')
        for variant, options in self.games():
            expected = (self.stage(variant, **options) / MANIFEST).read_bytes()
            self.assertIn(b'kind = "game"\nentry = "content/', expected, variant)
            for edit in edits:
                staged = self.stage(variant, image.VALID_MANIFEST.replace(self.COMMENT, edit), **options)
                self.assertEqual((staged / MANIFEST).read_bytes(), expected, (variant, edit))

    def test_a_line_a_game_is_written_from_that_is_missing_repeated_or_respaced_writes_nothing(self):
        lines = {"kind": self.COMMENT, "id": 'id = "mun.testcard"\n', "title": 'title = "MUN Test Card"\n'}
        for key, line in lines.items():
            spaced = line.replace(" = ", "  = ", 1)
            for edit in ("", line + line, spaced):
                template = image.VALID_MANIFEST.replace(line, edit)
                for variant, options in self.games():
                    with self.assertRaises(CardError, msg=(variant, key, edit)) as ctx:
                        self.stage(variant, template, **options)
                    self.assertEqual(ctx.exception.code, "template_drift", (variant, key, edit))

    def test_each_option_s_line_missing_writes_nothing(self):
        profile, saves = 'profile = "linux-arm64-v0"\n', 'location = "saves"     # reserved for future save data; empty in v0\n'
        directory_saves = dict(directory="d", units=["u"], checks=[], max_bytes=1)
        cases = ((profile, "game-gl", dict(game_binary=self.game)),
                 (saves, "game-gl", dict(game_binary=self.game, saves=directory_saves)),
                 ('version = "0.1.0"\n', "valid", dict(version="1.0.0")),
                 ('id = "mun.testcard"\n', "valid", dict(card_id="mun.asked")))
        for line, variant, options in cases:
            with self.assertRaises(CardError, msg=line) as ctx:
                self.stage(variant, image.VALID_MANIFEST.replace(line, ""), **options)
            self.assertEqual(ctx.exception.code, "template_drift", line)

    def test_a_broken_variant_never_comes_out_valid(self):
        # The line each deliberate defect is written into (VARIANTS); without it there is no defect to write.
        defects = {"bad-toml": 'title = "MUN Test Card"\n', "missing-fields": 'version = "0.1.0"\n',
                   "bad-schema": "schema = 1\n", "bad-arch": 'arch = "aarch64"\n',
                   "bad-profile": 'profile = "linux-arm64-v0"\n', "unsafe-path": 'root = "content"\n',
                   "absolute-path": 'cover = "cover.png"\n', "missing-file": 'cover = "cover.png"\n',
                   "game-without-entry": self.COMMENT}
        for variant, line in defects.items():
            with self.assertRaises(CardError, msg=variant) as ctx:
                validate_card(DirectorySource(self.stage(variant)))
            self.assertNotEqual(ctx.exception.code, "template_drift", variant)
            with self.assertRaises(CardError, msg=variant) as ctx:
                self.stage(variant, image.VALID_MANIFEST.replace(line, ""))
            self.assertEqual(ctx.exception.code, "template_drift", variant)

    def test_a_refused_template_leaves_the_package_already_there_as_it_was(self):
        from mun_card import cli
        target = self.tmp / "kept.mun"
        target.write_bytes(b"the previous package")
        template = image.VALID_MANIFEST.replace(self.COMMENT, 'kind  = "test"\n')
        err = io.StringIO()
        with unittest.mock.patch.object(image, "VALID_MANIFEST", template), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["create", str(target), "--variant", "game-gl", "--game", str(self.game), "--force"])
        self.assertNotEqual(code, 0)
        self.assertIn("template_drift", err.getvalue())
        self.assertEqual(target.read_bytes(), b"the previous package")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["kept.mun", "sample"], "nothing else is left")


class ImageTests(unittest.TestCase):
    def build(self, variant: str, size: Optional[int] = 8) -> Path:
        tmp = Path(tempfile.mkdtemp(prefix="cardimg-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        staging = tmp / "stage"
        staging.mkdir()
        image.populate(staging, variant)
        dest = tmp / f"{variant}.img"
        image.create_image(dest, staging, size)
        return dest

    def test_per_file_hashes_list_every_regular_file(self):
        import hashlib
        from mun_card.source import DebugfsSource
        img = self.build("valid")
        source = DebugfsSource(img, image.find_tool("debugfs"))
        files = dict(source.walk())
        self.assertEqual(set(files), {MANIFEST, "cover.png", "content/README.txt", "content/hello.txt", "content/assets/palette.txt"})
        self.assertEqual(files["content/hello.txt"], len("hola desde la tarjeta\n"))
        digest = hashlib.sha256(source.read("content/hello.txt", files["content/hello.txt"])[:files["content/hello.txt"]]).hexdigest()
        self.assertEqual(digest, hashlib.sha256(b"hola desde la tarjeta\n").hexdigest())
        # The CLI form, with saves/ ignored the way the lab compares before/after play.
        from mun_card import cli
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["hash", str(img), "--files", "--ignore", "saves"])
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 5); self.assertTrue(all(len(l.split("  ")[0]) == 64 for l in lines))

    def test_full_variant_leaves_no_free_block_and_still_validates(self):
        for size in (64, None):
            with self.subTest(size=size):
                img = self.build("full", size=size)
                self.assertGreater(image.fill_to_capacity(img), 0, "mke2fs leaves a margin; debugfs takes it")
                dumpe2fs = image.find_tool("dumpe2fs")
                text = subprocess.run([dumpe2fs, "-h", str(img)], capture_output=True, text=True).stdout
                free = next(int(l.split(":")[1]) for l in text.splitlines() if l.startswith("Free blocks:"))
                self.assertEqual(free, 0, "a save of any size must hit ENOSPC on this card, the fitted one too")
                info = validate_card(DebugfsSource(img, image.find_tool("debugfs")))
                self.assertEqual(info.kind, "test")

    def test_full_variant_that_could_not_fill_the_image_says_so(self):
        img = self.build("full", size=64)
        # A debugfs that allocates nothing and still exits 0, as debugfs does when it cannot allocate.
        idle = img.parent / "debugfs"
        idle.write_text("#!/bin/sh\nexit 0\n")
        idle.chmod(0o755)
        real = image.find_tool
        with unittest.mock.patch.object(image, "find_tool", lambda name: str(idle) if name == "debugfs" else real(name)):
            with self.assertRaises(CardError) as caught:
                image.fill_to_capacity(img)
        self.assertEqual(caught.exception.code, "image_size")
        self.assertIn("bloques libres", caught.exception.detail)

    def test_valid_image_is_clean_ext4_and_inspects_unchanged(self):
        dest = self.build("valid")
        before = image.sha256_file(dest)
        fs = ext4.check_mountable(dest)
        self.assertTrue(fs["magic_ok"] and fs["clean"] and not fs["needs_recovery"])
        self.assertEqual(fs["label"], image.CARD_LABEL_PREFIX)
        info = validate_card(DebugfsSource(dest, image.find_tool("debugfs")))
        self.assertEqual(info.id, "mun.testcard")
        self.assertEqual(image.sha256_file(dest), before, "inspection must not modify the image")

    def test_debugfs_source_matches_directory_source_on_defects(self):
        for variant in ("symlink", "missing-file", "cover-too-big", "bad-toml"):
            dest = self.build(variant)
            with self.assertRaises(CardError, msg=variant) as ctx:
                validate_card(DebugfsSource(dest, image.find_tool("debugfs")))
            self.assertEqual(ctx.exception.code,
                             {"symlink": "path_symlink", "missing-file": "path_missing",
                              "cover-too-big": "cover_too_large", "bad-toml": "manifest_syntax"}[variant])

    def test_reproducible_build(self):
        a, b = self.build("valid"), self.build("valid")
        self.assertEqual(image.sha256_file(a), image.sha256_file(b))

    def test_reproducible_build_in_different_seconds(self):
        # A staged file's ctime is when it last changed, and no call sets it
        # back. Staging the second tree in a later second makes any time the
        # image takes from the staging tree or the clock, instead of the
        # fixed epoch, show up as a difference.
        first = self.build("valid")
        staged = [first.parent / "stage", *(first.parent / "stage").rglob("*")]
        last_change = max(os.lstat(path).st_ctime for path in staged)
        time.sleep(max(0.0, int(last_change) + 1.05 - time.time()))
        second = self.build("valid")
        restaged = [second.parent / "stage", *(second.parent / "stage").rglob("*")]
        self.assertGreater(int(min(os.lstat(path).st_ctime for path in restaged)), int(last_change),
                           "the two trees must be staged in different seconds")
        self.assertEqual(image.sha256_file(first), image.sha256_file(second))

    def test_the_same_card_built_in_another_language_is_the_same_image(self):
        # dumpe2fs translates each group's rows, "Free inodes:" among them,
        # but not the superblock summary. The image must not depend on the
        # language the host speaks.
        reference = self.build("valid")
        spanish = self.translating_environment(reference)
        with unittest.mock.patch.dict(os.environ, spanish):
            in_spanish = self.build("valid")
        with unittest.mock.patch.dict(os.environ, {"LC_ALL": "C", "LANGUAGE": "C"}):
            in_c = self.build("valid")
        self.assertEqual(image.sha256_file(in_spanish), image.sha256_file(in_c))
        self.assertEqual(image.sha256_file(in_spanish), image.sha256_file(reference))

    def translating_environment(self, card: Path) -> dict:
        """An environment in which this host's dumpe2fs prints Spanish, or a skip."""
        dumpe2fs = image.find_tool("dumpe2fs")

        def report(env):
            return subprocess.run([dumpe2fs, str(card)], capture_output=True, text=True,
                                  env=dict(os.environ, **env)).stdout

        self.assertIn("\n  Free inodes:", report({"LC_ALL": "C", "LANGUAGE": "C"}))
        for env in ({"LC_ALL": "es_ES.UTF-8", "LANG": "es_ES.UTF-8", "LANGUAGE": "es"},
                    {"LC_ALL": "C.UTF-8", "LANGUAGE": "es"}):
            if "\n  Free inodes:" not in report(env):
                return env
        self.skipTest("this host's dumpe2fs prints no Spanish (no Spanish locale or translations)")

    def test_an_inode_map_that_cannot_be_read_is_refused_not_taken_as_empty(self):
        # What dumpe2fs prints for one group, in English and in Spanish; the
        # superblock summary is English in both.
        summary = "Inode count:              2048\nFree inodes:              2028\nFirst inode:              11\n\n"
        english = (summary + "Group 0: (Blocks 1-8191) csum 0x39e7\n"
                   "  6530 free blocks, 2028 free inodes, 5 directories, 2028 unused inodes\n"
                   "  Free blocks: 1662-8191\n  Free inodes: 21-2048\n")
        spanish = (summary + "Grupo 0: (Bloques 1-8191) csum 0x39e7\n"
                   "  6530 bloques libres, 2028 nodos-i libres, 5 directorios, 2028 nodos-i sin usar\n"
                   "  Bloques libres: 1662-8191\n  Nodos-i libres: 21-2048\n")
        self.assertEqual(image.allocated_inodes(english), list(range(11, 21)))
        # Rows it does not recognise, or a group's row missing, must not read
        # as "no inode free": every free inode would become a target.
        two_groups = english.replace("Inode count:              2048", "Inode count:              4096").replace(
            "Free inodes:              2028", "Free inodes:              4076")
        for report in (spanish, two_groups, two_groups + "Group 1: (Blocks 8193-16383)\n  Free inodes: 2049-4095\n"):
            with self.assertRaises(CardError) as ctx:
                image.allocated_inodes(report)
            self.assertEqual(ctx.exception.code, "dumpe2fs_failed")
        complete = two_groups + "Group 1: (Blocks 8193-16383)\n  Free inodes: 2049-4096\n"
        self.assertEqual(image.allocated_inodes(complete), list(range(11, 21)))

    def test_a_debugfs_complaint_fails_the_build_and_leaves_no_image(self):
        # debugfs exits 0 when one of its requests fails; what it prints on
        # stderr besides its version line is the only sign.
        tmp = Path(tempfile.mkdtemp(prefix="cardimg-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        fake = tmp / "debugfs"
        fake.write_text('#!/bin/sh\necho "debugfs 1.47.0 (5-Feb-2023)" >&2\n'
                        'echo "<13>: File not found by ext2_lookup" >&2\n')
        fake.chmod(0o755)
        staging = tmp / "stage"
        staging.mkdir()
        image.populate(staging, "valid")
        real = image.find_tool
        with unittest.mock.patch.object(image, "find_tool", lambda name: str(fake) if name == "debugfs" else real(name)):
            with self.assertRaises(CardError) as ctx:
                image.create_image(tmp / "x.img", staging, 8)
        self.assertEqual(ctx.exception.code, "debugfs_failed")
        self.assertIn("File not found", ctx.exception.detail)
        self.assertEqual(sorted(path.name for path in tmp.iterdir()), ["debugfs", "stage"])

    def test_non_ext4_and_recovery_flag_are_rejected(self):
        tmp = Path(tempfile.mkdtemp(prefix="cardimg-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        raw = tmp / "raw.img"
        raw.write_bytes(b"\0" * (4 * 1024 * 1024))
        with self.assertRaises(CardError) as ctx:
            ext4.check_mountable(raw)
        self.assertEqual(ctx.exception.code, "image_not_ext4")
        dest = self.build("valid")
        # Set the needs_recovery incompat bit as an unclean shutdown would leave it.
        with open(dest, "r+b") as handle:
            handle.seek(1024 + 0x60)
            flags = int.from_bytes(handle.read(4), "little") | ext4.INCOMPAT_RECOVER
            handle.seek(1024 + 0x60)
            handle.write(flags.to_bytes(4, "little"))
        with self.assertRaises(CardError) as ctx:
            ext4.check_mountable(dest)
        self.assertEqual(ctx.exception.code, "image_needs_recovery")

    def test_partitioned_image_is_rejected(self):
        tmp = Path(tempfile.mkdtemp(prefix="cardimg-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        disk = tmp / "disk.img"
        data = bytearray(4 * 1024 * 1024)
        data[446:462] = bytes([0x00, 0x20, 0x21, 0x00, 0x83, 0x2A, 0x2B, 0x00, 0x00, 0x08, 0x00, 0x00, 0x00, 0x18, 0x00, 0x00])
        data[510:512] = b"\x55\xaa"
        disk.write_bytes(bytes(data))
        with self.assertRaises(CardError) as ctx:
            ext4.check_mountable(disk)
        self.assertEqual(ctx.exception.code, "image_partitioned")

    def test_cli_inspect_exit_codes(self):
        valid, broken = self.build("valid"), self.build("bad-schema")
        tool = ROOT / "tools" / "mun-card" / "mun-card"
        self.assertEqual(subprocess.run([sys.executable, str(tool), "inspect", str(valid)], capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, str(tool), "inspect", str(broken)], capture_output=True).returncode, 2)


class NamingGenerationTests(unittest.TestCase):
    """Naming generations: the manifest's name tells the two apart."""

    def staged(self, naming="mun", variant="valid") -> Path:
        tmp = Path(tempfile.mkdtemp(prefix="card-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        staging = tmp / "card"; staging.mkdir()
        image.populate(staging, variant, naming=naming)
        return staging

    def test_both_generations_validate_and_say_which_they_are(self):
        for naming, name in (("mun", "mun.toml"), ("earlier", "neptune.toml")):
            with self.subTest(naming=naming):
                staging = self.staged(naming)
                self.assertEqual(sorted(p.name for p in staging.glob("*.toml")), [name])
                self.assertEqual(validate_card(DirectorySource(staging)).naming, naming)

    def test_both_names_at_the_root_are_refused_whatever_either_holds(self):
        for other in ("same text", "broken", "symlink", "directory"):
            with self.subTest(other=other):
                staging = self.staged("mun")
                earlier = staging / "neptune.toml"
                if other == "same text":
                    earlier.write_text((staging / MANIFEST).read_text())
                elif other == "broken":
                    earlier.write_text("[card\n")
                elif other == "symlink":
                    os.symlink("/etc/hostname", earlier)
                else:
                    earlier.mkdir()
                with self.assertRaises(CardError) as ctx:
                    validate_card(DirectorySource(staging))
                self.assertEqual(ctx.exception.code, "manifest_ambiguous")
        with self.assertRaises(CardError) as ctx:
            validate_card(DirectorySource(self.staged("mun", "ambiguous-manifest")))
        self.assertEqual(ctx.exception.code, "manifest_ambiguous")

    def test_the_save_format_follows_the_generation(self):
        from mun_card.validate import save_format
        self.assertEqual(save_format({"naming": "mun"}), "mun-save/1")
        self.assertEqual(save_format({"naming": "earlier"}), "neptune-save/1")
        self.assertEqual(save_format({}), "neptune-save/1", "a card described without a naming generation")

    @unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
    def test_new_cards_have_mun_names_unless_asked_for_the_earlier_ones(self):
        from mun_card import cli
        with tempfile.TemporaryDirectory() as tmp:
            for args, name in (([], "mun.toml"), (["--earlier-names"], "neptune.toml")):
                img = Path(tmp) / f"x{len(args)}.img"
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(["create", str(img), "--size", "8"] + args), 0)
                source = DebugfsSource(img, image.find_tool("debugfs"))
                self.assertIsNotNone(source.stat(name), args)
                self.assertEqual(validate_card(source).naming, "mun" if not args else "earlier")


@unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
class ConvertTests(unittest.TestCase):
    """mun-card convert (docs/game-cards.md): a verified copy with MUN names; the source never changes."""

    COMPATIBLE = b"\x7fELF built with MUN_%s NEPTUNE_%s mun-save/1 neptune-save/1"

    def setUp(self):
        from mun_card import convert
        self.convert = convert
        self.base = Path(tempfile.mkdtemp(prefix="convert-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = self.base / "gamecards"; self.root.mkdir()

    def envelope(self, n, fmt="neptune-save/1", game="mun.collect", **extra):
        return (json.dumps({"format": fmt, "game": game, "content_version": "0.1.0", "schema": 1,
                            "payload": {"n": n}, **extra}, ensure_ascii=False) + "\n").encode()

    def card(self, name="old", naming="earlier", saves=None, executable=None, variant="game", extra=None, prepare=None):
        game = self.base / "mun-collect"; game.write_bytes(executable if executable is not None else self.COMPATIBLE)
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp) / "c"; staging.mkdir()
            image.populate(staging, variant, "Prueba", game if variant.startswith("game") else None, naming=naming)
            save_dir = staging / "saves" / "mun.collect"
            for file_name, data in (saves if saves is not None else {"save.json": self.envelope(3),
                                                                     "save.json.prev": self.envelope(2)}).items():
                save_dir.mkdir(parents=True, exist_ok=True)
                (save_dir / file_name).write_bytes(data)
            for relative, data in (extra or {}).items():
                (staging / relative).parent.mkdir(parents=True, exist_ok=True)
                (staging / relative).write_bytes(data)
            if prepare:
                prepare(staging)
            image.create_image(self.root / f"{name}.img", staging, 8)
        return self.root / f"{name}.img"

    def directory_card(self, name, document):
        """An earlier-generation card with directory saves whose save.json holds `document`."""
        game = self.base / "sample"; game.write_bytes(b"\x7fELF /run/mun/card/content")
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp) / "c"; staging.mkdir()
            image.populate(staging, "game-gl", "Sample", game, naming="earlier",
                           saves={"directory": ".Sample/save", "units": ["*.sav"], "checks": ["zlib-xml"],
                                  "max_bytes": 4096})
            card_id = validate_card(DirectorySource(staging)).id
            (staging / "saves" / card_id).mkdir(parents=True)
            raw = document(card_id) if callable(document) else document
            (staging / "saves" / card_id / "save.json").write_bytes(raw)
            image.create_image(self.root / f"{name}.img", staging, 8)
        return self.root / f"{name}.img"

    def files_document(self, card_id, files, **over):
        import base64, hashlib
        document = {"format": "neptune-save/1", "game": card_id, "schema": 1, "payload_kind": "files",
                    "payload": {"files": [{"path": n, "size": len(d), "sha256": hashlib.sha256(d).hexdigest(),
                                           "data": base64.b64encode(d).decode()} for n, d in files.items()]}}
        document.update(over)
        for key in [k for k, v in over.items() if v is None]:
            del document[key]
        return (json.dumps(document) + "\n").encode()

    def run_convert(self, source, name="new", stated=True):
        return self.convert.convert(source, self.root / f"{name}.img", self.root, stated)

    def files(self, img):
        source = DebugfsSource(img, image.find_tool("debugfs"))
        return {relative: source.read(relative, size)[:size] for relative, size in source.walk()}

    def assert_nothing_left(self, source, before):
        self.assertEqual(image.sha256_file(source), before, "the source never changes")
        self.assertFalse((self.root / "new.img").exists())
        self.assertFalse([p for p in self.root.iterdir() if ".converting-" in p.name], "no temporary file left")
        registry = json.loads((self.root / "attached.json").read_text()) if (self.root / "attached.json").exists() else {}
        self.assertEqual(registry, {}, "the reservation is released")

    def test_only_the_manifest_name_and_the_save_formats_change(self):
        source = self.card(extra={"saves/mun.collect/save.json.damaged-20260101T000000Z": b"not json {",
                                  "saves/other.game/save.json": self.envelope(9, game="other.game")})
        before = image.sha256_file(source)
        result = self.run_convert(source)
        self.assertEqual(image.sha256_file(source), before)
        self.assertEqual(result["saves_converted"], ["save.json", "save.json.prev"])
        old, new = self.files(source), self.files(self.root / "new.img")
        self.assertEqual(new.pop("mun.toml"), old.pop("neptune.toml"), "renamed with identical bytes")
        for name, n in (("save.json", 3), ("save.json.prev", 2)):
            path = f"saves/mun.collect/{name}"
            self.assertEqual(json.loads(new.pop(path)), dict(json.loads(old.pop(path)), format="mun-save/1"))
            self.assertEqual(json.loads(self.files(self.root / "new.img")[path])["payload"], {"n": n})
        self.assertEqual(new, old, "every other file byte-identical, damaged saves and other games' saves included")
        self.assertEqual(validate_card(DebugfsSource(self.root / "new.img", image.find_tool("debugfs"))).naming, "mun")
        self.assertEqual(result["game_compatibility"], "declared, not verified")
        self.assertEqual(json.loads((self.root / "attached.json").read_text()), {})

    def test_a_directory_save_card_converts_with_its_payload_intact(self):
        import base64, hashlib
        data = b"x" * 100
        payload = {"files": [{"path": "save-0000.sav", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                              "data": base64.b64encode(data).decode()}]}
        doc = lambda p: (json.dumps({"format": "neptune-save/1", "game": "mun.sample", "schema": 1,
                                     "payload_kind": "files", "payload": p}) + "\n").encode()
        game = self.base / "sample"; game.write_bytes(b"\x7fELF /run/mun/card/content")
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp) / "c"; staging.mkdir()
            image.populate(staging, "game-gl", "Sample", game, naming="earlier",
                           saves={"directory": ".Sample/save", "units": ["*.sav"], "checks": ["any"], "max_bytes": 4096})
            info = validate_card(DirectorySource(staging))
            (staging / "saves" / info.id).mkdir(parents=True)
            (staging / "saves" / info.id / "save.json").write_bytes(doc(payload))
            image.create_image(self.root / "aq.img", staging, 8)
        result = self.run_convert(self.root / "aq.img")
        self.assertEqual(result["saves_converted"], ["save.json"])
        # A damaged payload is recovered on another copy first, never carried.
        bad = dict(payload, files=[dict(payload["files"][0], sha256="0" * 64)])
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp) / "c"; staging.mkdir()
            image.populate(staging, "game-gl", "Sample", game, naming="earlier",
                           saves={"directory": ".Sample/save", "units": ["*.sav"], "checks": ["any"], "max_bytes": 4096})
            (staging / "saves" / info.id).mkdir(parents=True)
            (staging / "saves" / info.id / "save.json").write_bytes(doc(bad))
            image.create_image(self.root / "aqbad.img", staging, 8)
        with self.assertRaises(CardError) as ctx:
            self.run_convert(self.root / "aqbad.img", "aqbadnew")
        self.assertEqual(ctx.exception.code, "save_damaged")

    def test_refusals_leave_the_source_as_it_was_and_no_destination(self):
        cases = {
            "damaged save.json": (lambda: self.card(saves={"save.json": b"not json"}), "save_damaged"),
            "damaged save.json.prev": (lambda: self.card(saves={"save.json": self.envelope(1), "save.json.prev": b"{"}), "save_damaged"),
            "save of the other generation": (lambda: self.card(saves={"save.json": self.envelope(1, "mun-save/1")}), "save_damaged"),
            "another game's save in the card's place": (lambda: self.card(saves={"save.json": self.envelope(1, game="x.y")}), "save_damaged"),
            "already MUN names": (lambda: self.card(naming="mun"), "already_mun"),
            "invalid card": (lambda: self.card(variant="bad-arch", saves={}), "arch_unsupported"),
            "reads only neptune-save/1": (lambda: self.card(executable=b"\x7fELF MUN_%s neptune-save/1"), "game_earlier_only"),
            "reads only NEPTUNE_": (lambda: self.card(executable=b"\x7fELF NEPTUNE_%s mun-save/1"), "game_earlier_only"),
            "content only at /run/neptune/card": (lambda: self.card(executable=b"\x7fELF MUN_ mun-save/1 /run/neptune/card/content"),
                                                  "game_earlier_only"),
        }
        for what, (make, code) in cases.items():
            with self.subTest(what):
                for leftover in self.root.iterdir():
                    leftover.unlink()
                source = make(); before = image.sha256_file(source)
                with self.assertRaises(CardError) as ctx:
                    self.run_convert(source)
                self.assertEqual(ctx.exception.code, code)
                self.assert_nothing_left(source, before)

    # Review of the implementation, R1: what a save is, and whether it exists,
    # is decided from the image, never from the host extraction.

    def test_a_special_file_where_a_save_would_be_is_not_an_absent_save(self):
        for name in ("save.json", "save.json.prev"):
            with self.subTest(name=name):
                for leftover in self.root.iterdir():
                    leftover.unlink()
                def fifo(staging, name=name):
                    save_dir = staging / "saves" / "mun.collect"
                    save_dir.mkdir(parents=True, exist_ok=True)
                    os.mkfifo(save_dir / name)
                saves = {"save.json": self.envelope(3)} if name == "save.json.prev" else {}
                source = self.card(saves=saves, prepare=fifo); before = image.sha256_file(source)
                self.assertEqual(DebugfsSource(source, image.find_tool("debugfs")).stat(f"saves/mun.collect/{name}").kind, "other")
                with self.assertRaises(CardError) as ctx:
                    self.run_convert(source)
                self.assertEqual(ctx.exception.code, "special_file")
                self.assert_nothing_left(source, before)

    def test_a_special_file_anywhere_on_the_card_is_refused(self):
        source = self.card(prepare=lambda staging: os.mkfifo(staging / "content" / "pipe")); before = image.sha256_file(source)
        with self.assertRaises(CardError) as ctx:
            self.run_convert(source)
        self.assertEqual((ctx.exception.code, ctx.exception.detail), ("special_file", "content/pipe"))
        self.assert_nothing_left(source, before)

    def test_a_link_in_the_save_path_is_refused_before_any_host_file_is_read(self):
        host = self.base / "host-sentinel"; host.mkdir()
        sentinel = self.envelope(9); (host / "save.json").write_bytes(sentinel)
        def link(staging):
            (staging / "saves").mkdir(exist_ok=True)
            (staging / "saves" / "mun.collect").symlink_to(host, target_is_directory=True)
        source = self.card(saves={}, prepare=link); before = image.sha256_file(source)
        reads, real_read, real_open = [], Path.read_bytes, os.open
        def observed_read(path):
            if Path(path).resolve() == (host / "save.json").resolve():
                reads.append(str(path))
            return real_read(path)
        def observed_open(path, *args, **kwargs):
            if Path(path).resolve() == (host / "save.json").resolve():
                reads.append(str(path))
            return real_open(path, *args, **kwargs)
        with unittest.mock.patch.object(Path, "read_bytes", observed_read), \
                unittest.mock.patch.object(os, "open", observed_open):
            with self.assertRaises(CardError) as ctx:
                self.run_convert(source)
        self.assertEqual(ctx.exception.code, "save_damaged")
        self.assertEqual(reads, [], "the card's link never leads to a read on the host")
        self.assertEqual((host / "save.json").read_bytes(), sentinel)
        self.assert_nothing_left(source, before)

    # R2: a save is carried only if the console would restore it.

    def test_a_save_the_console_would_not_restore_is_refused(self):
        slot = zlib.compress(b"<Save a='1'/>")
        cases = {
            "directory save without its kind": lambda cid: self.files_document(cid, {"a.sav": slot}, payload_kind=None),
            "directory save without its kind, broken files": lambda cid: (json.dumps(
                {"format": "neptune-save/1", "game": cid, "schema": 1, "payload": {"files": "broken"}}) + "\n").encode(),
            "directory save of another schema": lambda cid: self.files_document(cid, {"a.sav": slot}, schema=99),
            "a file that is not a declared unit": lambda cid: self.files_document(cid, {"a.zsc": slot}),
            "a unit that fails its check": lambda cid: self.files_document(cid, {"a.sav": b"not zlib"}),
        }
        for what, document in cases.items():
            with self.subTest(what):
                for leftover in self.root.iterdir():
                    leftover.unlink()
                source = self.directory_card("old", document); before = image.sha256_file(source)
                with self.assertRaises(CardError) as ctx:
                    self.run_convert(source)
                self.assertEqual(ctx.exception.code, "save_damaged")
                self.assert_nothing_left(source, before)
        for leftover in self.root.iterdir():
            leftover.unlink()
        self.run_convert(self.directory_card("old", lambda cid: self.files_document(cid, {"a.sav": slot})))
        self.assertTrue((self.root / "new.img").exists(), "the valid directory save still converts")
        single = {
            "a files kind on a single-object card": self.envelope(1, payload_kind="files"),
            "a schema that is not a save schema": self.envelope(1, schema=0),
            "a payload that is not an object": (json.dumps({"format": "neptune-save/1", "game": "mun.collect",
                                                            "schema": 1, "payload": [1, 2]}) + "\n").encode(),
        }
        for what, raw in single.items():
            with self.subTest(what):
                for leftover in self.root.iterdir():
                    leftover.unlink()
                source = self.card(saves={"save.json": raw}); before = image.sha256_file(source)
                with self.assertRaises(CardError) as ctx:
                    self.run_convert(source)
                self.assertEqual(ctx.exception.code, "save_damaged")
                self.assert_nothing_left(source, before)

    def test_without_the_statement_nothing_is_converted(self):
        source = self.card(); before = image.sha256_file(source)
        with self.assertRaises(CardError) as ctx:
            self.run_convert(source, stated=False)
        self.assertEqual(ctx.exception.code, "compatibility_unstated")
        self.assert_nothing_left(source, before)

    def test_an_existing_destination_or_an_unclean_source_is_refused(self):
        source = self.card(); before = image.sha256_file(source)
        (self.root / "new.img").write_bytes(b"someone else's card")
        with self.assertRaises(CardError) as ctx:
            self.run_convert(source)
        self.assertEqual(ctx.exception.code, "image_exists")
        self.assertEqual((self.root / "new.img").read_bytes(), b"someone else's card")
        (self.root / "new.img").unlink()
        unclean = self.root / "unclean.img"; shutil.copyfile(source, unclean)
        with open(unclean, "r+b") as handle:          # mark the filesystem as having errors
            handle.seek(ext4.SUPERBLOCK_OFFSET + 0x3A); state = int.from_bytes(handle.read(2), "little")
            handle.seek(ext4.SUPERBLOCK_OFFSET + 0x3A); handle.write((state | ext4.STATE_ERRORS).to_bytes(2, "little"))
        unclean_before = image.sha256_file(unclean)
        with self.assertRaises(CardError) as ctx:
            self.run_convert(unclean)
        self.assertEqual(ctx.exception.code, "image_has_errors")
        self.assertEqual(image.sha256_file(unclean), unclean_before, "never repaired")
        with self.assertRaises(CardError) as ctx:
            self.convert.convert(source, self.base / "elsewhere.img", self.root, True)
        self.assertEqual(ctx.exception.code, "image_path")
        self.assertEqual(image.sha256_file(source), before)

    def test_a_card_held_by_a_console_is_refused(self):
        source = self.card(); before = image.sha256_file(source)
        (self.root / "attached.json").write_text(json.dumps({"old": {"instance": "a", "pid": os.getppid()}}))
        with self.assertRaises(CardError) as ctx:
            self.run_convert(source)
        self.assertEqual(ctx.exception.code, "card_in_use")
        self.assertEqual(json.loads((self.root / "attached.json").read_text()), {"old": {"instance": "a", "pid": os.getppid()}})
        self.assertEqual(image.sha256_file(source), before)
        (self.root / "attached.json").write_text(json.dumps({"old": {"instance": "a", "pid": 2 ** 22 + 7}}))
        self.run_convert(source)                        # a dead holder is stale, as for the lab tool
        self.assertTrue((self.root / "new.img").exists())

    def test_an_attach_during_the_conversion_is_refused(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("munvm_for_convert", ROOT / "vm" / "munvm.py")
        vm = importlib.util.module_from_spec(spec); spec.loader.exec_module(vm)
        vm.ATTACH_REGISTRY = self.root / "attached.json"
        vm.INSTANCE = "a"
        vm.read_pid = lambda: os.getpid() + 1
        # The reservation's pid is this test's own process, standing in for
        # the run of mun-card that holds it.
        from unittest.mock import patch as patch_host
        stand_in = patch_host.object(vm.host, "process_command", lambda host, pid: "python3 ./mun card convert old new")
        stand_in.start()
        self.addCleanup(stand_in.stop)
        refused = []
        original = self.convert._eligibility
        def attach_meanwhile(*args, **kwargs):
            for name in ("old", "new"):
                with self.assertRaises(vm.LabError) as ctx:
                    vm.registry_claim(name)
                refused.append(str(ctx.exception))
            return original(*args, **kwargs)
        source = self.card()
        with unittest.mock.patch.object(self.convert, "_eligibility", attach_meanwhile):
            self.run_convert(source)
        self.assertEqual(len(refused), 2)
        self.assertTrue(all("reserved by a card conversion" in message for message in refused), refused)
        vm.registry_claim("old")                        # afterwards the card can be attached again
        self.assertEqual(json.loads((self.root / "attached.json").read_text())["old"]["instance"], "a")

    def test_a_failure_while_copying_or_verifying_leaves_nothing(self):
        failures = {
            "copy": ("shutil.copyfile", OSError("disk full")),
            "verification": ("_tree", CardError("convert_failed", "simulated")),
        }
        for what, (target, error) in failures.items():
            with self.subTest(what):
                for leftover in self.root.iterdir():
                    leftover.unlink()
                source = self.card(); before = image.sha256_file(source)
                if target.startswith("shutil."):
                    patcher = unittest.mock.patch.object(self.convert.shutil, "copyfile", side_effect=error)
                else:
                    patcher = unittest.mock.patch.object(self.convert, target, side_effect=error)
                with patcher, self.assertRaises(type(error)):
                    self.run_convert(source)
                self.assert_nothing_left(source, before)

    def test_a_destination_that_appears_meanwhile_is_not_replaced(self):
        source = self.card(); before = image.sha256_file(source)
        original = self.convert._convert_reserved
        def racing(*args, **kwargs):
            result = original(*args, **kwargs)
            (self.root / "new.img").write_bytes(b"appeared")
            return result
        with unittest.mock.patch.object(self.convert, "_convert_reserved", racing):
            with self.assertRaises(CardError) as ctx:
                self.run_convert(source)
        self.assertEqual(ctx.exception.code, "image_exists")
        self.assertEqual((self.root / "new.img").read_bytes(), b"appeared")
        self.assertEqual(image.sha256_file(source), before)
        self.assertFalse([p for p in self.root.iterdir() if ".converting-" in p.name])


@unittest.skipUnless(have_e2fsprogs(), "e2fsprogs (mke2fs, debugfs) not installed")
class GamePackageWriterTests(unittest.TestCase):
    """`mun-card create` writes a game package, NAME.mun, as the file it names (mun_card.package); a bare name
    and an explicit `.img` keep the laboratory's paths; a package that is not there never stands for a lab
    image. Expected values: the package rule, and the edition of the same inputs written as an `.img`."""

    def setUp(self):
        from mun_card import cli
        self.cli = cli
        self.tmp = Path(tempfile.mkdtemp(prefix="card pkg "))   # spaces around the name: only the base name is checked
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lab = self.tmp / "lab"
        self.lab.mkdir()
        patcher = unittest.mock.patch.object(cli, "CARD_ROOT", self.lab)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.game = self.tmp / "sample"
        self.game.write_bytes(b"\x7fELF sample")
        here = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, here)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def create(self, target, *extra):
        return self.run_cli("create", target, "--variant", "game-gl", "--game", str(self.game), *extra)[0]

    def inspected(self, target):
        code, out, _ = self.run_cli("inspect", target, "--json")
        self.assertEqual(code, 0, target)
        return json.loads(out)

    def test_every_spelling_of_a_package_target_is_the_file_it_names_and_the_same_game(self):
        (self.tmp / "deep dir").mkdir()
        targets = {"bare.mun": self.tmp / "bare.mun", "./dot.mun": self.tmp / "dot.mun",
                   str(self.tmp / "deep dir" / "abs.mun"): self.tmp / "deep dir" / "abs.mun"}
        self.assertEqual(self.create("./control.img"), 0)
        control = self.inspected("./control.img")
        for target, path in targets.items():
            self.assertEqual(self.create(target), 0, target)
            self.assertTrue(path.is_file(), target)
            report = self.inspected(str(path))
            self.assertTrue(report["valid"], target)
            self.assertEqual((report["card"]["kind"], report["card"]["runnable"], report["card"]["entry"]),
                             (control["card"]["kind"], control["card"]["runnable"], control["card"]["entry"]))
            self.assertEqual(report["card"]["kind"], "game")
            self.assertTrue(report["card"]["runnable"])
            self.assertEqual(report["edition"], control["edition"], "the same inputs give the same edition under any name")
        self.assertEqual(sorted(p.name for p in self.lab.iterdir()), [], "no laboratory image was made for a package")
        self.assertEqual(sorted(p.name for p in self.tmp.glob("*.part")), [], "no partial file is left")

    def test_a_bare_name_and_an_explicit_img_keep_the_laboratory_paths(self):
        self.assertEqual(self.create("labcard"), 0)
        self.assertTrue((self.lab / "labcard.img").is_file())
        self.assertEqual(self.create("./here.img"), 0)
        self.assertTrue((self.tmp / "here.img").is_file())

    def test_a_package_that_is_not_there_never_stands_for_a_laboratory_image(self):
        self.assertEqual(self.create(str(self.lab / "missing.mun.img")), 0)    # what a bare "missing.mun" made before
        code, _, err = self.run_cli("inspect", "missing.mun", "--json")
        self.assertNotEqual(code, 0)
        self.assertIn("image_missing", err)
        self.assertTrue(self.inspected(str(self.lab / "missing.mun.img"))["valid"], "the old lab image stays addressable")

    def test_a_package_name_the_rule_refuses_is_refused_before_anything_is_written(self):
        for name in ("_demo.mun", "niño.mun", "a" * 121 + ".mun"):
            code, _, err = self.run_cli("create", name, "--variant", "game-gl", "--game", str(self.game))
            self.assertNotEqual(code, 0, name)
            self.assertIn("name_invalid", err, name)
            self.assertFalse((self.tmp / name).exists(), name)
        self.assertIn("demo.mun", self.run_cli("create", "_demo.mun", "--variant", "game-gl", "--game", str(self.game))[2])

    def test_a_package_ending_in_capitals_is_refused_and_never_a_laboratory_image(self):
        code, _, err = self.run_cli("create", "tower.MUN", "--variant", "game-gl", "--game", str(self.game))
        self.assertNotEqual(code, 0)
        self.assertIn("name_invalid", err)
        self.assertIn("tower.mun", err)
        self.assertFalse((self.lab / "tower.MUN.img").exists())
        self.assertFalse((self.tmp / "tower.MUN").exists())

    def test_a_file_already_there_under_such_a_name_is_not_written_over_either(self):
        for name in ("_demo.mun", "niño.mundisk"):
            (self.tmp / name).write_bytes(b"left as it was")
            code, _, err = self.run_cli("create", name, "--variant", "game-gl", "--game", str(self.game), "--force")
            self.assertNotEqual(code, 0, name)
            self.assertIn("name_invalid", err, name)
            self.assertEqual((self.tmp / name).read_bytes(), b"left as it was", name)
        # Read, any file is what it is: a package's name is the rule for what is written.
        self.assertNotIn("name_invalid", self.run_cli("inspect", "_demo.mun", "--json")[2])

    def test_an_existing_package_is_replaced_only_with_force(self):
        self.assertEqual(self.create("keep.mun"), 0)
        self.assertNotEqual(self.create("keep.mun"), 0)
        self.assertEqual(self.create("keep.mun", "--force"), 0)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.name.startswith("keep")), ["keep.mun"])

    def test_the_writer_keeps_every_byte_that_makes_an_edition(self):
        # Expected editions: the writer before `.mun` (MUN OS f9fffdb, `./mun card create X.img` and the same with
        # `--variant game-gl --game sample`, `sample` holding b"\x7fELF sample"), read back with `inspect --json`.
        # The template's comments and the files it embeds are part of an edition: changing them gives every game
        # made from the same inputs a new edition; and the template's literals are the writer's substitution keys.
        self.assertEqual(self.run_cli("create", "test.mun")[0], 0)
        self.assertEqual(self.create("game.mun"), 0)
        self.assertEqual(self.inspected("test.mun")["edition"],
                         "6122be75388d0c16c27995153588fc4313b87e49519bf5cf16bba1245f67b3dd")
        game = self.inspected("game.mun")
        self.assertEqual(game["edition"], "bc645c05720e74cd5ff859716cf7b89ea370c3c7290c2696dac8e502dd95603f")
        self.assertEqual((game["card"]["kind"], game["card"]["runnable"], game["card"]["entry"]),
                         ("game", True, "content/sample"))

    def test_package_name_says_the_rule_the_console_reads(self):
        self.assertEqual(self.run_cli("package-name", "build/My Game 2.mun")[0], 0)
        code, out, _ = self.run_cli("package-name", "_demo.mun", "--json")
        self.assertEqual(code, 1)
        facts = json.loads(out)
        self.assertEqual((facts["name"], facts["valid"], facts["suggested"]), ("_demo.mun", False, "demo.mun"))
        self.assertEqual((facts["suffixes"], facts["written"], facts["stem_max"]), ([".mun", ".mundisk"], ".mun", 120))
        self.assertEqual(json.loads(self.run_cli("package-name", "old.mundisk", "--json")[1])["valid"], True)


if __name__ == "__main__":
    unittest.main()
