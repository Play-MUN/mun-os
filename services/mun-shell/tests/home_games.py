"""Home's game and its save: which copy of a game Home stands on, and when it
offers to continue (qml/stage/HomeGame.qml).

Run by behaviour.py's stage cases, with its stand-ins. What the interface is
told of the games played is not written here: the launcher's own count
(services/mun-launchd/play_time.py) makes it from the sessions each case
plays, so that the two ends of the contract are checked together. Nor is what
Home remembers of a game played on a whole card: the interface keeps it from
the launcher's result, and the cases start from the file it left.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mun-launchd"))

from play_time import PlayTime  # noqa: E402

GAME = "studio.northline"
A, B, C = ("a" * 64, "b" * 64, "c" * 64)          # three editions of it
CARD, OTHER_CARD = "NPT-card-1", "NPT-card-2"     # two whole cards
LIBRARY_SERIAL = "NPT-lib-north"                  # what a game of the library is given once opened
SAVED_AT = 1797214000
WORDS = {
    "en": {"play": "Play", "continue": "Continue", "choose": "Choose in Games",
           "copy": "The copy you played last is not available.",
           "out": "The copy you played last is on a microSD that is not inserted."},
    "es": {"play": "Jugar", "continue": "Continuar", "choose": "Elegir en Juegos",
           "copy": "La copia que jugaste la última vez no está disponible.",
           "out": "La copia que jugaste la última vez está en una microSD que no está puesta."},
}
# Which copy it is does not depend on the language: in Spanish, the cases that
# say each of the words.
IN_SPANISH = ("same", "edition", "from-card", "choose", "card-beside", "card-swapped", "card-swapped-same", "other-card")
# What Home remembers of a session of CARD, as the interface wrote it; and as
# one did that did not keep the card's serial yet.
KEPT, EARLIER = "kept", "earlier"


def session(edition, where="console", saved=True, serial=CARD):
    """One session of the game: its edition, where it saves and whether a save of it was kept."""
    said = {"card_id": GAME, "title": "Northline", "version": "1.0.0", "edition": edition, "where": where}
    if where == "card":
        said["serial"] = serial
    return said, {"ok": True, "synced_at": SAVED_AT, "notes": []} if saved else {"ok": True, "notes": [{"code": "no_save_asked"}]}


def told(sessions):
    """What the launcher tells of the games played after `sessions`, ten minutes each."""
    count = PlayTime(None)
    for number, (said, saves) in enumerate(sessions):
        sid, start = f"s{number}", 1000.0 * number
        count.follow(dict(said, id=sid), start)
        count.follow(dict(said, id=sid), start + 600)
        count.ended(dict(said, session=sid, reason="exited", code=0, saves=saves))
        count.follow(None, start + 601)
    return count.told()


def cases(checks, world_run, package, card_record, chosen_insertion, settings_of):
    """`world_run`, `package`: behaviour.py's; `card_record`: a whole card's
    record in the reader, its game's; `chosen_insertion`: that of a game of
    the library once it is opened; `settings_of`: the settings file that the
    interface left in a case."""

    def row(edition, key="console/northline.mun", location="console"):
        return dict(package("Northline", location, edition=edition, cover=False), id=GAME, key=key, file=key.split("/")[1])

    def in_reader(edition, serial):
        return dict(card_record, serial=serial, edition=edition, info=dict(card_record["info"], id=GAME))

    def opens(card):
        """The card service's part when a game of the library is chosen, as
        its select() plays it: the card in the reader is set aside, and the
        copy asked for comes under a slot and an insertion of its own, read
        first and valid later, with its own edition."""
        def answer(service, cardd, message):
            if message.get("type") != "select":
                return False
            if card:
                cardd.push({"type": "card", "card": dict(card, state="waiting", active=False, info=None)})
            chosen = dict(card_record, slot="c2", insertion=chosen_insertion, serial=LIBRARY_SERIAL,
                          library={"key": message["key"], "location": message["key"].split("/")[0], "saves": "console"})
            service.push({"type": "selected", "ok": True, "slot": "c2", "serial": chosen["serial"]})
            cardd.push({"type": "card", "card": dict(chosen, state="reading", info=None, edition="")})
            time.sleep(0.3)
            cardd.push({"type": "card", "card": dict(chosen, edition=message["edition"], info=dict(card_record["info"], id=GAME))})
            return True
        return answer

    def after(name, played, card, settings):
        """The interface back from the session `played`, with `card` in the reader: the stage, and the settings file it leaves."""
        said, saves = played
        result = dict(said, session=name, reason="exited", code=0, played=600, saves=saves)
        probes, _, output = world_run(name, [{"wait": 1500, "probe": "back"}], first=card, settings=settings,
                                      launcher={"type": "snapshot", "state": "idle", "last_result": result, "played": told([played])})
        return probes.get("back") or {}, settings_of(name), output

    # The card of the session is kept, not the one in the reader when its
    # result is read, whose world is not entered; and none after a game of the
    # library.
    kept = {}
    for language in WORDS:
        name = f"stage-home-save-remember-{language}"
        at, kept[language], output = after(name, session(A, "card"), in_reader(A, CARD), f"[interface]\nlanguage={language}\n")
        checks.expect(name, "a whole card played is remembered by its edition and its serial, and its world is entered",
                      (at.get("home") or {}).get("last") == {"title": "Northline", "version": "1.0.0", "edition": A, "where": "card",
                                                             "serial": CARD, "storage": ""}
                      and f"last-serial={CARD}\n" in kept[language] and (at.get("world") or {}).get("open") is True,
                      (at.get("home"), kept[language], output[-600:]))
    name = "stage-home-save-remember-swapped"
    at, left, output = after(name, session(A, "card"), in_reader(A, OTHER_CARD), "")
    checks.expect(name, "with another card of the same edition in by then, the one played is remembered and the other's world is not entered",
                  f"last-serial={CARD}\n" in left and (at.get("world") or {}).get("open") is False, (at, left, output[-600:]))
    name = "stage-home-save-remember-library"
    at, left, output = after(name, session(A), None, kept["en"])
    checks.expect(name, "a game of the library played after it leaves no card remembered",
                  (at.get("home") or {}).get("last", {}).get("serial") == "" and "last-where=console\n" in left and CARD not in left,
                  (at.get("home"), left, output[-600:]))

    # What was played before (sessions), the last game kept (edition, where; or
    # what a session of CARD left), what is here now; and what Home does: its
    # way, its action, its note, and what A plays: the edition of the game of the
    # library it opens or the serial of the card, None when it goes to Games.
    before_saves = [{"id": GAME, "seconds": 600, "sessions": 1, "last": SAVED_AT, "saved": 1}]
    here_a, here_b, here_c = row(A), row(B), row(C, "console/northline-2.mun")
    situations = [
        ("same", [session(A)], (A, "console"), [here_a], None, "resume", "continue", "", A),
        ("moved", [session(A)], (A, "console"), [row(A, "c1/NORTH-old.mun", "c1")], None, "resume", "continue", "", A),
        ("unsaved", [session(A, saved=False)], (A, "console"), [here_a], None, "resume", "play", "", A),
        ("never", [], (A, "console"), [here_b], None, "new", "play", "copy", B),
        ("edition", [session(A)], (A, "console"), [here_b], None, "resume", "play", "copy", B),
        ("edition-again", [session(A), session(B, saved=False)], (B, "console"), [here_b], None, "resume", "play", "", B),
        ("edition-saved", [session(A), session(B)], (B, "console"), [here_b], None, "resume", "continue", "", B),
        ("edition-back", [session(A), session(B, saved=False)], (B, "console"), [here_a], None, "resume", "continue", "copy", A),
        ("renamed-beside-card", [session(A)], (A, "console"), [row(A, "console/NORTH-old.mun")], in_reader(A, CARD),
         "resume", "continue", "", A),
        ("from-card", [session(A, "card")], KEPT, [here_a], None, "resume", "play", "out", A),
        ("card", [session(A, "card")], KEPT, [], in_reader(A, CARD), "resume", "continue", "", CARD),
        ("card-beside", [session(A, "card")], KEPT, [here_b], in_reader(A, CARD), "resume", "continue", "", CARD),
        ("card-swapped", [session(A, "card")], KEPT, [here_b], in_reader(A, OTHER_CARD), "choose", "choose", "out", None),
        ("card-swapped-same", [session(A, "card")], KEPT, [here_a], in_reader(A, OTHER_CARD), "choose", "choose", "out", None),
        ("card-rewritten", [session(A, "card")], KEPT, [here_b], in_reader(C, CARD), "choose", "choose", "copy", None),
        ("other-card", [session(A, "card")], KEPT, [], in_reader(A, OTHER_CARD), "resume", "play", "out", OTHER_CARD),
        ("card-earlier", [session(A, "card")], EARLIER, [], in_reader(A, CARD), "resume", "continue", "", CARD),
        ("card-earlier-beside", [session(A, "card")], EARLIER, [here_b], in_reader(A, CARD), "choose", "choose", "", None),
        ("card-earlier-out", [session(A, "card")], EARLIER, [here_b], None, "resume", "play", "out", B),
        ("to-card", [session(A)], (A, "console"), [], in_reader(A, CARD), "resume", "play", "copy", CARD),
        ("both", [session(A), session(A, "card")], (A, "console"), [here_a], in_reader(A, CARD), "resume", "continue", "", A),
        ("before", before_saves, (A, "console"), [here_a], None, "resume", "play", "", A),
        ("choose", [session(A)], (A, "console"), [here_b, here_c], None, "choose", "choose", "copy", None),
        ("choose-new", [], None, [here_b, here_c], None, "choose", "choose", "", None),
        ("choose-card", [session(B)], (A, "console"), [here_b], in_reader(B, CARD), "choose", "choose", "copy", None),
    ]
    for case, past, last, packages, card, mode, action, note, opened in situations:
        for language, words in WORDS.items():
            if language == "es" and case not in IN_SPANISH:
                continue
            name = f"stage-home-save-{case}-{language}"
            settings = f"[interface]\nlanguage={language}\n"
            if last in (KEPT, EARLIER):
                settings = kept[language] if last == KEPT else kept[language].replace(f"last-serial={CARD}\n", "")
            elif last:
                settings += "[home]\nlast-title=Northline\nlast-version=1.0.0\nlast-edition={}\nlast-where={}\n".format(*last)
            probes, received, output = world_run(
                name, [{"wait": 1500, "probe": "home"}, {"wait": 50, "key": "a"}, {"wait": 1500, "probe": "after"}],
                first=card, settings=settings, answer=opens(card), shelves={"locations": ["console", "c1"], "packages": packages},
                launcher={"type": "snapshot", "state": "idle", "played": past if past is before_saves else told(past)})
            at, then = ((probes.get(label) or {}) for label in ("home", "after"))
            home = at.get("home") or {}
            checks.expect(name, f"Home's way is {mode!r}, its action {words[action]!r}, and it says what became of the last copy",
                          (home.get("mode"), home.get("title"), home.get("actions"), home.get("note"))
                          == (mode, "Northline", [words[action]], words[note] if note else ""), (home, output[-600:]))
            asked = [m["edition"] for m in received if m.get("type") == "select"]
            launches = [m for m in received if m.get("type") == "launch"]
            if opened is None:
                checks.expect(name, "A opens nothing: it goes to Games, where the copies are",
                              not asked and not launches and then.get("destination") == "games" and then.get("zone") == "content"
                              and (then.get("games") or {}).get("titles") == ["Northline", "Northline"], (received, then))
            else:
                played = ([], [opened]) if opened in (CARD, OTHER_CARD) else ([opened], [LIBRARY_SERIAL])
                checks.expect(name, "A plays the copy Home stands on, once: a card in the reader needs no opening",
                              (asked, [m["serial"] for m in launches]) == played, (received, then.get("dialog")))
