"""The scene files mun-displayd plays: SCENE.bin in a directory, whole
frames of panel.FRAME bytes. A name and a file are untrusted until checked:
`load_scene` refuses a bad name, a link, an empty or partial file and one
past SCENE_MAX before it is used. A file that is not there is said apart
(MissingScene): a console may carry only some scenes, or none, and asking
for one it lacks is not a mistake.

A scene with words may also be there in a language: SCENE.LANG.bin (LANG
two lower-case letters, `welcome.es.bin`). Asked for in a language,
`load_scene` takes that file when it is there and SCENE.bin when it is not;
the scene's name never carries the language."""
import os
import re
from typing import Optional

from panel import FRAME

SCENE_MAX = 64 << 20
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
LANGUAGE = re.compile(r"[a-z]{2}\Z")


class MissingScene(ValueError):
    """The scene's file is not in the directory (ENOENT)."""


def check_language(language: object) -> str:
    if not isinstance(language, str) or not LANGUAGE.match(language):
        raise ValueError("bad language %r (two lower-case letters)" % (language,))
    return language


def load_scene(scenes: str, name: object, language: Optional[str] = None) -> bytes:
    """NAME.LANGUAGE.bin from the directory `scenes` when a language is given and that file is there, else
    NAME.bin; MissingScene when neither is there, ValueError for a bad name or language, or a file that is not
    whole frames (a broken NAME.LANGUAGE.bin is not passed over for NAME.bin)."""
    if not isinstance(name, str) or not NAME.match(name):
        raise ValueError("bad scene name %r" % (name,))
    if language is not None:
        try:
            return _read(scenes, "%s.%s" % (name, check_language(language)))
        except MissingScene:
            pass
    return _read(scenes, name)


def _read(scenes: str, stem: str) -> bytes:
    path = os.path.join(scenes, stem + ".bin")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            size = os.fstat(fd).st_size
            if size == 0 or size % FRAME or size > SCENE_MAX:
                raise ValueError("%s: %d bytes is not a whole number of frames (1..%d MiB)" % (stem, size, SCENE_MAX >> 20))
            data = b""
            while len(data) < size:
                part = os.read(fd, size - len(data))
                if not part:
                    break
                data += part
        finally:
            os.close(fd)
    except FileNotFoundError as error:
        raise MissingScene("%s: %s" % (stem, error.strerror)) from error
    except OSError as error:
        raise ValueError("%s: %s" % (stem, error.strerror)) from error
    if len(data) != size:
        raise ValueError("%s: changed while read" % stem)
    return data
