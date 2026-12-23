"""Whether the GPU failed under a game (docs/runtime.md, "When the GPU fails").

A game that loses the GPU ends badly by itself, as it would for a fault of its
own. What tells the two apart is the kernel's record of the GPU: its driver
says that it recovered the GPU and names the process whose work hung it, by
its command line. Only that line, of this session's game, is evidence. An error
of the display controller, which the same driver prints under the same
device's name, is not, nor is a fault of another process or of before.

The lines that go with it are kept, for whoever has to find out why, in a
private file of bounded size (keep()); nothing of them leaves the console.

Contract: at most READ_TIMEOUT twice. One look at a time: a session's, from the
launcher's loop when its result depends on it, or beside it. Without a readable journal there is no evidence.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional

READ_TIMEOUT = 3.0
# msm (Adreno), drivers/gpu/drm/msm/msm_gpu.c, recover_worker():
#   "%s: offending task: %s (%s)" - the GPU's chip id, the process's name and
#   its command line, printed after "%s: hangcheck recover!".
OFFENDER = re.compile(r"\*ERROR\* (?P<gpu>\S+): offending task: (?P<name>.*?) \((?P<command>.*)\)$")
# What is kept beside it: the GPU's own lines, from any of the driver's functions.
RELATED = re.compile(r"\b(gpu|adreno|gmu|hangcheck|msm|iommu|smmu)\b", re.IGNORECASE)

FAULTS_KEPT = 8
LINES_MAX, LINE_MAX = 200, 500
SYSLOG_KERNEL = "0"


class KernelLine(NamedTuple):
    at: float  # CLOCK_MONOTONIC, seconds
    text: str


Read = Callable[[List[str], float], "subprocess.CompletedProcess[str]"]


def _run(command: List[str], timeout: float) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        command, capture_output=True, text=True, errors="replace", check=False, timeout=timeout
    )


def kernel_lines(since: float, run: Read = _run) -> List[KernelLine]:
    """What the kernel said from `since` on, as the journal kept it. Lines a
    program wrote into the kernel's log are not the kernel's: the kernel
    itself never lets them take its own facility."""
    try:
        # What was said just now may still be on its way to the journal.
        run(["journalctl", "--sync"], READ_TIMEOUT)
        done = run(
            [
                "journalctl",
                "--dmesg",
                "--boot=0",
                "--output=json",
                "--no-pager",
                "--output-fields=MESSAGE,SYSLOG_FACILITY,_SOURCE_MONOTONIC_TIMESTAMP",
                "--lines=2000",
            ],
            READ_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    lines = []
    for line in done.stdout.splitlines():
        try:
            entry: Dict[str, object] = json.loads(line)
            at = int(str(entry.get("_SOURCE_MONOTONIC_TIMESTAMP"))) / 1e6
        except (ValueError, RecursionError, AttributeError):
            continue
        text = entry.get("MESSAGE")
        if (
            isinstance(text, str)
            and at >= since
            and entry.get("SYSLOG_FACILITY", SYSLOG_KERNEL) == SYSLOG_KERNEL
        ):
            lines.append(KernelLine(at, text))
    return lines


def evidence(program: Path, lines: List[KernelLine]) -> Optional[Dict[str, Any]]:
    """The GPU's fault under `program`, the session's own copy of its game (no
    other process has its path), or None: {"at", "gpu", "lines"}."""
    for line in lines:
        found = OFFENDER.search(line.text)
        if found and (found["command"] == str(program) or found["command"].startswith(f"{program} ")):
            related = [
                f"[{other.at:.6f}] {other.text[:LINE_MAX]}" for other in lines if RELATED.search(other.text)
            ]
            return {"at": line.at, "gpu": found["gpu"], "lines": related[-LINES_MAX:]}
    return None


def keep(directory: Path, sid: str, fault: Dict[str, Any], facts: Dict[str, object]) -> Path:
    """Write the fault of session `sid` for its later study, and drop the
    oldest beyond FAULTS_KEPT. Raises OSError when it cannot be written."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"{sid}.json"
    part = directory / f".{sid}.part"
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump({"format": 1, "session": sid, **facts, **fault}, out, indent=1)
        out.flush()
        os.fsync(out.fileno())
    os.replace(part, path)
    kept = sorted(directory.glob("*.json"), key=lambda entry: entry.stat().st_mtime, reverse=True)
    for old in kept[FAULTS_KEPT:]:
        old.unlink(missing_ok=True)
    return path


class GpuFaults:
    """The GPU's faults of this console's sessions: found, and kept in `directory`."""

    def __init__(
        self,
        directory: Path,
        log: Callable[[str], None],
        read: Callable[[float], List[KernelLine]] = kernel_lines,
    ):
        self.directory, self.log, self.read = directory, log, read

    def under(
        self, sid: str, program: Path, since: float, facts: Dict[str, object]
    ) -> Optional[Dict[str, Any]]:
        """The fault under `program` since `since` (monotonic seconds), or
        None. One that cannot be written down is a fault all the same."""
        fault = evidence(program, self.read(since))
        if fault is None:
            return None
        try:
            self.log(
                f"session {sid}: the kernel names the game in a GPU fault; kept in {keep(self.directory, sid, fault, facts)}"
            )
        except OSError as exc:
            self.log(
                f"session {sid}: the kernel names the game in a GPU fault, which could not be kept: {exc}"
            )
        return fault
