"""What refuses a launch while the dashboard is still on screen
(docs/runtime.md, "Before the dashboard stops").

Once the launcher stops the shell, whatever goes wrong is told only after
the game's session has been taken down and the shell started again, and on a
display that shows nothing it is not told at all. So the conditions under
which a game cannot be seen or should not be started are read first, and a
launch they refuse is answered like any other refusal: with a code the shell
words, the dashboard never having left the screen.

Two are read here, both from what the kernel exposes in sysfs, read-only:

- No display. Every connector of the display's card says whether something
  is plugged into it. A launch is refused only when at least one says
  "disconnected" and none says "connected". A connector whose state the
  kernel does not know (a writeback connector, a bridge that cannot tell)
  refuses nothing, nor does a card whose connectors cannot be read: what is
  not known is not a reason to keep a game from starting.

- Too hot. The limits are the kernel's own, the trip points of its thermal
  zones (devicetree, per board), not figures kept here. For each zone the
  limit is its lowest "hot" trip, at which the kernel itself raises the
  alarm, and CRITICAL_MARGIN below its lowest "critical" trip, at which the
  kernel powers the machine off; the lower of the two when it has both.
  "passive" and "active" trips are the kernel's ordinary throttling and
  refuse nothing. A zone without trip points is not an input: nothing says
  what its figure means (on the Radxa Dragon Q6A, `ufs-thermal` reads some
  35 K above the rest of the board with no storage of that kind fitted).
  A zone that cannot be read is skipped.

Neither waits for anything: a console that is merely warm starts its game.
Cooling between trials is a matter for a benchmark, never for the launcher.
"""
from pathlib import Path
from typing import List, Optional, Tuple

DRM = Path("/sys/class/drm")
THERMAL = Path("/sys/class/thermal")
# Millidegrees Celsius below a zone's critical trip from which no game is
# started. A choice, not a measurement: a game adds heat for as long as it
# runs, the kernel's answer to the critical trip is to power the console
# off, and ten kelvin is the room left between the two. It is open to a
# figure measured on each board.
CRITICAL_MARGIN = 10000


def display_connected(root: Path = DRM) -> Optional[bool]:
    """Whether a display is plugged in: True, False, or None when the kernel
    does not say."""
    answer = None
    for status in sorted(root.glob("card*-*/status")):
        try:
            word = status.read_text(encoding="ascii", errors="replace").strip()
        except OSError:
            continue
        if word == "connected":
            return True
        if word == "disconnected":
            answer = False
    return answer


def _number(path: Path) -> Optional[int]:
    try:
        return int(path.read_text(encoding="ascii", errors="replace").strip())
    except (OSError, ValueError):
        return None


def zone_limit(zone: Path, margin: int = CRITICAL_MARGIN) -> Optional[int]:
    """The temperature, in millidegrees, from which `zone` refuses a launch;
    None for a zone with no "hot" and no "critical" trip."""
    limits: List[int] = []
    for kind in sorted(zone.glob("trip_point_*_type")):
        try:
            word = kind.read_text(encoding="ascii", errors="replace").strip()
        except OSError:
            continue
        value = _number(kind.with_name(kind.name[:-len("type")] + "temp"))
        if value is None:
            continue
        if word == "hot":
            limits.append(value)
        elif word == "critical":
            limits.append(value - margin)
    return min(limits) if limits else None


def too_hot(root: Path = THERMAL, margin: int = CRITICAL_MARGIN) -> Optional[Tuple[str, int, int]]:
    """(zone, temperature, limit) of the zone furthest over its limit, in
    millidegrees; None when none is at its limit."""
    worst: Optional[Tuple[str, int, int]] = None
    for zone in sorted(root.glob("thermal_zone*")):
        limit = zone_limit(zone, margin)
        if limit is None:
            continue
        value = _number(zone / "temp")
        if value is None or value < limit:
            continue
        try:
            name = (zone / "type").read_text(encoding="ascii", errors="replace").strip() or zone.name
        except OSError:
            name = zone.name
        if worst is None or value - limit > worst[1] - worst[2]:
            worst = (name, value, limit)
    return worst


def refusal(drm: Path = DRM, thermal: Path = THERMAL) -> Optional[dict]:
    """The error that refuses a launch now, or None."""
    if display_connected(drm) is False:
        return {"code": "no_display", "message": "No hay ninguna pantalla conectada a la consola"}
    hot = too_hot(thermal)
    if hot is not None:
        name, value, limit = hot
        return {"code": "too_hot", "message": "La consola está demasiado caliente para arrancar un juego",
                "detail": f"{name}: {value / 1000:.1f} °C, límite {limit / 1000:.1f} °C"}
    return None
