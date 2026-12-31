#!/usr/bin/env python3
"""The upstream source archives an image build compiles, Python 3 standard
library only.

What the console needs and Debian's snapshot does not have as the console
needs it is built from its author's release: the compositor's Weston, in every
image, and, for a board, its graphics driver. A declaration names each archive
by an https URL, its SHA-256, its name, version and licence. There are two, and
an image takes both: os/mkosi/pinned-sources.json, for every image, and the
profile's own, os/mkosi/mkosi.profiles/<name>/pinned-sources.json.

The archives are untrusted input like a profile's packages (profiles.py, which
downloads them): only https is followed and a file is kept only if it matches
its SHA-256. The build step reads them, read-only, as sources/<name>.tar.xz.

    source_archives.py check PROFILE_DIR         validate what the profile's images build from
    source_archives.py fetch PROFILE_DIR DEST    download and verify it into DEST; its record on stdout
"""

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from profiles import DIGEST, ProfileError, download, https_url  # noqa: E402

DECLARATION = "pinned-sources.json"
DECLARATION_FORMAT = "mun-pinned-sources/1"
ENTRY_FIELDS = {"name", "version", "url", "sha256", "license"}
NAME = re.compile(r"[a-z][a-z0-9-]{0,63}")
VERSION = re.compile(r"[0-9][A-Za-z0-9.+~-]{0,63}")
SUFFIX = ".tar.xz"


def check_entry(entry: Any, where: str) -> Dict[str, str]:
    """One archive of a declaration, checked."""
    if not isinstance(entry, dict) or set(entry) != ENTRY_FIELDS:
        raise ProfileError(f"{where}: an archive has exactly {', '.join(sorted(ENTRY_FIELDS))}")
    if not all(isinstance(value, str) for value in entry.values()):
        raise ProfileError(f"{where}: every field is text")
    if not NAME.fullmatch(entry["name"]):
        raise ProfileError(f"{where}: name not allowed: {entry['name']!r}")
    where = f"{where} ({entry['name']})"
    if not VERSION.fullmatch(entry["version"]):
        raise ProfileError(f"{where}: version not allowed: {entry['version']!r}")
    if not https_url(entry["url"], f"{where}: url").endswith(SUFFIX):
        raise ProfileError(f"{where}: the URL must end in {SUFFIX}")
    if not DIGEST.fullmatch(entry["sha256"]):
        raise ProfileError(f"{where}: sha256 must be 64 lowercase hexadecimal digits")
    if not entry["license"].strip() or len(entry["license"]) > 256:
        raise ProfileError(f"{where}: state the archive's licence")
    return entry


def read(path: Path) -> List[Dict[str, str]]:
    """The archives of one declaration, checked; none when there is no file."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ProfileError(f"{path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != DECLARATION_FORMAT:
        raise ProfileError(f"{path}: not a {DECLARATION_FORMAT} declaration")
    unknown = set(data) - {"format", "sources", "_comment"}
    if unknown:
        raise ProfileError(f"{path}: unknown {', '.join(sorted(unknown))}")
    entries = data.get("sources")
    if not isinstance(entries, list) or not entries:
        raise ProfileError(f"{path}: sources must list at least one archive (or remove the file)")
    return [check_entry(entry, f"{path}: source {index + 1}") for index, entry in enumerate(entries)]


def declared(profile: Path) -> List[Dict[str, str]]:
    """What an image of `profile` builds from: the common declaration's
    archives (os/mkosi, two levels above the profile) and the profile's own."""
    entries = read(profile.parent.parent / DECLARATION) + read(profile / DECLARATION)
    names = [entry["name"] for entry in entries]
    twice = sorted({name for name in names if names.count(name) > 1})
    if twice:
        raise ProfileError(f"{profile}: source given twice: {', '.join(twice)}")
    return entries


def recorded(info: Dict[str, Any]) -> List[Dict[str, str]]:
    """The archives a BUILD-INFO says its image was built from, checked as a
    declaration's are; none in one made before they were recorded."""
    return [check_entry({key: value for key, value in entry.items() if key != "size"}, "BUILD-INFO: pinned_sources")
            for entry in info.get("pinned_sources") or []]


def matches(path: Path, digest: str) -> bool:
    """Whether `path` is a file with that SHA-256."""
    if not path.is_file():
        return False
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(block)
    return hasher.hexdigest() == digest


def fetch(entries: List[Dict[str, str]], destination: Path, opener: Optional[Callable] = None) -> List[Dict[str, Any]]:
    """Every archive of `entries` into `destination`, verified; one that is
    there already is kept. The record BUILD-INFO keeps of them."""
    records = []
    destination.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        target = destination / f"{entry['name']}{SUFFIX}"
        if not matches(target, entry["sha256"]):
            print(f"== source {entry['name']} {entry['version']}: {entry['url']}", file=sys.stderr, flush=True)
            download(entry["url"], target, entry["sha256"], opener)
            # Read by whoever builds from it or unpacks a published copy.
            target.chmod(0o644)
        records.append({**entry, "size": target.stat().st_size})
    return records


def main(argv: List[str]) -> int:
    try:
        if len(argv) == 2 and argv[0] == "check":
            for entry in declared(Path(argv[1])):
                print(f"source {entry['name']} {entry['version']}")
            return 0
        if len(argv) == 3 and argv[0] == "fetch":
            json.dump(fetch(declared(Path(argv[1])), Path(argv[2])), sys.stdout, indent=2, sort_keys=True)
            sys.stdout.write("\n")
            return 0
    except (ProfileError, OSError) as exc:
        print(f"source_archives: {exc}", file=sys.stderr)
        return 1
    print((__doc__ or "").strip(), file=sys.stderr)
    return 64


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
