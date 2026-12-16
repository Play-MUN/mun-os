#!/usr/bin/env python3
"""mun-performance: the console at its fastest while a game runs.

    mun-performance on     before a game starts
    mun-performance off    after it has ended

`on` sets every CPU frequency policy and every devfreq device (the GPU among
them) that offers the `performance` governor to it, after keeping the
governor each one had in STATE. `off` puts those governors back and removes
STATE. A second `on` keeps the first one's record, so `off` always returns
to what the console had before any game. Run as root by
mun-performance.service (Type=oneshot, RemainAfterExit), which the
launcher starts before a game's unit and stops at the session's cleanup.

The kernel's thermal limits stay in force: `performance` asks for the
highest frequency, and a hot board is still held below it. Measured on the
Dragon Q6A with a Godot game at 1080p: render CPU time per frame 9.8 ms
with the default governors, 4.2–4.5 ms at performance; the GPU, which had
dropped from 812 to 315 MHz now and then, stayed at 812 MHz.

A device that cannot be set is reported and skipped: a game is never kept
from starting for this. Exit status 1 for a record or restore failure, 64 for invalid commands.
Standard library only.
"""

import glob
import json
import os
import sys
from typing import Dict, List, Tuple

SYSFS = os.environ.get("MUN_PERFORMANCE_SYSFS", "/sys")
STATE = os.environ.get("MUN_PERFORMANCE_STATE", "/run/mun-performance/governors.json")
GOVERNOR = "performance"


def say(message: str) -> None:
    print("mun-performance: " + message, flush=True)


def targets() -> List[Tuple[str, str]]:
    """(governor file, available governors file) of each device that may run
    at performance."""
    found = []
    for policy in sorted(glob.glob(os.path.join(SYSFS, "devices/system/cpu/cpufreq/policy*"))):
        found.append((os.path.join(policy, "scaling_governor"), os.path.join(policy, "scaling_available_governors")))
    for device in sorted(glob.glob(os.path.join(SYSFS, "class/devfreq/*"))):
        found.append((os.path.join(device, "governor"), os.path.join(device, "available_governors")))
    return found


def read(path: str) -> str:
    with open(path) as f:
        return f.read().strip()


def write(path: str, value: str) -> None:
    with open(path, "w") as f:
        f.write(value)


def previous() -> Dict[str, str]:
    try:
        with open(STATE) as f:
            saved = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(saved, dict) or any(
        not isinstance(value, str) or not value or len(value.split()) != 1 for value in saved.values()
    ):
        raise ValueError("invalid governor record")
    return saved


def record(kept: Dict[str, str]) -> None:
    # Save the original values before the first write, even on partial starts.
    os.makedirs(os.path.dirname(STATE), mode=0o700, exist_ok=True)
    temporary = STATE + ".new"
    with open(temporary, "w") as f:
        json.dump(kept, f, indent=1, sort_keys=True)
    os.replace(temporary, STATE)


def supports_performance(governor: str, available: str) -> bool:
    if GOVERNOR in read(available).split():
        return True
    # Linux devfreq can load the governor on the first write. Restrict
    # that request to a GPU identified by firmware, never an arbitrary bus.
    if os.path.basename(governor) != "governor":
        return False
    node = os.path.join(os.path.dirname(governor), "device/of_node/name")
    try:
        return read(node).rstrip("\x00") == "gpu"
    except FileNotFoundError:
        return False


def turn_on() -> None:
    kept = previous()
    pending = []
    for governor, available in targets():
        try:
            if supports_performance(governor, available):
                current = read(governor)
                if current != GOVERNOR:
                    kept.setdefault(governor, current)
                    pending.append(governor)
        except OSError as error:
            say(f"{governor}: {error.strerror}")
    record(kept)
    changed = 0
    for governor in pending:
        try:
            write(governor, GOVERNOR)
            changed += 1
        except OSError as error:
            say(f"{governor}: {error.strerror}")
    say(f"on: {changed} devices changed, {len(kept)} originals kept")


def turn_off() -> bool:
    kept = previous()
    if not kept:
        say("off: nothing to put back")
        return True
    available = dict(targets())
    pending = {}
    for governor, value in sorted(kept.items()):
        try:
            # Accept only rediscovered paths and values still offered by this device.
            if governor not in available or value not in read(available[governor]).split():
                raise ValueError("device or original governor unavailable")
            if read(governor) == GOVERNOR:
                write(governor, value)
        except (OSError, ValueError) as error:
            pending[governor] = value
            say(f"{governor}: {error}")
    if pending:
        record(pending)
        return False
    os.remove(STATE)
    say("off: all recorded devices released")
    return True


def main(argv: List[str]) -> int:
    try:
        if argv[1:] == ["on"]:
            turn_on()
        elif argv[1:] == ["off"]:
            return 0 if turn_off() else 1
        else:
            print("usage: mun-performance on | off", file=sys.stderr)
            return 64
    except (OSError, ValueError) as error:
        say(f"cannot switch governors: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
