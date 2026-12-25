"""How long each game has been played on this console, for the player.

One small JSON file, one entry per game (its `card.id`: an update of a game
goes on with its time):

    {"v": 1, "games": {"mun.collect": {"seconds": 5025, "sessions": 3, "last": 1797214784}}}

`seconds` counts while the game runs, from its start to its end: neither its
preparation nor the return to the menus. `sessions` are the times it was
started, and `last` when it was last seen running, by the console's clock,
which may have no battery and proves nothing on its own.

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
from typing import Any, Callable, Dict, Optional

VERSION = 1
SAVE_EVERY = 300.0
# Far more games than a console holds: past them, the one played longest ago
# is forgotten.
MAX_GAMES = 1000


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
        self.games: Dict[str, Dict[str, float]] = {}
        self._session: Optional[str] = None
        self._game = ""
        self._seen = self._saved = 0.0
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
            self._session, self._game, self._seen, self._saved = sid, game, now, now
            self._entry()["sessions"] += 1
        if self._session is None:
            return
        entry = self._entry()
        entry["seconds"] += now - self._seen
        entry["last"] = self.wall()
        self._seen = now
        if now - self._saved >= SAVE_EVERY:
            self._save(now)

    def _entry(self) -> Dict[str, float]:
        if self._game not in self.games and len(self.games) >= MAX_GAMES:
            del self.games[min(self.games, key=lambda game: self.games[game]["last"])]
        return self.games.setdefault(self._game, {"seconds": 0.0, "sessions": 0, "last": self.wall()})

    def _load(self, path: Path) -> None:
        try:
            kept = json.loads(path.read_text())
            self.games = {
                game: {name: int(entry[name]) for name in ("seconds", "sessions", "last")}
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
        if self.path is None:
            return
        whole = {
            game: {name: int(value) for name, value in entry.items()} for game, entry in self.games.items()
        }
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
