"""What a session says about its saves names where they are kept: the
console for a game of the library, its card otherwise (docs/library.md)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

import launchd  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
from test_launchd import Harness, game_card  # noqa: E402

SENTENCES = ["Partida guardada en la tarjeta (10:42)",
             "La partida de la tarjeta no se pudo cargar: dañada",
             "Los cambios de la partida de esta sesión no llegaron a la tarjeta",
             "No se pudo comprobar si la última partida llegó a la tarjeta"]


EDITION = "a" * 64


def card(where, edition=EDITION, location="console"):
    """The fixture card as the card service publishes it: a whole card, or a
    game of the library (`where` "console") its package in `location`, of
    `edition` (None: not read yet)."""
    told = dict(game_card(), edition=edition)
    if where == "console":
        told["library"] = {"location": location, "key": f"{location}/collect.mun", "saves": "console"}
    return told


class WhatTheResultSaysOfTheGame(unittest.TestCase):
    """The result names where the session's saves are kept and its edition,
    as the session knew them: the shell remembers the game by these, and
    never by the medium it finds when the result is read."""

    def played(self, where, edition=EDITION, location="console"):
        h = Harness(card(where, edition, location))
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        h.pump()
        h.advance(0.5)
        return h, sid

    def test_a_session_that_ends_says_where_it_saves_and_its_edition(self):
        for where in ("console", "card"):
            h, sid = self.played(where)
            h.runner.finish(sid)
            h.advance(0.5)
            result = h.result()
            self.assertEqual((result["reason"], result["where"], result["edition"]), ("exited", where, EDITION))

    def test_a_game_of_the_library_says_what_holds_its_package(self):
        # The library names the console, and each medium by its slot.
        for location, storage in (("console", "console"), ("c1", "removable"), ("usb1", "removable")):
            h, sid = self.played("console", location=location)
            h.runner.finish(sid)
            h.advance(0.5)
            self.assertEqual((h.result()["where"], h.result()["storage"]), ("console", storage))

    def test_a_whole_card_says_no_storage(self):
        h, sid = self.played("card")
        h.runner.finish(sid)
        h.advance(0.5)
        self.assertNotIn("storage", h.result())

    def test_an_edition_not_read_is_not_said(self):
        h, sid = self.played("card", edition=None)
        h.runner.finish(sid)
        h.advance(0.5)
        self.assertEqual(h.result()["where"], "card")
        self.assertNotIn("edition", h.result())

    def test_a_session_the_launcher_lost_says_them_from_its_record(self):
        # What the session's record holds: the session as the launcher that
        # started it handed it to the unit's start (Runner.start_unit, which
        # writes it with keep_session).
        h = Harness(card("console"))
        started = {}
        h.runner.start_unit = lambda sid, session: started.update({sid: json.loads(json.dumps(session))})
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        h.pump()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / "session.json").write_text(json.dumps(started[sid]))
            after = Harness()
            launchd.record_interrupted(after.m.results, sid, dest)
        result = after.result()
        self.assertEqual((result["reason"], result["where"], result["edition"]), ("interrupted", "console", EDITION))

    def test_a_session_from_a_launcher_before_says_neither(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / "session.json").write_text('{"card_id": "mun.collect", "title": "MUN Collect", "version": "0.1.0"}')
            after = Harness()
            launchd.record_interrupted(after.m.results, "s1", dest)
        self.assertFalse({"where", "storage", "edition"} & set(after.result()))


class SavesPlaceTests(unittest.TestCase):
    def test_a_card_keeps_its_words_and_says_card(self):
        for sentence in SENTENCES:
            told = launchd.saves_place({"ok": True, "message": sentence}, "card")
            self.assertEqual((told["message"], told["where"]), (sentence, "card"))
        self.assertEqual(launchd.saves_place({"ok": True, "message": SENTENCES[0]}, None)["where"], "card")

    def test_a_game_of_the_library_is_told_the_console(self):
        for sentence in SENTENCES:
            told = launchd.saves_place({"ok": True, "message": sentence}, "console")
            self.assertNotIn("la tarjeta", told["message"])
            self.assertIn("la consola", told["message"])
            self.assertEqual(told["where"], "console")
        self.assertEqual(launchd.saves_place({"ok": True, "message": SENTENCES[0]}, "console")["message"],
                         "Partida guardada en la consola (10:42)")

    def test_what_a_game_declares_names_no_place_and_is_left_as_it_is(self):
        sentence = "La última partida no se guardó: La partida supera el tamaño declarado por el juego"
        self.assertEqual(launchd.saves_place({"ok": False, "message": sentence}, "console")["message"], sentence)

    def test_the_given_record_is_not_changed_and_its_other_fields_stay(self):
        given = {"ok": False, "message": SENTENCES[0], "synced_at": 5, "carried": ["a"]}
        told = launchd.saves_place(given, "console")
        self.assertEqual(given["message"], SENTENCES[0])
        self.assertEqual((told["synced_at"], told["carried"], told["ok"]), (5, ["a"], False))

    def test_the_shell_names_the_place_in_both_languages_from_the_same_field(self):
        # What it then says is checked where the interface's logic is run
        # (services/mun-shell/tests/qml_test.js); here, that the place is
        # taken from `where` and written into no sentence.
        text = (ROOT / "services" / "mun-shell" / "qml" / "I18n.qml").read_text(encoding="utf-8")
        self.assertIn('const where = saves.where === "console" ? 0 : saves.where === "card" ? 1 : 2', text)
        self.assertIn('const on = [t(" on this console", " en la consola"), t(" on the card", " en la tarjeta"), ""][where]', text)
        saves = text[text.index("function savesText("):text.index("function platformText(")]
        sentences = saves[saves.index("const at ="):]
        for place in ("on the card", "on this console", "en la consola", "en la tarjeta"):
            self.assertNotIn(place, sentences.replace("The save on the card was not used", ""))

    def test_the_digital_home_says_how_many_games_it_has_not_that_a_slot_is_empty(self):
        main = (ROOT / "services" / "mun-shell" / "qml" / "Main.qml").read_text(encoding="utf-8")
        start = main.index("readonly property string slotText:")
        body = main[start:main.index("readonly property int libraryGames", start)]
        self.assertLess(body.index("if (hasLibrary)"), body.index('I18n.t("Slot empty", "Ranura vacía")'),
                        "a console with a library answers before the slot's own words")
        for pair in ('I18n.t("No games", "Sin juegos")', 'I18n.t("1 game", "1 juego")',
                     'I18n.t(count + " games", count + " juegos")'):
            self.assertIn(pair, body)


if __name__ == "__main__":
    unittest.main()
