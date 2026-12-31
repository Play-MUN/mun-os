"""The codes the services send against the words the shell has for them
(services/mun-shell/qml/I18n.qml): the shell words an error from its code,
in the player's language, and shows a generic line for a code it does not
know. So a code a service can send to the shell has an entry there, the
table names no code that nothing sends, and the notes and reasons of a
session's result are the ones the shell words.

The codes are read from the sources, by the ways the services write them;
a code written another way is not seen, and `test_the_search_finds_...`
holds the search against codes known to be sent."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
I18N = (ROOT / "services/mun-shell/qml/I18n.qml").read_text(encoding="utf-8")
# The services, and the modules of the card tool they import to read a card.
SERVICES = ("services/mun-cardd/cardd.py", "services/mun-cardd/card_saves.py", "services/mun-cardd/card_wire.py", "services/mun-cardd/library.py", "services/mun-cardd/exfat.py",
            "services/mun-launchd/launchd.py", "services/mun-launchd/card_link.py", "services/mun-launchd/save_gate.py", "services/mun-launchd/save_units.py", "services/mun-launchd/directory_saves.py",
            "services/mun-launchd/launch_frames.py", "services/mun-launchd/preflight.py", "services/mun-launchd/game_end.py",
            "tools/mun-card/mun_card/validate.py", "tools/mun-card/mun_card/edition.py", "tools/mun-card/mun_card/ext4.py",
            "tools/mun-card/mun_card/source.py", "tools/mun-card/mun_card/saves.py", "tools/mun-card/mun_card/minitoml.py")
# The shell's own refusals, said with a code as a service's are.
SHELL = ("services/mun-shell/src/launchclient.cpp", "services/mun-shell/src/cardclient.cpp")
CODE = r"[a-z]+(?:_[a-z]+)*"
# {"code": "x"}; a CardError raised with its code; a code beside its sentence
# (the services' sentences are Spanish and begin with a capital; a code
# written so is of several words, or other strings would pass for one).
WRITTEN = (rf'"code":\s*"({CODE})"', rf'\bCardError\(\s*"({CODE})"', r'"([a-z]+(?:_[a-z]+)+)"\s*,\s*f?"[A-ZÁÉÍÓÚ¿]')
SHELL_WRITTEN = (rf'Finished\(false, QStringLiteral\("({CODE})"\)',)

# Codes a service sends that the shell never words as an error, and why.
NOT_WORDED = {
    # Answers to a game through the save gate (docs/saves.md), and what a
    # session's save note carries as `error` for the journal: the shell
    # words the note, not this code.
    "save_busy": "game", "save_damaged": "game", "save_failed": "game", "save_invalid": "game",
    "save_path_unsafe": "game", "save_timeout": "game", "save_too_large": "game", "write_failed": "game",
    "save_changed": "game", "card_unverified": "game",
    # Answers to the launcher's question about what the card holds of a
    # session's save: the launcher's own, said in the note's detail.
    "read_failed": "launcher", "save_state_failed": "launcher",
    # Said to the launcher's journal: the shell asked for a game's world to
    # show and is not answered (docs/library.md, "The game shown").
    "world_unavailable": "launcher",
    # A request no shell forms: malformed, unknown or too long.
    "bad_request": "protocol",
    # Printed by the launcher's command-line requests, for a person at a terminal.
    "no_reply": "command line", "no_snapshot": "command line", "cardd_unavailable": "command line",
    # What went wrong with the console after a game, not with the game: the
    # shell has one line for all of it (I18n.qml, platformText).
    "display_stuck": "platform",
    # Notes of a MUN Shape export, shown by the Shape report with their own words.
    "shape_export_failed": "shape", "shape_export_size": "shape",
}


def written(paths, patterns):
    found = set()
    for path in paths:
        text = (ROOT / path).read_text(encoding="utf-8")
        for pattern in patterns:
            found.update(re.findall(pattern, text))
    return found


def function(name):
    """The text of I18n.qml's function `name`."""
    start = I18N.index(f"\n    function {name}(")
    return I18N[start:I18N.index("\n    }\n", start)]


def launcher():
    """The launcher's sessions, how a game's end is told and the save directory of one, where its notes are written."""
    return "".join((ROOT / "services/mun-launchd" / module).read_text(encoding="utf-8")
                   for module in ("launchd.py", "game_end.py", "directory_saves.py"))


def save_notes():
    """The codes of the notes the launcher puts in a result's `saves`."""
    unverified = re.search(rf'SAVE_UNVERIFIED = \{{"code": "({CODE})"', launcher()).group(1)
    return {code or unverified for line in launcher().splitlines() if re.search(r'notes(\.append\(|": \[|(: List\[dict\])? = \[|, lines = \[)', line)
            for code in re.findall(rf'\{{"code": (?:"({CODE})"|SAVE_UNVERIFIED\["code"\])', line)}


def session_reasons():
    """The reasons the launcher ends a session with."""
    # _end("x", …) and _record("x", …); game_end's Ending("x", …) and reason="x"; the pair a hold of the system
    # button gives; a result written whole.
    ways = (rf'(?:_end|_record|Ending)\(\s*"({CODE})"', rf'\breason="({CODE})"', rf'\("({CODE})", "El jugador', rf'"reason": "({CODE})"')
    return {reason for way in ways for reason in re.findall(way, launcher())}


class ErrorCodeTests(unittest.TestCase):
    def setUp(self):
        self.table = set(re.findall(rf'^\s+"({CODE})": ', function("errorTexts"), re.M))
        self.sent = written(SERVICES, WRITTEN)
        self.shell = written(SHELL, SHELL_WRITTEN)

    def test_the_search_finds_codes_written_each_way(self):
        # One code known to be written each way, in each kind of source.
        for code in ("another_card_active", "manifest_missing", "card_busy", "in_use", "image_needs_recovery"):
            self.assertIn(code, self.sent)
        self.assertIn("launcher_unavailable", self.shell)
        self.assertGreater(len(self.table), 40)

    def test_every_code_a_service_sends_the_shell_has_words(self):
        # A save note's code and a reason are worded elsewhere (below),
        # unless the same word is also an error's code.
        elsewhere = (save_notes() | session_reasons()) - self.table
        self.assertEqual(self.sent - set(NOT_WORDED) - elsewhere - self.table, set())
        self.assertEqual(self.shell - self.table, set())

    def test_the_table_names_no_code_that_nothing_sends(self):
        self.assertEqual(self.table - self.sent - self.shell, set())

    def test_a_code_left_without_words_is_one_a_service_sends(self):
        self.assertEqual(set(NOT_WORDED) - self.sent, set())
        self.assertEqual(set(NOT_WORDED) & self.table, set())

    def test_every_note_of_a_sessions_saves_has_words(self):
        worded = set(re.findall(rf'case "({CODE})":', function("saveNote")))
        self.assertGreaterEqual(len(save_notes()), 10)
        self.assertEqual(save_notes(), worded)

    def test_every_reason_a_session_ends_for_has_words(self):
        reasons = session_reasons()
        self.assertTrue({"exited", "card_removed", "prepare_failed", "interrupted", "gpu_lost", "cancelled"} <= reasons, reasons)
        for name in ("sessionTitle", "sessionText"):
            worded = set(re.findall(rf'case "({CODE})":', function(name)))
            self.assertEqual(reasons - worded, set(), name)

    def test_a_preparation_the_card_service_refuses_has_words(self):
        # The launcher ends the session with the refusal's own code, so a
        # code the card service answers a `stage` with is a reason too: it
        # is a reason with words, or a code of the table, which the
        # interface words a reason it has no case for from.
        self.assertIn('self._end(error.get("code", "prepare_failed")', launcher())
        cardd = (ROOT / "services/mun-cardd/cardd.py").read_text(encoding="utf-8")
        stage = cardd[cardd.index("\n    def stage("):]
        stage = stage[:stage.index("\n    def ", 1)]
        refused = set(re.findall(rf'fail\("({CODE})"', stage)) | set(re.findall(rf'"code":\s*"({CODE})"', stage))
        self.assertTrue({"card_unavailable", "save_pending", "card_mismatch"} <= refused, refused)
        for name in ("sessionTitle", "sessionText"):
            worded = set(re.findall(rf'case "({CODE})":', function(name)))
            self.assertEqual(refused - worded - self.table, set(), name)
            self.assertIn("hasOwnProperty.call(errorTexts(),", function(name))

    def test_no_service_sentence_is_shown(self):
        # The shell reads a service's `message` nowhere: only codes.
        for path in sorted((ROOT / "services/mun-shell/qml").rglob("*.qml")):
            text = path.read_text(encoding="utf-8")
            if path.name == "I18n.qml":
                # platformText asks only whether the launcher reported anything.
                text = text.replace("!platform.message", "")
            self.assertIsNone(re.search(r"\b(?:error|result|saves|platform|reply)\.message\b", text), path.name)
            # A signal's `message` is named where the handler is declared
            # and used nowhere: only its code goes on.
            if path.name != "I18n.qml":
                for line in text.splitlines():
                    rest = re.sub(r"function on[A-Z]\w*\([^)]*\)", "", line.split("//")[0])
                    self.assertIsNone(re.search(r"\bmessage\b", rest), f"{path.name}: {line.strip()}")
            # Nor its `detail` among a dialog's lines: that is for the journal.
            self.assertIsNone(re.search(r"facts\.push\([^\n]*\.detail\b", text), path.name)


if __name__ == "__main__":
    unittest.main()
