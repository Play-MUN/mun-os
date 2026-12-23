"""How a game's session ended, when the game ended by itself (docs/runtime.md,
"How a session ends").

Two facts are kept apart: the reason the console gives, and how the process
went (its code or its signal), which stays as systemd told it whatever the
reason. ending() draws the reason from the game's unit and, for a game with
a compositor, from which of the two ended first; with_fault() makes it
`gpu_lost` when the kernel says that the GPU failed under a game that then
ended badly.
"""

from dataclasses import dataclass, replace
from typing import Any, Dict, Optional

from session_compositor import CompositorStatus


@dataclass(frozen=True)
class Ending:
    reason: str
    message: str
    code: Optional[int] = None
    signal: Optional[int] = None
    detail: str = ""
    # A failure of the console's own, told beside the game's result.
    platform: Optional[Dict[str, Any]] = None

    @property
    def abnormal(self) -> bool:
        """The game's process ended badly, of its own."""
        return self.reason in ("crashed", "failed")


def of_the_game(status: Dict[str, Any]) -> Ending:
    """From the game's unit alone (parse_unit_status()): its exit status is
    kept apart from a failure of its systemd unit."""
    code, unit_result = status.get("exit_code"), status.get("result")
    if status.get("started") is False:
        return Ending("start_failed", "El juego no llegó a arrancar", detail=f"systemd: {unit_result}")
    if status.get("signal"):
        return Ending(
            "crashed",
            f"El juego terminó de forma inesperada (señal {status['signal']})",
            signal=status["signal"],
        )
    if code not in (None, 0):
        return Ending("failed", f"El juego terminó con error (código {code})", code=code)
    platform = None
    if unit_result not in (None, "success"):
        # The game exited 0; the unit failed for a reason of the console's.
        platform = {
            "ok": False,
            "code": unit_result,
            "message": f"La consola no cerró la sesión con normalidad (systemd: {unit_result})",
        }
    return Ending("exited", "La sesión terminó", code=0, platform=platform)


def ending(status: Dict[str, Any], compositor: Optional[CompositorStatus] = None) -> Ending:
    """`compositor` is the state of the session's, looked at after the game
    was seen ended. A game whose compositor fell first lost its display,
    however it took it. When which was first cannot be told, the game's own
    end stands and the detail says so: nothing is blamed on a guess.

    Each instant is when an end was learned of, by the launcher's connection
    or by systemd: a moment after it came, never before."""
    own = of_the_game(status)
    if compositor is None or compositor.state == "up" or own.reason == "start_failed":
        return own
    if compositor.state == "unknown":
        return replace(own, detail="compositor: its state could not be read")
    fell, ended = compositor.exited_at, status.get("exited_at")
    if fell is None or ended is None or fell == ended:
        return replace(own, detail="compositor: it ended too; which ended first is not known")
    if fell > ended:
        return replace(
            own, detail=f"compositor: it ended too, seen {(fell - ended) / 1e3:.1f} ms after the game"
        )
    return Ending(
        "display_lost",
        "Se perdió la pantalla del juego",
        code=own.code,
        signal=own.signal,
        detail=f"compositor: ended {(ended - fell) / 1e3:.1f} ms before the game",
    )


def with_fault(own: Ending, fault: Optional[Dict[str, Any]]) -> Ending:
    """The same end, now that the kernel was asked about the GPU. A fault under
    this game is why it ended badly by itself; any other end keeps its reason
    and says that there was one."""
    if fault is None:
        return own
    said = f"GPU {fault['gpu']}, {fault['at']:.3f} s after boot"
    end = replace(own, detail="; ".join(part for part in (own.detail, said) if part))
    if not own.abnormal:
        return end
    return replace(end, reason="gpu_lost", message="La GPU falló durante el juego")
