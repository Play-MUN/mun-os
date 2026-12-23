"""Host checks of the MUN OS image composition (os/) and of the staging split of
the service installers. No builder, mkosi or QEMU is needed; the image build
itself is exercised in a builder VM (os/README.md)."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
OS = ROOT / "os"
MKOSI = OS / "mkosi"
# The QEMU development profile: what only the laboratory's guests have
# (qemu-ga, the lab display, the host's time zone) is checked against it.
QEMU_DEV = MKOSI / "mkosi.profiles" / "qemu-dev" / "mkosi.conf"
# Every profile this checkout has (os/mkosi/mkosi.profiles/<name>/).
PROFILES = sorted(MKOSI.glob("mkosi.profiles/*/mkosi.conf"))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inputs_tool = load("mun_inputs", OS / "builder" / "inputs.py")
build_info = load("mun_build_info", OS / "builder" / "build_info.py")
profiles = load("mun_profiles", OS / "builder" / "profiles.py")


def mkosi_list(path, key):
    """The values of a multi-line mkosi list setting, comments dropped."""
    values, active = [], False
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if re.match(rf"^{key}=", line):
            active = True
            values += line.split("=", 1)[1].split()
            continue
        if active and line.startswith((" ", "\t")):
            values += line.split()
        elif active and line.strip():
            active = False
        elif active and not raw.strip():
            active = False
    return values


def package_file(path):
    return [line.strip() for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")]


class CompositionTests(unittest.TestCase):
    def test_every_service_runtime_package_is_in_the_image(self):
        image = set(mkosi_list(MKOSI / "mkosi.conf", "Packages"))
        for path in sorted(ROOT.glob("services/*/deploy/*packages")):
            if path.name == "build-packages":
                continue
            missing = set(package_file(path)) - image
            self.assertFalse(missing, f"{path.relative_to(ROOT)} lists packages the image lacks: {sorted(missing)}")

    def test_the_gl_profile_contract_names_every_library_the_image_promises(self):
        # docs/runtime.md is what a developer reads; the list is what the image installs. Each package of the
        # list is named there, as `package`, and the contract names no other package (a library's file name,
        # `libname.so.N`, is not one).
        promised = package_file(ROOT / "services/mun-launchd/deploy/runtime-linux-arm64-gl-v0.packages")
        contract = (ROOT / "docs/runtime.md").read_text()
        section = contract[contract.index("**`linux-arm64-gl-v0`.**"):contract.index("**`linux-arm64-wayland-v0`.**")]
        named = {name for name in re.findall(r"`(lib[a-z0-9.+-]+)`", section) if ".so" not in name}
        self.assertEqual(sorted(named), sorted(promised))

    def test_the_wayland_profile_contract_names_every_library_the_image_promises(self):
        # As the GL profile's, and the Vulkan driver is not among them: which one an image has is its own business.
        promised = package_file(ROOT / "services/mun-launchd/deploy/runtime-linux-arm64-wayland-v0.packages")
        contract = (ROOT / "docs/runtime.md").read_text()
        section = contract[contract.index("**`linux-arm64-wayland-v0`.**"):contract.index("## Environment")]
        named = {name for name in re.findall(r"`(lib[a-z0-9.+-]+)`", section) if ".so" not in name}
        self.assertEqual(sorted(named), sorted(promised))
        self.assertNotIn("mesa-vulkan-drivers", promised)

    def test_only_the_virtual_image_draws_vulkan_on_the_processor(self):
        # A game on hardware must find its GPU or nothing: Debian's drivers include one that needs no GPU at all.
        self.assertNotIn("mesa-vulkan-drivers", mkosi_list(MKOSI / "mkosi.conf", "Packages"))
        having = [profile.parent.name for profile in PROFILES
                  if "mesa-vulkan-drivers" in mkosi_list(profile, "Packages")]
        self.assertEqual(having, ["qemu-dev"])

    def test_the_seat_daemon_that_comes_with_the_compositor_does_not_run(self):
        preset = next(MKOSI.glob("mkosi.extra/**/10-mun.preset")).read_text()
        self.assertRegex(preset, r"(?m)^disable seatd\.service$")

    def test_every_service_build_package_is_in_the_build_overlay(self):
        overlay = set(mkosi_list(MKOSI / "mkosi.conf", "BuildPackages"))
        for path in sorted(ROOT.glob("services/*/deploy/build-packages")):
            missing = set(package_file(path)) - overlay
            self.assertFalse(missing, f"{path.relative_to(ROOT)}: {sorted(missing)} missing from BuildPackages")

    def test_compilers_stay_out_of_the_image(self):
        for profile in PROFILES:
            image = set(mkosi_list(MKOSI / "mkosi.conf", "Packages")) | set(mkosi_list(profile, "Packages"))
            for tool in ("gcc", "g++", "cmake", "make", "qt6-base-dev", "qt6-shadertools-dev", "libsdl2-dev"):
                self.assertNotIn(tool, image, profile.parent.name)

    def test_the_qemu_profile_says_it_is_a_development_build(self):
        text = QEMU_DEV.read_text()
        self.assertIn("MUN_ENVIRONMENT=qemu-arm64", text)
        self.assertIn("MUN_RELEASE=false", text)
        self.assertNotIn("MUN_RELEASE=true", (MKOSI / "mkosi.conf").read_text())
        self.assertEqual(profiles.image_format(QEMU_DEV.parent), "qcow2", "the guests' image, by default")
        self.assertEqual(profiles.pinned(QEMU_DEV.parent), [], "Debian's kernel, from the snapshot")

    def test_every_profile_is_a_development_profile_with_a_known_format(self):
        self.assertIn(QEMU_DEV, PROFILES)
        for profile in PROFILES:
            settings = profiles.settings(profile.parent)
            self.assertEqual(settings.get("MUN_RELEASE"), ["false"], profile.parent.name)
            self.assertEqual(len(settings.get("MUN_ENVIRONMENT", [])), 1, profile.parent.name)
            self.assertIn(profiles.image_format(profile.parent), profiles.FORMATS)
            profiles.pinned(profile.parent)

    def test_settings_sit_in_the_sections_mkosi_expects(self):
        # mkosi warns, and a later version may refuse, when a setting is in
        # another section: Environment= belongs to [Build].
        for path in (MKOSI / "mkosi.conf", *PROFILES):
            section = None
            for line in path.read_text().splitlines():
                if re.match(r"^\[\w+\]$", line):
                    section = line
                elif line.startswith("Environment="):
                    self.assertEqual(section, "[Build]", path)

    def test_development_access_is_only_in_the_development_profile(self):
        # Everything the profile adds beyond booting (the kernel and systemd-boot)
        # is development access or tooling, and none of it is common.
        boot = {"linux-image-arm64", "systemd-boot-efi"}
        development = set(mkosi_list(QEMU_DEV, "Packages")) - boot
        self.assertTrue(any(name.startswith("qemu-guest") for name in development), "qemu-ga comes with the profile")
        self.assertFalse(development & set(mkosi_list(MKOSI / "mkosi.conf", "Packages")))
        common = (MKOSI / "mkosi.conf").read_text() + (MKOSI / "mkosi.postinst.chroot").read_text()
        for access in ("qemu-guest", "openssh-server", "RootPassword", "Autologin", "Ssh="):
            self.assertNotIn(access, common)
        self.assertNotIn("RootPassword", QEMU_DEV.read_text())
        self.assertNotIn("Autologin", QEMU_DEV.read_text())

    def test_the_image_boots_quietly(self):
        # Firmware, then the shell's standby picture (deploy/mun-standby), then its start-up.
        cmdline = mkosi_list(QEMU_DEV, "KernelCommandLine")
        for parameter in ("quiet", "loglevel=3", "vt.global_cursor_default=0"):
            self.assertIn(parameter, cmdline)
        self.assertIn("systemd.firstboot=off", cmdline, "first boot must never wait for an answer")

    def test_the_console_services_are_enabled_and_tty1_left_to_the_shell(self):
        preset = (MKOSI / "mkosi.extra" / "usr" / "lib" / "systemd" / "system-preset" / "10-mun.preset").read_text()
        for unit in ("run-mun-launch.mount", "mun-cardd.service", "mun-launchd.service",
                     "mun-shell.service", "mun-standby.service", "mun-reset.service"):
            self.assertIn(f"enable {unit}", preset)
        self.assertIn("disable getty@.service", preset)

    def test_nothing_connects_until_the_player_allows_it(self):
        # services/mun-network: the cable's link is left down, and the
        # player's answer is put in place at every start before networkd.
        network = MKOSI / "mkosi.extra" / "usr" / "lib" / "systemd" / "network"
        self.assertRegex((network / "20-mun-wired.network").read_text(), r"(?m)^ActivationPolicy=manual$")
        preset = (MKOSI / "mkosi.extra" / "usr" / "lib" / "systemd" / "system-preset" / "10-mun.preset").read_text()
        self.assertRegex(preset, r"(?m)^enable mun-internet\.service$")
        unit = (ROOT / "services" / "mun-network" / "deploy" / "mun-internet.service").read_text()
        self.assertRegex(unit, r"(?m)^Before=.*systemd-networkd\.service")
        # The board's laboratory keeps the link-local address alone, and the
        # player's runtime drop-in, read after it, turns DHCP on.
        lab = (QEMU_DEV.parent.parent / "q6a-dev" / "extra" / "usr" / "lib" / "systemd" / "network"
               / "20-mun-wired.network.d" / "40-mun-lab.conf").read_text()
        for line in ("DHCP=no", "IPv6AcceptRA=no", "LinkLocalAddressing=ipv6"):
            self.assertRegex(lab, rf"(?m)^{line}$")
        helper = (ROOT / "services" / "mun-network" / "network.py").read_text()
        runtime = re.search(r'"20-mun-wired\.network\.d" / "([^"]+)"', helper).group(1)
        self.assertGreater(runtime, "40-mun-lab.conf")

    def test_the_lab_image_resolves_its_own_name(self):
        hostname = re.search(r"(?m)^Hostname=(\S+)$", QEMU_DEV.read_text()).group(1)
        hosts = (QEMU_DEV.parent / "extra" / "etc" / "hosts").read_text()
        self.assertRegex(hosts, rf"(?m)^127\.0\.1\.1\s+{re.escape(hostname)}$")
        self.assertRegex(hosts, r"(?m)^127\.0\.0\.1\s+localhost$")

    def test_the_journal_is_bounded_and_forwards_nowhere(self):
        extra = MKOSI / "mkosi.extra"
        bound = (extra / "usr" / "lib" / "systemd" / "journald.conf.d" / "60-mun.conf").read_text()
        self.assertRegex(bound, r"(?m)^\[Journal\]$")
        self.assertRegex(bound, r"(?m)^SystemMaxUse=32M$")
        # Debian's systemd ships journald.conf.d/syslog.conf with forwarding
        # on; a file of the same name in /etc replaces it.
        syslog = (extra / "etc" / "systemd" / "journald.conf.d" / "syslog.conf").read_text()
        self.assertRegex(syslog, r"(?m)^ForwardToSyslog=no$")
        self.assertNotIn("rsyslog", mkosi_list(MKOSI / "mkosi.conf", "Packages"))

    def test_no_key_chord_restarts_the_console(self):
        # Whoever can write key events (a keyboard, or a process that reaches
        # an input device) must not be able to restart the console with them:
        # systemd's burst action, the target the kernel's signal starts, and
        # the kernel's own SysRq keys.
        extra = MKOSI / "mkosi.extra"
        manager = (extra / "usr" / "lib" / "systemd" / "system.conf.d" / "60-mun.conf").read_text()
        self.assertRegex(manager, r"(?m)^\[Manager\]$")
        self.assertRegex(manager, r"(?m)^CtrlAltDelBurstAction=none$")
        target = extra / "etc" / "systemd" / "system" / "ctrl-alt-del.target"
        self.assertTrue(target.is_symlink(), "ctrl-alt-del.target is not masked")
        self.assertEqual(os.readlink(target), "/dev/null")
        # reboot.target is the chord's target by an Alias=: enabling it, as
        # the distribution's preset does for every unit, writes that alias
        # over the mask when the image is composed.
        preset = (extra / "usr" / "lib" / "systemd" / "system-preset" / "10-mun.preset").read_text()
        self.assertRegex(preset, r"(?m)^disable reboot\.target$")
        sysctl = (extra / "usr" / "lib" / "sysctl.d" / "60-mun.conf").read_text()
        self.assertRegex(sysctl, r"(?m)^kernel\.sysrq = 0$")

    def test_package_translations_go_only_with_the_c_locale(self):
        # Removing them is safe only while no other locale is generated.
        text = (MKOSI / "mkosi.conf").read_text()
        self.assertRegex(text, r"(?m)^Locale=C\.UTF-8$")
        self.assertRegex(text, r"(?m)^RemoveFiles=/usr/share/locale/\*$")
        self.assertNotIn("locales", mkosi_list(MKOSI / "mkosi.conf", "Packages"))

    def test_build_scripts_never_have_network(self):
        text = (MKOSI / "mkosi.conf").read_text()
        self.assertRegex(text, r"(?m)^WithNetwork=no$")
        for script in ("mkosi.prepare.chroot", "mkosi.build.chroot", "mkosi.postinst.chroot"):
            body = (MKOSI / script).read_text()
            for fetcher in ("git clone", "curl ", "wget ", "apt-get", "pip "):
                self.assertNotIn(fetcher, body, f"{script} must not fetch anything")

    def test_scripts_are_executable(self):
        for path in [*MKOSI.glob("mkosi.*.chroot"), *OS.glob("builder/*"),
                     *ROOT.glob("services/*/deploy/*.sh"), ROOT / "mun"]:
            if path.suffix in (".sh", ".py", ".chroot", "") and path.is_file():
                self.assertTrue(path.stat().st_mode & stat.S_IXUSR, f"{path.relative_to(ROOT)} is not executable")


class FrontDisplayDeployTests(unittest.TestCase):
    """services/mun-displayd/deploy: the front display's service in the image (its README, State)."""

    DEPLOY = ROOT / "services" / "mun-displayd" / "deploy"

    def test_it_starts_only_with_the_panels_device_and_reaches_nothing_else(self):
        unit = (self.DEPLOY / "mun-displayd.service").read_text()
        self.assertRegex(unit, r"(?m)^ConditionPathExists=/dev/spidev12\.0$")
        self.assertRegex(unit, r"(?m)^User=mun-display$")
        self.assertRegex(unit, r"(?m)^CapabilityBoundingSet=$")
        self.assertRegex(unit, r"(?m)^DevicePolicy=closed$")
        self.assertEqual(re.findall(r"(?m)^DeviceAllow=(.*)$", unit), ["/dev/spidev12.0 rw"])
        self.assertRegex(unit, r"(?m)^RestrictAddressFamilies=AF_UNIX$")
        # The player's Off for this boot lives in the runtime directory (displayd.py, --run): kept across a restart.
        self.assertRegex(unit, r"(?m)^RuntimeDirectoryPreserve=yes$")
        rule = (self.DEPLOY / "70-mun-display.rules").read_text()
        # The device is the service user's alone: the shell is in the group for the socket, not for the panel.
        self.assertIn('KERNEL=="spidev12.0", OWNER="mun-display", GROUP="mun-display", MODE="0600"', rule)
        # Every assignment of a spidev device's owner, group or mode, in this rule or any other the image carries,
        # is that one: udev applies the last it reads, so a second line or a later file that widened it would win.
        rules = sorted(ROOT.glob("services/*/deploy/*.rules")) + sorted((ROOT / "os").rglob("*.rules"))
        self.assertIn(self.DEPLOY / "70-mun-display.rules", rules)
        for path in rules:
            for line in path.read_text().splitlines():
                if line.lstrip().startswith("#") or "spidev" not in line:
                    continue
                assigned = dict(re.findall(r'\b(MODE|OWNER|GROUP)\s*:?=\s*"([^"]*)"', line))
                if assigned:
                    self.assertEqual(assigned, {"OWNER": "mun-display", "GROUP": "mun-display", "MODE": "0600"},
                                     f"{path.relative_to(ROOT)}: {line}")
        # Started by the device once it is ready (systemd.device, SYSTEMD_WANTS), not only at boot: a start that
        # came before the device, or before its group, does not leave the console without its panel.
        self.assertIn('TAG+="systemd", ENV{SYSTEMD_WANTS}+="mun-displayd.service"', rule)

    def test_its_socket_is_where_the_launcher_and_the_shell_look_for_it(self):
        unit = (self.DEPLOY / "mun-displayd.service").read_text()
        made = re.search(r"--socket (\S+)", unit).group(1)
        link = re.search(r"(?m)^L (\S+) - - - - (\S+)$", (self.DEPLOY / "tmpfiles.conf").read_text())
        self.assertEqual(link.group(2), made)
        launcher = (ROOT / "services" / "mun-launchd" / "front_display.py").read_text()
        shell = (ROOT / "services" / "mun-shell" / "src" / "frontdisplay.cpp").read_text()
        self.assertIn('SOCKET = "%s"' % link.group(1), launcher)
        # The sessions' sockets the launcher takes are the ones the service makes in its runtime directory.
        self.assertIn('SESSIONS = "%s/sessions"' % re.search(r"--run (\S+)", unit).group(1), launcher)
        self.assertIn('QStringLiteral("%s")' % link.group(1), shell)
        self.assertRegex((ROOT / "services" / "mun-shell" / "deploy" / "mun-shell.service").read_text(),
                         r"(?m)^SupplementaryGroups=.*\bmun-display\b")
        self.assertIn("m mun-shell mun-display", (ROOT / "services" / "mun-shell" / "deploy" / "sysusers.conf").read_text())

    def test_the_image_stages_every_module_it_imports_and_enables_it(self):
        service = ROOT / "services" / "mun-displayd"
        own = {path.stem for path in service.glob("*.py")} - {"displayd"}   # displayd.py is installed apart
        stage = (self.DEPLOY / "stage.sh").read_text()
        staged = set(re.search(r'MODULES="([^"]*)"', stage).group(1).replace(".py", "").split())
        self.assertEqual(staged, own, "every module of the service is staged")
        self.assertIn('"$MUN/services/mun-displayd/deploy/stage.sh"', (MKOSI / "mkosi.build.chroot").read_text())
        preset = (MKOSI / "mkosi.extra" / "usr" / "lib" / "systemd" / "system-preset" / "10-mun.preset").read_text()
        self.assertRegex(preset, r"(?m)^enable mun-displayd\.service$")


class ShellTests(unittest.TestCase):
    SHELL = ROOT / "services" / "mun-shell"

    def test_the_player_settings_live_in_the_state_directory(self):
        unit = (self.SHELL / "deploy" / "mun-shell.service").read_text()
        self.assertRegex(unit, r"(?m)^StateDirectory=mun-shell$")
        self.assertIn('qEnvironmentVariable("STATE_DIRECTORY")', (self.SHELL / "src" / "shellsettings.cpp").read_text())

    def test_a_new_resolution_restarts_the_shell_cleanly(self):
        # The shell exits with its restart status to open the display in a new
        # mode; the unit must start it again at once and not count a failure.
        header = (self.SHELL / "src" / "displaymode.h").read_text()
        status = re.search(r"kRestartStatus = (\d+);", header).group(1)
        unit = (self.SHELL / "deploy" / "mun-shell.service").read_text()
        self.assertRegex(unit, rf"(?m)^RestartForceExitStatus={status}$")
        success = re.search(r"(?m)^SuccessExitStatus=(.+)$", unit).group(1).split()
        self.assertIn(status, success)
        self.assertIn("1", success, "Qt's VT handler exits 1 after SIGTERM: a stop, not a failure")

    def test_a_clean_stop_removes_the_decoding_markers_and_a_crash_keeps_them(self):
        # The launcher stops the shell around every game (SIGTERM, a clean
        # stop): an identity or a motion that was only being decoded then must
        # not be skipped at the next start. After a crash the markers stay.
        unit = (self.SHELL / "deploy" / "mun-shell.service").read_text()
        self.assertRegex(unit, r"(?m)^Environment=XDG_RUNTIME_DIR=/run/mun-shell$")
        self.assertRegex(unit, r"(?m)^RuntimeDirectory=mun-shell$")
        line = re.search(r"(?m)^ExecStopPost=(.+)$", unit).group(1)
        argv = shlex.split(line.replace("$$", "$"))
        self.assertEqual(argv[:2], ["/bin/sh", "-c"])
        names = ("shape-decoding", "shape-decoding-motion")
        sources = (self.SHELL / "src" / "shape.cpp").read_text() + (self.SHELL / "src" / "motionscene.cpp").read_text()
        for name in names:
            self.assertRegex(sources, rf'"/?{name}"', f"{name} is the shell's own marker")
        for result, kept in (("success", False), ("signal", True), ("core-dump", True), ("exit-code", True),
                             ("oom-kill", True), ("watchdog", True)):
            with tempfile.TemporaryDirectory() as runtime:
                for name in names:
                    (Path(runtime) / name).write_text("0123456789abcdef")
                (Path(runtime) / "started").write_text("")
                subprocess.run(["/bin/sh", "-c", argv[2]], check=True,
                               env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "SERVICE_RESULT": result,
                                    "XDG_RUNTIME_DIR": runtime})
                self.assertEqual([(Path(runtime) / name).exists() for name in names], [kept, kept], result)
                self.assertTrue((Path(runtime) / "started").exists(), "nothing else is removed")

    def test_the_shell_reaches_only_local_and_kernel_sockets(self):
        # Its service sockets and D-Bus are local (AF_UNIX); the network
        # panel's addresses and udev's device events come over netlink. No
        # Internet socket: content from a card is read here, and a shell made
        # to misbehave by one must not reach a network. Measured in a guest
        # with this restriction: turning off and the console reset (both
        # through sudo), the network panel and the sounds all work.
        unit = (self.SHELL / "deploy" / "mun-shell.service").read_text()
        self.assertRegex(unit, r"(?m)^RestrictAddressFamilies=AF_UNIX AF_NETLINK$")

    def test_the_shell_waits_for_its_display_and_failures_restart_it(self):
        # A display driver can come up after the unit: no condition may skip
        # the unit (a skipped unit is never retried), the shell waits itself
        # and exits with its own status without a display, and systemd keeps
        # starting it. Its failure statuses must not count as clean stops.
        unit = (self.SHELL / "deploy" / "mun-shell.service").read_text()
        self.assertNotRegex(unit, r"(?m)^Condition", "a condition would skip the unit for good")
        unit_section = unit.split("[Service]", 1)[0]
        self.assertRegex(unit_section, r"(?m)^StartLimitIntervalSec=0$", "never stop restarting")
        self.assertRegex(unit, r"(?m)^Restart=on-failure$")
        # One second: a new resolution is a restart (status 75), and the
        # screen stays black for this long before the shell starts again.
        # Without a display the shell waits for one itself before it exits,
        # so a missing display does not make it spin.
        self.assertRegex(unit, r"(?m)^RestartSec=1$")
        self.assertEqual(re.search(r"(?m)^SuccessExitStatus=(.+)$", unit).group(1).split(), ["1", "75"])
        no_display = re.search(r"kNoDisplayStatus = (\d+);", (self.SHELL / "src" / "displaydevice.h").read_text()).group(1)
        no_interface = re.search(r"kInterfaceFailedStatus = (\d+);", (self.SHELL / "src" / "main.cpp").read_text()).group(1)
        self.assertEqual((no_display, no_interface), ("69", "70"))
        main = (self.SHELL / "src" / "main.cpp").read_text()
        self.assertIn("return display::kNoDisplayStatus;", main)
        self.assertNotRegex(main, r"exit\(1\)|return 1;", "1 is Qt's clean stop, not a failure")
        self.assertLess(main.index("display::awaitDisplay()"), main.index("QGuiApplication app("),
                        "the wait comes before Qt opens the display")

    def test_the_display_rules_are_tested_on_the_host(self):
        # src/displaydevice.* is standard C++ so that `make check` runs its
        # rules (tests/displaydevice_test.cpp); the shell compiles the same file.
        cmake = (self.SHELL / "CMakeLists.txt").read_text()
        self.assertIn("src/displaydevice.cpp", cmake)
        self.assertRegex(cmake, r"pkg_check_modules\(DRM REQUIRED IMPORTED_TARGET libdrm\)")
        header = (self.SHELL / "src" / "displaydevice.h").read_text()
        self.assertNotRegex(header + (self.SHELL / "src" / "displaydevice.cpp").read_text(), r"#include <(Q|xf86)",
                            "no Qt and no libdrm in the rules")
        makefile = (ROOT / "Makefile").read_text()
        self.assertIn("services/mun-shell/tests test", makefile)

    def test_every_offered_resolution_has_a_modeline_of_its_size(self):
        # A virtual connector gets each mode as a modeline: its displayed size
        # must be the mode's, or the canvas would be scaled for another one.
        source = (self.SHELL / "src" / "displaymode.cpp").read_text()
        modes = re.findall(r'QStringLiteral\("(\d+x\d+)"\)', source.split("kModes{", 1)[1].split("};", 1)[0])
        self.assertEqual(modes, ["1280x720", "1920x1080", "2560x1440"])
        lines = dict(re.findall(r'\{QStringLiteral\("(\d+x\d+)"\), QStringLiteral\("([^"]+)"\)\}', source))
        for mode in modes:
            fields = lines[mode].split()
            self.assertEqual(len(fields), 11, mode)
            width, height = (int(n) for n in mode.split("x"))
            hdisp, hss, hse, htot, vdisp, vss, vse, vtot = (int(n) for n in fields[1:9])
            self.assertEqual((hdisp, vdisp), (width, height), mode)
            self.assertTrue(hdisp < hss < hse < htot and vdisp < vss < vse < vtot, mode)
            refresh = float(fields[0]) * 1e6 / (htot * vtot)
            self.assertAlmostEqual(refresh, 60, delta=0.5, msg=mode)
            self.assertIn(fields[9], ("+hsync", "-hsync"))
            self.assertIn(fields[10], ("+vsync", "-vsync"))

    def test_the_interface_sounds_are_plain_pcm_and_all_accounted_for(self):
        # What the player (src/systemsounds.cpp) accepts, and nothing but the
        # samples: authoring tools add chunks (metadata, provenance) that have
        # no place in the console.
        sounds = sorted((self.SHELL / "sounds").glob("*.wav"))
        menus = {"move", "enter", "back"}
        events = {"launch", "game_return", "shape_exit", "eject", "shutdown", "success", "warning", "error",
                  "controller_connect", "controller_disconnect"}
        self.assertEqual({p.stem for p in sounds}, menus | events,
                         "the start-up's sound is not in the source: the image carries it")
        cmake = (self.SHELL / "CMakeLists.txt").read_text()
        player = (self.SHELL / "src" / "systemsounds.cpp").read_text()
        for path in sounds:
            data = path.read_bytes()
            self.assertEqual((data[:4], data[8:12]), (b"RIFF", b"WAVE"), path.name)
            chunks, at = [], 12
            while at < len(data):
                size = int.from_bytes(data[at + 4:at + 8], "little")
                chunks.append((data[at:at + 4], data[at + 8:at + 8 + size]))
                at += 8 + size + (size & 1)
            self.assertEqual([name for name, _ in chunks], [b"fmt ", b"data"], f"{path.name}: only the format and the samples")
            fmt, samples = chunks[0][1], chunks[1][1]
            tag, channels, rate = int.from_bytes(fmt[0:2], "little"), int.from_bytes(fmt[2:4], "little"), int.from_bytes(fmt[4:8], "little")
            self.assertEqual((tag, channels, rate, int.from_bytes(fmt[14:16], "little")), (1, 2, 48000, 16), path.name)
            if path.stem in menus:
                self.assertLessEqual(len(samples) / (48000 * 4), 1.0, f"{path.name}: a menu sound lasts under a second")
            else:
                self.assertLessEqual(len(samples) / (48000 * 4), 3.5, f"{path.name}: an event's sound is short")
            self.assertIn(f"sounds/{path.name}", cmake, "compiled in")
            self.assertIn(f'"{path.stem}"', player, "loaded by the player")
        # Asked for by the menus and events (Main.qml), named by an option or
        # a dialog's answer (Panels.qml), or played by the shell's own code.
        panels = (self.SHELL / "qml" / "Panels.qml").read_text()
        played = set(re.findall(r'sound\("([a-z_]+)"\)', (self.SHELL / "qml" / "Main.qml").read_text()))
        played |= set(re.findall(r'sound: "([a-z_]+)"', panels)) | set(re.findall(r'"", "([a-z_]+)"\)', panels))
        for source in (self.SHELL / "src").glob("*.cpp"):
            played |= set(re.findall(r'play\(QStringLiteral\("([a-z_]+)"\)\)', source.read_text()))
        self.assertEqual(played, {p.stem for p in sounds}, "every sound asked for exists, and every one is used")
        boot = (self.SHELL / "qml" / "BootLayer.qml").read_text()
        self.assertIn('SystemSounds.play("startup")', boot, "the start-up plays its sound")
        self.assertIn("ShellSettings.systemSounds", boot, "and only with the interface sounds on")
        self.assertIn('"/usr/share/mun-shell/startup.wav"', player, "read from the file the image carries")
        self.assertNotIn("startup.wav", cmake, "never compiled in")
        self.assertIn('SystemSounds.has("startup")', boot, "without it there is no intro")
        unit = (self.SHELL / "deploy" / "mun-shell.service").read_text()
        self.assertRegex(unit, r"(?m)^SupplementaryGroups=.*\baudio\b", "the shell may open the sound device")

    def test_turning_off_waits_for_its_sound(self):
        # Turning off (Main.qml) plays `shutdown` and goes down when the
        # shutdownSound timer fires, counted from when the sound is asked
        # for: the sound is over by then, and the README says the timer's
        # figure. A new sound, or a new wait, changes all three together.
        data = (self.SHELL / "sounds" / "shutdown.wav").read_bytes()
        at = 12
        while data[at:at + 4] != b"data":
            at += 8 + int.from_bytes(data[at + 4:at + 8], "little")
        seconds = int.from_bytes(data[at + 4:at + 8], "little") / (48000 * 4)
        main = (self.SHELL / "qml" / "Main.qml").read_text()
        wait = int(re.search(r"id: shutdownSound\s+interval: (\d+)", main).group(1)) / 1000
        self.assertLessEqual(seconds, wait, "the console goes down after its sound, not during it")
        self.assertGreater(seconds, wait - 0.5, "and not long after it")
        readme = (self.SHELL / "README.md").read_text()
        self.assertIn(f"it goes down once the sound has played, {wait:g} s", " ".join(readme.split()))

    def test_the_lab_display_describes_the_shells_three_modes(self):
        # The virtual display's EDID (os/builder/lab_edid.py): what the
        # initrd carries is the generator's output, a valid EDID 1.3 block
        # whose detailed timings are exactly the shell's modes, 1080p first
        # (preferred), each at 60 Hz.
        spec = importlib.util.spec_from_file_location("lab_edid", ROOT / "os" / "builder" / "lab_edid.py")
        lab_edid = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lab_edid)
        shipped = ROOT / "os/mkosi/mkosi.images/initrd/mkosi.profiles/qemu-dev/extra/usr/lib/firmware/edid/mun-lab.bin"
        block = shipped.read_bytes()
        self.assertEqual(block, lab_edid.edid(), "regenerate it with os/builder/lab_edid.py")
        self.assertEqual((len(block), block[:8], sum(block) % 256), (128, bytes.fromhex("00ffffffffffff00"), 0))
        self.assertTrue(block[24] & 0x02, "the first detailed timing is the preferred mode")
        modes = []
        for at in (54, 72, 90):
            d = block[at:at + 18]
            clock = int.from_bytes(d[0:2], "little") * 10_000
            ha, hb = d[2] | (d[4] >> 4) << 8, d[3] | (d[4] & 0x0F) << 8
            va, vb = d[5] | (d[7] >> 4) << 8, d[6] | (d[7] & 0x0F) << 8
            self.assertAlmostEqual(clock / ((ha + hb) * (va + vb)), 60, delta=0.1)
            modes.append(f"{ha}x{va}")
        self.assertEqual(modes, ["1920x1080", "2560x1440", "1280x720"])
        source = (self.SHELL / "src" / "displaymode.cpp").read_text()
        offered = re.findall(r'QStringLiteral\("(\d+x\d+)"\)', source.split("kModes{", 1)[1].split("};", 1)[0])
        self.assertEqual(sorted(modes), sorted(offered), "the lab display takes every mode the shell offers")
        profile = (ROOT / "os/mkosi/mkosi.profiles/qemu-dev/mkosi.conf").read_text()
        self.assertIn("drm.edid_firmware=Virtual-1:edid/mun-lab.bin", profile)

    def test_the_launcher_may_open_the_display_card_read_the_input_devices_and_nothing_else(self):
        # DisplayHold (display_hold.py) keeps the console's mode for a game: one
        # device, and no capability to master a display someone else holds.
        # The system button (system_button.py) is read from the input
        # devices, which the launcher may never write to.
        unit = (ROOT / "services/mun-launchd/deploy/mun-launchd.service").read_text()
        self.assertRegex(unit, r"(?m)^DevicePolicy=closed$")
        self.assertEqual(re.findall(r"(?m)^DeviceAllow=(.+)$", unit), ["/dev/dri/card0 rw", "char-input r"])
        capabilities = re.search(r"(?m)^CapabilityBoundingSet=(.+)$", unit).group(1).split()
        self.assertNotIn("CAP_SYS_ADMIN", capabilities)

    def test_every_compiled_in_font_carries_its_licence(self):
        cmake = (self.SHELL / "CMakeLists.txt").read_text()
        fonts = sorted((self.SHELL / "fonts").glob("*.ttf"))
        self.assertTrue(fonts)
        for font in fonts:
            self.assertIn(f"fonts/{font.name}", cmake, "the font is compiled in")
            family = font.stem.split("-")[0]
            licence = self.SHELL / "fonts" / f"{family}-OFL.txt"
            self.assertTrue(licence.is_file(), f"{font.name} needs {licence.name}")
            self.assertIn("SIL Open Font License", licence.read_text())

    def test_text_from_cards_is_never_read_as_markup(self):
        # Card titles and service messages reach the screen; only the two text
        # components may create a Text, and both are plain text.
        for name in ("UiText.qml", "MarkText.qml"):
            self.assertIn("textFormat: Text.PlainText", (self.SHELL / "qml" / name).read_text())
        for path in sorted((self.SHELL / "qml").glob("*.qml")):
            if path.name in ("UiText.qml", "MarkText.qml"):
                continue
            self.assertNotRegex(path.read_text(), r"(?m)^\s*Text\s*\{", path.name)


class IdentityTests(unittest.TestCase):
    def test_the_shell_shows_mun_and_takes_version_and_stage_from_the_image(self):
        shell = ROOT / "services" / "mun-shell"
        for path in [*shell.glob("qml/*.qml"), *shell.glob("src/*")]:
            self.assertNotIn("Neptune", path.read_text(), path.name)
        about = (shell / "qml" / "Panels.qml").read_text()
        for fact in ("SystemInfo.osTitle", "SystemInfo.environment", "SystemInfo.release"):
            self.assertIn(fact, about, "About this console names the system as the image does")
        self.assertIn("/usr/lib/mun/release", (shell / "src" / "systeminfo.cpp").read_text())
        postinst = (MKOSI / "mkosi.postinst.chroot").read_text()
        for key in ("version = \"$IMAGE_VERSION\"", "environment = \"$MUN_ENVIRONMENT\"", "release = $MUN_RELEASE"):
            self.assertIn(key, postinst, "the release file the shell reads comes from the build's own metadata")


class StagedServiceTests(unittest.TestCase):
    def test_the_image_build_loads_each_staged_service(self):
        postinst = (MKOSI / "mkosi.postinst.chroot").read_text()
        for script in ("/opt/mun/cardd/cardd.py", "/opt/mun/launchd/launchd.py"):
            unit = (ROOT / "services" / ("mun-" + script.split("/")[3]) / "deploy" / ("mun-" + script.split("/")[3] + ".service")).read_text()
            self.assertIn(f"ExecStart=/usr/bin/python3 {script}", unit)
            self.assertIn(script, postinst)
        self.assertIn('python3 -E -s -B "$script" --help', postinst,
                      "loaded, not only parsed: a missing module is found at build time")


class InputTests(unittest.TestCase):
    def setUp(self):
        self.inputs = json.loads((OS / "inputs.json").read_text())

    def test_versions_are_concrete_development_versions(self):
        self.assertRegex(self.inputs["version"], r"^\d+\.\d+\.\d+-dev$")

    def test_every_archive_is_the_one_dated_snapshot(self):
        snapshot = self.inputs["debian"]["snapshot"]
        self.assertRegex(snapshot, r"^\d{8}T\d{6}Z$")
        for archive in self.inputs["debian"]["archives"]:
            self.assertTrue(archive["url"].startswith("https://snapshot.debian.org/archive/"), archive["url"])
            self.assertTrue(archive["url"].endswith("/" + snapshot), archive["url"])

    def test_the_builder_image_is_one_pinned_debian_build(self):
        builder = self.inputs["builder"]
        self.assertRegex(builder["sha512"], r"^[0-9a-f]{128}$")
        self.assertTrue(builder["url"].endswith("/" + builder["image"]), builder["url"])
        build = builder["url"].rsplit("/", 2)[-2]
        self.assertIn(build, builder["image"])
        self.assertEqual(builder["sums_url"], builder["url"].rsplit("/", 1)[0] + "/SHA512SUMS")

    def test_only_the_development_image_takes_the_hosts_time_zone(self):
        dev = MKOSI / "mkosi.profiles" / "qemu-dev"
        self.assertIn("ExtraTrees=extra", (dev / "mkosi.conf").read_text())
        unit = (dev / "extra/usr/lib/systemd/system/mun-lab-timezone.service").read_text()
        self.assertIn("Before=mun-shell.service", unit)
        script = (dev / "extra/usr/lib/mun/lab-timezone").read_text()
        self.assertIn("/usr/share/zoneinfo/$zone", script, "the zone must name an existing zone file")
        self.assertFalse(list((MKOSI / "mkosi.extra").rglob("mun-lab-timezone*")), "not in the common image")

    def test_only_the_virtual_consoles_own_keyboard_has_a_system_button_on_home(self):
        rules = list((ROOT / "os").rglob("*.hwdb"))
        self.assertEqual([path.relative_to(MKOSI).parts[:2] for path in rules], [("mkosi.profiles", "qemu-dev")],
                         "no other profile, a board's included, changes a keyboard's keys")
        match, change = [line for line in rules[0].read_text().splitlines() if line and not line.startswith("#")]
        # udev's name for an input device is its bus, vendor and product
        # (hwdb.d/60-keyboard.hwdb): USB is bus 3, and QEMU's USB HID devices
        # are 0627:0001 (hw/usb/dev-hid.c). Its keyboard is the guest's only one.
        self.assertEqual(match, "evdev:input:b{:04X}v{:04X}p{:04X}*".format(3, 0x0627, 0x0001))
        self.assertIn('"usb-kbd,bus=xhci.0"', (ROOT / "vm" / "munvm.py").read_text())
        # A USB key's scan code is its HID usage: page 7 (keyboard), usage 0x4A (Home).
        self.assertEqual(change, " KEYBOARD_KEY_{:x}=homepage".format(0x07 << 16 | 0x4A))
        # The name is the kernel's, KEY_ left out (input-event-codes.h): the key the launcher looks for.
        launcher = (ROOT / "services" / "mun-launchd" / "system_button.py").read_text()
        self.assertIn("BTN_MODE, KEY_HOMEPAGE = 0x13c, 172", launcher)

    def test_the_image_carries_the_licences(self):
        build = (MKOSI / "mkosi.build.chroot").read_text()
        self.assertIn('"$MUN/LICENSE" "$DESTDIR/usr/share/doc/mun-os/LICENSE"', build)
        self.assertIn('"$MUN/NOTICE" "$DESTDIR/usr/share/doc/mun-os/NOTICE"', build)
        self.assertIn('"$MUN/NAME-AND-LOGO.txt" "$DESTDIR/usr/share/doc/mun-os/NAME-AND-LOGO.txt"', build,
                      "the logo is not under the licence: its own terms go with the image")
        notice = (ROOT / "NOTICE").read_text()
        self.assertIn("Copyright 2026 Iván Moreno Mendoza", notice)
        self.assertIn("NAME-AND-LOGO.txt", notice, "the notice points to the terms it does not cover")
        terms = (ROOT / "NAME-AND-LOGO.txt").read_text()
        self.assertIn("qml/Logo.js", terms)
        self.assertIn("startup.wav", terms, "and so is the start-up's sound, which the image carries")
        for drawing in ("src/shortintro.h", "src/shortintro.cpp", "src/shortintromark.h", "src/shortintroitem.h",
                        "src/shortintroitem.cpp"):
            self.assertIn(drawing, terms, "the start-up's intro and the mark it draws are outside the licence too")
            self.assertTrue((ROOT / "services" / "mun-shell" / drawing).is_file(), drawing)
        stage = (ROOT / "services" / "mun-shell" / "deploy" / "stage.sh").read_text()
        self.assertIn('fonts/*-OFL.txt', stage, "the typefaces compiled into the shell go with their licence")
        for font in (ROOT / "services" / "mun-shell" / "fonts").glob("*.ttf"):
            self.assertTrue((font.parent / f"{font.stem.split('-')[0]}-OFL.txt").is_file(), font.name)

    def test_every_statement_of_the_terms_names_the_same_exceptions(self):
        # NAME-AND-LOGO.txt is the reference: what it keeps outside the Apache License is named the same way
        # wherever MUN OS states its licence, so that no distributed text grants what the terms reserve.
        terms = (ROOT / "NAME-AND-LOGO.txt").read_text()
        reserved = terms.split("except as these terms allow:", 1)[1].split("These are their terms:", 1)[0]
        bullets = [item for item in reserved.split("\n- ")[1:]]
        paths = set(re.findall(r"services/[\w./*-]*\w(?:\.\*|\*\.\w+)?", reserved))
        # The categories a reader recognises, in the words of each language; the terms list them one per item.
        english = (("logos",), ("start-up",), ("interface sounds",), ("front display's scenes",))
        spanish = (("logotipos",), ("arranque",), ("sonidos de la interfaz",), ("escenas de la pantalla frontal",))
        self.assertEqual(len(bullets), len(english), "one category per reserved item: name a new one here too")
        for bullet, words in zip(bullets, english):
            self.assertTrue(any(word in " ".join(bullet.split()) for word in words), (words, bullet))
        for path in paths:
            self.assertTrue(list(ROOT.glob(path)), f"{path}: the terms name files the source must hold")
        notice = (ROOT / "NOTICE").read_text()
        self.assertEqual(set(re.findall(r"services/[\w./*-]*\w(?:\.\*|\*\.\w+)?", notice)), paths,
                         "NOTICE, which every image and download carries, lists exactly what the terms reserve")
        earlier = {"en": "Earlier releases distributed the interface sounds under the Apache License 2.0",
                   "es": "Las versiones anteriores distribuyeron los sonidos de la interfaz con la Apache License 2.0"}
        self.assertIn(earlier["en"], " ".join(notice.split()), "copies already given keep their licence")
        for name, language, words in (("README.md", "en", english), ("CONTRIBUTING.md", "en", english),
                                      ("docs/licensing.md", "en", english), ("README.es.md", "es", spanish),
                                      ("CONTRIBUTING.es.md", "es", spanish)):
            text = (ROOT / name).read_text()
            self.assertIn("NAME-AND-LOGO.txt", text, name)
            self.assertIn(earlier[language], " ".join(text.split()), name)
            own = "own work" if language == "en" else "obra propia"
            statements = [" ".join(paragraph.split()) for paragraph in text.split("\n\n")
                          if own in " ".join(paragraph.split()) and "Apache License" in paragraph]
            self.assertTrue(statements, f"{name} states the licence of MUN OS's own work")
            for statement in statements:
                for category in words:
                    self.assertTrue(any(word in statement for word in category),
                                    f"{name}: a statement of the licence leaves out {category[0]}: {statement[:90]}")

    def test_every_input_states_its_distribution_conditions(self):
        for entry in (self.inputs["debian"], self.inputs["builder"]):
            self.assertTrue(entry.get("license"))

    def test_the_repository_carries_no_third_party_game(self):
        # MUN OS is agnostic of any game (owner, 2026-09-29): a port of a game
        # someone owns is built from a recipe kept outside (os/README.md).
        self.assertNotIn("sources", self.inputs, "no third-party game source is pinned here")
        self.assertEqual(sorted(p.name for p in (ROOT / "examples").iterdir() if p.is_dir()),
                         ["front-display", "mun-collect", "mun-gl-probe", "shape"])
        # examples/front-display is MUN OS's own client of its front display
        # contract and a sample, not a game. examples/shape holds Shape packages drawn by its own scripts, data
        # for the console's presentation, not a game; the reef's studio is
        # the 3D scene and the bake that draw one of them (its installed
        # modules and its renders stay local, ignored).
        # What Git tracks; in a tree without Git, or without its
        # repository, what is on disk less what stays local.
        try:
            listed = subprocess.run(["git", "ls-files", "-z", "--", "examples/shape"], cwd=ROOT, capture_output=True)
            tracked = listed.stdout.decode() if listed.returncode == 0 else ""
        except OSError:
            tracked = ""
        files = ([Path(name) for name in tracked.split("\0") if name] if tracked else
                 [p.relative_to(ROOT) for p in (ROOT / "examples" / "shape").rglob("*")
                  if p.is_file() and not {"node_modules", "render"} & set(p.parts)])
        studio = Path("examples/shape/reef-studio")
        self.assertLessEqual({p.suffix for p in files if studio not in p.parents},
                             {".py", ".md", ".json", ".png", ".wav"})
        self.assertLessEqual({p.suffix for p in files if studio in p.parents},
                             {".js", ".mjs", ".html", ".json", ".py", ".md", ""})
        build = (OS / "mkosi" / "mkosi.build.chroot").read_text()
        self.assertIn('"$SRCDIR"/recipes/*/', build, "other games come from recipes only")

    def test_sources_name_only_the_snapshot_and_check_signatures(self):
        text = inputs_tool.sources(self.inputs)
        self.assertEqual(text.count("Types: deb\n"), len(self.inputs["debian"]["archives"]))
        self.assertNotIn("deb.debian.org", text)
        self.assertNotIn("security.debian.org", text)
        self.assertNotIn("Trusted: yes", text)
        self.assertEqual(text.count("Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg"), 2)
        self.assertIn("Suites: trixie trixie-updates", text)
        self.assertIn("Suites: trixie-security", text)

    def test_get_prints_lists_one_per_line(self):
        self.assertEqual(inputs_tool.get(self.inputs, "builder.packages").splitlines(), self.inputs["builder"]["packages"])
        self.assertEqual(inputs_tool.get(self.inputs, "debian.snapshot"), self.inputs["debian"]["snapshot"])


DEBIAN_KERNEL = {"type": "deb", "name": "linux-image-6.12.107+deb13-arm64", "version": "6.12.107-1",
                 "architecture": "arm64"}
PINNED_KERNEL = {"name": "linux-image-7.1.2-example", "version": "7.1.2-3", "architecture": "arm64",
                 "url": "https://example.invalid/pool/linux-image-7.1.2-example_7.1.2-3_arm64.deb",
                 "sha256": "b" * 64, "size": 1234, "license": "GPL-2.0-only",
                 "source": {"repository": "https://example.invalid/kernel.git", "commit": "f" * 40}}
PINNED_SOURCE = {"name": "example", "version": "1.0", "url": "https://example.invalid/example-1.0.tar.xz",
                 "sha256": "a" * 64, "license": "MIT", "size": 12}


class BuildInfoTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)

    def build_info(self, image_name="mun-os-0.1.0-dev-qemu-arm64.qcow2", image_format="qcow2", pinned=(),
                   kernel=DEBIAN_KERNEL, check=True, config=MKOSI, clean=True):
        """BUILD-INFO of a fake build of the qemu-dev profile's configuration,
        as build_info.py writes it, or the finished process with check=False."""
        tmp = self.tmp
        (tmp / "games" / "mun-collect").mkdir(parents=True, exist_ok=True)
        game = tmp / "games" / "mun-collect" / "mun-collect"
        game.write_bytes(b"\x7fELF game")
        game.chmod(0o755)
        image = tmp / image_name
        image.write_bytes(b"image")
        raw = tmp / "mun-os.raw"
        raw.write_bytes(b"raw")
        manifest = tmp / "manifest.json"
        manifest.write_text(json.dumps({"packages": [
            {"type": "deb", "name": "systemd", "version": "257.13-1~deb13u1", "architecture": "arm64"},
            kernel,
            {"type": "deb", "name": "libgl1-mesa-dri", "version": "25.0.7-2+deb13u1", "architecture": "arm64"}]}))
        builder = tmp / "builder-packages.tsv"
        builder.write_text("mkosi\t25.3-7\tall\nsystemd\t257.13-1~deb13u1\tarm64\n")
        toolchain = tmp / "toolchain.tsv"
        toolchain.write_text("gcc\t4:14.2.0-1\tarm64\ncmake\t3.31.6-2\tarm64\n")
        initrd_manifest = tmp / "initrd-manifest.json"
        initrd_manifest.write_text(json.dumps({"packages": [
            {"type": "deb", "name": "lvm2", "version": "2.03.31-2", "architecture": "arm64"}]}))
        initrd = tmp / "initrd.cpio.zst"
        initrd.write_bytes(b"cpio")
        source = tmp / "source.json"
        source.write_text(json.dumps({"commit": "c" * 40, "clean": clean}))
        record = tmp / "pinned.json"
        record.write_text(json.dumps(list(pinned)))
        archives = tmp / "sources.json"
        archives.write_text(json.dumps([PINNED_SOURCE]))
        result = subprocess.run([sys.executable, str(OS / "builder" / "build_info.py"),
                                 "--inputs", str(OS / "inputs.json"), "--source-info", str(source), "--profile", "qemu-dev",
                                 "--build-id", "20260927T000000Z-cccccccccccc", "--started", "2026-09-27T00:00:00Z",
                                 "--image", str(image), "--raw", str(raw), "--image-format", image_format,
                                 "--pinned", str(record), "--sources", str(archives), "--manifest", str(manifest),
                                 "--initrd-manifest", str(initrd_manifest), "--initrd", str(initrd),
                                 "--builder-packages", str(builder), "--toolchain", str(toolchain),
                                 "--config", str(config), "--out", str(tmp)],
                                capture_output=True, text=True)
        if not check:
            return result
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_a_release_is_never_recorded_for_uncommitted_changes(self):
        # No profile is a release profile today; the day one is, a build of
        # a tree with uncommitted changes must not come out saying "release".
        config = self.tmp / "config"
        profile = config / "mkosi.profiles" / "qemu-dev"
        profile.mkdir(parents=True)
        text = QEMU_DEV.read_text()
        self.assertIn("MUN_RELEASE=false", text)
        (profile / "mkosi.conf").write_text(text.replace("MUN_RELEASE=false", "MUN_RELEASE=true"))
        refused = self.build_info(config=config, clean=False, check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("uncommitted", refused.stderr)
        self.assertTrue(self.build_info(config=config, clean=True)["release"])
        self.assertFalse(self.build_info(clean=False)["release"], "a development build of changes is still made")

    def test_build_info_names_identity_inputs_and_absences(self):
        (self.tmp / "games" / "mygame").mkdir(parents=True)
        ported = self.tmp / "games" / "mygame" / "mygame"
        ported.write_bytes(b"\x7fELF ported")
        ported.chmod(0o755)
        recipe = {"name": "mygame", "license": "GPL-2.0", "recipe_sha256": "d" * 64,
                  "sources": [{"path": "source", "git": "https://example.invalid/mygame", "commit": "e" * 40}],
                  "patches": []}
        (self.tmp / "recipes.json").write_text(json.dumps([recipe]))
        info = self.build_info()
        self.assertEqual((info["name"], info["environment"], info["release"]), ("MUN OS", "qemu-arm64", False))
        self.assertTrue(info["version"].endswith("-dev"))
        self.assertEqual(info["kernel"], {"packages": {"linux-image-6.12.107+deb13-arm64": "6.12.107-1"}})
        self.assertEqual(info["mesa"], {"libgl1-mesa-dri": "25.0.7-2+deb13u1"})
        self.assertTrue(info["firmware"].startswith("not installed"), "an absent component says so")
        self.assertEqual(info["toolchain"], {"gcc": "4:14.2.0-1", "cmake": "3.31.6-2"})
        self.assertEqual(info["builder"]["tools"]["mkosi"], "25.3-7")
        self.assertEqual([p["name"] for p in info["packages"]], sorted(p["name"] for p in info["packages"]))
        self.assertEqual(info["games"]["mun-collect"]["sha256"], hashlib.sha256(b"\x7fELF game").hexdigest())
        self.assertNotIn("recipe", info["games"]["mun-collect"])
        self.assertEqual(info["games"]["mygame"]["recipe"], recipe, "a recipe's game records its recipe")
        self.assertTrue(info["startup_sound"].startswith("not in this image"), "an image without the sound says so")
        self.assertIn("mkosi.conf", info["config"]["files"])
        self.assertEqual(info["initrd"]["packages"], [{"name": "lvm2", "version": "2.03.31-2", "architecture": "arm64"}])
        self.assertEqual(info["initrd"]["sha256"], hashlib.sha256(b"cpio").hexdigest())
        self.assertEqual(info["debian"]["snapshot"], json.loads((OS / "inputs.json").read_text())["debian"]["snapshot"])
        self.assertEqual(info["shape"], {"format": "mun-shape/1", "minor": 1, "motion": {"draft": 1}},
                         "the MUN Shape format the console reads, from the checker the card service uses, and "
                         "beside it, for tools that know them, its minor version and the motion draft it plays")

    def test_build_info_names_the_startup_sound_the_image_carries(self):
        for source in ("this repository", "given to the build"):
            given = {"file": "/usr/share/mun-shell/startup.wav", "size": 960044, "sha256": "f" * 64, "source": source}
            (self.tmp / "startup-sound.json").write_text(json.dumps(given))
            self.assertEqual(self.build_info()["startup_sound"], given)
        build = (MKOSI / "mkosi.build.chroot").read_text()
        self.assertTrue((ROOT / "services" / "mun-shell" / "startup.wav").is_file(), "the repository carries it")
        self.assertIn('SOUND="$MUN/services/mun-shell/startup.wav"', build, "every build takes the repository's")
        self.assertIn('SOUND="$SRCDIR/assets/startup.wav"', build, "or the one given to it, in its place")
        self.assertIn('install -D -m 0644 "$SOUND" "$DESTDIR/usr/share/mun-shell/startup.wav"', build,
                      "installed where the shell reads it")
        self.assertIn('"$ARTIFACTS/startup-sound.json" "$OUT/startup-sound.json"', (OS / "builder" / "build.sh").read_text())

    def test_a_qemu_build_records_its_qcow2_and_no_pinned_package(self):
        info = self.build_info()
        self.assertEqual(info["image_format"], "qcow2")
        self.assertEqual(info["pinned_packages"], [])
        self.assertEqual(info["pinned_sources"], [PINNED_SOURCE], "what it compiled, from where and under which licence")
        self.assertEqual(set(info["artifacts"]), {"mun-os-0.1.0-dev-qemu-arm64.qcow2", "raw_image"})
        self.assertEqual(info["artifacts"]["raw_image"]["note"],
                         "the uncompressed disk the qcow2 was converted from; not shipped")

    def test_a_board_build_records_its_raw_image_and_pinned_kernel(self):
        installed = {"type": "deb", "name": PINNED_KERNEL["name"], "version": PINNED_KERNEL["version"],
                     "architecture": "arm64"}
        info = self.build_info("mun-os-0.1.0-dev-example-arm64.img.xz", "raw", [PINNED_KERNEL], kernel=installed)
        self.assertEqual(info["image_format"], "raw")
        self.assertIn("mun-os-0.1.0-dev-example-arm64.img.xz", info["artifacts"])
        self.assertIn("decompresses to", info["artifacts"]["raw_image"]["note"])
        self.assertEqual(info["pinned_packages"], [dict(PINNED_KERNEL, installed=True)],
                         "where it came from, its digest, licence and source")
        self.assertEqual(info["kernel"]["pinned"], {PINNED_KERNEL["name"]: PINNED_KERNEL["version"]})
        self.assertTrue(info["kernel"]["packages"].startswith("absent"),
                        "a pinned kernel is not listed as one from the Debian snapshot")
        self.assertNotIn("QEMU", info["firmware"])

    def test_a_pinned_package_installed_at_another_version_fails_the_build(self):
        other = {"type": "deb", "name": PINNED_KERNEL["name"], "version": "7.1.3-1", "architecture": "arm64"}
        result = self.build_info("mun-os-0.1.0-dev-example-arm64.img.xz", "raw", [PINNED_KERNEL], kernel=other,
                                 check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not the pinned 7.1.2-3", result.stderr)

    def test_an_unknown_image_format_is_refused(self):
        result = self.build_info(image_format="vhd", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--image-format", result.stderr)


class ProfileTests(unittest.TestCase):
    """A profile's image format and pinned packages (os/builder/profiles.py),
    on temporary profiles: none of this repository's profiles pins one."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def profile(self, environment="", declaration=None, name="example-dev"):
        profile = self.root / name
        profile.mkdir(exist_ok=True)
        (profile / "mkosi.conf").write_text(
            "[Build]\nEnvironment=\n        MUN_ENVIRONMENT=example-arm64\n        MUN_RELEASE=false\n" + environment)
        target = profile / "pinned-packages.json"
        if declaration is not None:
            target.write_text(declaration if isinstance(declaration, str) else json.dumps(declaration))
        elif target.exists():
            target.unlink()
        return profile

    @staticmethod
    def entry(**changes):
        entry = {"name": "linux-image-7.1.2-example", "version": "7.1.2-3",
                 "url": "https://example.invalid/pool/linux-image-7.1.2-example_7.1.2-3_arm64.deb",
                 "sha256": hashlib.sha256(b"deb").hexdigest(), "license": "GPL-2.0-only",
                 "source": {"repository": "https://example.invalid/kernel.git", "commit": "f" * 40}}
        entry.update(changes)
        return {key: value for key, value in entry.items() if value is not None}

    def declaration(self, *entries):
        return {"format": "mun-pinned-packages/1", "packages": list(entries) or [self.entry()]}

    def refused(self, declaration, message):
        with self.assertRaises(profiles.ProfileError) as refused:
            profiles.pinned(self.profile(declaration=declaration))
        self.assertIn(message, str(refused.exception))

    def test_the_format_is_qcow2_unless_the_profile_says_raw(self):
        self.assertEqual(profiles.image_format(self.profile()), "qcow2")
        self.assertEqual(profiles.image_format(self.profile("        MUN_IMAGE_FORMAT=raw\n", name="raw-dev")), "raw")
        for index, setting in enumerate(("MUN_IMAGE_FORMAT=vhd\n", "MUN_IMAGE_FORMAT=\n",
                                         "MUN_IMAGE_FORMAT=raw\n        MUN_IMAGE_FORMAT=qcow2\n")):
            with self.assertRaises(profiles.ProfileError, msg=setting) as refused:
                profiles.image_format(self.profile("        " + setting, name=f"bad{index}-dev"))
            self.assertIn("MUN_IMAGE_FORMAT", str(refused.exception))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(profiles.main(["format", str(self.root / "raw-dev")]), 0)
        self.assertEqual(out.getvalue(), "raw\n", "what build.sh reads")

    def test_no_declaration_pins_nothing(self):
        profile = self.profile()
        self.assertEqual(profiles.pinned(profile), [])
        self.assertEqual(profiles.fetch(profile, self.root / "packages", opener=self.fail_open), [])
        self.assertFalse((self.root / "packages").exists(), "nothing for mkosi to see")

    def fail_open(self, url, timeout):
        raise AssertionError("nothing may be downloaded")

    def test_a_complete_entry_is_accepted_with_a_commit_or_a_tag(self):
        tagged = self.entry(name="linux-dtb-example", url="https://example.invalid/linux-dtb-example_1.0_arm64.deb",
                            source={"repository": "https://example.invalid/kernel.git", "tag": "v1.0"})
        entries = profiles.pinned(self.profile(declaration=self.declaration(self.entry(), tagged)))
        self.assertEqual([e["name"] for e in entries], ["linux-image-7.1.2-example", "linux-dtb-example"])

    def test_a_digest_that_is_not_sha256_is_refused(self):
        self.refused(self.declaration(self.entry(sha256="ab" * 20)), "sha256")

    def test_only_https_is_allowed(self):
        self.refused(self.declaration(self.entry(url="http://example.invalid/pool/x_1_arm64.deb")), "https")
        self.refused(self.declaration(self.entry(url="ftp://example.invalid/x_1_arm64.deb")), "https")
        self.refused(self.declaration(self.entry(url="https://user:secret@example.invalid/x_1_arm64.deb")),
                     "credentials")
        self.refused(self.declaration(self.entry(
            source={"repository": "http://example.invalid/kernel.git", "commit": "f" * 40})), "https")

    def test_the_file_name_is_one_plain_deb_name(self):
        for url in ("https://example.invalid/pool/..%2F..%2Fetc%2Fpasswd.deb", "https://example.invalid/pool/",
                    "https://example.invalid/pool/.hidden.deb", "https://example.invalid/pool/kernel.tar",
                    "https://example.invalid/pool/a%2Fb.deb"):
            self.refused(self.declaration(self.entry(url=url)), "file name")

    def test_a_missing_or_unknown_field_is_refused(self):
        self.refused(self.declaration(self.entry(license=None)), "missing license")
        self.refused(self.declaration(self.entry(mirror="https://example.invalid/")), "unknown mirror")
        self.refused(self.declaration(self.entry(source={"repository": "https://example.invalid/k.git"})), "source")
        self.refused(self.declaration(self.entry(source={"repository": "https://example.invalid/k.git",
                                                          "commit": "f" * 40, "tag": "v1"})), "source")
        self.refused(self.declaration(self.entry(source={"repository": "https://example.invalid/k.git",
                                                          "commit": "main"})), "commit")
        self.refused(dict(self.declaration(), extra=True), "unknown extra")

    def test_names_versions_and_the_document_itself_are_checked(self):
        self.refused(self.declaration(self.entry(name="Linux Image")), "package name")
        self.refused(self.declaration(self.entry(version="latest")), "Debian version")
        self.refused(self.declaration(self.entry(), self.entry()), "given twice")
        self.refused({"format": "mun-pinned-packages/2", "packages": [self.entry()]}, "not a mun-pinned-packages/1")
        self.refused({"format": "mun-pinned-packages/1", "packages": []}, "at least one")
        self.refused("{not json", str(self.root))

    @staticmethod
    def response(data):
        return contextlib.closing(io.BytesIO(data))

    def test_a_download_is_kept_only_if_it_matches_its_digest(self):
        target = self.root / "x.deb"
        profiles.download("https://example.invalid/x.deb", target, hashlib.sha256(b"deb").hexdigest(),
                          opener=lambda url, timeout: self.response(b"deb"))
        self.assertEqual(target.read_bytes(), b"deb")
        other = self.root / "y.deb"
        with self.assertRaises(profiles.ProfileError) as refused:
            profiles.download("https://example.invalid/y.deb", other, hashlib.sha256(b"deb").hexdigest(),
                              opener=lambda url, timeout: self.response(b"not the pinned file"))
        self.assertIn("does not match", str(refused.exception))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["x.deb"], "nothing else is left behind")

    def test_a_download_larger_than_the_limit_stops(self):
        with patch.object(profiles, "SIZE_LIMIT", 4), patch.object(profiles, "CHUNK", 2):
            with self.assertRaises(profiles.ProfileError):
                profiles.download("https://example.invalid/x.deb", self.root / "x.deb", "0" * 64,
                                  opener=lambda url, timeout: self.response(b"too large"))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_redirect_is_followed_only_to_https(self):
        handler = profiles.HttpsOnly()
        request = urllib.request.Request("https://example.invalid/x.deb")
        with self.assertRaises(profiles.ProfileError):
            handler.redirect_request(request, None, 302, "Found", {}, "http://example.invalid/x.deb")
        followed = handler.redirect_request(request, None, 302, "Found", {}, "https://mirror.example.invalid/x.deb")
        self.assertEqual(followed.full_url, "https://mirror.example.invalid/x.deb")

    def fetch(self, fields):
        profile = self.profile(declaration=self.declaration())
        output = "".join(f"{key}: {value}\n" for key, value in fields.items())

        def run(command, **kwargs):
            self.assertEqual(command[:2], ["dpkg-deb", "--field"])
            return subprocess.CompletedProcess(command, 0, output, "")
        with contextlib.redirect_stderr(io.StringIO()):
            return profiles.fetch(profile, self.root / "packages", opener=lambda url, timeout: self.response(b"deb"),
                                  run=run)

    def test_a_fetched_package_must_be_the_declared_one(self):
        records = self.fetch({"Package": "linux-image-7.1.2-example", "Version": "7.1.2-3", "Architecture": "arm64"})
        self.assertEqual(records[0]["architecture"], "arm64")
        self.assertEqual((records[0]["size"], records[0]["license"]), (3, "GPL-2.0-only"))
        self.assertTrue((self.root / "packages" / "linux-image-7.1.2-example_7.1.2-3_arm64.deb").is_file())
        for fields, message in (({"Package": "linux-image-other", "Version": "7.1.2-3", "Architecture": "arm64"},
                                 "not the declared"),
                                ({"Package": "linux-image-7.1.2-example", "Version": "7.1.2-4", "Architecture": "arm64"},
                                 "not the declared"),
                                ({"Package": "linux-image-7.1.2-example", "Version": "7.1.2-3", "Architecture": "amd64"},
                                 "amd64")):
            shutil.rmtree(self.root / "packages")
            with self.assertRaises(profiles.ProfileError) as refused:
                self.fetch(fields)
            self.assertIn(message, str(refused.exception))
            self.assertEqual(list((self.root / "packages").iterdir()), [], "a refused file is not offered to mkosi")


class BuildScriptTests(unittest.TestCase):
    """What os/builder/build.sh does with a profile's format and pinned
    packages; the script itself runs only in a builder."""

    def setUp(self):
        self.script = (OS / "builder" / "build.sh").read_text()

    def test_a_qcow2_build_converts_the_disk_as_before(self):
        self.assertIn('IMAGE="mun-os-$VERSION-${ENVIRONMENT:-$PROFILE}.qcow2"', self.script)
        self.assertIn('qemu-img convert -O qcow2 -c -o compression_type=zstd "$WORK/image/mun-os.raw" "$OUT/$IMAGE"',
                      self.script)

    def test_a_raw_build_is_the_disk_compressed_with_xz(self):
        self.assertIn('IMAGE="mun-os-$VERSION-${ENVIRONMENT:-$PROFILE}.img.xz"', self.script)
        self.assertRegex(self.script, r'xz --threads=0 --check=crc64 --stdout "\$WORK/image/mun-os.raw" > "\$OUT/\$IMAGE"')
        self.assertIn('IMAGE_FORMAT="$(python3 "$HERE/profiles.py" format "$PROFILE_DIR")"', self.script)
        builder = json.loads((OS / "inputs.json").read_text())["builder"]["packages"]
        self.assertIn("xz-utils", builder)

    def test_pinned_packages_reach_mkosi_only_through_a_declaration(self):
        self.assertIn(f'[ ! -f "$PROFILE_DIR/{profiles.DECLARATION}" ] || PINNED_DIR="$WORK/packages"', self.script)
        self.assertIn('${PINNED_DIR:+--package-directory="$PINNED_DIR"}', self.script)
        self.assertLess(self.script.index('profiles.py" fetch'), self.script.index("{ mkosi --profile"),
                        "verified before mkosi runs")
        self.assertIn('--image-format "$IMAGE_FORMAT" --pinned "$WORK/pinned.json"', self.script)
        # mkosi 25 makes a package directory a local APT repository with reprepro.
        self.assertIn("reprepro", json.loads((OS / "inputs.json").read_text())["builder"]["packages"])


class EntryPointTests(unittest.TestCase):
    def run_mun(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "mun"), *args], capture_output=True, text=True)

    def test_an_official_build_is_refused_until_hardware_is_selected(self):
        result = self.run_mun("build")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not selected", result.stderr)
        self.assertIn("./mun dev build", result.stderr)

    def test_help_lists_the_development_route(self):
        result = self.run_mun()
        self.assertEqual(result.returncode, 0)
        for command in ("./mun dev build", "./mun dev run", "./mun dev vm", "./mun card", "./mun vm"):
            self.assertIn(command, result.stdout)

    def test_the_card_and_lab_tools_are_reached_through_mun(self):
        cards = self.run_mun("card", "variants")
        self.assertEqual(cards.returncode, 0, cards.stderr)
        self.assertIn("bad-arch", cards.stdout)
        lab = self.run_mun("vm", "--help")
        self.assertEqual(lab.returncode, 0)
        self.assertIn("./mun vm", lab.stdout)


if __name__ == "__main__":
    unittest.main()
