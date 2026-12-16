"""The player's front-display preferences: their Off and their brightness.

`Preferences` keeps them in a file, replaced whole (temporary file, fsync,
rename, fsync of the folder), and marks an Off in a second file that lasts
until the next boot, so that an Off the disk refuses still holds across a
restart of the service in the same boot. `save` says what it achieved and
never more: "kept", "this_boot" or "not_kept". `load` says when the file
cannot be believed (`known` False): the display then stays dark until the
player chooses again. `Remembered` keeps them in memory only, for tests."""
import json
import os
from typing import Any, Dict

import journal
from panel import check_contrast


class Preferences:
    """{"v": 1, "off": bool, "contrast": 1..20} in `path`; an Off also marked by the file `marker`."""

    def __init__(self, path: str, marker: str, default_contrast: int):
        self.path, self.marker, self.default = path, marker, default_contrast

    def load(self) -> Dict[str, Any]:
        """{"off", "contrast", "known"}."""
        off = os.path.exists(self.marker)
        try:
            with open(self.path, "rb") as f:
                data = json.loads(f.read(4096).decode("utf-8"))
        except FileNotFoundError:
            return {"off": off, "contrast": self.default, "known": True}
        except (OSError, ValueError) as error:
            journal.log("preferences: %s cannot be read (%s); the display stays dark" % (self.path, error))
            return {"off": off, "contrast": self.default, "known": False}
        try:
            if not isinstance(data, dict) or data.get("v") != 1 or not isinstance(data.get("off"), bool):
                raise ValueError("not a preferences file")
            contrast = check_contrast(data.get("contrast"))
        except ValueError as error:
            journal.log("preferences: %s: %s; the display stays dark" % (self.path, error))
            return {"off": off, "contrast": self.default, "known": False}
        return {"off": off or data["off"], "contrast": contrast, "known": True}

    def save(self, off: bool, contrast: int) -> str:
        """"kept", "this_boot" (an Off only the boot marker took) or "not_kept"."""
        marked = self._mark() if off else False
        stored = self._write({"v": 1, "off": off, "contrast": contrast})
        if not off and not self._unmark():
            return "not_kept"
        if stored:
            return "kept"
        return "this_boot" if marked else "not_kept"

    def _mark(self) -> bool:
        try:
            os.close(os.open(self.marker, os.O_WRONLY | os.O_CREAT | os.O_CLOEXEC, 0o644))
            return True
        except OSError as error:
            journal.log("preferences: the Off marker %s could not be written: %s" % (self.marker, error))
            return False

    def _unmark(self) -> bool:
        try:
            os.unlink(self.marker)
        except FileNotFoundError:
            pass
        except OSError as error:
            journal.log("preferences: the Off marker %s could not be removed: %s" % (self.marker, error))
            return False
        return True

    def _write(self, data: Dict[str, Any]) -> bool:
        folder = os.path.dirname(self.path) or "."
        part = self.path + ".part"
        try:
            fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o644)
            try:
                body = json.dumps(data).encode() + b"\n"
                if os.write(fd, body) != len(body):
                    raise OSError("short write")
                os.fsync(fd)
            finally:
                os.close(fd)
            os.rename(part, self.path)
            dfd = os.open(folder, os.O_RDONLY | os.O_CLOEXEC)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
            return True
        except OSError as error:
            journal.log("preferences: %s could not be written: %s" % (self.path, error))
            try:
                os.unlink(part)
            except OSError:
                pass
            return False


class Remembered:
    """Preferences kept in memory only."""

    def __init__(self, default_contrast: int, off: bool = False, known: bool = True):
        self.value: Dict[str, Any] = {"off": off, "contrast": default_contrast, "known": known}

    def load(self) -> Dict[str, Any]:
        return dict(self.value)

    def save(self, off: bool, contrast: int) -> str:
        self.value = {"off": off, "contrast": contrast, "known": True}
        return "kept"
