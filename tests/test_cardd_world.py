"""The world of a game of the library shown without the game being opened
(docs/library.md, "The game shown"): its MUN Shape copied out of the package
on request, one game at a time, given back before a game starts and before
the medium it is on leaves.

The copy is the real one (cardd.PackageShape) over a real directory; only the
mount of the package file is stood in for, by a copy of the directory."""

import json
import os
import shutil
import sys
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "services" / "mun-cardd"))
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

import cardd  # noqa: E402
import library  # noqa: E402
from mun_card.errors import CardError  # noqa: E402
from test_cardd_library import EDITION_B, LibraryHarness  # noqa: E402

SEA = ROOT / "examples" / "shape" / "sea"
PAPER = ROOT / "examples" / "shape" / "paper"


class WorldTests(LibraryHarness):
    def setUp(self):
        super().setUp()
        self.shapes = {"sea.mun": SEA, "paper.mun": PAPER}      # file name → what its content/mun-shape holds
        self.mounts = []                                        # the files opened for a copy, in order
        self.gate = threading.Event(); self.gate.set()          # clear: a copy waits with its file open
        self.root = self.tmp / "shape"
        patcher = patch.object(cardd, "mounted_package", self.mounted); patcher.start(); self.addCleanup(patcher.stop)
        self.library = self.manager.library = library.Library(
            {"console": self.console}, {}, self.tmp / "export", self.read, self.h.pending.append,
            self.manager.publish_library, lambda message: None,
            world=lambda package: cardd.PackageShape(self.root, package, self.tmp / "scratch"), remove=cardd._remove_tree)
        self.library.closed = self.manager.world_closed
        self.package("sea.mun")
        self.package("paper.mun", edition=EDITION_B)
        self.package("plain.mun", edition="c" * 64)
        self.scan()

    def read(self, path):
        return {**super().read(path), "shape": path.name in self.shapes}

    @contextmanager
    def mounted(self, path, scratch):
        self.mounts.append(path.name)
        if isinstance(self.shapes[path.name], Exception):
            raise self.shapes[path.name]
        shutil.copytree(self.shapes[path.name], scratch / "content" / "mun-shape")
        self.gate.wait(10)
        try:
            yield
        finally:
            shutil.rmtree(scratch)

    def ask(self, key):
        replies = []
        self.manager.world({"type": "world", "key": key}, replies.append)
        return replies

    def row(self, key):
        return next(p for p in self.manager.snapshot()["library"]["packages"] if p["key"] == key)["shape"]

    def settle(self, key):
        for _ in range(100):
            if self.row(key)["state"] != "preparing":
                return self.row(key)
            self.h.pump(0.1)
        self.fail(f"the copy of {key} did not end")

    def exports(self):
        return sorted(os.listdir(self.root)) if self.root.exists() else []

    def test_a_row_says_whether_its_game_has_one_and_nothing_is_copied_unasked(self):
        self.assertEqual([self.row(f"console/{name}.mun") for name in ("sea", "paper", "plain")],
                         [{"state": "available"}, {"state": "available"}, None])
        self.assertEqual((self.mounts, self.exports()), ([], []))

    def test_the_game_asked_for_has_its_world_copied_and_becomes_no_card(self):
        replies = self.ask("console/sea.mun")
        self.assertEqual((replies, self.row("console/sea.mun")), ([{"type": "world", "ok": True}], {"state": "preparing"}))
        record = self.settle("console/sea.mun")
        self.assertEqual(record["state"], "ready", record)
        folder = Path(record["path"])
        self.assertEqual(self.exports(), [folder.name])
        self.assertEqual(folder.name, record["insertion"] + ".1", "the shell's rule for an export's name")
        self.assertEqual(json.loads((folder / "shape.json").read_text())["insertion"], record["insertion"])
        self.assertEqual((self.manager.cards, (self.tmp / "scratch").exists()), ({}, False), "no card, and its file closed")

    def test_asked_for_again_it_is_the_same_copy(self):
        self.ask("console/sea.mun")
        first = self.settle("console/sea.mun")
        self.assertTrue(self.ask("console/sea.mun")[0]["ok"])
        self.h.pump(0.1)
        self.assertEqual((self.row("console/sea.mun"), self.mounts), (first, ["sea.mun"]))

    def test_the_next_game_asked_for_takes_its_place(self):
        self.ask("console/sea.mun")
        self.settle("console/sea.mun")
        self.ask("console/paper.mun")
        record = self.settle("console/paper.mun")
        self.assertEqual(self.exports(), [Path(record["path"]).name])
        self.assertEqual(self.row("console/sea.mun"), {"state": "available"})

    def test_a_copy_nobody_waits_for_any_more_leaves_nothing_and_the_next_one_follows(self):
        self.gate.clear()
        self.ask("console/sea.mun")
        self.ask("console/paper.mun")                           # while the first has its file open
        self.assertEqual(self.mounts, ["sea.mun"], "one file open at a time")
        self.gate.set()
        record = self.settle("console/paper.mun")
        self.assertEqual((self.mounts, self.exports()), (["sea.mun", "paper.mun"], [Path(record["path"]).name]))
        self.assertEqual(self.row("console/sea.mun"), {"state": "available"})

    def test_nothing_is_shown_of_a_game_without_one_or_that_is_not_listed(self):
        for key in ("console/plain.mun", "console/none.mun", None, 7):
            self.assertEqual(self.ask(key)[0]["error"]["code"], "world_unavailable", key)
        self.assertEqual(self.mounts, [])

    def test_a_world_that_cannot_be_copied_is_unused_and_its_game_stays(self):
        self.shapes["sea.mun"] = CardError("mount_failed", "No se pudo montar el paquete en solo lectura")
        self.ask("console/sea.mun")
        record = self.settle("console/sea.mun")
        self.assertEqual((record["state"], record.get("path"), self.exports()), ("unused", None, []))
        self.assertEqual(self.library.find("console/sea.mun").state, "valid")

    def test_a_package_that_leaves_or_changes_takes_its_world_with_it(self):
        self.ask("console/sea.mun")
        self.settle("console/sea.mun")
        os.unlink(self.console / "sea.mun")
        self.scan()
        self.assertEqual((self.exports(), self.library.shown), ([], None))

    def test_a_game_that_starts_has_the_memory_of_the_one_shown(self):
        self.ask("console/sea.mun")
        self.settle("console/sea.mun")
        self.select("console/plain.mun")
        self.h.pump(0.2)
        card, before = self.card(), self.exports()
        self.assertEqual(len(before), 1, "choosing a game does not take it from the screen")
        with patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(self.tmp)):
            self.manager.stage({"slot": card.slot, "serial": card.serial, "insertion": card.insertion,
                                "version": card.info["version"], "dest": str(self.tmp / "launch")}, lambda message: None)
        self.assertEqual((self.exports(), self.row("console/sea.mun")), ([], {"state": "available"}))

    def test_a_medium_leaves_once_the_world_it_holds_is_closed(self):
        mount = self.tmp / "mounts" / "c1"
        self.package("sea.mun", directory=mount / "MUN")
        os.unlink(self.console / "sea.mun")
        with patch.object(cardd, "is_package_medium", lambda path: (Path(path) / "MUN").is_dir()):
            self.manager.device_added("vdd", "NPT-medium", "/dev/vdd")
            self.h.pump()
        self.scan()
        key = next(key for key in self.library.packages if key.startswith("medium-"))
        self.gate.clear()
        self.assertTrue(self.ask(key)[0]["ok"])
        replies = []
        self.manager.release({"serial": "NPT-medium"}, replies.append)
        self.assertEqual((replies, self.ask(key)[0]["ok"]), ([], False), "it waits, and no copy begins meanwhile")
        self.gate.set()
        for _ in range(50):
            if replies:
                break
            self.h.pump(0.1)
        self.assertEqual([reply["ok"] for reply in replies], [True])
        self.assertEqual((self.exports(), key in self.library.packages), ([], False))


if __name__ == "__main__":
    unittest.main()
