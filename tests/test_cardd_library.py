"""The console's library in mun-cardd (docs/library.md): package files found
and read, a package chosen as the active card, its saves in the console's
save store, and what leaves when a package or its medium does."""

import errno
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "services" / "mun-cardd"))
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

import cardd  # noqa: E402
import card_saves  # noqa: E402
import library  # noqa: E402
from mun_card.errors import CardError  # noqa: E402
from test_cardd import Harness, RealDirMounter, game_info  # noqa: E402
from test_cardd_saves import DIRECTORY, files_envelope  # noqa: E402

MEDIUM = "medium-" + __import__("hashlib").sha256(b"NPT-medium").hexdigest()[:8]
SD = "medium-" + __import__("hashlib").sha256(b"NPT-sd").hexdigest()[:8]
EDITION_A = "a" * 64
EDITION_B = "b" * 64


class LibraryHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="library-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        silenced = redirect_stdout(io.StringIO()); silenced.__enter__(); self.addCleanup(silenced.__exit__, None, None, None)
        self.console = self.tmp / "console"; self.console.mkdir()
        self.store = self.tmp / "saves"
        self.contents = {}                 # file name → (info, edition) the fake reader answers with
        self.loops = []
        self.start()
        for name, value in (("loop_attach", self.attach), ("loop_detach", self.loops.remove)):
            patcher = patch.object(cardd, name, value); patcher.start(); self.addCleanup(patcher.stop)
        # What the mount of a chosen package holds: the edition the library
        # listed, unless a test says the file changed in between.
        self.opened = None
        patcher = patch.object(cardd.card_edition, "of_mount", self.of_mount); patcher.start(); self.addCleanup(patcher.stop)
        self.active_info = game_info()

    def start(self):
        # The card service as it starts: nothing kept from before but what is on disk, the library's files and the
        # console's save store.
        self.h = Harness(mounter=RealDirMounter(self.tmp / "mounts"), validator=self.validate)
        self.manager = self.h.manager
        self.manager.save_store = self.store
        self.manager.library = library.Library(
            {"console": self.console}, {}, self.tmp / "export", self.read, self.h.pending.append,
            self.manager.publish_library, lambda message: None)

    def validate(self, mount):
        self.validated = getattr(self, "validated", 0) + 1
        return dict(self.active_info)

    def read(self, path):
        if path.name not in self.contents:
            raise CardError("manifest_missing", "Falta el manifiesto")
        info, edition = self.contents[path.name]
        return {"info": dict(info), "edition": edition}

    def of_mount(self, mount, manifest, root, entry, cover, check=lambda: None):
        if isinstance(self.opened, Exception):
            raise self.opened
        if self.opened:
            return self.opened
        card = next((c for c in self.manager.cards.values() if c.mount == str(mount)), None)
        return self.contents[card.package.path.name][1] if card is not None and card.package else EDITION_A

    def attach(self, path):
        node = f"/dev/loop{len(self.loops) + 7}"
        self.loops.append(node)
        return node

    def package(self, name, info=None, edition=EDITION_A, directory=None):
        self.contents[name] = (info or game_info(), edition)
        (directory or self.console).mkdir(parents=True, exist_ok=True)
        ((directory or self.console) / name).write_bytes(b"image")

    def scan(self):
        self.manager.library_scan()
        for _ in range(4):
            self.h.pump(0.1)

    def select(self, key):
        replies = []
        self.manager.select({"key": key}, replies.append)
        self.h.pump()
        return replies[0]

    def card(self):
        return next(iter(self.manager.cards.values()))


class ScanTests(LibraryHarness):
    def test_packages_are_found_read_and_published_with_their_four_names(self):
        self.package("hello.mundisk")
        self.scan()
        listed = self.manager.snapshot()["library"]["packages"]
        self.assertEqual([(p["key"], p["state"], p["id"], p["edition"], p["location"], p["trust"]) for p in listed],
                         [("console/hello.mundisk", "valid", "mun.collect", EDITION_A, "console", "local")])
        self.assertTrue(any(e["type"] == "library" for e in self.h.events))

    def test_only_regular_files_with_the_package_name_are_looked_at(self):
        self.package("hello.mundisk")
        (self.console / "notes.txt").write_text("x")
        (self.console / "..mundisk").write_text("x")
        (self.console / "._hello.mundisk").write_text("x")       # what a Mac leaves beside a copied file
        (self.console / "héllo.mundisk").write_text("x")
        os.symlink("/etc/passwd", self.console / "link.mundisk")
        (self.console / "dir.mundisk").mkdir()
        self.scan()
        self.package("My Game 2.mundisk", edition=EDITION_B)      # a name a person gives: spaces are fine
        self.scan()
        self.assertEqual(sorted(self.manager.library.packages), ["console/My Game 2.mundisk", "console/hello.mundisk"])

    def test_a_game_package_is_read_under_both_its_names_and_neither_hides_the_other(self):
        # mun_card.package: `.mun`, and `.mundisk` before it, read for good. Two names for the same bytes are two
        # copies of one edition (the interface groups them); nothing is renamed, merged or copied.
        self.package("alone.mun")
        self.package("older.mundisk", edition=EDITION_B)
        self.package("pair.mun")
        self.package("pair.mundisk")
        for ignored in ("pair.img", "pair.mun.img", "pair.MUN"):
            (self.console / ignored).write_text("x")
        self.scan()
        listed = {p["key"]: (p["state"], p["edition"]) for p in self.manager.snapshot()["library"]["packages"]}
        self.assertEqual(listed, {"console/alone.mun": ("valid", EDITION_A), "console/older.mundisk": ("valid", EDITION_B),
                                  "console/pair.mun": ("valid", EDITION_A), "console/pair.mundisk": ("valid", EDITION_A)})

    def test_a_package_name_the_rule_refuses_is_said_once_whatever_its_ending(self):
        said = []
        self.manager.library.log = said.append
        for name in ("_demo.mun", "-demo.mundisk", "niño.mun", "a" * 121 + ".mun", "TOWER.MUN"):
            (self.console / name).write_text("x")
        (self.console / "._demo.mun").write_text("x")             # what a Mac leaves: not said
        self.scan()
        self.scan()
        refused = sorted(line.split("'")[1] for line in said if "is not looked at" in line)
        self.assertEqual(refused, sorted(["_demo.mun", "-demo.mundisk", "niño.mun", "a" * 121 + ".mun", "TOWER.MUN"]))
        self.assertEqual(self.manager.library.packages, {})

    def test_the_limits_count_files_of_both_endings_and_say_what_they_leave_out(self):
        # MAX_PACKAGES a location and MAX_LIBRARY_PACKAGES in all, as before `.mun`: files are counted in name
        # order, whatever their ending; nothing is raised, merged or copied to make room.
        said = []
        self.manager.library.log = said.append
        per = library.MAX_PACKAGES
        for n in range(per):
            (self.console / ("G%03d%s" % (n, ".mun" if n % 2 else ".mundisk"))).write_bytes(b"image")
        found = self.manager.library._candidates("console", self.console)
        self.assertEqual(len(found), per)
        (self.console / "A000.mun").write_bytes(b"image")        # sorts first: the last one by name is left out
        found = self.manager.library._candidates("console", self.console)
        self.assertEqual(len(found), per)
        self.assertIn("A000.mun", found)
        self.assertNotIn("G%03d.mun" % (per - 1), found)
        self.assertTrue(any(f"more than {per} packages" in line for line in said))
        locations = {"console": self.console}
        for m in range(1, library.MAX_LIBRARY_PACKAGES // per + 1):
            where = self.tmp / f"m{m}"
            where.mkdir()
            for n in range(per):
                (where / ("H%03d.mun" % n)).write_bytes(b"image")
            locations[f"medium-0000000{m}"] = where
        self.manager.library.locations = locations
        self.manager.library.scan()
        self.assertEqual(len(self.manager.library.packages), library.MAX_LIBRARY_PACKAGES)
        self.assertTrue(any(f"more than {library.MAX_LIBRARY_PACKAGES} packages in all" in line for line in said))

    def test_a_file_that_is_no_card_is_listed_as_refused_and_cannot_be_chosen(self):
        (self.console / "broken.mundisk").write_bytes(b"x")
        self.scan()
        self.assertEqual(self.manager.library.packages["console/broken.mundisk"].error["code"], "manifest_missing")
        self.assertEqual(self.select("console/broken.mundisk")["error"]["code"], "package_unavailable")

    def test_a_file_that_changed_is_read_again_and_one_that_left_is_forgotten(self):
        self.package("hello.mundisk")
        self.scan()
        self.contents["hello.mundisk"] = (game_info(version="0.2.0"), EDITION_B)
        os.utime(self.console / "hello.mundisk", ns=(1, 1))
        self.scan()
        self.assertEqual(self.manager.library.packages["console/hello.mundisk"].edition, EDITION_B)
        (self.console / "hello.mundisk").unlink()
        self.scan()
        self.assertEqual(self.manager.library.packages, {})

    def test_two_copies_of_an_edition_keep_their_own_covers(self):
        # In one location they shared one PNG, named by location and edition:
        # taking one copy away deleted the cover the other still showed.
        cover = __import__("base64").b64encode(b"\x89PNG fake").decode()
        info = game_info(cover="cover.png", cover_data=cover)
        self.package("one.mundisk", info=info)
        self.package("two.mundisk", info=info)
        self.scan()
        export = self.tmp / "export"
        covers = {name: Path(p.cover) for name, p in ((p.path.name, p) for p in self.manager.library.packages.values())}
        self.assertNotEqual(covers["one.mundisk"], covers["two.mundisk"])
        self.assertTrue(all(path.read_bytes() == b"\x89PNG fake" for path in covers.values()))
        (self.console / "one.mundisk").unlink()
        self.scan()
        self.assertTrue(covers["two.mundisk"].exists(), "the copy that stays keeps its cover")
        self.assertEqual(self.manager.snapshot()["library"]["packages"][0]["cover"], str(covers["two.mundisk"]))
        self.assertEqual([p.name for p in export.iterdir()], [covers["two.mundisk"].name])
        (self.console / "two.mundisk").unlink()
        self.scan()
        self.assertEqual(list(export.iterdir()), [], "and the last copy's leaves with it")

    def test_a_cover_exported_again_after_a_restart_has_another_name(self):
        # The shell draws a cover's path once: with the same name after the
        # service came back, the covers it had drawn while the old files
        # were gone stayed blank until the shell itself was restarted.
        cover = __import__("base64").b64encode(b"\x89PNG fake").decode()
        self.package("one.mundisk", info=game_info(cover="cover.png", cover_data=cover))
        self.scan()
        first = Path(self.manager.library.packages["console/one.mundisk"].cover)
        # While the service runs the name stays: a scan that finds nothing
        # new leaves the row, and the picture the shell holds, as they are.
        self.scan()
        self.assertEqual(Path(self.manager.library.packages["console/one.mundisk"].cover), first)
        self.assertEqual(first.read_bytes(), b"\x89PNG fake")
        # The service again, as its start does it: the export emptied, the
        # same package read by another library.
        shutil.rmtree(self.tmp / "export")
        self.manager.library = library.Library(
            {"console": self.console}, {}, self.tmp / "export", self.read, self.h.pending.append,
            self.manager.publish_library, lambda message: None)
        self.scan()
        again = Path(self.manager.library.packages["console/one.mundisk"].cover)
        self.assertNotEqual(again.name, first.name)
        self.assertEqual(again.read_bytes(), b"\x89PNG fake")
        self.assertEqual([p.name for p in (self.tmp / "export").iterdir()], [again.name])

    def test_the_catalogue_alone_makes_an_edition_official(self):
        self.manager.library.catalogue = {EDITION_A: {"id": "mun.collect", "version": "0.1.0"},
                                          EDITION_B: {"id": "another.game", "version": "0.1.0"}}
        self.package("a.mundisk")
        self.package("b.mundisk", edition=EDITION_B)      # claims an id the catalogue does not give its edition
        self.scan()
        trust = {p.path.name: p.trust for p in self.manager.library.packages.values()}
        self.assertEqual(trust, {"a.mundisk": "official", "b.mundisk": "local"})


class NamespaceTests(unittest.TestCase):
    def test_two_local_packages_with_one_title_never_share_saves(self):
        first = library.save_namespace("local", "mun.collect", EDITION_A)
        second = library.save_namespace("local", "mun.collect", EDITION_B)
        self.assertNotEqual(first, second)
        self.assertFalse(first.startswith(second) or second.startswith(first))

    def test_a_local_package_never_reaches_an_official_titles_saves(self):
        official = library.save_namespace("official", "mun.collect", EDITION_A)
        self.assertEqual(official, "official/mun.collect")
        self.assertFalse(library.save_namespace("local", "mun.collect", EDITION_A).startswith("official/"))
        self.assertEqual(official, library.save_namespace("official", "mun.collect", EDITION_B),
                         "official editions of a title keep its saves through an update")


class SelectTests(LibraryHarness):
    def setUp(self):
        super().setUp()
        self.package("hello.mundisk")
        self.scan()

    def save(self, **over):
        card = self.card()
        request = {"type": "save", "slot": card.slot, "insertion": card.insertion, "serial": card.serial,
                   "version": "0.1.0", "game": "mun.collect", "session": "s1", "schema": 1, "payload": {"n": 1}}
        request.update(over)
        replies = []
        self.manager.save(request, replies.append)
        self.h.pump()
        return replies[0]

    def test_a_chosen_package_is_the_active_card_and_says_where_it_came_from(self):
        reply = self.select("console/hello.mundisk")
        self.assertTrue(reply["ok"])
        record = self.manager.snapshot()["cards"][0]
        self.assertEqual((record["state"], record["active"], record["edition"]), ("valid", True, EDITION_A))
        self.assertEqual(record["library"], {"key": "console/hello.mundisk", "location": "console", "medium": None, "saves": "console"})
        self.assertTrue(record["serial"].startswith("NPT-lib-"))

    def test_a_file_that_changed_is_refused_reread_and_opened_only_as_what_it_is(self):
        # The file was replaced after the library listed it. Nothing is
        # opened under the earlier game's name; the row is read again; the
        # player's confirmation names the new edition; the earlier save stays.
        self.select("console/hello.mundisk")
        self.assertTrue(self.save(payload={"earlier": 1})["ok"])
        earlier_store = self.card().store
        self.manager.release({"serial": self.card().serial}, lambda reply: None); self.h.pump()
        self.opened = EDITION_B
        self.contents["hello.mundisk"] = (game_info(version="0.2.0"), EDITION_B)
        self.select("console/hello.mundisk")
        record = self.manager.snapshot()["cards"][0]
        self.assertEqual((record["state"], record["error"]["code"], record["error"]["detail"]),
                         ("invalid", "edition_changed", EDITION_B))
        self.assertIsNone(self.card().store, "no place for saves was given to it")
        self.assertEqual(self.save()["error"]["code"], "card_unavailable")
        for _ in range(4):
            self.h.pump(0.1)
        listed = self.manager.library.packages["console/hello.mundisk"]
        self.assertEqual((listed.edition, listed.info["version"]), (EDITION_B, "0.2.0"), "the row was read again")
        # Confirmed: chosen again as the edition it is now.
        replies = []
        self.manager.select({"key": "console/hello.mundisk", "edition": EDITION_B}, replies.append); self.h.pump()
        self.assertTrue(replies[0]["ok"])
        record = self.manager.snapshot()["cards"][0]
        self.assertEqual((len(self.manager.cards), record["state"], record["edition"]), (1, "valid", EDITION_B))
        self.assertNotEqual(self.card().store, earlier_store)
        self.assertEqual(card_saves._copy_save_out(Path(self.card().store), self.card().info, self.tmp / "none.json", log=cardd.log),
                         {"present": False}, "the earlier edition's save is not handed to this one")
        self.assertTrue(self.save(payload={"now": 1}, version="0.1.0")["ok"])
        self.assertEqual(json.loads((Path(earlier_store) / "saves" / "mun.collect" / "save.json").read_text())["payload"],
                         {"earlier": 1}, "and is intact")

    def test_a_choice_names_the_edition_the_row_showed_even_if_the_library_has_since_read_another(self):
        # This order: the row shows A; the file is replaced and the library
        # reads it again as B; then the press arrives, still for A. Chosen by
        # its key alone, B was opened without a word, since the listing and
        # the mount agreed. The choice carries the edition seen.
        self.contents["hello.mundisk"] = (game_info(version="0.2.0"), EDITION_B)
        os.utime(self.console / "hello.mundisk", ns=(7, 7))
        self.scan()
        self.assertEqual(self.manager.library.packages["console/hello.mundisk"].edition, EDITION_B)
        replies = []
        self.manager.select({"key": "console/hello.mundisk", "edition": EDITION_A}, replies.append); self.h.pump()
        record = self.manager.snapshot()["cards"][0]
        self.assertEqual((record["state"], record["error"]["code"], record["error"]["detail"]),
                         ("invalid", "edition_changed", EDITION_B))
        self.assertIsNone(self.card().store)
        # Without an edition (an older shell), the listing is what was chosen.
        self.manager.select({"key": "console/hello.mundisk"}, replies.append); self.h.pump()
        self.assertEqual(self.manager.snapshot()["cards"][0]["state"], "valid")

    def test_a_confirmation_for_an_edition_the_file_is_not_is_refused_too(self):
        self.opened = EDITION_B
        replies = []
        self.manager.select({"key": "console/hello.mundisk", "edition": "c" * 64}, replies.append); self.h.pump()
        self.assertEqual(self.manager.snapshot()["cards"][0]["error"]["code"], "edition_changed")

    def test_a_package_whose_edition_cannot_be_read_is_refused_and_saves_nothing(self):
        self.opened = CardError("source_unreadable", "No se pudo leer la tarjeta")
        self.select("console/hello.mundisk")
        record = self.manager.snapshot()["cards"][0]
        self.assertEqual((record["state"], record["error"]["code"]), ("invalid", "source_unreadable"))
        self.assertIsNone(self.card().store)

    def test_its_serial_names_the_file_chosen_and_stays_through_a_change_of_edition(self):
        self.select("console/hello.mundisk")
        first = self.card().serial
        self.manager.release({"serial": first}, lambda reply: None); self.h.pump()
        self.opened = EDITION_B
        self.manager.select({"key": "console/hello.mundisk", "edition": EDITION_B}, lambda reply: None); self.h.pump()
        self.assertEqual((self.card().state, self.card().serial), ("valid", first))

    def test_a_rescan_of_devices_does_not_take_a_chosen_package_for_a_card_that_left(self):
        self.select("console/hello.mundisk")
        self.scan()
        self.assertEqual(len(self.manager.cards), 1)

    def test_its_save_is_written_to_the_console_and_nothing_is_remounted(self):
        self.select("console/hello.mundisk")
        reply = self.save()
        self.assertTrue(reply["ok"], reply)
        expected = self.store / "local" / "mun.collect" / EDITION_A[:32] / "saves" / "mun.collect" / "save.json"
        self.assertEqual(json.loads(expected.read_text())["payload"], {"n": 1})
        self.assertFalse(any(entry[0] == "remount" for entry in self.h.mounter.log))
        mount = Path(self.card().mount)
        self.assertEqual(list((mount / "saves").iterdir()), [], "the package's own save directory is not written to")
        self.assertTrue(self.save(payload={"n": 2})["ok"])
        self.assertEqual(json.loads(expected.with_name("save.json.prev").read_text())["payload"], {"n": 1})

    def test_the_next_session_is_handed_the_consoles_save(self):
        self.select("console/hello.mundisk")
        self.save()
        target = self.tmp / "work" / "save.json"; target.parent.mkdir()
        out = card_saves._copy_save_out(Path(self.card().store), self.card().info, target, log=cardd.log)
        self.assertEqual((out["present"], out["copied"]), (True, True))
        self.assertEqual(json.loads(target.read_text())["payload"], {"n": 1})

    def test_a_game_renamed_from_mundisk_to_mun_finds_its_save_after_a_restart(self):
        # A package's saves are its edition's (library.save_namespace: trust, game, edition), never its file's: the
        # same bytes renamed NAME.mun, with the console started again, are handed the save made from NAME.mundisk.
        self.select("console/hello.mundisk")
        self.assertTrue(self.save()["ok"])
        before = self.card().store
        self.manager.release({"serial": self.card().serial}, lambda reply: None); self.h.pump()
        (self.console / "hello.mundisk").rename(self.console / "hello.mun")
        self.contents["hello.mun"] = self.contents.pop("hello.mundisk")
        self.start()
        self.scan()
        self.assertEqual(self.select("console/hello.mun")["ok"], True)
        self.assertEqual((self.card().store, self.card().edition), (before, EDITION_A))
        target = self.tmp / "work" / "save.json"; target.parent.mkdir()
        out = card_saves._copy_save_out(Path(self.card().store), self.card().info, target, log=cardd.log)
        self.assertEqual((out["present"], out["copied"]), (True, True), out)
        self.assertEqual(json.loads(target.read_text())["payload"], {"n": 1})

    def test_a_full_console_says_so_at_the_first_save_and_at_the_next(self):
        # The first save makes the game's directory, so a full disk refuses
        # it there; the next one finds the directory and is refused at the
        # file. The game is told the same, and nothing is left half written.
        full = OSError(errno.ENOSPC, "No space left on device")
        self.select("console/hello.mundisk")
        store = Path(self.card().store)
        self.assertFalse(store.exists())
        with patch.object(os, "mkdir", side_effect=full):
            first = self.save()
        self.assertEqual((first["ok"], first["error"]["code"]), (False, "no_space"))
        self.assertIn("en la consola", first["error"]["message"])
        self.assertTrue(self.save(payload={"n": 1})["ok"])
        with patch.object(os, "write", side_effect=full):
            later = self.save(payload={"n": 2})
        self.assertEqual((later["ok"], later["error"]["code"]), (False, "no_space"))
        kept = [path for path in store.rglob("*") if path.is_file()]
        self.assertEqual([json.loads(path.read_text())["payload"] for path in kept], [{"n": 1}])

    def test_a_directory_save_is_kept_the_same_way(self):
        info = game_info(**DIRECTORY)
        store = self.store / "local" / "x"
        store.mkdir(parents=True)
        card_saves._write_save_files(store, info, files_envelope(), 0, lambda: 0,
                                lambda: None, lambda: None)
        target = self.tmp / "handout.json"
        out = card_saves._copy_save_out(store, info, target, log=cardd.log)
        self.assertEqual((out["present"], out["copied"]), (True, True), out)

    def test_two_packages_with_one_title_keep_their_saves_apart(self):
        self.package("other.mundisk", edition=EDITION_B)
        self.scan()
        self.select("console/hello.mundisk")
        self.save(payload={"mine": 1})
        self.manager.release({"serial": self.card().serial}, lambda reply: None); self.h.pump()
        self.select("console/other.mundisk")
        out = card_saves._copy_save_out(Path(self.card().store), self.card().info, self.tmp / "none.json", log=cardd.log)
        self.assertEqual(out, {"present": False})

    def test_leaving_a_game_removes_the_card_and_keeps_the_file(self):
        self.select("console/hello.mundisk")
        replies = []
        self.manager.release({"serial": self.card().serial}, replies.append); self.h.pump()
        self.assertTrue(replies[0]["ok"])
        self.assertEqual((self.manager.cards, self.loops), ({}, []))
        self.assertEqual(self.h.events[-1]["type"], "removed")
        self.assertTrue((self.console / "hello.mundisk").exists())
        self.assertTrue(self.select("console/hello.mundisk")["ok"], "and it can be chosen again")

    def test_a_package_is_refused_while_another_game_of_the_library_is_held(self):
        # A card in the reader is another matter: tests/test_cardd_handoff.py.
        self.package("other.mundisk", edition=EDITION_B)
        self.scan()
        self.select("console/hello.mundisk")
        self.assertEqual(self.select("console/other.mundisk")["error"]["code"], "another_card_active")
        self.assertEqual(len(self.loops), 1)

    def test_a_medium_put_in_while_a_package_is_active_waits(self):
        self.select("console/hello.mundisk")
        self.manager.device_added("vdc", "NPT-disc", "/dev/vdc"); self.h.pump()
        states = {card.device: card.state for card in self.manager.cards.values()}
        self.assertEqual(states["vdc"], "waiting")

    def test_a_package_deleted_while_active_goes_as_a_card_pulled_out(self):
        self.select("console/hello.mundisk")
        insertion = self.card().insertion
        (self.console / "hello.mundisk").unlink()
        self.scan()
        self.assertEqual((self.manager.cards, self.loops), ({}, []))
        self.assertIn({"type": "removed", "insertion": insertion},
                      [{"type": e["type"], "insertion": e.get("insertion")} for e in self.h.events])


class MediumTests(LibraryHarness):
    """A medium of package files in a reader: a location, never a game."""

    def insert_medium(self):
        mount = self.tmp / "mounts" / f"c{self.manager._slot_counter + 1}"   # the slot this insertion takes
        self.package("carried.mundisk", edition=EDITION_B, directory=mount / "MUN")
        with patch.object(cardd, "is_package_medium", lambda path: (Path(path) / "MUN").is_dir()):
            self.manager.device_added("vdd", "NPT-medium", "/dev/vdd")
            for _ in range(4):
                self.h.pump(0.1)

    def test_a_medium_released_while_it_is_read_stays_released(self):
        mount = self.tmp / "mounts" / f"c{self.manager._slot_counter + 1}"
        self.package("carried.mundisk", edition=EDITION_B, directory=mount / "MUN")
        replies = []
        with patch.object(cardd, "is_package_medium", lambda path: (Path(path) / "MUN").is_dir()):
            self.manager.device_added("vdd", "NPT-medium", "/dev/vdd")
            for _ in range(500):                 # the reader's verdict is waiting for the manager
                if self.h.pending:
                    break
                time.sleep(0.01)
            self.assertEqual(self.card().state, "reading")
            self.manager.release({"serial": "NPT-medium"}, replies.append)
            for _ in range(4):
                self.h.pump(0.1)
        self.assertEqual([reply["ok"] for reply in replies], [True])
        record = self.manager.snapshot()["cards"][0]
        self.assertEqual((record["state"], self.card().mount), ("released", None))
        self.assertEqual(self.manager.snapshot()["library"]["packages"], [])

    def test_it_becomes_a_location_and_is_not_the_active_card(self):
        self.insert_medium()
        record = self.manager.snapshot()["cards"][0]
        self.assertEqual((record["state"], record["active"]), ("library", False))
        self.assertEqual([p["location"] for p in self.manager.snapshot()["library"]["packages"]], [MEDIUM])

    def test_put_in_again_its_games_keep_their_names(self):
        # Named by the slot it took, a medium's games changed their keys at
        # every insertion (c1, then c7): the shell lost the row it remembered.
        self.insert_medium()
        first = [p["key"] for p in self.manager.snapshot()["library"]["packages"]]
        self.manager.device_removed("vdd")
        self.insert_medium()
        self.assertEqual([p["key"] for p in self.manager.snapshot()["library"]["packages"]], first)
        self.assertNotEqual(self.manager.snapshot()["cards"][0]["slot"], "c1")

    def test_pulling_it_while_idle_takes_its_packages_from_the_list(self):
        self.insert_medium()
        self.manager.device_removed("vdd")
        self.assertEqual(self.manager.snapshot()["library"]["packages"], [])

    def test_pulling_it_with_its_game_chosen_removes_that_card_too(self):
        self.insert_medium()
        self.active_info = game_info()
        self.assertTrue(self.select(MEDIUM + "/carried.mundisk")["ok"])
        self.manager.device_removed("vdd")
        self.assertEqual((self.manager.cards, self.loops), ({}, []))
        removed = [e for e in self.h.events if e["type"] == "removed"]
        self.assertEqual(len(removed), 2, "the game and the medium")

    def choose_from_it(self):
        self.insert_medium()
        self.active_info = game_info()
        self.assertTrue(self.select(MEDIUM + "/carried.mundisk")["ok"])
        game = next(card for card in self.manager.cards.values() if card.package is not None)
        self.assertEqual(game.to_dict()["library"]["medium"], "NPT-medium", "the launcher is told which medium holds it")
        self.h.mounter.log.clear(); self.h.events.clear()
        return game

    def test_released_with_its_game_chosen_the_game_is_given_back_first(self):
        # Nobody plays it (the launcher refuses while somebody does): its
        # mount is of a file on the medium, so it goes before the medium's.
        game, replies = self.choose_from_it(), []
        medium = self.manager.cards["vdd"]
        self.manager.release({"serial": "NPT-medium"}, replies.append); self.h.pump(0.1)
        self.assertEqual([reply["ok"] for reply in replies], [True])
        unmounted = [entry[1] for entry in self.h.mounter.log if entry[0] == "umount"]
        self.assertEqual(unmounted[:2], [game.slot, medium.slot])
        self.assertEqual((self.loops, [card.state for card in self.manager.cards.values()]), ([], ["released"]))
        told = [(event["type"], (event.get("card") or event).get("slot")) for event in self.h.events
                if event["type"] in ("removed", "card")]
        self.assertLess(told.index(("removed", game.slot)), told.index(("card", medium.slot)))
        self.assertEqual(self.manager.snapshot()["library"]["packages"], [])

    def test_a_save_of_its_game_is_finished_before_either_goes(self):
        game, replies = self.choose_from_it(), []
        game.saving = True
        self.manager.release({"serial": "NPT-medium"}, replies.append); self.h.pump(0.1)
        self.assertEqual((replies, game.mount is not None, self.manager.cards["vdd"].mount is not None), ([], True, True))
        game.saving = False
        self.manager._advance_release(game); self.h.pump(0.1)
        self.assertEqual([reply["ok"] for reply in replies], [True])

    def test_a_game_that_cannot_be_unmounted_keeps_its_medium(self):
        game, replies = self.choose_from_it(), []
        self.h.mounter.fail_strict_unmount = True
        self.manager.release({"serial": "NPT-medium"}, replies.append); self.h.pump(0.1)
        self.assertEqual([(reply["ok"], reply["serial"], reply["error"]["code"]) for reply in replies],
                         [(False, "NPT-medium", "unmount_failed")])
        medium = self.manager.cards["vdd"]
        self.assertEqual((game.releasing, medium.releasing, medium.state), (False, False, "library"))
        self.assertEqual(self.manager.snapshot()["library"]["packages"][0]["state"], "valid")
        self.h.mounter.fail_strict_unmount = False
        self.manager.release({"serial": "NPT-medium"}, replies.append); self.h.pump(0.1)
        self.assertTrue(replies[-1]["ok"], "asked again, it goes")

    def test_a_game_still_being_read_answers_at_the_deadline_and_the_medium_goes_on(self):
        game, replies = self.choose_from_it(), []
        game.edition_reading = True
        self.manager.release({"serial": "NPT-medium"}, replies.append); self.h.pump(0.1)
        self.assertEqual(replies, [])
        self.manager._release_overdue(game, game.release_timer); self.h.pump(0.1)
        self.assertEqual([(reply["serial"], reply["error"]["code"], reply["error"]["pending"]) for reply in replies],
                         [("NPT-medium", "card_busy", True)])
        game.edition_reading = False
        self.manager._advance_release(game); self.h.pump(0.1)
        self.assertEqual(self.manager.cards["vdd"].state, "released")

    def test_the_medium_pulled_while_it_waits_for_its_game_is_no_safe_removal(self):
        game, replies = self.choose_from_it(), []
        game.saving = True
        self.manager.release({"serial": "NPT-medium"}, replies.append); self.h.pump(0.1)
        self.manager.device_removed("vdd"); self.h.pump(0.1)
        self.assertEqual([reply["error"]["code"] for reply in replies], ["card_removed"])
        self.assertEqual((self.manager.cards, self.loops), ({}, []))

    def test_a_game_of_the_console_is_not_given_back_for_a_medium(self):
        self.insert_medium()
        self.package("hello.mundisk", edition=EDITION_A); self.scan()
        self.active_info = game_info()
        self.assertTrue(self.select("console/hello.mundisk")["ok"])
        replies = []
        self.manager.release({"serial": "NPT-medium"}, replies.append); self.h.pump(0.1)
        self.assertEqual([reply["ok"] for reply in replies], [True])
        self.assertEqual([card.state for card in self.manager.cards.values() if card.package is not None], ["valid"])

    def test_a_card_with_a_manifest_is_a_game_whatever_else_it_holds(self):
        mount = self.tmp / "probe"; (mount / "MUN").mkdir(parents=True)
        self.assertTrue(cardd.is_package_medium(mount))
        (mount / "mun.toml").write_text("")
        self.assertFalse(cardd.is_package_medium(mount))


def exfat_sector(dirty=False):
    sector = bytearray(512)
    sector[0:3] = b"\xeb\x76\x90"
    sector[3:11] = b"EXFAT   "
    sector[106] = 0x02 if dirty else 0x00
    sector[510:512] = b"\x55\xaa"
    return bytes(sector)


class ExfatProbeTests(unittest.TestCase):
    """An ordinary removable medium: exFAT in its first partition, or on the
    whole medium. Told by the volume's own boot sector, never by a guess."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="exfat-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dev = self.tmp / "dev"; self.dev.mkdir()
        self.sys = self.tmp / "sys"; self.sys.mkdir()

    def node(self, name, data):
        (self.dev / name).write_bytes(data)
        return self.dev / name

    def test_the_first_partition_of_a_partitioned_medium(self):
        self.node("vdb", bytes(510) + b"\x55\xaa")         # a partition table, no file system
        self.node("vdb1", exfat_sector())
        (self.sys / "vdb" / "vdb1").mkdir(parents=True)
        found = cardd.probe_exfat(self.dev / "vdb", self.sys)
        self.assertEqual((found.node, found.dirty), (str(self.dev / "vdb1"), False))

    def test_a_reader_whose_partitions_are_named_with_p(self):
        self.node("mmcblk1", bytes(512))
        self.node("mmcblk1p1", exfat_sector(dirty=True))
        (self.sys / "mmcblk1" / "mmcblk1p1").mkdir(parents=True)
        found = cardd.probe_exfat(self.dev / "mmcblk1", self.sys)
        self.assertEqual((found.node, found.dirty), (str(self.dev / "mmcblk1p1"), True))

    def test_the_whole_medium_without_a_partition_table(self):
        self.node("vdb", exfat_sector())
        (self.sys / "vdb").mkdir()
        self.assertEqual(cardd.probe_exfat(self.dev / "vdb", self.sys).node, str(self.dev / "vdb"))

    def test_anything_else_is_no_exfat_medium(self):
        (self.sys / "vdb" / "vdb1").mkdir(parents=True)
        self.node("vdb", exfat_sector())                    # the whole medium is not looked at when it has partitions
        for first in (bytes(512), b"\xeb\x58\x90MSDOS5.0" + bytes(499) + b"\x55\xaa",   # FAT32
                      exfat_sector()[:509] + b"\0\0\0", exfat_sector()[:20] + b"x" + exfat_sector()[21:], b"short"):
            self.node("vdb1", first)
            self.assertIsNone(cardd.probe_exfat(self.dev / "vdb", self.sys), first[:12])
        self.assertIsNone(cardd.probe_exfat(self.dev / "missing", self.sys))


class ExfatMediumTests(LibraryHarness):
    def insert(self, with_games=True):
        mount = self.tmp / "mounts" / "c1"
        if with_games:
            self.package("carried.mundisk", edition=EDITION_B, directory=mount / "MUN")
        mounter = self.h.mounter
        real_mount = mounter.mount

        def mount_as_exfat(card, path):
            target = real_mount(card, path)
            for made in ("content", "saves"):          # the stand-in's card layout: an exFAT medium has none
                shutil.rmtree(Path(target) / made)
            card.filesystem = "exfat"
            return target
        mounter.mount = mount_as_exfat
        self.manager.device_added("vdd", "NPT-sd", "/dev/vdd")
        for _ in range(4):
            self.h.pump(0.1)

    def test_with_a_folder_of_games_it_is_a_location(self):
        self.insert()
        record = self.manager.snapshot()["cards"][0]
        self.assertEqual((record["state"], record["active"]), ("library", False))
        self.assertEqual([p["key"] for p in self.manager.snapshot()["library"]["packages"]], [SD + "/carried.mundisk"])

    def test_without_one_it_is_refused_and_never_read_as_a_game(self):
        self.insert(with_games=False)
        record = self.manager.snapshot()["cards"][0]
        self.assertEqual((record["state"], record["error"]["code"]), ("invalid", "medium_without_games"))
        self.assertEqual(getattr(self, "validated", 0), 0)


class OffTests(unittest.TestCase):
    def test_a_console_without_locations_publishes_no_library_and_refuses_a_choice(self):
        h = Harness()
        self.assertNotIn("library", h.manager.snapshot())
        replies = []
        h.manager.select({"key": "console/x.mundisk"}, replies.append)
        self.assertEqual(replies[0]["error"]["code"], "package_unavailable")
        self.assertEqual(library.parse_locations(""), {})
        self.assertEqual(library.parse_locations("console=/var/lib/mun/library:bad:x=relative"),
                         {"console": Path("/var/lib/mun/library")})


if __name__ == "__main__":
    unittest.main()
