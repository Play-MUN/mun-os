"""What a game's unit may touch and what it is told, by its runtime profile
(docs/runtime.md, "Runtime profiles").

A profile is data (PROFILES): the devices, groups and ceilings of the unit,
its environment, and what the console gives its sessions: a display of
their own or the session's compositor, and a cache. unit_properties() and
unit_environment() turn it, with the facts of one session, into what
systemd-run is told; missing() says what this console lacks for it. Nothing
here starts anything or keeps state.
"""
import os
from pathlib import Path
from typing import Dict, List, Optional, TypedDict

import session_compositor
from save_units import card_naming

# Where a mount-access game sees its Game Card inside the unit (docs/runtime.md): a
# fixed path, so a game's data location can be built into it. systemd mounts
# the card's block device there (MountImages=) read-only, nosuid, nodev,
# noexec, in the unit's own mount namespace, and the mount goes with the
# unit. The card service's own mount lives in its private namespace and
# cannot be bound from outside; the device can. Same block device, same
# superblock: the service's read-write window for a save (docs/saves.md) never
# reaches the game, whose mount stays read-only on its own flags.
CONTENT_MOUNT = Path(os.environ.get("MUN_CONTENT_MOUNT", "/run/mun/card"))
# Where a game finds its session's endpoint to the front display, when it
# declares the API and the service gives one (front_display.py).
GAME_DISPLAY_SOCKET = "/run/mun/display-game.sock"
# What tells a game's engine that it runs apart from the system: the file of
# systemd's container interface, in a /run/host only the unit sees. SDL and
# Godot look for it to decide how to notice a gamepad that arrives while the
# game runs. Without it they wait for udev to say so over netlink, which
# never enters the unit's network namespace (PrivateNetwork=); with it they
# watch /dev/input, which the unit does see.
CONTAINER_MANAGER = Path(__file__).resolve().parent / "container-manager"
CONTAINER_MANAGER_DIR = Path("/run/host")
# Cleanup after a game unit, as a unit of its own (deploy/mun-launch-cleanup@.service)
# started by the game unit's OnSuccess=/OnFailure=; see unit_properties().
CLEANUP_UNIT = "mun-launch-cleanup@{sid}.service"
STOP_TIMEOUT = 3.0         # SIGTERM grace before SIGKILL
# The GPU's nodes, and where its Vulkan driver says it is installed.
DRI_DIR = Path(os.environ.get("MUN_DRI_DIR", "/dev/dri"))
VULKAN_DRIVERS = Path("/usr/share/vulkan/icd.d")

# Runtime profiles (docs/runtime.md): what a game unit may touch
# and what it is told, chosen by the manifest's content.profile the validator
# already accepted. Everything else about the unit is common: no capabilities,
# no network, read-only system, the session's work/ as the only writable path.
#
# linux-arm64-v0: framebuffer and evdev, as before. linux-arm64-gl-v0
# (provisional until a complete game has run on it): DRM/KMS with a render
# node for Mesa, ALSA for audio, evdev for input; SDL is pointed at KMSDRM and
# ALSA and OpenAL Soft at ALSA, because the console runs no display or sound
# server and their probing would otherwise burn time before falling back.
# Input devices are read-only in every profile: what is written to an event
# device is delivered to the whole console as if a key had been pressed, so a
# game with write access could type on the console's keyboard (Ctrl+Alt+Del
# reboots it). Reading, and grabbing a device (an ioctl), need no write
# access; force feedback and keyboard LEDs do, and games do not get them.
# Memory and task ceilings are provisional lab figures for a software-rendered
# 2D game, not console specifications. `shm_max` bounds the session's own
# /dev/shm (unit_properties()), well inside its memory ceiling.
FRAMEBUFFER_PROFILE = "linux-arm64-v0"
GL_PROFILE = "linux-arm64-gl-v0"
# linux-arm64-wayland-v0 (beta, docs/runtime.md): Vulkan 1.3 in a
# window of the session's own compositor (session_compositor.py). The game gets
# the GPU's render nodes and never the display's card, which is the
# compositor's; input does not travel through Wayland except for a keyboard
# and a mouse, since gamepads are read from their devices.
WAYLAND_PROFILE = "linux-arm64-wayland-v0"


class RuntimeProfile(TypedDict):
    groups: tuple[str, ...]
    devices: tuple[str, ...]
    memory_max: str
    tasks_max: str
    shm_max: str
    # Whose the display is during the session: the game's from the kernel
    # console ("console"), the game's with the mode and the black picture the
    # launcher leaves on it ("held"), or the session's compositor's
    # ("compositor"). Only the last two can tell a game's first picture
    # (docs/runtime.md, "First picture"), and only then is its absence bounded.
    display: str
    # Whether its games keep a cache between sessions (game_cache.py).
    cache: bool
    environment: Dict[str, str]


PROFILES: Dict[str, RuntimeProfile] = {
    FRAMEBUFFER_PROFILE: {
        "groups": ("video", "input"),
        "devices": ("/dev/fb0 rw", "char-input r"),
        "memory_max": "512M", "tasks_max": "32", "shm_max": "128M",
        "display": "console", "cache": False,
        "environment": {},
    },
    GL_PROFILE: {
        "groups": ("video", "render", "audio", "input"),
        "devices": ("char-drm rw", "char-alsa rw", "char-input r"),
        "memory_max": "2G", "tasks_max": "64", "shm_max": "512M",
        "display": "held", "cache": False,
        "environment": {"SDL_VIDEODRIVER": "kmsdrm", "SDL_AUDIODRIVER": "alsa", "ALSOFT_DRIVERS": "alsa"},
    },
    WAYLAND_PROFILE: {
        "groups": ("render", "audio", "input"),
        "devices": ("char-alsa rw", "char-input r"),     # and the render nodes this console has
        # 2 G: one large game measured at 0.9 to 1.15 G on the reference board.
        # 128 tasks, provisional: 21 seen, and an engine's workers and a
        # driver's scale with the processor's cores.
        "memory_max": "2G", "tasks_max": "128", "shm_max": "512M",
        "display": "compositor", "cache": True,
        # SDL drops what a gamepad says while its window has no keyboard focus,
        # and on a console with no keyboard no window ever has it.
        "environment": {"SDL_VIDEODRIVER": "wayland", "SDL_AUDIODRIVER": "alsa", "ALSOFT_DRIVERS": "alsa",
                        "SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS": "1"},
    },
}


def display_of(profile: Optional[str]) -> str:
    """Whose the display is in a session of `profile` (RuntimeProfile.display);
    a card that names none holds a framebuffer game."""
    spec = PROFILES.get(profile or FRAMEBUFFER_PROFILE)
    return spec["display"] if spec is not None else "console"


def sees_first_image(profile: Optional[str]) -> bool:
    """Whether the launcher can tell a game of `profile` has shown its first picture."""
    return display_of(profile) != "console"


def keeps_cache(profile: Optional[str]) -> bool:
    """Whether a game of `profile` keeps a cache between its sessions."""
    spec = PROFILES.get(profile or "")
    return spec is not None and spec["cache"]


def render_nodes(dri: Path = DRI_DIR) -> List[str]:
    """The GPU's render nodes: drawing, without the display."""
    return sorted(str(node) for node in dri.glob("renderD*"))


def missing(profile: Optional[str], dri: Path = DRI_DIR, drivers: Path = VULKAN_DRIVERS) -> Optional[str]:
    """What this console lacks to run a game of `profile`, or None when it has
    it all. Asked while the dashboard is still on screen: a console without
    the profile's pieces refuses the game there, and nothing is started."""
    if display_of(profile) != "compositor":
        return None
    if not render_nodes(dri):
        return f"no render node in {dri}"
    if not any(drivers.glob("*.json")):
        return f"no Vulkan driver in {drivers}"
    return session_compositor.missing()


def unit_properties(profile: Optional[str], sid: str, dest: Path, content: Optional[dict] = None,
                    display_socket: Optional[str] = None, cache: Optional[Path] = None) -> List[str]:
    """systemd properties of a game unit for `profile`; raises for an unknown one.
    `content` is the card's {"device", "root"} to mount read-only at CONTENT_MOUNT
    (mount access), or None for a copy-only game."""
    if profile not in PROFILES:
        raise RuntimeError(f"unknown runtime profile {profile!r}")
    spec = PROFILES[profile]
    properties = [
        "KillMode=control-group", f"TimeoutStopSec={int(STOP_TIMEOUT)}",
        f"WorkingDirectory={dest / 'work'}", f"ReadWritePaths={dest / 'work'}",
    ]
    if content is not None:
        # PID 1 mounts the card's device inside the unit's namespace; the
        # device cgroup must let the unit's setup open it (read-only), the
        # node's root:disk 0660 mode still keeps the game itself away from it.
        # The leading "-" makes a vanished device non-fatal for namespace
        # set-up; the launcher ends the session on removal anyway.
        # errors=remount-ro: without an error policy of the mount's own,
        # ext4 takes the one written in the card's superblock, and a card
        # may say "panic": the first damaged inode a game reads would then
        # stop the kernel. The card service's mount fixes the policy the same
        # way; this one must not be the mount that leaves it to the card.
        properties.append(f"MountImages=-{content['device']}:{CONTENT_MOUNT}:root:ro,nosuid,nodev,noexec,errors=remount-ro")
    properties += [f"SupplementaryGroups={group}" for group in spec["groups"]]
    properties += [
        "NoNewPrivileges=yes", "CapabilityBoundingSet=", "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes",
        "PrivateNetwork=yes", "ProtectKernelTunables=yes", "ProtectKernelModules=yes",
        "ProtectControlGroups=yes", "RestrictNamespaces=yes", "RestrictRealtime=yes",
        "LockPersonality=yes", "RestrictSUIDSGID=yes", f"MemoryMax={spec['memory_max']}", f"TasksMax={spec['tasks_max']}",
        "DevicePolicy=closed",
        # Shared memory and IPC of the session's own. In the system's
        # /dev/shm a game's files outlived it: their memory was no longer
        # counted against any session (MemoryMax= bounds one), it added up
        # from session to session, and the next card's game could read them;
        # System V IPC objects and POSIX message queues stayed the same way.
        # The unit gets a tmpfs of its own on /dev/shm, world-writable with
        # the sticky bit like the system's so that shm_open() works for the
        # game user, bounded, charged to the unit's memory like anything the
        # game writes, and gone with the unit's mount namespace; and an IPC
        # namespace of its own, which also brings its own /dev/mqueue.
        "PrivateIPC=yes", f"TemporaryFileSystem=/dev/shm:nosuid,nodev,size={spec['shm_max']},mode=1777",
        # On a tmpfs of its own: the bind alone would leave the file's mount
        # point in the console's /run, for the system to find.
        f"TemporaryFileSystem={CONTAINER_MANAGER_DIR}:ro,nosuid,nodev,noexec,mode=755",
        f"BindReadOnlyPaths={CONTAINER_MANAGER}:{CONTAINER_MANAGER_DIR / 'container-manager'}",
    ]
    properties += [f"DeviceAllow={device}" for device in spec["devices"]]
    if spec["display"] == "compositor":
        properties += [f"DeviceAllow={node} rw" for node in render_nodes()]
    if content is not None:
        properties.append(f"DeviceAllow={content['device']} r")
    if display_socket:
        # The session's endpoint to the front display, and nothing else of the
        # service's: the game never sees the system's control socket. "-": an
        # endpoint gone between its opening and the unit's start (the service
        # restarted) is left out, and the game plays as on a console without
        # the panel; the front display is never on a launch's path.
        properties.append(f"BindPaths=-{display_socket}:{GAME_DISPLAY_SOCKET}")
    if cache is not None:
        # The game's own cache (game_cache.py), writable at <session>/cache. The
        # other games' stay out of reach under their root-only parent.
        properties.append(f"BindPaths={cache}:{dest / 'cache'}")
    # The cleanup runs as root when the unit stops, whatever happened to
    # launchd: copy gone, shell back if no launcher is there to do it. It is a
    # unit of its own, in the host's mount namespace, and not ExecStopPost=:
    # systemd gives every process of this unit, a "+" one included, the
    # unit's MountImages=, and while the card service holds the card
    # read-write for a save the kernel refuses a new read-only mount of it
    # ("Can't mount, would change RO state", EBUSY). The hook then never ran
    # and the unit failed with exit-code although the game had exited 0.
    # OnSuccess= covers an exit 0 and a stop, OnFailure= a crash, a kill and
    # a non-zero exit; the unit's own Result is then only the game's.
    cleanup = CLEANUP_UNIT.format(sid=sid)
    properties += [
        "StandardOutput=journal", "StandardError=journal",
        f"OnSuccess={cleanup}", f"OnFailure={cleanup}",
    ]
    return properties


# The game environment is one set of facts published under MUN_ and, for
# cards of the earlier naming generation only (docs/game-cards.md), also under
# NEPTUNE_, the names games on those cards were built against (docs/game-cards.md).
# Both always carry the same values, because they come from the same entry.
GAME_ENV_PREFIXES = {"mun": ("MUN_",), "earlier": ("MUN_", "NEPTUNE_")}

# The console's language, as the shell sends it with the launch (docs/runtime.md). Every game is told it under its
# naming's prefixes and in the POSIX variables an engine reads (Godot's OS.get_locale(), gettext's LANGUAGE). The
# image carries no locale data: a program that passes LANG to setlocale() gets "C" back, as it does without LANG.
GAME_LANGUAGES = {"en": "en_US.UTF-8", "es": "es_ES.UTF-8"}


def unit_environment(profile: Optional[str], sid: str, session: dict, dest: Path,
                     cache: bool = False) -> Dict[str, str]:
    """Environment a game unit receives: session facts, the save contract, profile hints."""
    if profile not in PROFILES:
        raise RuntimeError(f"unknown runtime profile {profile!r}")
    facts = {}
    if session.get("content") is not None:
        facts["CONTENT_DIR"] = str(CONTENT_MOUNT / session["content"]["root"])
    facts.update({
        "CARD_ID": str(session.get("card_id", "")),
        "CONTENT_VERSION": str(session.get("version", "")),
        "SESSION": sid,
        "RUNTIME_PROFILE": profile,
    })
    if session.get("display"):
        facts["DISPLAY_MODE"] = str(session["display"])     # the display's mode as the game starts
    if session.get("entry"):
        facts["MENU_ENTRY"] = str(session["entry"])         # the option of its menu the player chose
    if session.get("display_socket"):
        facts["DISPLAY_SOCKET"] = GAME_DISPLAY_SOCKET       # its session's endpoint to the front display
    language = session.get("language")
    if not (isinstance(language, str) and language in GAME_LANGUAGES):
        language = None                                     # an earlier shell, or a record from before
    if language is not None:
        facts["LANGUAGE"] = language                        # the console's language, en or es
    if not session.get("saves"):
        # Saves (docs/saves.md): the current save as a file, and the socket to ask for a
        # write. A game with directory saves (docs/saves.md) is saved by the console instead.
        facts["SAVE_FILE"] = str(dest / "work" / "save.json")
        facts["SAVE_SOCKET"] = str(dest / "save.sock")
    prefixes = GAME_ENV_PREFIXES[card_naming(session)]
    environment = {prefix + name: value for name, value in facts.items() for prefix in prefixes}
    environment["HOME"] = str(dest / "work")
    if cache:
        environment["XDG_CACHE_HOME"] = str(dest / "cache")   # kept between sessions (game_cache.py)
    elif PROFILES[profile]["cache"]:
        # None this time. Mesa would fall back to HOME, which is memory the
        # session pays for and loses: it is told to keep nothing instead.
        environment["MESA_SHADER_CACHE_DISABLE"] = "true"
    if PROFILES[profile]["display"] == "compositor":
        # By the absolute path of its socket: XDG_RUNTIME_DIR is the game's own
        # directory, never the compositor's.
        environment["WAYLAND_DISPLAY"] = str(session_compositor.socket_path(sid))
        environment["XDG_RUNTIME_DIR"] = str(dest / "work")
    if language is not None:
        environment["LANG"] = GAME_LANGUAGES[language]
        environment["LANGUAGE"] = language
    environment.update(PROFILES[profile]["environment"])
    return environment
