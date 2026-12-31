#!/usr/bin/env python3
"""MUN OS development builds and image guests (host side of `./mun dev`).

A build runs in a disposable builder: a new QEMU guest made from the pinned
Debian cloud image (os/inputs.json), with its own disk, key and seed. The
host copies in the committed source tree, the builder provisions itself from
the pinned Debian snapshot and runs os/builder/build.sh, and the host takes
the results back into .local/mun/builds/<name>/ and deletes the builder. No
earlier builder or earlier build takes part.

An image guest boots a copy-on-write disk made from one build's image. It has
no network interface; vm/munvm.py drives it (cards, keys, screenshots,
commands through qemu-ga) as instance <name>.

Running a guest needs what vm/munvm.py needs (Python and QEMU). Building also
needs Git, OpenSSH, an ISO tool for the builder's seed (hdiutil on macOS,
xorriso or genisoimage on Linux) and, to be practical, an ARM64 host with
hardware acceleration: under TCG the builder is emulated and a build takes
hours. Building on Windows is not supported (use WSL 2).
"""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import shlex
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle  # noqa: E402
import sources as package_sources  # noqa: E402
import munvm as vm  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "os" / "builder"))
import profiles as build_profiles  # noqa: E402
import recipes as game_recipes  # noqa: E402
import source_archives  # noqa: E402

REPO_ROOT = vm.REPO_ROOT
MUN_ROOT = REPO_ROOT / ".local" / "mun"
# Verified downloads may be shared between checkouts (reported in the build log).
CACHE_ROOT = Path(os.environ.get("MUN_CACHE_DIR", str(MUN_ROOT / "cache")))
BUILDERS_ROOT = MUN_ROOT / "builders"
BUILDS_ROOT = MUN_ROOT / "builds"
BUNDLES_ROOT = MUN_ROOT / "bundles"
SOURCES_ROOT = MUN_ROOT / "sources"
CARD_TOOL = REPO_ROOT / "tools" / "mun-card" / "mun-card"
GUESTS_ROOT = vm.GUESTS_ROOT
INPUTS_FILE = REPO_ROOT / "os" / "inputs.json"
PROFILES_ROOT = REPO_ROOT / "os" / "mkosi" / "mkosi.profiles"
# A profile's name reaches the builder's command line: plain names only.
PROFILE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{1,15}")
# The image a guest runs: what each image format a build may have is called
# (os/builder/profiles.py, build.sh). Only the qcow2 runs as a guest; the raw
# one is written to a board's storage.
IMAGE_SUFFIXES = {"qcow2": ".qcow2", "raw": ".img.xz"}
GUEST_FORMAT = "qcow2"

BUILDER_VCPUS = int(os.environ.get("MUN_BUILDER_VCPUS", str(max(2, min(8, (os.cpu_count() or 4) - 2)))))
BUILDER_MEMORY = os.environ.get("MUN_BUILDER_MEMORY", "8G")
BUILDER_DISK = os.environ.get("MUN_BUILDER_DISK", "60G")
BUILDER_USER = "builder"
RECIPE_LIMIT = 16 * 1024 * 1024


def inputs() -> Dict[str, Any]:
    return json.loads(INPUTS_FILE.read_text())


def profiles() -> List[str]:
    """The composition profiles this checkout has: the directories of
    os/mkosi/mkosi.profiles/ with a mkosi.conf."""
    if not PROFILES_ROOT.is_dir():
        return []
    return sorted(p.name for p in PROFILES_ROOT.iterdir()
                  if p.is_dir() and PROFILE_NAME.fullmatch(p.name) and (p / "mkosi.conf").is_file())


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


HOST_LOG: Optional[Path] = None   # the running build's logs/host.log


def log(text: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {text}"
    print(line, flush=True)
    if HOST_LOG is not None and HOST_LOG.parent.is_dir():
        with HOST_LOG.open("a") as handle:
            handle.write(line + "\n")


# ------------------------------------------------------------------ inputs

def builder_base_image() -> Path:
    """The pinned Debian cloud image, downloaded once and verified every time.
    The published SHA512SUMS must list the pinned digest before a download is
    trusted; a cached copy is re-hashed against the pin before each build."""
    spec = inputs()["builder"]
    image = CACHE_ROOT / spec["image"]
    if not image.exists():
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        sums = CACHE_ROOT / (spec["image"] + ".SHA512SUMS")
        vm.download(spec["sums_url"], sums)
        if vm.expected_sum(sums, spec["image"]) != spec["sha512"]:
            raise vm.LabError("the published SHA512SUMS does not list the pinned builder image digest")
        vm.download(spec["url"], image, spec["sha512"])
    log(f"verifying the builder image {image.name} against its pinned SHA-512 ...")
    if vm.sha512_file(image) != spec["sha512"]:
        raise vm.LabError(f"{image} does not match the pinned SHA-512; delete it to download it again")
    return image


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO_ROOT), *args], check=True, capture_output=True, text=True).stdout.strip()


def source_state() -> Dict[str, Any]:
    """What the build is made from: the checkout's commit and whether the
    working tree matches it (ignored files never count; they are never sent)."""
    try:
        commit = git("rev-parse", "HEAD")
    except (OSError, subprocess.CalledProcessError) as exc:
        raise vm.LabError(f"not a git checkout: {exc}") from exc
    status = git("status", "--porcelain", "--untracked-files=normal")
    return {
        "commit": commit,
        "tree": git("rev-parse", "HEAD^{tree}"),
        "commit_time": int(git("show", "-s", "--format=%ct", "HEAD")),
        "describe": git("describe", "--always", "--dirty"),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "clean": status == "",
        "changes": status.splitlines()[:50],
    }


def source_archive(clean: bool, destination: Path) -> str:
    """A tar of exactly what is built: the commit itself for a clean checkout;
    tracked and untracked-but-not-ignored files for an explicit dirty build."""
    if clean:
        subprocess.run(["git", "-C", str(REPO_ROOT), "archive", "--format=tar", "-o", str(destination), "HEAD"],
                       check=True)
    else:
        names = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--cached", "--others",
                                "--exclude-standard"], check=True, capture_output=True).stdout.split(b"\0")
        with tarfile.open(destination, "w") as tar:
            for name in sorted(n.decode() for n in names if n):
                path = REPO_ROOT / name
                if path.is_file() or path.is_symlink():
                    tar.add(str(path), arcname=name, recursive=False)
    return sha256_file(destination)


# ----------------------------------------------------------------- builder

def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Builder:
    """One disposable builder VM. Everything it has lives in its own directory."""

    def __init__(self, name: str):
        self.name = name
        self.dir = BUILDERS_ROOT / name
        self.disk = self.dir / "system.qcow2"
        self.efivars = self.dir / "efivars.fd"
        self.seed_dir = self.dir / "seed"
        self.seed_iso = self.dir / "seed.iso"
        self.key = self.dir / "id_ed25519"
        self.known_hosts = self.dir / "known_hosts"
        self.pidfile = self.dir / "qemu.pid"
        self.qmp = vm.socket_path(self.dir, "qmp.sock")
        self.console = self.dir / "console.log"
        self.port = 0

    def create(self, base: Path) -> None:
        if self.dir.exists():
            raise vm.LabError(f"builder {self.dir} exists: every build starts from a new builder")
        self.dir.mkdir(parents=True)
        vm.run([vm.which("qemu-img"), "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", str(base),
                str(self.disk), BUILDER_DISK])
        with self.efivars.open("wb") as handle:
            handle.truncate(64 * 1024 * 1024)
        # A key for this builder only; it dies with the builder and never enters an image.
        vm.run([vm.which("ssh-keygen"), "-q", "-t", "ed25519", "-N", "", "-C", f"mun-builder-{self.name}",
                "-f", str(self.key)])
        self.seed_dir.mkdir()
        (self.seed_dir / "meta-data").write_text(
            f"instance-id: mun-builder-{self.name}\nlocal-hostname: mun-builder\n")
        (self.seed_dir / "user-data").write_text(f"""#cloud-config
hostname: mun-builder
ssh_pwauth: false
disable_root: true
users:
  - name: {BUILDER_USER}
    shell: /bin/bash
    sudo: ["ALL=(ALL) NOPASSWD:ALL"]
    lock_passwd: true
    ssh_authorized_keys:
      - {self.key.with_suffix('.pub').read_text().strip()}
package_update: false
package_upgrade: false
growpart:
  mode: auto
  devices: ["/"]
""")
        vm.make_seed_iso(self.seed_dir, self.seed_iso)

    def qemu_command(self) -> List[str]:
        return [
            vm.which("qemu-system-aarch64"),
            "-name", f"mun-builder-{self.name}",
            *vm.host.machine_arguments(vm.accelerator()),
            "-smp", str(BUILDER_VCPUS),
            "-m", BUILDER_MEMORY,
            "-rtc", "base=utc",
            "-drive", f"if=pflash,format=raw,readonly=on,file={vm.option_path(vm.firmware_path())}",
            "-drive", f"if=pflash,format=raw,file={vm.option_path(self.efivars)}",
            "-blockdev", json.dumps({"driver": "qcow2", "node-name": "sys",
                                     "file": {"driver": "file", "filename": str(self.disk)}}),
            "-device", "virtio-blk-pci,drive=sys,bootindex=0",
            "-blockdev", json.dumps({"driver": "raw", "node-name": "seed", "read-only": True,
                                     "file": {"driver": "file", "filename": str(self.seed_iso)}}),
            "-device", "virtio-blk-pci,drive=seed",
            "-device", "virtio-rng-pci",
            "-netdev", f"user,id=net0,hostfwd=tcp:127.0.0.1:{self.port}-:22",
            "-device", "virtio-net-pci,netdev=net0",
            "-display", "none",
            "-serial", f"file:{vm.option_path(self.console)}",
            "-monitor", "none",
            "-qmp", f"unix:{vm.option_path(self.qmp)},server,nowait",
            "-pidfile", str(self.pidfile),
            "-daemonize",
        ]

    def start(self) -> None:
        self.port = free_port()
        vm.run(self.qemu_command())
        log(f"builder {self.name} started ({BUILDER_VCPUS} vCPU, {BUILDER_MEMORY}); console -> {self.console}")

    def pid(self) -> Optional[int]:
        try:
            pid = int(self.pidfile.read_text().strip())
        except (OSError, ValueError):
            return None
        return pid if vm.pid_alive(pid) else None

    def ssh_base(self) -> List[str]:
        # Nothing of the user's or the system's ssh configuration applies to
        # the builder: no file is read (-F), only this builder's key is
        # offered, the user's key store is neither asked nor forwarded
        # (IdentityAgent, ForwardAgent), and no jump host is used. A
        # `Host *` block would otherwise send a build through a proxy or
        # let the builder sign with the user's keys.
        return [vm.which("ssh"), "-F", os.devnull, "-i", str(self.key), "-p", str(self.port),
                "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "ForwardAgent=no",
                "-o", "ProxyJump=none",
                "-o", f"UserKnownHostsFile={self.known_hosts}", "-o", "StrictHostKeyChecking=accept-new",
                "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR", "-o", "BatchMode=yes",
                "-o", "ServerAliveInterval=30", f"{BUILDER_USER}@127.0.0.1"]

    def wait(self, timeout: int = 300) -> None:
        deadline = time.monotonic() + timeout
        started = time.monotonic()
        while time.monotonic() < deadline:
            if self.pid() is None:
                raise vm.LabError(f"builder QEMU exited during boot; see {self.console}")
            if subprocess.run(self.ssh_base() + ["true"], capture_output=True).returncode == 0:
                log(f"builder reachable over SSH after {int(time.monotonic() - started)} s")
                return
            time.sleep(3)
        raise vm.LabError(f"builder not reachable after {timeout} s; see {self.console}")

    def run(self, command: str, log_file: Optional[Path] = None, stdin: Optional[Any] = None) -> None:
        """Run a command in the builder, streaming its output (and into log_file)."""
        proc = subprocess.Popen(self.ssh_base() + [command], stdin=stdin, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        assert proc.stdout is not None
        sink = log_file.open("ab") if log_file else None
        try:
            for line in iter(proc.stdout.readline, b""):
                sys.stdout.buffer.write(line)
                sys.stdout.flush()
                if sink:
                    sink.write(line)
        finally:
            if sink:
                sink.close()
        if proc.wait() != 0:
            raise vm.LabError(f"builder command failed (exit {proc.returncode}): {command}")

    def fetch(self, remote_dir: str, destination: Path) -> None:
        destination.mkdir(parents=True)
        pull = subprocess.Popen(self.ssh_base() + [f"sudo tar -C {remote_dir} -cf - ."], stdout=subprocess.PIPE)
        unpack = subprocess.run([vm.which("tar"), "-xf", "-", "-C", str(destination)], stdin=pull.stdout)
        pull.wait()
        if pull.returncode != 0 or unpack.returncode != 0:
            raise vm.LabError("copying the build results from the builder failed")

    def stop(self) -> None:
        if self.pid() is None:
            return
        try:
            qmp = vm.Qmp(self.qmp)
            try:
                qmp.execute("system_powerdown")
            finally:
                qmp.close()
        except (vm.LabError, OSError):
            pass
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and self.pid() is not None:
            time.sleep(1)
        if self.pid() is not None:
            qmp = vm.Qmp(self.qmp)
            try:
                qmp.execute("quit")
            finally:
                qmp.close()
            time.sleep(2)

    def destroy(self) -> None:
        if self.pid() is not None:
            raise vm.LabError(f"builder {self.name} still running")
        shutil.rmtree(self.dir)
        if self.qmp.parent != self.dir:
            shutil.rmtree(self.qmp.parent, ignore_errors=True)


# ------------------------------------------------------------------- shell

# A fast loop for the shell's look, apart from builds: one builder kept
# between runs, provisioned once from the pinned Debian snapshot with the
# image's own build packages, compiles services/mun-shell of a working tree
# (committed or not) incrementally, and the binary is copied into a running
# guest. Nothing it makes is a build: no BUILD-INFO, no behaviour checks, and
# never for a board. A guest made from a build of these inputs runs the same
# Debian and Qt the binary is compiled against.
SHELL_BUILDER = "shell-dev"
SHELL_OUT = MUN_ROOT / "shell-dev"
SHELL_TARGET = "/opt/mun/shell/bin/mun-shell"


def build_packages(conf: Optional[Path] = None) -> List[str]:
    """The image's build packages: mkosi.conf's BuildPackages= list, comments left out."""
    conf = conf or REPO_ROOT / "os" / "mkosi" / "mkosi.conf"
    packages: List[str] = []
    inside = False
    for line in conf.read_text().splitlines():
        if line.startswith("BuildPackages="):
            inside = True
            packages += line.split("=", 1)[1].split("#", 1)[0].split()
            continue
        if inside:
            if line and not line[0].isspace():
                break
            packages += line.split("#", 1)[0].split()
    return packages


class ShellBuilder(Builder):
    """The shell's builder: kept between runs, its SSH port written beside it so that a later run finds it."""

    def __init__(self) -> None:
        super().__init__(SHELL_BUILDER)
        self.portfile = self.dir / "ssh.port"
        self.ready = self.dir / "provisioned"

    def start(self) -> None:
        super().start()
        self.portfile.write_text(f"{self.port}\n")

    def attach(self) -> bool:
        if self.pid() is None:
            return False
        try:
            self.port = int(self.portfile.read_text())
        except (OSError, ValueError):
            return False
        return True

    def up(self) -> None:
        """Running and provisioned; made the first time, provisioned again when the inputs change."""
        if not self.dir.exists():
            self.create(builder_base_image())
        if not self.attach():
            self.start()
            self.wait()
        wanted = "\n".join(build_packages()) + "\n" + INPUTS_FILE.read_text()
        if self.ready.exists() and self.ready.read_text() == wanted:
            return
        log("provisioning the shell's builder from the pinned Debian snapshot (once) ...")
        with tempfile.TemporaryDirectory(prefix="mun-shell-inputs-") as tmp:
            pack = Path(tmp) / "inputs.tar"
            with tarfile.open(pack, "w") as tar:
                tar.add(str(INPUTS_FILE), arcname="os/inputs.json")
                tar.add(str(REPO_ROOT / "os" / "builder" / "inputs.py"), arcname="os/builder/inputs.py")
            with pack.open("rb") as stream:
                self.run("sudo rm -rf /srv/shell/inputs && sudo mkdir -p /srv/shell/inputs "
                         "&& sudo tar -xf - -C /srv/shell/inputs", stdin=stream)
        packages = " ".join(shlex.quote(name) for name in build_packages())
        self.run("set -e; sudo rm -f /etc/apt/sources.list /etc/apt/sources.list.d/*; "
                 "python3 /srv/shell/inputs/os/builder/inputs.py sources "
                 "| sudo tee /etc/apt/sources.list.d/mun-snapshot.sources >/dev/null; "
                 "printf 'APT::Install-Recommends \"false\";\\nAcquire::Retries \"5\";\\n' "
                 "| sudo tee /etc/apt/apt.conf.d/80-mun-shell >/dev/null; "
                 f"sudo apt-get update -q; sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q {packages}",
                 log_file=self.dir / "provision.log")
        self.ready.write_text(wanted)


def shell_sources(source: Path) -> List[str]:
    """services/mun-shell of the checkout at `source`, as its working tree has it: tracked and untracked
    files that Git does not ignore, relative to services/mun-shell."""
    listed = subprocess.run(["git", "-C", str(source), "ls-files", "-z", "-co", "--exclude-standard",
                             "--", "services/mun-shell"], capture_output=True, check=True, env=git_env()).stdout
    prefix = "services/mun-shell/"
    return [name[len(prefix):] for name in listed.decode().split("\0")
            if name.startswith(prefix) and (source / name).is_file()]


def shell_build(builder: ShellBuilder, source: Path) -> Path:
    """Compile the shell of `source` in the builder, keeping its build directory; the binary, here."""
    files = shell_sources(source)
    if "CMakeLists.txt" not in files:
        raise vm.LabError(f"{source} has no services/mun-shell")
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="mun-shell-src-") as tmp:
        pack = Path(tmp) / "shell.tar"
        with tarfile.open(pack, "w") as tar:
            for name in files:
                tar.add(str(source / "services" / "mun-shell" / name), arcname=name, recursive=False)
        with pack.open("rb") as stream:
            # The sources are replaced whole (a deleted file goes); the build directory stays, and the
            # files keep their times, so only what changed is compiled again.
            builder.run("sudo rm -rf /srv/shell/src && sudo mkdir -p /srv/shell/src /srv/shell/out "
                        "&& sudo tar -xf - -C /srv/shell/src", stdin=stream)
    describe = git_in(source, "describe", "--always", "--dirty")
    builder.run(f"sudo sh /srv/shell/src/deploy/build.sh /srv/shell/src /srv/shell/build "
                f"{shlex.quote('shell-dev-' + describe)} && sudo cp /srv/shell/build/mun-shell /srv/shell/out/",
                log_file=builder.dir / "build.log")
    fresh = SHELL_OUT / "next"
    shutil.rmtree(fresh, ignore_errors=True)
    builder.fetch("/srv/shell/out", fresh)
    binary = SHELL_OUT / "mun-shell"
    os.replace(fresh / "mun-shell", binary)
    shutil.rmtree(fresh, ignore_errors=True)
    log(f"shell of {source} ({describe}) compiled in {time.monotonic() - started:.0f} s -> {binary}")
    return binary


def git_env() -> Dict[str, str]:
    """This environment without Git's own variables: a hook's GIT_DIR or GIT_INDEX_FILE would point a
    `git -C SOURCE` at the repository being committed instead of SOURCE."""
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def git_in(source: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(source), *args], capture_output=True, text=True,
                          check=True, env=git_env()).stdout.strip()


def shell_push(guest: str, binary: Path) -> None:
    """Put `binary` in place of the guest's shell and restart it; the image's own is kept beside it."""
    vm.select_instance(guest)
    if vm.read_pid() is None:
        raise vm.LabError(f"guest {guest} is not running (./mun dev run --guest {guest})")
    started = time.monotonic()
    vm.qga_put(binary, SHELL_TARGET + ".next")
    result = vm.guest_command(
        f"set -e; t={SHELL_TARGET}; [ -e $t.image ] || cp -p $t $t.image; chmod 0755 $t.next; "
        "mv -f $t.next $t; systemctl restart mun-shell; sleep 2; systemctl is-active mun-shell", timeout=60)
    if result.returncode != 0:
        raise vm.LabError(f"the shell did not come back in {guest}: {(result.stdout + result.stderr).strip()[-300:]}")
    log(f"shell replaced in {guest} and restarted in {time.monotonic() - started:.0f} s")


def cmd_shell(args: argparse.Namespace) -> int:
    if not vm.HOST.daemonizes:
        raise vm.LabError(f"the shell's builder is not supported on {vm.HOST.label}")
    builder = ShellBuilder()
    if args.action == "stop":
        if builder.attach():
            builder.stop()
        log("the shell's builder is stopped; its disk is kept for the next run")
        return 0
    if args.action == "restore":
        vm.select_instance(args.guest)
        result = vm.guest_command(f"set -e; t={SHELL_TARGET}; [ -e $t.image ]; mv -f $t.image $t; "
                                  "systemctl restart mun-shell; systemctl is-active mun-shell", timeout=60)
        if result.returncode != 0:
            raise vm.LabError(f"nothing to restore in {args.guest}, or the shell did not come back")
        log(f"{args.guest} runs its image's own shell again")
        return 0
    source = Path(args.source).resolve()
    binary = SHELL_OUT / "mun-shell"
    if args.action in ("build", "push"):
        builder.up()
        binary = shell_build(builder, source)
    if args.action == "push":
        shell_push(args.guest, binary)
    return 0


# ------------------------------------------------------------------- build

# The start-up's sound: the image carries the repository's
# (services/mun-shell/startup.wav), or a file given to the build in its place,
# where the shell plays it (services/mun-shell/src/systemsounds.cpp).
STARTUP_SOUND_MAX = 4 * 1024 * 1024


def check_startup_sound(path: Path) -> bytes:
    """The start-up's sound at `path`, read whole, or LabError: a RIFF WAVE
    file of PCM, 16-bit, 48 kHz, stereo, with whole samples, at most
    STARTUP_SOUND_MAX bytes. Checked before a builder starts."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise vm.LabError(f"the start-up's sound {path}: {exc.strerror or exc}") from exc
    if size > STARTUP_SOUND_MAX:
        raise vm.LabError(f"the start-up's sound {path} holds {size} bytes; at most {STARTUP_SOUND_MAX}")
    data = path.read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise vm.LabError(f"the start-up's sound {path} is not a WAVE file")
    fmt, samples, at = None, b"", 12
    while at + 8 <= len(data):
        kind, length = data[at:at + 4], int.from_bytes(data[at + 4:at + 8], "little")
        body = data[at + 8:at + 8 + length]
        if kind == b"fmt " and len(body) >= 16:
            fmt = body
        elif kind == b"data":
            samples = body
        at += 8 + length + (length & 1)
    shape = None if fmt is None else tuple(int.from_bytes(fmt[a:b], "little") for a, b in ((0, 2), (2, 4), (4, 8), (14, 16)))
    if shape != (1, 2, 48000, 16):
        raise vm.LabError(f"the start-up's sound {path} is not PCM, 16-bit, 48 kHz, stereo")
    if not samples or len(samples) % 4:
        raise vm.LabError(f"the start-up's sound {path} holds no whole samples")
    return data


def cmd_build(args: argparse.Namespace) -> None:
    if not vm.HOST.daemonizes:
        raise vm.LabError(f"building is not supported on {vm.HOST.label}; build inside WSL 2 (Linux), "
                          "or download an image with `./mun get`")
    available = profiles()
    if args.profile not in available:
        raise vm.LabError(f"unknown profile {args.profile}; available: {', '.join(available)}")
    # The profile's own settings, checked before a builder starts, as the
    # recipes are (os/builder/profiles.py).
    try:
        profile_format = build_profiles.image_format(PROFILES_ROOT / args.profile)
        build_profiles.pinned(PROFILES_ROOT / args.profile)
        source_archives.declared(PROFILES_ROOT / args.profile)
    except (build_profiles.ProfileError, OSError) as exc:
        raise vm.LabError(str(exc)) from exc
    name = args.name or time.strftime("b%m%d-%H%M%S")
    if not NAME.fullmatch(name):
        raise vm.LabError("build name: 2-16 lowercase letters, digits or '-', starting with a letter or digit")
    final = BUILDS_ROOT / name
    if final.exists() or (BUILDS_ROOT / f"{name}.partial").exists():
        raise vm.LabError(f"build {name} exists; choose another --name")
    recipes = []
    for directory in args.recipe or []:
        try:
            recipes.append((Path(directory).resolve(), game_recipes.load(Path(directory))))
        except game_recipes.RecipeError as exc:
            raise vm.LabError(str(exc)) from exc
        # A recipe holds a manifest, a build script and patches; game data
        # goes on the card its owner makes, never into a build.
        size = sum(f.stat().st_size for f in Path(directory).rglob("*") if f.is_file())
        if size > RECIPE_LIMIT:
            raise vm.LabError(f"recipe {directory} holds {size / 1e6:.0f} MB: a recipe is instructions and patches, "
                              "not game data (that goes on the card)")
    if len({data["name"] for _path, data in recipes}) != len(recipes):
        raise vm.LabError("two recipes with the same name")
    startup = getattr(args, "startup_sound", None)
    sound = check_startup_sound(Path(startup).expanduser()) if startup else None
    source = source_state()
    if not source["clean"] and not args.allow_dirty:
        raise vm.LabError("the checkout has uncommitted changes; commit them, or pass --allow-dirty to "
                          "build the working tree (recorded as clean: false in BUILD-INFO)")
    started = time.monotonic()
    partial = BUILDS_ROOT / f"{name}.partial"
    (partial / "logs").mkdir(parents=True)
    global HOST_LOG
    HOST_LOG = partial / "logs" / "host.log"
    log(f"build {name}: {source['describe']} on {source['branch']}, clean={source['clean']}, profile {args.profile}")
    if vm.accelerator() == "tcg":
        log(f"{vm.HOST.label}: the builder runs emulated (TCG); expect a build to take hours")
    cache_reused = (CACHE_ROOT / inputs()["builder"]["image"]).exists()
    base = builder_base_image()
    with tempfile.TemporaryDirectory(prefix="mun-source-") as tmp:
        archive = Path(tmp) / "source.tar"
        source["archive_sha256"] = source_archive(source["clean"], archive)
        source["builder_image_cache"] = "reused a verified download" if cache_reused else "downloaded"
        source_info = Path(tmp) / "source.json"
        source_info.write_text(json.dumps(source, indent=2) + "\n")
        builder = Builder(name)
        builder.create(base)
        try:
            builder.start()
            builder.wait()
            log("copying the source tree into the builder ...")
            with archive.open("rb") as tar:
                builder.run("sudo mkdir -p /srv/mun/src /srv/mun/out && sudo tar -xf - -C /srv/mun/src", stdin=tar)
            with source_info.open("rb") as info:
                builder.run("sudo tee /srv/mun/source.json >/dev/null", stdin=info)
            for path, data in recipes:
                log(f"copying recipe {data['name']} into the builder ...")
                packed = Path(tmp) / f"recipe-{data['name']}.tar"
                with tarfile.open(packed, "w") as tar:
                    tar.add(str(path), arcname=data["name"])
                with packed.open("rb") as recipe_tar:
                    builder.run("sudo mkdir -p /srv/mun/recipes && sudo tar -xf - -C /srv/mun/recipes", stdin=recipe_tar)
            if sound is not None:
                log("copying the start-up's sound into the builder ...")
                held = Path(tmp) / "startup.wav"
                held.write_bytes(sound)
                with held.open("rb") as wav:
                    builder.run("sudo mkdir -p /srv/mun/assets && sudo tee /srv/mun/assets/startup.wav >/dev/null", stdin=wav)
            log("provisioning the builder from the pinned Debian snapshot ...")
            builder.run("sudo /srv/mun/src/os/builder/provision.sh /srv/mun/out", log_file=partial / "logs" / "provision.log")
            log("building the image ...")
            builder.run(f"sudo /srv/mun/src/os/builder/build.sh --profile {args.profile} --out /srv/mun/out "
                        f"--source-info /srv/mun/source.json" + (" --recipes /srv/mun/recipes" if recipes else "")
                        + (" --assets /srv/mun/assets" if sound is not None else ""),
                        log_file=partial / "logs" / "build.log")
            log("copying the results back ...")
            results = partial / "results"
            builder.fetch("/srv/mun/out", results)
        finally:
            builder.stop()
            if builder.console.exists():
                shutil.copy2(builder.console, partial / "logs" / "builder-console.log")
            if args.keep_builder:
                log(f"builder kept in {builder.dir} (--keep-builder)")
            else:
                builder.destroy()
    elapsed = int(time.monotonic() - started)
    info = publish_build(partial, final, f"build {name} finished in {elapsed} s; "
                                         f"builder image cache: {source['builder_image_cache']}")
    HOST_LOG = final / "logs" / "host.log"
    log(f"build {name} done in {elapsed // 60} min {elapsed % 60} s: {info['name']} {info['version']} "
        f"({info['environment']}, release={str(info['release']).lower()}), build id {info['build_id']}")
    log(f"image: {final / image_name(info)}" + ("" if profile_format == GUEST_FORMAT else
        f" ({profile_format}: a disk to write to the board's storage; it does not run as a guest)"))


def publish_build(partial: Path, final: Path, note: str) -> Dict[str, Any]:
    """Move what the builder produced (partial/results) next to the host's
    logs, check it against its SHA256SUMS, then make it the finished build
    in one rename. A build that fails a check stays `.partial`."""
    results = partial / "results"
    for item in results.iterdir():
        if item.name == "logs":
            for entry in item.iterdir():
                shutil.move(str(entry), str(partial / "logs" / entry.name))
            item.rmdir()
        else:
            shutil.move(str(item), str(partial / item.name))
    results.rmdir()
    verify_sums(partial)
    with (partial / "logs" / "host.log").open("a") as handle:
        handle.write(note + "\n")
    partial.rename(final)
    return json.loads((final / "BUILD-INFO.json").read_text())


def image_format(info: Dict[str, Any]) -> str:
    """The format of a build's image. Builds made before BUILD-INFO recorded
    it have none and are all qcow2."""
    found = info.get("image_format", GUEST_FORMAT)
    if found not in IMAGE_SUFFIXES:
        raise vm.LabError(f"BUILD-INFO names an image format this checkout does not know: {found!r}")
    return found


def image_name(info: Dict[str, Any]) -> str:
    suffix = IMAGE_SUFFIXES[image_format(info)]
    names = [name for name in info["artifacts"] if name.endswith(suffix)]
    if len(names) != 1:
        raise vm.LabError("BUILD-INFO does not name exactly one image")
    return names[0]


def guest_image(build: Path, info: Optional[Dict[str, Any]] = None) -> str:
    """The name of the build's image if a guest can run it; otherwise why not."""
    if info is None:
        info = json.loads((build / "BUILD-INFO.json").read_text())
    found = image_format(info)
    if found != GUEST_FORMAT:
        raise vm.LabError(f"build {build.name} is a {found} disk image ({image_name(info)}) to write to a board's "
                          f"storage; a guest runs a {GUEST_FORMAT} image, such as a build of the qemu-dev profile")
    return image_name(info)


def runs_in_guest(build: Path) -> bool:
    try:
        return image_format(json.loads((build / "BUILD-INFO.json").read_text())) == GUEST_FORMAT
    except (OSError, ValueError, vm.LabError):
        return False


def verify_sums(directory: Path) -> None:
    sums = directory / "SHA256SUMS"
    if not sums.is_file():
        raise vm.LabError(f"{sums} missing")
    for line in sums.read_text().splitlines():
        digest, _, name = line.partition("  ")
        path = directory / name
        if not path.is_file() or sha256_file(path) != digest:
            raise vm.LabError(f"{path} does not match SHA256SUMS")


def builds() -> List[Path]:
    if not BUILDS_ROOT.is_dir():
        return []
    done = [p for p in BUILDS_ROOT.iterdir() if p.is_dir() and (p / "BUILD-INFO.json").is_file()
            and not p.name.endswith(".partial")]

    def finished(build: Path) -> str:
        try:
            return json.loads((build / "BUILD-INFO.json").read_text())["built"]["finished"]
        except (OSError, ValueError, KeyError, TypeError):
            return ""
    return sorted(done, key=lambda p: (finished(p), p.name))


# ------------------------------------------------------------------ guests

def create_guest(name: str, build: Path) -> None:
    """A new guest disk: copy-on-write over the build's image, which stays untouched."""
    info = json.loads((build / "BUILD-INFO.json").read_text())
    image = build / guest_image(build, info)
    root = GUESTS_ROOT / name
    if (root / "guest.json").exists():
        raise vm.LabError(f"guest {name} exists")
    root.mkdir(parents=True, exist_ok=True)
    digest = sha256_file(image)
    if digest != info["artifacts"][image.name]["sha256"]:
        raise vm.LabError(f"{image} does not match its BUILD-INFO hash")
    vm.run([vm.which("qemu-img"), "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", str(image),
            str(root / "system.qcow2")])
    with (root / "efivars.fd").open("wb") as handle:
        handle.truncate(64 * 1024 * 1024)
    vm.write_json_atomically(root / "state.json", {"cards": {}})
    vm.write_json_atomically(root / "guest.json", {
        "build": build.name, "build_id": info["build_id"], "image": str(image), "image_sha256": digest,
        "version": info["version"], "environment": info["environment"], "release": info["release"],
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    log(f"guest {name}: new disk over build {build.name} ({info['build_id']})")


def guest_build(name: str, build: Optional[str]) -> Tuple[Path, bool]:
    """The build guest `name` runs (True) or would be made from the first
    time (False): `build`, or the latest."""
    if not NAME.fullmatch(name):
        raise vm.LabError("guest name: 2-16 lowercase letters, digits or '-', starting with a letter or digit")
    guest_file = GUESTS_ROOT / name / "guest.json"
    if guest_file.exists():
        recorded = json.loads(guest_file.read_text())["build"]
        if build and build != recorded:
            raise vm.LabError(f"guest {name} runs build {recorded}; use a new --guest name for build {build}")
        return BUILDS_ROOT / recorded, True
    available = builds()
    if build:
        chosen = BUILDS_ROOT / build
        if chosen not in available:
            raise vm.LabError(f"no finished build {build} in {BUILDS_ROOT}")
        guest_image(chosen)
        return chosen, False
    runnable = [b for b in available if runs_in_guest(b)]
    if runnable:
        return runnable[-1], False
    if available:
        raise vm.LabError("no build here runs as a guest (they are disk images for a board): "
                          "run `./mun dev build` first")
    raise vm.LabError("no build yet: run `./mun dev build` first")


def ensure_guest(name: str, build: Optional[str]) -> Path:
    """Guest `name`, made the first time from `build` (default: the latest);
    returns its build's directory."""
    chosen, exists = guest_build(name, build)
    if not exists:
        create_guest(name, chosen)
    return chosen


def cmd_run(args: argparse.Namespace) -> int:
    name = args.guest
    ensure_guest(name, args.build)
    if args.window:
        extra = (["--audio", args.audio] if args.audio else []) + (["--card", args.card] if getattr(args, "card", None) else [])
        return vm.main(["--instance", name, "open"] + extra)
    return vm.main(["--instance", name, "start", "--audio", args.audio or "none", "--wait", str(args.wait)])


def cmd_shape(args: argparse.Namespace) -> int:
    """A MUN Shape package folder in a laboratory console (vm/shapepreview.py)."""
    import threading
    import shapepreview

    folder = Path(args.folder)
    if folder.is_symlink() or not folder.is_dir():
        raise vm.LabError(f"{folder} is not a folder")
    # Which console it would be, before a guest is made or started: one whose
    # build records no MUN Shape is refused, the guest left as it is.
    build_dir, recorded = guest_build(args.guest, args.build)
    available = [b for b in builds() if runs_in_guest(b)]
    shapepreview.check_build(args.guest, build_dir, available[-1] if available else None, recorded)
    # A package with motion on a console that plays none: said before the
    # console starts, and again with each card the preview makes.
    notice = shapepreview.folder_notice(args.guest, build_dir, folder)
    if notice:
        print(f"[shape] warning: {notice}", flush=True)
    build_dir = ensure_guest(args.guest, args.build)
    base = None
    if args.base:
        base = Path(args.base) if args.base.endswith(".img") or "/" in args.base else vm.CARD_ROOT / f"{args.base}.img"
        if base.is_symlink() or not base.is_file():
            raise vm.LabError(f"no card {args.base}")
        if base.stem in shapepreview.card_names(args.guest):
            raise vm.LabError(f"{base.stem} is the preview's own card; start from another one")
    vm.select_instance(args.guest)
    # Takes the guest's preview lock: a second preview of this console stops here.
    preview = shapepreview.Preview(folder.resolve(), args.guest, build_dir, base.resolve() if base else None, args.title)
    stop = threading.Event()
    hint = (f"the console stays on: ./mun dev vm {args.guest} stop (or destroy --yes) when you are done"
            if not args.window else "")
    if args.window and vm.read_pid() is not None:
        # QEMU's window opens with the console; one already on keeps its display.
        print(f"[shape] guest {args.guest} is already on, so no window opens: the preview runs in it as it is "
              f"(./mun dev vm {args.guest} screenshot); for a window, stop it first: ./mun dev vm {args.guest} stop",
              flush=True)
        args.window = False
        hint = f"the console stays on: ./mun dev vm {args.guest} stop (or destroy --yes) when you are done"
    if vm.read_pid() is None and args.window:
        # The window keeps this process in the foreground; the preview runs beside it.
        worker = threading.Thread(target=preview.run, args=(stop, args.watch, True), name="shape-preview", daemon=True)
        worker.start()
        try:
            return vm.main(["--instance", args.guest, "open"] + (["--audio", args.audio] if args.audio else []))
        finally:
            stop.set()
            worker.join(30)
            preview.finish()
    if vm.read_pid() is None:
        started = vm.main(["--instance", args.guest, "start", "--audio", args.audio or "none", "--wait", "240"])
        if started:
            return started
    try:
        preview.run(stop, args.watch, follow=args.watch)
        if args.watch:
            print(f"[shape] stopped; {hint}" if hint else "[shape] stopped")
    except KeyboardInterrupt:
        pass
    finally:
        if args.watch:
            preview.finish()
    if not args.watch and hint:
        print(f"[shape] {hint}")
    return 0


def cmd_vm(args: argparse.Namespace) -> int:
    rest = args.rest[1:] if args.rest[:1] == ["--"] else args.rest
    return vm.main(["--instance", args.guest] + rest)


def cmd_list(args: argparse.Namespace) -> None:
    for build in builds():
        info = json.loads((build / "BUILD-INFO.json").read_text())
        origin = ""
        if (build / "ORIGIN.json").is_file():
            with contextlib.suppress(OSError, ValueError, KeyError):
                origin = f" downloaded from {json.loads((build / 'ORIGIN.json').read_text())['source']}"
        print(f"build {build.name:16} {info['version']} {info['environment']} release={str(info['release']).lower()} "
              f"id {info['build_id']} source {info['source']['describe']}{origin} shape {shape_of(build)}")
    if GUESTS_ROOT.is_dir():
        for guest in sorted(GUESTS_ROOT.glob("*/guest.json")):
            data = json.loads(guest.read_text())
            print(f"guest {guest.parent.name:16} build {data['build']} created {data['created']} "
                  f"shape {shape_of(BUILDS_ROOT / data['build'])}")


def shape_of(build: Path) -> str:
    """The MUN Shape format a build's console reads, or why there is none to
    show: a build made before builds recorded it, or one no longer here."""
    import shapepreview
    if not (build / "BUILD-INFO.json").is_file():
        return "unknown (build not here)"
    found = shapepreview.build_shape(build)
    if found is None:
        return "not recorded"
    draft = shapepreview.build_motion(build)
    return found + (f" with motion (draft {draft})" if draft is not None else "")


# ------------------------------------------------------------ downloads

# A download carries MUN's own software only: a build that also built a
# third-party game (from a recipe, `--recipe`) is not bundled, whatever that
# game's terms.
OWN_GAMES = {"mun-collect", "mun-gl-probe"}
# The game on a bundle's cards: the build's own example game.
BUNDLED_GAME = "mun-collect"
# The cards a bundle carries, made from the build's own example game. Two are
# MUN Collect dressed in a MUN Shape package, each under a name of its own,
# so a player sees MUN Shape without the card tools (which need e2fsprogs):
# collect-sea in the sea sample (mun-shape/1), collect-reef in Reef, the
# example with motion (mun-shape/1.1, a draft; a console without the motion
# player shows its v1 look). Installing a bundle never replaces a card that
# exists (vm/bundle.py): it may hold saves.
BUNDLED_CARDS = {
    "demo": ("MUN Test Card", []),
    "collect": ("MUN Collect", ["--variant", "game", "--game", "{game}"]),
    "collect-sea": ("MUN Collect", ["--variant", "game", "--game", "{game}", "--shape", "{repo}/examples/shape/sea"]),
    "collect-reef": ("MUN Collect", ["--variant", "game", "--game", "{game}", "--shape", "{repo}/examples/shape/reef"]),
}


def licence_texts() -> Tuple[Path, ...]:
    """The texts a download carries beside the image, as the image carries
    them in /usr/share/doc: MUN OS's licence, its notice, the terms of the
    MUN and Play MUN names and logos, and the typefaces' licences."""
    return (REPO_ROOT / "LICENSE", REPO_ROOT / "NOTICE", REPO_ROOT / "NAME-AND-LOGO.txt",
            *sorted((REPO_ROOT / "services" / "mun-shell" / "fonts").glob("*-OFL.txt")))


def cmd_bundle(args: argparse.Namespace) -> None:
    """A downloadable bundle of a finished build (vm/bundle.py), with its cards."""
    build = BUILDS_ROOT / args.build
    if build not in builds():
        raise vm.LabError(f"no finished build {args.build} in {BUILDS_ROOT}")
    if (build / "ORIGIN.json").exists():
        raise vm.LabError(f"build {args.build} was downloaded; bundle the build it came from instead")
    info = json.loads((build / "BUILD-INFO.json").read_text())
    # A bundle is something `./mun get` installs and `./mun play` runs.
    guest_image(build, info)
    others = sorted(set(info.get("games", {})) - OWN_GAMES)
    if others:
        raise vm.LabError(f"build {args.build} also built {', '.join(others)}: a download carries MUN's own software "
                          "only; bundle a build made without it")
    # The image and the game come from the build. The cards' MUN Shape
    # packages, the card tool and the licence texts come from this checkout,
    # and release.json names the build's commit for all of it: so a build of
    # a commit is bundled from that commit, with nothing changed.
    source = info.get("source", {})
    one_commit = bool(source.get("clean", False))
    if one_commit:
        checkout = source_state()
        if checkout["commit"] != source.get("commit") or not checkout["clean"]:
            state = "has uncommitted changes" if checkout["commit"] == source.get("commit") \
                else f"is at {checkout['commit'][:12]}"
            raise vm.LabError(f"build {args.build} was made from commit {str(source.get('commit'))[:12]} and this "
                              f"checkout {state}: the cards, the card tool and the licence texts of a bundle come "
                              "from the checkout, so bundle it from that commit with a clean working tree")
    elif info.get("release"):
        raise vm.LabError(f"build {args.build} is a release image of uncommitted changes (clean: false in "
                          "BUILD-INFO): it is not bundled")
    else:
        log(f"warning: build {args.build} is of uncommitted changes (clean: false in BUILD-INFO); fine for a "
            "local test, not for publication: its release.json says the bundle is not of one commit")
    game = build / "games" / BUNDLED_GAME / BUNDLED_GAME
    if not game.is_file() or sha256_file(game) != (info.get("games", {}).get(BUNDLED_GAME) or {}).get("sha256"):
        raise vm.LabError(f"{game} is not the {BUNDLED_GAME} that build {args.build} recorded in BUILD-INFO: "
                          "the cards of a bundle carry the game the build compiled")
    destination = Path(args.out) if args.out else BUNDLES_ROOT / args.build
    with tempfile.TemporaryDirectory(prefix="mun-bundle-") as tmp:
        cards = {}
        for name, (title, extra) in BUNDLED_CARDS.items():
            image = Path(tmp) / f"{name}.img"
            command = [sys.executable, str(CARD_TOOL), "create", str(image), "--title", title]
            command += [part.format(game=game, repo=REPO_ROOT) for part in extra]
            result = subprocess.run(command, capture_output=True, text=True)
            if result.returncode:
                raise vm.LabError(f"making the {name} card failed: {(result.stderr or result.stdout).strip()}")
            cards[name] = (image, title)
        try:
            manifest = bundle.make(build, destination, cards, licence_texts(), one_commit=one_commit)
        except bundle.BundleError as exc:
            raise vm.LabError(str(exc)) from exc
    total = sum(entry["size"] for entry in manifest["files"])
    log(f"bundle of build {args.build} ({manifest['build_id']}): {destination} "
        f"({len(manifest['files'])} files, {total / 1e6:.0f} MB); serve the directory, then `./mun get <URL>`")


def cmd_sources(args: argparse.Namespace) -> None:
    """The corresponding source of a build: its Debian packages'
    (vm/sources.py) and the upstream archives it compiled."""
    build = BUILDS_ROOT / args.build
    if build not in builds():
        raise vm.LabError(f"no finished build {args.build} in {BUILDS_ROOT}")
    info = json.loads((build / "BUILD-INFO.json").read_text())
    pinned = [f"{p.get('name')} {p.get('version')}" for p in info.get("pinned_packages") or []]
    if pinned:
        raise vm.LabError(f"build {args.build} has packages pinned from outside the Debian snapshot "
                          f"({', '.join(pinned)}): this tool fetches Debian sources only, and theirs are the "
                          "repositories BUILD-INFO names (pinned_packages)")
    out = Path(args.out) if args.out else SOURCES_ROOT / info["build_id"]
    try:
        if not args.list:
            # Under archives/, a name no Debian source directory has: those
            # are NAME_VERSION.
            source_archives.fetch(source_archives.recorded(info), out / "archives")
        manifest = package_sources.collect(info, out, fetch_files=not args.list, report=log)
    except (package_sources.SourcesError, build_profiles.ProfileError) as exc:
        raise vm.LabError(f"{exc}; run the same command again to resume") from exc
    size = sum(int(f["size"]) for s in manifest["sources"] for f in s["files"])
    log(f"{'listed' if args.list else 'sources in'} {out}: {len(manifest['sources'])} source packages, "
        f"{size / 1e6:.0f} MB, and {len(manifest['archives'])} upstream archives; archive the directory and publish it "
        "beside the release (docs/releasing.md)")


def install(source: str, name: Optional[str] = None) -> Path:
    """Download a bundle, verify it and install it as a build; its path."""
    import urllib.error
    try:
        # One download at a time: two would share the staging directory and
        # its partial files.
        with vm.lab_lock(BUILDS_ROOT / ".downloads.lock", "the downloads", timeout=5):
            build, cards = bundle.get(source, BUILDS_ROOT, vm.CARD_ROOT, name, report=log)
    except bundle.BundleError as exc:
        raise vm.LabError(str(exc)) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise vm.LabError(f"download failed: {exc}; run the same command again to resume") from exc
    for card in cards:
        log(f"card {card.stem}: {card}")
    return build


def guest_builds() -> Dict[str, str]:
    """The build each guest runs, by the guest's name. A guest whose record
    cannot be read is left out: it is not one to suggest."""
    found = {}
    for record in sorted(GUESTS_ROOT.glob("*/guest.json")):
        try:
            found[record.parent.name] = str(json.loads(record.read_text())["build"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def play_options(build: str) -> str:
    """What `mun play` needs to start `build`: nothing when plain `mun play`
    would; the guest that runs it already; or a new guest, whose name no
    other has. A guest stays on its build, and a new `play` takes the latest
    one, which need not be this one."""
    guests = guest_builds()
    if guests.get("play") == build:
        return ""
    for guest, its_build in guests.items():
        if its_build == build:
            return f" --guest {guest}"
    if not (GUESTS_ROOT / "play" / "guest.json").exists():
        try:
            if guest_build("play", None)[0].name == build:
                return ""
        except vm.LabError:
            pass
        return f" --build {build}"
    guest, n = build, 1
    while (GUESTS_ROOT / guest).exists():
        n += 1
        guest = f"{build[:15 - len(str(n))]}-{n}"
    return f" --build {build} --guest {guest}"


def mun_command() -> str:
    """How this computer runs the tools: Windows has no `./mun`."""
    return "py mun" if vm.HOST.system == "windows" else "./mun"


def cmd_get(args: argparse.Namespace) -> None:
    build = install(args.source, args.name)
    card = " --card collect" if (vm.CARD_ROOT / "collect.img").exists() else ""
    log(f"build {build.name} ready. Play: {mun_command()} play{play_options(build.name)}{card}")
    kept = guest_builds().get("play")
    if kept and kept != build.name:
        log(f"the console `play` stays as it is, on build {kept}")


def cmd_play(args: argparse.Namespace) -> int:
    """The console in a window: guest `play` over the latest (or given)
    build, created the first time, with a card inserted once it is up."""
    if args.card:
        vm.card_path(args.card)                      # refuses a bad name before anything starts
        if not (vm.CARD_ROOT / f"{args.card}.img").is_file():
            raise vm.LabError(f"no card {args.card} in {vm.CARD_ROOT}")
    run_args = argparse.Namespace(guest=args.guest, build=args.build, window=True, audio=args.audio, wait=0,
                                  card=args.card)
    return cmd_run(run_args)


# --------------------------------------------------------------- smoke check

# Python run in the guest as root through qemu-ga: wait until the card
# service lists the medium with serial SERIAL as a valid game, SECONDS at
# most; `card` is its entry. Both scripts below begin with it.
GUEST_CARD_WAIT = r"""import json, socket, time
def first_message(path, wanted):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(20)
        sock.connect(path)
        buffer = b""
        while True:
            data = sock.recv(65536)
            if not data:
                return {}
            buffer += data
            while b"\n" in buffer:
                line, _, buffer = buffer.partition(b"\n")
                message = json.loads(line)
                if message.get("type") == wanted:
                    return message
deadline = time.time() + SECONDS
card = None
while time.time() < deadline and card is None:
    snapshot = first_message("/run/mun/cardd.sock", "snapshot")
    card = next((c for c in snapshot.get("cards", []) if c.get("serial") == "SERIAL" and c.get("state") == "valid"
                 and (c.get("info") or {}).get("kind") == "game"), None)
    if card is None:
        time.sleep(2)
if card is None:
    print(json.dumps({"ok": False, "why": "the medium never became a valid game"}))
    raise SystemExit(1)
"""

# Only the wait: the shell's Games shows the games the card service lists.
GUEST_CARD_VALID = "python3 - <<'EOF'\n" + GUEST_CARD_WAIT + "EOF"

# Run in the guest as root through qemu-ga: wait for the card service to show
# a valid game card, then ask the launcher to start it, as the shell's Play
# does (the launcher's own protocol, so the check does not depend on the
# shell's navigation). Prints one JSON line.
GUEST_LAUNCH = "python3 - <<'EOF'\n" + GUEST_CARD_WAIT + r"""def launch(card):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(30)
        sock.connect("/run/mun/launchd.sock")
        sock.sendall((json.dumps({"type": "launch", "slot": card["slot"], "serial": card["serial"],
                                  "version": card["info"].get("version")}) + "\n").encode())
        buffer = b""
        while True:
            data = sock.recv(65536)
            if not data:
                return {}
            buffer += data
            while b"\n" in buffer:
                line, _, buffer = buffer.partition(b"\n")
                message = json.loads(line)
                if message.get("type") == "launch_result":
                    return message
# A slow guest can list the card before the launcher has its own view of the
# reader; those refusals mean "not yet", so ask again until the deadline.
NOT_YET = ("reader_unavailable", "card_mismatch", "busy")
message = {}
while time.time() < deadline:
    message = launch(card)
    if message.get("accepted") or (message.get("error") or {}).get("code") not in NOT_YET:
        break
    time.sleep(2)
print(json.dumps({"ok": bool(message.get("accepted")), "result": message}))
raise SystemExit(0 if message.get("accepted") else 1)
EOF"""


def screen_drawn(guest: str) -> bool:
    """Whether the guest's display shows anything but black: a QMP
    screendump in PPM (read with the standard library), sampled."""
    target = GUESTS_ROOT / guest / "screens" / "smoke-probe.ppm"
    target.parent.mkdir(parents=True, exist_ok=True)
    qmp = vm.Qmp(vm.PATHS["qmp"])
    try:
        qmp.execute("screendump", filename=str(target.resolve()), format="ppm")
    finally:
        qmp.close()
    data = target.read_bytes()
    # P6 header: magic, width, height, maximum value, each followed by whitespace.
    fields = data.split(maxsplit=4)
    if len(fields) < 5 or fields[0] != b"P6":
        return False
    pixels = fields[4]
    return any(value > 24 for value in pixels[::997])


# What the shell says of a card's MUN Shape motion in this boot's journal: the
# player's line once its images are decoded, or why the package's v1 look is
# shown instead (services/mun-shell/src/motionscene.cpp).
MOTION_SAID = ("journalctl -u mun-shell -b --no-pager -o cat | "
               "grep -E 'mun-shell: motion: (backend |.*v1 look instead)' | tail -1")


def shell_plays_motion(timeout: float) -> str:
    """Wait up to `timeout` seconds for the selected guest's shell to say it
    plays the motion of the card whose world is shown (enter_card_world);
    what it said of it (backend, look, images, memory). A LabError if it
    shows the package's v1 look instead, or says nothing of the motion in
    time."""
    deadline = time.monotonic() + timeout
    while True:
        said = vm.guest_command(MOTION_SAID, timeout=60).stdout.strip()
        if said or time.monotonic() >= deadline:
            break
        time.sleep(3)
    if "motion: backend " not in said:
        raise vm.LabError(f"the shell does not play the card's motion: {said or 'it said nothing of it'}")
    return said.split("motion: ", 1)[-1]


# The shell's settings (services/mun-shell/src/shellsettings.cpp, in the
# unit's StateDirectory): whether this console has shown its welcome.
SHELL_WELCOMED = "grep -qx 'welcomed=on' /var/lib/mun-shell/settings.ini"
# What this boot's shell says as the welcome ends (qml/stage/Welcome.qml).
WELCOME_ENDED = ("journalctl -u mun-shell -b --no-pager -o cat | "
                 "grep -c 'mun-shell: welcome: over; welcomed'")
# When this boot's start-up began (qml/BootLayer.qml) on the guest's
# monotonic clock, then that clock now: "BEGAN NOW", or only "NOW" before.
START_UP_BEGAN = ("journalctl -u mun-shell -b --no-pager -o short-monotonic | "
                  r"grep -m1 'mun-shell: start-up: waited' | sed 's/^\[ *\([0-9.]*\)\].*/\1/'; "
                  "cut -d' ' -f1 /proc/uptime")
# The start-up hands the screen over this long after it began at the latest:
# its intro ends within its own 5 s, and the system it waits for is taken as
# ready kReady (20 s) after the start whatever it does (qml/BootLayer.qml).
# Until then a key does nothing, or A ends the start-up.
START_UP_LIMIT = 20.0


def press(guest: str, *keys: str) -> None:
    """Press `keys`, in order, on guest `guest`'s virtual keyboard."""
    if vm.main(["--instance", guest, "send-key", *keys]) != 0:
        raise vm.LabError(f"keys {' '.join(keys)} could not be pressed")


def enter_card_world(guest: str, serial: str, timeout: float) -> None:
    """Take guest `guest`'s shell to the world of the inserted card with
    serial `serial` as a player goes there: through the welcome, which a
    console shows until it is answered, each question with the choice it
    shows selected and then its last screen (A); then to Games, the arc's
    first destination, and A on its first tile, the card's (a smoke guest
    holds no other game). The shell shows a game's MUN Shape identity and
    motion in its world only (services/mun-shell/qml/stage/GameWorld.qml);
    whether it plays the motion there is shell_plays_motion's to say. A LabError if the card is
    not listed, or the welcome not over, within `timeout` seconds."""
    deadline = time.monotonic() + timeout
    listed = vm.guest_command(GUEST_CARD_VALID.replace("SECONDS", str(timeout)).replace("SERIAL", serial),
                              timeout=timeout + 60)
    if listed.returncode != 0:
        raise vm.LabError(f"the card is not listed as a game: {listed.stdout.strip()[-300:]}")
    if vm.guest_command(SHELL_WELCOMED, timeout=60).returncode != 0:
        # Until the start-up hands the screen over, A does nothing or ends
        # it; then each A answers one screen. One at a time, the journal
        # read after each, so that no A goes on to Home's action.
        while vm.guest_command(WELCOME_ENDED, timeout=60).stdout.strip() in ("", "0"):
            if time.monotonic() >= deadline:
                raise vm.LabError("the shell's welcome did not end")
            press(guest, "ret")
            time.sleep(2)
    else:
        # A console welcomed before says nothing when its start-up ends:
        # wait for the start-up's limit.
        while len(said := vm.guest_command(START_UP_BEGAN, timeout=60).stdout.split()) < 2:
            if time.monotonic() >= deadline:
                raise vm.LabError("the shell's start-up did not begin")
            time.sleep(2)
        time.sleep(max(0.0, float(said[0]) + START_UP_LIMIT - float(said[1])))
    # Left along the arc stops at its first destination, wherever the
    # controller was; A opens Games, A again the world of its first tile.
    press(guest, "left", "left", "left", "left", "ret", "ret")


def bundled_card_digest(source: str, card: str) -> Optional[str]:
    """The SHA-256 of card `card` as the bundle at `source` carries it
    (unpacked), from its manifest; None if the bundle has no such card or
    its manifest cannot be read."""
    try:
        manifest = bundle.Source(source).manifest()
    except (bundle.BundleError, OSError):
        return None
    return next((entry["image_sha256"] for entry in manifest["files"] if entry.get("card") == card), None)


def cmd_smoke(args: argparse.Namespace) -> int:
    """Boot a build (a bundle installed first, if given) and play its MUN
    Collect card: start, card, game, exit, clean power-off. The check each
    host runs on a real QEMU; it writes smoke.json next to the guest."""
    started = time.monotonic()
    steps: Dict[str, Any] = {}

    def step(name: str, detail: str = "") -> None:
        steps[name] = round(time.monotonic() - started, 1)
        log(f"smoke: {name}" + (f" ({detail})" if detail else "") + f" at {steps[name]} s")

    if args.bundle:
        # Installing a bundle never replaces a card that exists (it may hold
        # saves), so the card played below may be an earlier one.
        existing = vm.CARD_ROOT / f"{args.card}.img"
        card_was_there = os.path.lexists(existing)
        build: Optional[str] = install(args.bundle).name
        # Byte for byte the bundle's card (an earlier check of this bundle
        # unpacked it and nothing has saved on it): nothing to remark.
        if card_was_there and not (existing.is_file()
                                   and sha256_file(existing) == bundled_card_digest(args.bundle, args.card)):
            log(f"smoke: card {args.card} was already in {vm.CARD_ROOT}, is not the bundle's own byte for byte "
                "(another card, or one with saves on it) and was kept: this check plays the card that was there "
                "(docs/releasing.md checks a bundle from a fresh copy of the tools)")
    else:
        runnable = [b for b in builds() if runs_in_guest(b)]
        build = args.build or (runnable[-1].name if runnable else None)
    if not build:
        raise vm.LabError("no build to check: give --build or --bundle")
    if (BUILDS_ROOT / build / "BUILD-INFO.json").is_file():
        guest_image(BUILDS_ROOT / build)
    card = args.card
    if not (vm.CARD_ROOT / f"{card}.img").is_file():
        raise vm.LabError(f"no card {card} in {vm.CARD_ROOT} (a bundle brings one)")
    guest = args.guest
    if (GUESTS_ROOT / guest / "guest.json").exists():
        recorded = json.loads((GUESTS_ROOT / guest / "guest.json").read_text())["build"]
        if recorded != build:
            raise vm.LabError(f"guest {guest} runs build {recorded}; use another --guest for build {build}")
        if vm.main(["--instance", guest, "stop", "--hard"]) != 0:
            raise vm.LabError(f"could not stop guest {guest}")
    else:
        create_guest(guest, BUILDS_ROOT / build)
    report = {"host": vm.HOST.label, "accelerator": vm.accelerator(), "build": build,
              "qemu": ".".join(map(str, vm.host.qemu_version(vm.which("qemu-system-aarch64")))), "steps": steps}
    step("start", f"{report['host']}, {report['accelerator']}, QEMU {report['qemu']}")
    ok = False
    try:
        if vm.main(["--instance", guest, "start", "--audio", "none", "--wait", str(args.wait)]) != 0:
            raise vm.LabError("the guest did not come up")
        step("qemu-ga answered")
        vm.select_instance(guest)
        services = vm.guest_command("systemctl is-active mun-shell mun-cardd mun-launchd", timeout=60)
        if services.returncode != 0:
            raise vm.LabError(f"a console service is not active: {services.stdout.split()}")
        step("services active")
        if vm.main(["--instance", guest, "card-attach", card]) != 0:
            raise vm.LabError(f"card {card} could not be inserted")
        step("card inserted")
        if args.motion:
            # A card dressed in a package with motion (collect-reef), shown
            # in its world.
            enter_card_world(guest, vm.card_serial(card), args.card_timeout)
            step("world entered")
            report["motion"] = shell_plays_motion(args.card_timeout)
            step("motion drawn", report["motion"])
        launch = vm.guest_command(GUEST_LAUNCH.replace("SECONDS", str(args.card_timeout))
                                  .replace("SERIAL", vm.card_serial(card)), timeout=args.card_timeout + 60)
        if launch.returncode != 0:
            raise vm.LabError(f"the game did not start: {launch.stdout.strip()[-300:]}")
        step("game started")
        time.sleep(args.play)
        vm.main(["--instance", guest, "screenshot", "--name", "smoke-game.png"])
        vm.main(["--instance", guest, "send-key", "--hold", "300", "esc"])
        deadline = time.monotonic() + args.card_timeout
        result = ""
        while time.monotonic() < deadline:
            journal = vm.guest_command("journalctl -u mun-launchd -b --no-pager -o cat | grep ': result ' | tail -1",
                                       timeout=60).stdout.strip()
            if journal:
                result = journal
                break
            time.sleep(3)
        if "result exited (code=0" not in result:
            raise vm.LabError(f"the game did not end cleanly: {result or 'no result'}")
        step("game ended", result.split(": ", 1)[-1])
        # The launcher hands the screen back: the shell runs again, the card
        # service still sees the card.
        deadline = time.monotonic() + args.card_timeout
        while time.monotonic() < deadline:
            if vm.guest_command("systemctl is-active mun-shell", timeout=60).returncode == 0:
                break
            time.sleep(3)
        else:
            raise vm.LabError("MUN Shell did not come back after the game")
        step("shell back")
        while time.monotonic() < deadline and not screen_drawn(guest):
            time.sleep(3)
        if not screen_drawn(guest):
            raise vm.LabError("MUN Shell runs but the screen stayed black after the game")
        step("shell drawn")
        vm.main(["--instance", guest, "screenshot", "--name", "smoke-after.png"])
        if vm.main(["--instance", guest, "card-detach", card]) != 0:
            raise vm.LabError(f"card {card} was not released safely")
        step("card released")
        ok = True
    finally:
        stopped = vm.main(["--instance", guest, "stop", "--timeout", "300"]) == 0
        if not stopped:
            vm.main(["--instance", guest, "stop", "--hard"])
        step("powered off" if stopped else "forced off")
        report["ok"] = ok and stopped
        vm.write_json_atomically(GUESTS_ROOT / guest / "smoke.json", report)
    log(f"smoke: {'passed' if report['ok'] else 'failed'}; report {GUESTS_ROOT / guest / 'smoke.json'}")
    return 0 if report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="./mun dev", description="MUN OS development image (QEMU)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("build", help="build a development image in a new disposable builder")
    p.add_argument("--name", help="build name (default: time-based)")
    p.add_argument("--profile", default="qemu-dev",
                   help="composition profile, a directory of os/mkosi/mkosi.profiles/ (default qemu-dev)")
    p.add_argument("--recipe", action="append", metavar="DIR",
                   help="also compile a game from a recipe kept outside this repository (os/builder/recipes.py); "
                        "repeatable")
    p.add_argument("--startup-sound", metavar="FILE",
                   help="a start-up sound for the image in place of the repository's "
                        "services/mun-shell/startup.wav (PCM, 16-bit, 48 kHz, stereo, at most 4 MiB)")
    p.add_argument("--allow-dirty", action="store_true", help="build uncommitted changes (recorded in BUILD-INFO)")
    p.add_argument("--keep-builder", action="store_true", help="leave the builder VM's disk for inspection")
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("run", help="boot an image guest (a new disk from the latest or given build the first time)")
    p.add_argument("--guest", default="dev", help="guest name (default dev)")
    p.add_argument("--build", help="build to create the guest from (default: the latest)")
    p.add_argument("--window", action="store_true", help="open a window on this computer (foreground, sound on)")
    p.add_argument("--audio", choices=vm.AUDIO_BACKENDS,
                   help="sound backend (default none; with --window, this host's audible one)")
    p.add_argument("--wait", type=int, default=240, help="seconds to wait for qemu-ga in the guest (background start)")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("shape", help="preview a MUN Shape package folder in a laboratory console: a disposable "
                       "card made from it is inserted, and made again on every change with --watch")
    p.add_argument("folder", help="the package folder (shape.json and its files)")
    p.add_argument("--guest", default="shape", help="the console to use, made the first time (default shape)")
    p.add_argument("--build", help="build to make the guest from the first time (default: the latest)")
    p.add_argument("--base", metavar="CARD", help="dress a copy of this card (a name in .local/gamecards/ or an "
                   ".img path; it is only read) instead of MUN Collect")
    p.add_argument("--title", default="Shape preview", help="the MUN Collect card's title (default Shape preview)")
    p.add_argument("--watch", action="store_true", help="follow the folder: every change is checked and inserted "
                   "as a new card once the console may take it (Ctrl-C ends, the card leaves safely)")
    p.add_argument("--window", action="store_true", help="start the console with a window (foreground, sound on)")
    p.add_argument("--audio", choices=vm.AUDIO_BACKENDS, help="sound backend")
    p.set_defaults(func=cmd_shape)
    p = sub.add_parser("shell", help="the shell's fast loop for its look: compile services/mun-shell of a "
                       "working tree in a builder kept between runs, and put it in a running guest (never a "
                       "build, never for a board)")
    p.add_argument("action", choices=["build", "push", "restore", "stop"],
                   help="build: compile; push: compile and put it in --guest, restarting the shell; restore: give "
                        "--guest its image's own shell back; stop: stop the builder (its disk is kept)")
    p.add_argument("--source", default=str(REPO_ROOT), help="the checkout whose working tree is compiled "
                   "(default this one)")
    p.add_argument("--guest", default="dev", help="guest for push and restore (default dev)")
    p.set_defaults(func=cmd_shell)
    p = sub.add_parser("vm", help="any ./mun vm command for a guest: ./mun dev vm GUEST COMMAND ...")
    p.add_argument("guest")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_vm)
    sub.add_parser("list", help="list builds and guests").set_defaults(func=cmd_list)
    p = sub.add_parser("smoke", help="boot a build (or a bundle) and play its MUN Collect card: the check each host runs")
    p.add_argument("--build", help="build to check (default: the latest, or the bundle's)")
    p.add_argument("--bundle", help="install this bundle first (address as for ./mun get)")
    p.add_argument("--guest", default="smoke", help="guest name (default smoke)")
    p.add_argument("--card", default="collect", help="the game to play (default collect)")
    p.add_argument("--motion", action="store_true",
                   help="the card's MUN Shape has motion (collect-reef): the shell, taken through its welcome "
                        "to the card's world, must say it plays it")
    p.add_argument("--wait", type=int, default=1500, help="seconds to wait for the guest (emulated hosts are slow)")
    p.add_argument("--card-timeout", type=int, default=240, help="seconds for the card and for the game's end")
    p.add_argument("--play", type=int, default=15, help="seconds the game runs before Esc")
    p.set_defaults(func=cmd_smoke)
    p = sub.add_parser("bundle", help="make a downloadable bundle of a build (for ./mun get)")
    p.add_argument("--build", required=True)
    p.add_argument("--out", help="directory to create (default .local/mun/bundles/<build>)")
    p.set_defaults(func=cmd_bundle)
    p = sub.add_parser("sources", help="fetch the source of a build's Debian packages, to publish beside its release")
    p.add_argument("--build", required=True)
    p.add_argument("--out", help="directory (default .local/mun/sources/<build id>)")
    p.add_argument("--list", action="store_true", help="only resolve and list them (SOURCES.json), fetch nothing")
    p.set_defaults(func=cmd_sources)
    return parser


def get_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="./mun get", description="download and verify a MUN OS image, ready to play")
    parser.add_argument("source", help="a bundle: its URL (https) or a local directory or release.json")
    parser.add_argument("--name", help="build name to install it as (default d<month><day>-<time> of its build)")
    parser.set_defaults(func=cmd_get)
    return parser


def play_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="./mun play", description="the MUN console in a window")
    parser.add_argument("--build", help="build or download to play (default: the latest)")
    parser.add_argument("--guest", default="play", help="guest name (default play)")
    parser.add_argument("--card", help="a card in .local/gamecards/ to insert once the console is up, e.g. collect")
    parser.add_argument("--audio", choices=vm.AUDIO_BACKENDS, help="sound backend (default: this host's audible one)")
    parser.set_defaults(func=cmd_play)
    return parser


def main(argv: Optional[List[str]] = None, parser: Optional[argparse.ArgumentParser] = None) -> int:
    args = (parser or build_parser()).parse_args(argv)
    try:
        result = args.func(args)
    except vm.LabError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"error: command failed ({exc.returncode}): {' '.join(map(str, exc.cmd))}", file=sys.stderr)
        return exc.returncode or 1
    return result if isinstance(result, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
