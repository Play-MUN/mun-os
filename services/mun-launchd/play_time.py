"""How long each game has been played on this console, for the player.

One small JSON file, one entry per game (its `card.id`: an update of a game
goes on with its time):

    {"v": 1, "games": {"mun.collect": {"seconds": 5025, "sessions": 3, "last": 1797214784,
                                       "saves": [{"edition": "3f…", "where": "console"}]}}}

`seconds` counts while the game runs, from its start to its end: neither its
preparation nor the return to the menus. `sessions` are the times it was
started, and `last` when it was last seen running, by the console's clock,
which may have no battery and proves nothing on its own.

`saves` are the saves a session has told were kept, the last one last. The time
is the game's, whichever copy of it was played; a save is not: it belongs to an
edition and to where that copy saves, the console or one whole card, named by
its serial (docs/library.md). A file written before they were told apart names
none (`saved`), and none is made up from it.

It is written when a game ends and every `SAVE_EVERY` seconds while one
runs, so that a console that loses power loses at most that much of it. It
never leaves the console. A file that cannot be written costs the count,
never the game; one that cannot be read is put aside and the count begins
again.
"""

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

VERSION = 1
SAVE_EVERY = 300.0
# Far more games than a console holds: past them, the one played longest ago
# is forgotten.
MAX_GAMES = 1000
# The interface is told of the ones played last: a bounded message.
MAX_TOLD = 200
# The saves of one game that are told apart: more copies of it than are played.
# Past them, the one kept longest ago is forgotten.
MAX_SAVES = 8
COUNTS = ("seconds", "sessions", "last")
# What a result's notes say of a save that was kept (docs/runtime.md).
SAVE_KEPT = ("saved", "saved_earlier")


def save_of(said: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The save that a session's result, or this file, speaks of: `edition`,
    `where` and, for a whole card, its `serial`. None unless it says them all:
    a save that could be of two copies is of neither."""
    save: Dict[str, str] = {}
    for name in ("edition", "where", "serial") if said.get("where") == "card" else ("edition", "where"):
        value = said.get(name)
        if not isinstance(value, str) or not value:
            return None
        save[name] = value
    return save if save["where"] in ("console", "card") else None


class PlayTime:
    """Follows the game that runs, at every tick of the launcher; with no
    path it counts and keeps nothing."""

    def __init__(
        self,
        path: Optional[Path],
        *,
        wall: Callable[[], float] = time.time,
        log: Callable[[str], None] = lambda line: None,
    ):
        self.path = path
        self.wall = wall
        self.log = log
        self.games: Dict[str, Dict[str, Any]] = {}
        self._session: Optional[str] = None
        self._game = ""
        self._followed: Optional[str] = None  # the session counted last, also once it is over
        self._began = self._seen = self._saved = 0.0
        self._warned = False
        if path is not None:
            self._load(path)

    def follow(self, session: Optional[Dict[str, Any]], now: float) -> None:
        """The session whose game runs at `now`, on a clock that only goes
        forward, or None while none does."""
        sid = str(session["id"]) if session else None
        if sid != self._session:
            if self._session is not None:
                self._save(now)
            self._session = None
            game = session.get("card_id") if session else None
            if sid is None or not isinstance(game, str) or not game:
                return
            self._session = self._followed = sid
            self._game = game
            self._began = self._seen = self._saved = now
            self._entry()["sessions"] += 1
        if self._session is None:
            return
        entry = self._entry()
        entry["seconds"] += now - self._seen
        entry["last"] = self.wall()
        self._seen = now
        if now - self._saved >= SAVE_EVERY:
            self._save(now)

    def of(self, session: Dict[str, Any]) -> Dict[str, int]:
        """What that session's result says of its game: `played`, the whole
        seconds it ran, or nothing when it never did."""
        return {"played": int(self._seen - self._began)} if str(session["id"]) == self._followed else {}

    def ended(self, result: Dict[str, Any]) -> None:
        """A session's result: a save it tells was kept is noted, as the save
        of the copy that was played."""
        saves, entry = result.get("saves") or {}, self.games.get(str(result.get("card_id")))
        kept = saves.get("synced_at") or any(
            note.get("code") in SAVE_KEPT for note in saves.get("notes") or ()
        )
        save = save_of(result) if kept else None
        if entry is None or save is None or entry["saves"][-1:] == [save]:
            return
        entry["saves"] = ([other for other in entry["saves"] if other != save] + [save])[-MAX_SAVES:]
        self._write()

    def told(self) -> List[Dict[str, Any]]:
        """The games as the interface is told of them, the last played first."""
        last = sorted(self.games.items(), key=lambda item: item[1]["last"], reverse=True)[:MAX_TOLD]
        return [{"id": game, **self._whole(entry)} for game, entry in last]

    @staticmethod
    def _whole(entry: Dict[str, Any]) -> Dict[str, Any]:
        """An entry as it is written and told: whole seconds."""
        return {**{name: int(entry[name]) for name in COUNTS}, "saves": entry["saves"]}

    def _entry(self) -> Dict[str, Any]:
        if self._game not in self.games and len(self.games) >= MAX_GAMES:
            del self.games[min(self.games, key=lambda game: self.games[game]["last"])]
        return self.games.setdefault(
            self._game, {"seconds": 0.0, "sessions": 0, "last": self.wall(), "saves": []}
        )

    def _load(self, path: Path) -> None:
        try:
            kept = json.loads(path.read_text())
            self.games = {
                game: {
                    **{name: int(entry[name]) for name in COUNTS},
                    "saves": [save for save in map(save_of, entry.get("saves", ())) if save][-MAX_SAVES:],
                }
                for game, entry in kept["games"].items()
            }
        except FileNotFoundError:
            return
        except (OSError, ValueError, OverflowError, KeyError, TypeError, AttributeError) as exc:
            self.log(f"warning: the time played could not be read; it is counted from now on: {exc}")
            try:
                path.replace(path.with_suffix(".damaged"))
            except OSError:
                pass

    def _save(self, now: float) -> None:
        self._saved = now
        self._write()

    def _write(self) -> None:
        if self.path is None:
            return
        whole = {game: self._whole(entry) for game, entry in self.games.items()}
        tmp = self.path.with_suffix(".tmp")
        try:
            with open(tmp, "w") as out:
                json.dump({"v": VERSION, "games": whole}, out)
                out.flush()
                os.fsync(out.fileno())
            tmp.replace(self.path)
        except OSError as exc:
            if not self._warned:
                self._warned = True
                self.log(f"warning: the time played could not be written to {self.path}: {exc}")
