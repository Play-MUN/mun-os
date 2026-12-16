"""The game package's file name: one rule for the console's library, this tool and the developer kit.

A game package is a game's image kept as a file (docs/library.md). Its name
is `STEM.mun`; `STEM.mundisk`, the name before it, is read for good, as a
removable medium is read-only to the console, which never renames what it
holds. The stem is what a person names a file: 1 to STEM_MAX characters,
ASCII letters, digits, spaces, dots, dashes and underscores, beginning with a
letter or a digit, so never a hidden file (such as the "._NAME" a Mac leaves
beside each file it copies to a medium). The suffix is written in lowercase.

Only the base name is checked: the folders around it may be named anything.
The file name is where a package is, never what it is: it enters neither the
game's edition (mun_card.edition) nor the title the console shows, which is
the manifest's.
"""

import re
import unicodedata
from typing import Optional

WRITTEN = ".mun"                      # what a tool writes
SUFFIXES = (WRITTEN, ".mundisk")      # what the console's library reads
STEM_MAX = 120
_STEM = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,%d}" % (STEM_MAX - 1))
_KEEP = re.compile(r"[^A-Za-z0-9 ._-]+")


def suffix(name: str) -> Optional[str]:
    """The package suffix `name` ends in (".mun" or ".mundisk"), or None."""
    return next((each for each in SUFFIXES if name.endswith(each)), None)


def ending(name: str) -> Optional[str]:
    """A package suffix as `name` writes it, in any case (".MUN" included), or None: what a person meant as a
    package, read or not. Only the lowercase suffix is read (`suffix`)."""
    return next((name[-len(each):] for each in SUFFIXES if name.lower().endswith(each)), None)


def problem(name: str) -> Optional[str]:
    """Why `name`, a file's base name, is not a game package's name, or None when it is."""
    if "/" in name or "\\" in name:
        return "it is a path, not a file's name"
    read = suffix(name)
    if read is None:
        written = ending(name)
        if written is not None:
            return f"its ending {written} is read only in lowercase, {written.lower()}"
        return "it does not end in " + " or ".join(SUFFIXES)
    stem = name[:-len(read)]
    if not stem:
        return "it has no name before " + read
    if len(stem) > STEM_MAX:
        return f"its name before {read} has more than {STEM_MAX} characters"
    if not _STEM.fullmatch(stem):
        return ("its name may hold only letters, digits, spaces, dots, dashes and underscores (ASCII), "
                "beginning with a letter or a digit")
    return None


def suggested(name: str) -> str:
    """A name close to `name` that the rule accepts, ending in WRITTEN: what a tool offers when it refuses one."""
    stem = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    written = ending(stem)
    if written is not None:
        stem = stem[:-len(written)]
    elif stem.endswith(".img"):
        stem = stem[:-len(".img")]
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    stem = _KEEP.sub("-", stem).lstrip(" ._-")[:STEM_MAX].rstrip(" ")
    return (stem or "game") + WRITTEN
