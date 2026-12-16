"""What holds of a directory save whatever happened to the session
(docs/saves.md, services/mun-launchd/README.md: *What holds through every
recovery*).

Each walk is one session of a game with two save units over one card,
taken through steps drawn from a seed: the game writes a unit or removes
one, time passes, the launcher is restarted, the card service loses an
answer, is out of reach, takes no save while it still answers what the
card holds, or fails a write, and the session's directory refuses a file,
a removal, the reading of its record or the reading of what else it
keeps. The services are
the real ones, joined as in test_save_roundtrip; the card is read after
every step through the card service's own copy for the next launch.

Nothing here expects a particular outcome of a particular walk. After
every step:

- a unit the card held is still on it, and never in an earlier version
  than the card held before (every version the game writes is new);
- the session keeps no more files beside its record than its bound.

And at the end of every walk the faults stop, the game saves both units
and stops: the card holds exactly those, the session kept nothing beside
its record, and the player is told it was saved."""
import contextlib
import errno
import os
import random
import sys
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_save_roundtrip as roundtrip  # noqa: E402

card_link, cardd, directory_saves = roundtrip.card_link, roundtrip.cardd, roundtrip.directory_saves
UNITS = (roundtrip.UNIT, roundtrip.SLOT)
# The files of the session's directory that can be refused, by the fault that refuses each.
REFUSED = {"synced.json": "no record", "others.json": "no others", "failed.json": "no failed", "unanswered.json": "no unanswered"}
FAULTS = tuple(REFUSED.values()) + ("no removal", "record unread", "kept unread")
STEPS = ("write", "write", "write", "delete", "run", "run", "restart", "lose", "down", "unsent", "fail", "fault", "fault")


def version_bytes(version):
    """A unit as valid as any other, different for every version."""
    return zlib.compress(b"<Flag a='%d'/><Pos x='1' y='2'/>\n\0" % version)


@contextlib.contextmanager
def weather(record):
    """The faults of the session's directory, each on while its name is in
    the set this yields: a file that cannot be made or renamed onto ("no
    space"), payloads that cannot be removed, and a record or any other
    file kept there that cannot be opened (I/O errors)."""
    on, replace, os_open, unlink, opener = set(), os.replace, os.open, Path.unlink, open

    def refuse(path):
        if REFUSED.get(Path(path).name) in on:
            raise OSError(errno.ENOSPC, "No space left on device")

    def replacing(source, target, *args, **kwargs):
        refuse(target)
        return replace(source, target, *args, **kwargs)

    def opening(path, flags, *args, **kwargs):
        if flags & os.O_CREAT:
            refuse(path)
        return os_open(path, flags, *args, **kwargs)

    def unlinking(path, *args, **kwargs):
        if path.name.startswith("payload-") and "no removal" in on:
            raise OSError(errno.EIO, "Input/output error")
        return unlink(path, *args, **kwargs)

    def reading(path, *args, **kwargs):
        if path == record and "record unread" in on:
            raise OSError(errno.EIO, "Input/output error")
        if isinstance(path, Path) and path.parent == record.parent and path != record and "kept unread" in on:
            raise OSError(errno.EIO, "Input/output error")
        return opener(path, *args, **kwargs)
    with patch.multiple(os, replace=replacing, open=opening), patch.object(Path, "unlink", unlinking), patch("builtins.open", reading):
        yield on


class Walk:
    """One session and what is known of it from outside: what the game
    has in its directory, and the newest version of each unit the card
    was seen to hold."""

    def __init__(self, case, seed):
        self.case, self.rng, self.rig = case, random.Random(seed), roundtrip.Rig(case)
        self.sync_dir = self.rig.h.m.sync.sync_dir
        self.latest, self.versions, self.game, self.seen = 0, {}, {}, {}
        self.trail = [f"seed {seed}"]

    def write(self, name):
        self.latest += 1
        data = version_bytes(self.latest)
        self.versions[data] = self.latest
        self.game[name] = data
        self.rig.session.write(self.rig.h, name, data)
        self.trail.append(f"write {name} v{self.latest}")

    def run(self):
        """Time passes, the services come to rest, and the launcher gives
        up on every answer that was lost."""
        rig, first = self.rig, len(self.rig.requests)
        rig.tick(); rig.settle()
        for number in range(first, len(rig.requests)):
            if number in rig.lose:
                rig.tick(card_link.SAVE_TIMEOUT)
                rig.answer_times_out(number)
        rig.settle()
        self.trail.append("run")

    def step(self, faults):
        rig, kind = self.rig, self.rng.choice(STEPS)
        if kind == "write":
            self.write(self.rng.choice(UNITS))
            if self.rng.random() < 0.7:
                self.run()
        elif kind == "delete":
            name = self.rng.choice(UNITS)
            if name in self.game:
                (rig.h.savedir / name).unlink()
                del self.game[name]
                self.trail.append(f"delete {name}")
        elif kind == "run":
            self.run()
        elif kind == "restart":
            rig.launcher_restarts()
            self.trail.append("restart")
        elif kind == "lose":
            rig.lose.add(len(rig.requests))
            self.trail.append("the next answer is lost")
        elif kind == "down":
            rig.down = not rig.down
            self.trail.append("card service out of reach" if rig.down else "card service back")
        elif kind == "unsent":
            rig.unsent = not rig.unsent
            self.trail.append("no save can be sent" if rig.unsent else "saves can be sent again")
        elif kind == "fail":
            rig.fail_write[rig.writes] = cardd.CardError("no_space", "No hay espacio en la tarjeta para guardar la partida")
            self.trail.append("the next write fails")
        else:
            fault = self.rng.choice(FAULTS)
            faults ^= {fault}
            self.trail.append(f"{fault}: {'on' if fault in faults else 'off'}")

    def kept(self):
        return sorted(set(os.listdir(self.sync_dir)) - {"synced.json"})

    def card(self):
        return roundtrip.next_launch_units(self.rig) if self.rig.next_launch() is not None else {}

    def holds(self):
        """The invariants of every step. Returns what the card holds."""
        case, held, told = self.case, self.card(), "; ".join(self.trail)
        for name, version in self.seen.items():
            case.assertIn(name, held, f"a unit the card held is gone from it: {told}")
            case.assertGreaterEqual(self.versions[held[name]], version, f"{name} went back on the card: {told}")
        self.seen.update((name, self.versions[data]) for name, data in held.items())
        case.assertLessEqual(len(self.kept()), directory_saves.KEPT_PAYLOADS_MAX, told)
        return held

    def recovers(self, faults):
        rig = self.rig
        faults.clear()
        rig.down = rig.unsent = False
        rig.lose.difference_update(range(len(rig.requests), max(rig.lose, default=0) + 1))      # no answer still to be lost
        rig.fail_write.clear()
        self.trail.append("every fault stops")
        for name in UNITS:
            self.write(name)
        self.run(); self.run()
        told = "; ".join(self.trail)
        self.case.assertEqual((self.holds(), self.kept()), (self.game, []), told)
        rig.game_stops(); rig.settle()
        self.case.assertEqual((rig.notes(), self.card()), ((["saved"], True), self.game), told)


class ThroughEveryRecovery(unittest.TestCase):
    SEEDS, STEPS = 150, 30

    def test_no_unit_is_lost_or_taken_back_and_the_session_recovers(self):
        for seed in range(self.SEEDS):
            with self.subTest(seed=seed):
                try:
                    walk = Walk(self, seed)
                    with weather(walk.sync_dir / "synced.json") as faults:
                        for _ in range(self.STEPS):
                            walk.step(faults)
                            walk.holds()
                        walk.recovers(faults)
                finally:
                    self.doCleanups()       # each walk has its own services and card

    def test_the_walks_reach_the_states_they_are_about(self):
        # The walks would say nothing if their steps never met: counted
        # here, over the same seeds, are the sessions that at some step
        # kept a write in doubt, kept as many files as they may, were
        # adopted while their record could not be read, and kept a write
        # in doubt that could not be read back.
        doubt = full = unread = witness = 0
        for seed in range(self.SEEDS):
            try:
                walk = Walk(self, seed)
                met = set()
                with weather(walk.sync_dir / "synced.json") as faults:
                    for _ in range(self.STEPS):
                        walk.step(faults)
                        kept = walk.kept()
                        met.update(name.split(".")[0].split("-")[0] for name in kept)
                        if len(kept) == directory_saves.KEPT_PAYLOADS_MAX:
                            met.add("full")
                        if walk.trail[-1] == "restart" and "record unread" in faults:
                            met.add("unread")
                        if "kept unread" in faults and {"unanswered", "failed", "others", "payload"} & met:
                            met.add("witness")
            finally:
                self.doCleanups()
            doubt += bool(met & {"unanswered", "failed", "others"})
            full += "full" in met
            unread += "unread" in met
            witness += "witness" in met
        self.assertGreater(min(doubt, full, unread, witness), 0, (doubt, full, unread, witness))


if __name__ == "__main__":
    unittest.main()
