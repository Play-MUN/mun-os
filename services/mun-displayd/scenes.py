"""The scene files mun-displayd plays: SCENE.bin in a directory, whole
frames of panel.FRAME bytes. A name and a file are untrusted until checked:
`load_scene` refuses a bad name, a link, an empty or partial file and one
past SCENE_MAX before it is used. A file that is not there is said apart
(MissingScene): a console may carry only some scenes, or none, and asking
for one it lacks is not a mistake."""
import os
import re

from panel import FRAME

SCENE_MAX = 64 << 20
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


class MissingScene(ValueError):
    """The scene's file is not in the directory (ENOENT)."""


def load_scene(scenes: str, name: object) -> bytes:
    """NAME.bin from the directory `scenes`; MissingScene when it is not there, ValueError for a bad name or a
    file that is not whole frames."""
    if not isinstance(name, str) or not NAME.match(name):
        raise ValueError("bad scene name %r" % (name,))
    path = os.path.join(scenes, name + ".bin")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            size = os.fstat(fd).st_size
            if size == 0 or size % FRAME or size > SCENE_MAX:
                raise ValueError("%s: %d bytes is not a whole number of frames (1..%d MiB)" % (name, size, SCENE_MAX >> 20))
            data = b""
            while len(data) < size:
                part = os.read(fd, size - len(data))
                if not part:
                    break
                data += part
        finally:
            os.close(fd)
    except FileNotFoundError as error:
        raise MissingScene("%s: %s" % (name, error.strerror)) from error
    except OSError as error:
        raise ValueError("%s: %s" % (name, error.strerror)) from error
    if len(data) != size:
        raise ValueError("%s: changed while read" % name)
    return data
