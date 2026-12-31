"""Host tests of `./mun dev` (vm/mundev.py): what a build is made from, how its
results are checked, and how image guests are created. No builder VM, QEMU
or network is used; the build itself runs in a builder (os/README.md)."""

import argparse
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vm"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitenv  # noqa: E402
import mundev  # noqa: E402

vm = mundev.vm


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class Fixture(unittest.TestCase):
    def enterContext(self, context):
        result = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return result

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="mundev-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        # The repositories these tests make run none of the contributor's Git
        # nor the hook's GIT_DIR (tests/gitenv.py, tests/test_hook_safety.py).
        gitenv.isolate(self, self.root)
        self.enterContext(patch.object(mundev, "BUILDS_ROOT", self.root / "builds"))
        self.enterContext(patch.object(mundev, "BUILDERS_ROOT", self.root / "builders"))
        self.enterContext(patch.object(mundev, "GUESTS_ROOT", self.root / "guests"))
        self.enterContext(patch.object(vm, "GUESTS_ROOT", self.root / "guests"))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def build(self, name="b1", shape=None, image_format=None, motion=None):
        """A finished build: a qcow2 one as builds made before BUILD-INFO
        recorded the format, or one of `image_format`."""
        build = self.root / "builds" / name
        build.mkdir(parents=True)
        environment = "example-arm64" if image_format == "raw" else "qemu-arm64"
        image = build / f"mun-os-0.1.0-dev-{environment}{'.img.xz' if image_format == 'raw' else '.qcow2'}"
        image.write_bytes(b"image bytes")
        digest = hashlib.sha256(b"image bytes").hexdigest()
        info = {"build_id": f"id-{name}", "version": "0.1.0-dev", "environment": environment, "release": False,
                "built": {"finished": f"2026-09-27T00:00:0{name[-1]}Z"}, "source": {"describe": f"c0ffee{name[-1]}"},
                "artifacts": {image.name: {"sha256": digest}}}
        if image_format:
            info["image_format"] = image_format
        if shape:
            info["shape"] = {"format": shape}
        if motion is not None:
            info["shape"].update(minor=1, motion={"draft": motion})
        (build / "BUILD-INFO.json").write_text(json.dumps(info))
        (build / "SHA256SUMS").write_text(f"{digest}  {image.name}\n")
        return build


class SourceTests(Fixture):
    def repo(self):
        repo = self.root / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.email", "dev@example.invalid")
        git(repo, "config", "user.name", "Dev")
        (repo / ".gitignore").write_text(".local/\n")
        (repo / "tracked.txt").write_text("one\n")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "first")
        return repo

    @gitenv.needs_git
    def test_a_clean_checkout_is_built_from_its_commit(self):
        repo = self.repo()
        with patch.object(mundev, "REPO_ROOT", repo):
            state = mundev.source_state()
            self.assertTrue(state["clean"])
            self.assertEqual(state["commit"], git(repo, "rev-parse", "HEAD"))
            archive = self.root / "a.tar"
            digest = mundev.source_archive(True, archive)
        self.assertEqual(digest, hashlib.sha256(archive.read_bytes()).hexdigest())
        with tarfile.open(archive) as tar:
            self.assertEqual(sorted(tar.getnames()), [".gitignore", "tracked.txt"])

    @gitenv.needs_git
    def test_uncommitted_changes_are_seen_and_ignored_files_never_sent(self):
        repo = self.repo()
        (repo / "tracked.txt").write_text("changed\n")
        (repo / "new.txt").write_text("new\n")
        (repo / ".local").mkdir()
        (repo / ".local" / "secret.img").write_text("private card\n")
        with patch.object(mundev, "REPO_ROOT", repo):
            state = mundev.source_state()
            self.assertFalse(state["clean"])
            self.assertTrue(state["describe"].endswith("-dirty"))
            archive = self.root / "d.tar"
            mundev.source_archive(False, archive)
        with tarfile.open(archive) as tar:
            names = tar.getnames()
            self.assertEqual(sorted(names), [".gitignore", "new.txt", "tracked.txt"])
            self.assertEqual(tar.extractfile("tracked.txt").read(), b"changed\n")

    def test_a_dirty_build_needs_an_explicit_request(self):
        args = argparse.Namespace(profile="qemu-dev", name="b1", allow_dirty=False, recipe=None, keep_builder=False)
        with patch.object(mundev, "source_state", return_value={"clean": False}), \
                patch.object(mundev, "builder_base_image", side_effect=AssertionError("nothing may start")):
            with self.assertRaises(vm.LabError) as ctx:
                mundev.cmd_build(args)
        self.assertIn("--allow-dirty", str(ctx.exception))

    def test_the_startup_sound_is_checked_before_a_builder_starts(self):
        import wave

        def write(name, rate=48000, channels=2, width=2, frames=4800):
            path = self.root / name
            with wave.open(str(path), "wb") as out:
                out.setnchannels(channels)
                out.setsampwidth(width)
                out.setframerate(rate)
                out.writeframes(bytes(channels * width * frames))
            return path

        good = write("good.wav")
        self.assertEqual(mundev.check_startup_sound(good), good.read_bytes())
        carried = ROOT / "services" / "mun-shell" / "startup.wav"
        self.assertEqual(mundev.check_startup_sound(carried), carried.read_bytes(),
                         "the repository's own sound is one a build would take")
        for path, why in ((write("rate.wav", rate=44100), "48 kHz"), (write("mono.wav", channels=1), "stereo"),
                          (write("deep.wav", width=3), "16-bit"), (write("empty.wav", frames=0), "no whole samples"),
                          (self.root / "absent.wav", "absent")):
            with self.subTest(path=path.name), self.assertRaises(vm.LabError) as ctx:
                mundev.check_startup_sound(path)
            self.assertIn("start-up's sound", str(ctx.exception), why)
        large = self.root / "large.wav"
        large.write_bytes(good.read_bytes() + bytes(mundev.STARTUP_SOUND_MAX))
        with self.assertRaises(vm.LabError):
            mundev.check_startup_sound(large)
        args = argparse.Namespace(profile="qemu-dev", name="b1", allow_dirty=False, recipe=None, keep_builder=False,
                                  startup_sound=str(self.root / "mono.wav"))
        with patch.object(mundev, "source_state", return_value={"clean": True}), \
                patch.object(mundev, "builder_base_image", side_effect=AssertionError("nothing may start")):
            with self.assertRaises(vm.LabError) as ctx:
                mundev.cmd_build(args)
        self.assertIn("start-up's sound", str(ctx.exception))

    def test_only_known_profiles_and_new_names_are_built(self):
        args = argparse.Namespace(profile="release", name="b1", allow_dirty=False, recipe=None, keep_builder=False)
        with self.assertRaises(vm.LabError):
            mundev.cmd_build(args)
        (self.root / "builds" / "b1").mkdir(parents=True)
        args.profile = "qemu-dev"
        with self.assertRaises(vm.LabError) as ctx:
            mundev.cmd_build(args)
        self.assertIn("exists", str(ctx.exception))


class ProfileTests(Fixture):
    """Profiles are the directories of os/mkosi/mkosi.profiles/; a temporary
    one stands in for a board's development profile."""

    def profiles_root(self):
        root = self.root / "mkosi.profiles"
        for name in ("qemu-dev", "example-dev", "Odd Name", "notes"):
            (root / name).mkdir(parents=True)
        for name in ("qemu-dev", "example-dev", "Odd Name"):
            (root / name / "mkosi.conf").write_text("[Build]\nEnvironment=\n        MUN_RELEASE=false\n")
        self.enterContext(patch.object(mundev, "PROFILES_ROOT", root))
        return root

    def test_the_profiles_are_the_directories_with_a_mkosi_conf(self):
        self.assertIn("qemu-dev", mundev.profiles())
        self.profiles_root()
        self.assertEqual(mundev.profiles(), ["example-dev", "qemu-dev"], "plain names with a configuration only")

    def test_a_profile_is_checked_before_a_builder_starts(self):
        root = self.profiles_root()
        args = argparse.Namespace(profile="example-dev", name="b1", allow_dirty=False, recipe=None, keep_builder=False)
        for setting, declaration, message in (
                ("MUN_IMAGE_FORMAT=vhd", None, "MUN_IMAGE_FORMAT"),
                ("MUN_IMAGE_FORMAT=raw", {"format": "mun-pinned-packages/1", "packages": [{"name": "x"}]}, "missing")):
            (root / "example-dev" / "mkosi.conf").write_text(f"[Build]\nEnvironment=\n        {setting}\n")
            if declaration:
                (root / "example-dev" / "pinned-packages.json").write_text(json.dumps(declaration))
            with patch.object(mundev, "source_state", side_effect=AssertionError("nothing may start")):
                with self.assertRaises(vm.LabError) as refused:
                    mundev.cmd_build(args)
            self.assertIn(message, str(refused.exception))


class ImageFormatTests(Fixture):
    """A build's image is the qcow2 a guest runs, or a raw disk for a board,
    which no guest command takes."""

    def test_the_qemu_image_keeps_its_name(self):
        info = json.loads((self.build() / "BUILD-INFO.json").read_text())
        self.assertEqual(mundev.image_name(info), "mun-os-0.1.0-dev-qemu-arm64.qcow2")
        self.assertEqual(mundev.image_format(info), "qcow2", "a build that records no format is a qcow2")

    def test_a_raw_build_names_its_compressed_disk(self):
        build = self.build("b2", image_format="raw")
        info = json.loads((build / "BUILD-INFO.json").read_text())
        self.assertEqual(mundev.image_name(info), "mun-os-0.1.0-dev-example-arm64.img.xz")
        with self.assertRaises(vm.LabError):
            mundev.image_name(dict(info, image_format="vhd"))

    def refused(self, call, *args):
        with patch.object(vm, "run") as run, patch.object(vm, "main") as main, \
                patch.object(vm, "which", side_effect=lambda name: name):
            with self.assertRaises(vm.LabError) as refused:
                call(*args)
        run.assert_not_called()
        main.assert_not_called()
        self.assertIn("raw disk image", str(refused.exception))
        self.assertIn("qemu-dev", str(refused.exception), "and which build would do")
        return refused.exception

    def test_guest_commands_refuse_a_raw_build(self):
        self.build("b1")
        self.build("b2", image_format="raw")
        self.refused(mundev.create_guest, "one", self.root / "builds" / "b2")
        self.refused(mundev.cmd_run, argparse.Namespace(guest="one", build="b2", window=False, audio=None, wait=5))
        self.refused(mundev.cmd_play, argparse.Namespace(guest="play", build="b2", card=None, audio=None))
        self.refused(mundev.cmd_smoke, argparse.Namespace(bundle=None, build="b2", guest="smoke", card="collect",
                                                          wait=5, card_timeout=5, play=1))
        folder = self.root / "pkg"
        folder.mkdir()
        self.refused(mundev.cmd_shape, argparse.Namespace(folder=str(folder), guest="shape", build="b2", base=None,
                                                          title="t", watch=False, window=False, audio=None))
        self.refused(mundev.cmd_bundle, argparse.Namespace(build="b2", out=str(self.root / "bundle")))
        self.assertFalse((self.root / "guests").exists() and any((self.root / "guests").iterdir()), "no guest made")
        self.assertFalse((self.root / "bundle").exists())

    def test_without_a_build_the_latest_qemu_image_is_taken(self):
        self.build("b1")
        self.build("b2", image_format="raw")
        with patch.object(vm, "run"), patch.object(vm, "which", side_effect=lambda name: name), \
                patch.object(vm, "main", return_value=0):
            mundev.cmd_run(argparse.Namespace(guest="one", build=None, window=False, audio=None, wait=5))
        self.assertEqual(json.loads((self.root / "guests" / "one" / "guest.json").read_text())["build"], "b1")

    def test_only_raw_builds_are_not_a_guest(self):
        self.build("b2", image_format="raw")
        with patch.object(vm, "run") as run:
            with self.assertRaises(vm.LabError) as refused:
                mundev.cmd_run(argparse.Namespace(guest="one", build=None, window=False, audio=None, wait=5))
        run.assert_not_called()
        self.assertIn("./mun dev build", str(refused.exception))

    def test_sources_are_not_resolved_for_pinned_packages(self):
        build = self.build("b1")
        info = json.loads((build / "BUILD-INFO.json").read_text())
        info["pinned_packages"] = [{"name": "linux-image-7.1.2-example", "version": "7.1.2-3"}]
        (build / "BUILD-INFO.json").write_text(json.dumps(info))
        with patch.object(mundev.package_sources, "collect", side_effect=AssertionError("nothing fetched")):
            with self.assertRaises(vm.LabError) as refused:
                mundev.cmd_sources(argparse.Namespace(build="b1", out=None, list=True))
        self.assertIn("linux-image-7.1.2-example 7.1.2-3", str(refused.exception))


class ShellLoopTests(unittest.TestCase):
    """The shell's fast loop (./mun dev shell): what its builder installs and what it sends."""

    def test_the_builder_takes_the_images_build_packages_without_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "mkosi.conf"
            conf.write_text("[Content]\nPackages=\n        bash\nBuildPackages=\n        gcc\n"
                            "        # a comment line\n        cmake  # beside a name\n\n        qt6-base-dev\n"
                            "[Build]\nTools=mkosi\n")
            self.assertEqual(mundev.build_packages(conf), ["gcc", "cmake", "qt6-base-dev"])

    def test_the_repositorys_list_is_the_one_the_image_builds_with(self):
        packages = mundev.build_packages()
        for name in ("cmake", "ninja-build", "qt6-base-dev", "qt6-declarative-dev", "qt6-shadertools-dev"):
            self.assertIn(name, packages)
        self.assertFalse([name for name in packages if name.startswith("#")])

    @gitenv.needs_git
    def test_it_sends_the_working_tree_of_the_shell_and_nothing_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Git as the other repository tests have it: none of the caller's GIT_* (a hook's GIT_DIR would
            # point every command here at the repository being committed) and no configuration of theirs.
            gitenv.isolate(self, Path(tmp) / "home")
            repo = Path(tmp) / "repo"
            repo.mkdir()
            git(repo, "init", "-q")
            shell = repo / "services" / "mun-shell"
            (shell / "qml").mkdir(parents=True)
            (shell / "CMakeLists.txt").write_text("project(x)\n")
            (shell / "qml" / "A.qml").write_text("Item {}\n")
            (repo / ".gitignore").write_text("build/\n")
            git(repo, "add", ".")
            git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x")
            (shell / "qml" / "New.qml").write_text("Item {}\n")        # untracked: sent
            (shell / "build").mkdir()
            (shell / "build" / "out.o").write_text("x")              # ignored: never sent
            (repo / "other.txt").write_text("x")                      # outside the shell
            self.assertEqual(sorted(mundev.shell_sources(repo)), ["CMakeLists.txt", "qml/A.qml", "qml/New.qml"])


class QgaPutTests(unittest.TestCase):
    """`./mun vm put`: a file written into the guest in chunks, the handle always closed."""

    class FakeQga:
        def __init__(self, path, timeout):
            self.calls, self.sock = [], type("S", (), {"settimeout": lambda *a: None})()

        def execute(self, command, **arguments):
            self.calls.append((command, arguments))
            if command == "guest-file-open":
                return 7
            if command == "guest-file-write":
                import base64
                return {"count": len(base64.b64decode(arguments["buf-b64"]))}
            return {}

        def close(self):
            pass

    def test_a_file_goes_in_chunks_and_the_handle_is_closed(self):
        made = []

        def fake(path, timeout):
            made.append(self.FakeQga(path, timeout))
            return made[-1]

        with tempfile.TemporaryDirectory() as tmp, patch.object(vm, "Qga", fake), \
                patch.object(vm, "lab_lock", lambda *a, **k: contextlib.nullcontext()):
            local = Path(tmp) / "blob"
            data = bytes(range(256)) * 41    # 10,496 bytes: two whole chunks of 4,096 and a part
            local.write_bytes(data)
            self.assertEqual(vm.qga_put(local, "/opt/x.next", chunk=4096), len(data))
        calls = made[0].calls
        self.assertEqual(calls[0], ("guest-file-open", {"path": "/opt/x.next", "mode": "wb"}))
        writes = [c for c in calls if c[0] == "guest-file-write"]
        self.assertEqual(len(writes), 3)
        self.assertEqual(calls[-1], ("guest-file-close", {"handle": 7}))


class BuilderTests(Fixture):
    def test_each_builder_has_its_own_disk_key_and_seed(self):
        base = self.root / "base.qcow2"
        base.write_bytes(b"base")
        with patch.object(vm, "run") as run, patch.object(vm, "which", side_effect=lambda name: name), \
                patch.object(vm, "make_seed_iso"):
            run.side_effect = lambda cmd, **kw: (Path(cmd[-1]).with_suffix(".pub").write_text("ssh-ed25519 AAAA test")
                                                if cmd[0] == "ssh-keygen" else None)
            builder = mundev.Builder("b1")
            builder.create(base)
            with self.assertRaises(vm.LabError):
                mundev.Builder("b1").create(base)
        overlay = next(call.args[0] for call in run.call_args_list if call.args[0][0] == "qemu-img")
        self.assertIn(str(base), overlay, "the pinned image is only a backing file")
        user_data = (builder.seed_dir / "user-data").read_text()
        self.assertIn("ssh-ed25519 AAAA test", user_data)
        self.assertIn("ssh_pwauth: false", user_data)

    def test_ssh_to_the_builder_takes_nothing_from_the_users_configuration(self):
        # A Host * block of ~/.ssh/config (a jump host, forwarding of the
        # user's keys, other identities) must not reach a build.
        with patch.object(vm, "which", side_effect=lambda name: name):
            builder = mundev.Builder("b1")
            builder.port = 2222
            command = builder.ssh_base()
        self.assertEqual(command[:3], ["ssh", "-F", os.devnull], "no configuration file is read")
        options = [command[index + 1] for index, part in enumerate(command) if part == "-o"]
        for option in ("IdentitiesOnly=yes", "IdentityAgent=none", "ForwardAgent=no", "ProxyJump=none",
                       "BatchMode=yes", f"UserKnownHostsFile={builder.known_hosts}"):
            self.assertIn(option, options)
        self.assertEqual(command[command.index("-i") + 1], str(builder.key), "the builder's own key and no other")
        self.assertEqual(command[command.index("-p") + 1], "2222")
        self.assertEqual(command[-1], "builder@127.0.0.1")

    def test_the_builder_image_must_match_its_pin(self):
        cache = self.root / "cache"
        cache.mkdir()
        spec = mundev.inputs()["builder"]
        (cache / spec["image"]).write_bytes(b"not the pinned image")
        with patch.object(mundev, "CACHE_ROOT", cache):
            with self.assertRaises(vm.LabError):
                mundev.builder_base_image()


class ResultTests(Fixture):
    def test_results_are_checked_against_their_sums(self):
        build = self.build()
        mundev.verify_sums(build)
        (build / "mun-os-0.1.0-dev-qemu-arm64.qcow2").write_bytes(b"tampered")
        with self.assertRaises(vm.LabError):
            mundev.verify_sums(build)

    def test_results_are_published_under_the_final_name_with_the_host_note(self):
        built = self.build("tmp")
        partial = self.root / "builds" / "b3.partial"
        (partial / "logs").mkdir(parents=True)
        (partial / "logs" / "build.log").write_text("from the builder stream\n")
        built.rename(partial / "results")
        (partial / "results" / "logs").mkdir()
        (partial / "results" / "logs" / "mkosi.log").write_text("mkosi\n")
        final = self.root / "builds" / "b3"
        info = mundev.publish_build(partial, final, "build b3 finished in 1 s")
        self.assertEqual(info["build_id"], "id-tmp")
        self.assertFalse(partial.exists())
        self.assertEqual(sorted(p.name for p in (final / "logs").iterdir()), ["build.log", "host.log", "mkosi.log"])
        self.assertIn("finished in 1 s", (final / "logs" / "host.log").read_text())
        self.assertTrue((final / "mun-os-0.1.0-dev-qemu-arm64.qcow2").is_file())

    def test_a_result_that_fails_its_sums_is_not_published(self):
        built = self.build("tmp")
        partial = self.root / "builds" / "b4.partial"
        (partial / "logs").mkdir(parents=True)
        built.rename(partial / "results")
        (partial / "results" / "mun-os-0.1.0-dev-qemu-arm64.qcow2").write_bytes(b"torn copy")
        with self.assertRaises(vm.LabError):
            mundev.publish_build(partial, self.root / "builds" / "b4", "note")
        self.assertFalse((self.root / "builds" / "b4").exists())
        self.assertTrue(partial.is_dir(), "a failed build stays .partial, with its logs")

    def test_a_guest_disk_is_a_new_overlay_over_the_untouched_image(self):
        build = self.build()
        with patch.object(vm, "run") as run, patch.object(vm, "which", side_effect=lambda name: name):
            mundev.create_guest("one", build)
        command = run.call_args.args[0]
        self.assertEqual(command[:4], ["qemu-img", "create", "-q", "-f"])
        self.assertIn(str(build / "mun-os-0.1.0-dev-qemu-arm64.qcow2"), command)
        guest = json.loads((self.root / "guests" / "one" / "guest.json").read_text())
        self.assertEqual((guest["build"], guest["build_id"], guest["release"]), ("b1", "id-b1", False))
        with self.assertRaises(vm.LabError):
            mundev.create_guest("one", build)

    def test_a_guest_refuses_an_image_that_does_not_match_its_build_info(self):
        build = self.build()
        (build / "mun-os-0.1.0-dev-qemu-arm64.qcow2").write_bytes(b"other")
        with patch.object(vm, "run"), patch.object(vm, "which", side_effect=lambda name: name):
            with self.assertRaises(vm.LabError):
                mundev.create_guest("one", build)

    def test_run_keeps_a_guest_on_its_build_and_refuses_invalid_names(self):
        self.build("b1")
        self.build("b2")
        with patch.object(vm, "run"), patch.object(vm, "which", side_effect=lambda name: name), \
                patch.object(vm, "main", return_value=0) as main:
            mundev.cmd_run(argparse.Namespace(guest="one", build="b1", window=False, audio=None, wait=5))
            self.assertEqual(main.call_args.args[0][:3], ["--instance", "one", "start"])
            with self.assertRaises(vm.LabError):
                mundev.cmd_run(argparse.Namespace(guest="one", build="b2", window=False, audio=None, wait=5))
            for invalid in ("a", "../x", "Dev"):
                with self.assertRaises(vm.LabError):
                    mundev.cmd_run(argparse.Namespace(guest=invalid, build=None, window=False, audio=None, wait=5))
            mundev.cmd_run(argparse.Namespace(guest="two", build=None, window=True, audio=None, wait=5))
        self.assertEqual(json.loads((self.root / "guests" / "two" / "guest.json").read_text())["build"], "b2",
                         "without --build a new guest takes the latest build")
        self.assertEqual(main.call_args.args[0][2:], ["open"], "the window picks this host's audible backend itself")


class ShapeConsoleTests(Fixture):
    """`./mun dev shape` takes only a console whose build records MUN Shape,
    and says so before a guest is made or started."""

    def shape_args(self, guest, build=None):
        folder = self.root / "pkg"
        folder.mkdir(exist_ok=True)
        return argparse.Namespace(folder=str(folder), guest=guest, build=build, base=None, title="Shape preview",
                                  watch=True, window=True, audio=None)

    def test_an_existing_guest_of_an_older_build_is_refused_and_left_as_it_is(self):
        self.build("b1")
        self.build("b2", shape="mun-shape/1")
        with patch.object(vm, "run"), patch.object(vm, "which", side_effect=lambda name: name):
            mundev.create_guest("consola", self.root / "builds" / "b1")
        guest = (self.root / "guests" / "consola" / "guest.json").read_bytes()
        with patch.object(vm, "main") as main, patch.object(vm, "select_instance") as select:
            with self.assertRaises(vm.LabError) as refused:
                mundev.cmd_shape(self.shape_args("consola"))
        self.assertIn("guest consola runs build b1", str(refused.exception))
        self.assertIn("build b2", str(refused.exception))
        main.assert_not_called()
        select.assert_not_called()
        self.assertEqual((self.root / "guests" / "consola" / "guest.json").read_bytes(), guest)

    def test_a_new_guest_is_not_made_from_a_build_that_records_no_shape(self):
        self.build("b1")
        with patch.object(vm, "run") as run, patch.object(vm, "main") as main:
            with self.assertRaises(vm.LabError) as refused:
                mundev.cmd_shape(self.shape_args("shape", build="b1"))
        self.assertIn("./mun dev build", str(refused.exception))
        run.assert_not_called()
        main.assert_not_called()
        self.assertFalse((self.root / "guests" / "shape").exists(), "no guest made")

    def test_a_window_is_not_promised_for_a_console_already_on(self):
        import shapepreview
        self.build("b1", shape="mun-shape/1")
        with patch.object(vm, "run"), patch.object(vm, "which", side_effect=lambda name: name):
            mundev.create_guest("shape", self.root / "builds" / "b1")
        out = io.StringIO()
        with patch.object(vm, "select_instance"), patch.object(vm, "read_pid", return_value=4242), \
                patch.object(vm, "main") as main, patch.object(shapepreview, "Preview") as preview, \
                contextlib.redirect_stdout(out):
            self.assertEqual(mundev.cmd_shape(self.shape_args("shape")), 0)
        main.assert_not_called()                              # no `open`: QEMU's window comes only with a start
        preview.return_value.run.assert_called_once()
        self.assertIn("already on, so no window opens", out.getvalue())

    def test_a_package_with_motion_on_a_console_that_plays_none_is_said_before_it_starts(self):
        import shapepreview
        self.build("b1", shape="mun-shape/1")
        with patch.object(vm, "run"), patch.object(vm, "which", side_effect=lambda name: name):
            mundev.create_guest("shape", self.root / "builds" / "b1")
        args = self.shape_args("shape")
        args.folder = str(ROOT / "examples" / "shape" / "reef")
        out = io.StringIO()
        with patch.object(vm, "select_instance"), patch.object(vm, "read_pid", return_value=4242), \
                patch.object(vm, "main"), patch.object(shapepreview, "Preview"), contextlib.redirect_stdout(out):
            self.assertEqual(mundev.cmd_shape(args), 0)
        self.assertIn("[shape] warning: guest shape runs build b1, whose BUILD-INFO says it plays no Shape motion",
                      out.getvalue())

    def test_the_list_says_which_builds_and_guests_show_shape(self):
        self.build("b1")
        self.build("b2", shape="mun-shape/1")
        self.build("b3", shape="mun-shape/1", motion=1)
        with patch.object(vm, "run"), patch.object(vm, "which", side_effect=lambda name: name):
            mundev.create_guest("old", self.root / "builds" / "b1")
            mundev.create_guest("new", self.root / "builds" / "b2")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            mundev.cmd_list(argparse.Namespace())
        lines = out.getvalue().splitlines()
        self.assertTrue(any(line.startswith("build b3") and line.endswith("shape mun-shape/1 with motion (draft 1)")
                            for line in lines), lines)
        self.assertTrue(any(line.startswith("build b1") and line.endswith("shape not recorded") for line in lines))
        self.assertTrue(any(line.startswith("build b2") and line.endswith("shape mun-shape/1") for line in lines))
        self.assertTrue(any(line.startswith("guest new") and line.endswith("shape mun-shape/1") for line in lines))
        self.assertTrue(any(line.startswith("guest old") and line.endswith("shape not recorded") for line in lines))


class GetSuggestionTests(Fixture):
    """The command `mun get` ends with starts the build it installed, and
    touches no console there was: each is run here as `mun play` would."""

    def guest(self, name, build):
        mundev.create_guest(name, self.root / "builds" / build)

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(vm, "CARD_ROOT", self.root / "cards"))
        self.enterContext(patch.object(vm, "which", lambda name: name))
        self.enterContext(patch.object(vm, "run", lambda *a, **k: None))   # qemu-img: the disk is not looked at here

    def suggested(self, build, system="macos"):
        """What `mun get` says after installing `build`: the arguments of its
        play command, and every line."""
        lines = []
        with patch.object(mundev, "install", return_value=self.root / "builds" / build), \
                patch.object(mundev, "log", lines.append), \
                patch.object(vm, "HOST", mundev.vm.host.Host(system, "arm64")):
            mundev.cmd_get(argparse.Namespace(source="x", name=None))
        command = lines[0].split("Play: ", 1)[1]
        self.assertTrue(command.startswith("py mun play" if system == "windows" else "./mun play"), command)
        return command.split(" play", 1)[1].split(), lines

    def starts(self, options):
        """The build that `mun play` with these options would start."""
        parser = argparse.ArgumentParser()
        for option in ("--guest", "--build", "--card"):
            parser.add_argument(option)
        args = parser.parse_args(options)
        return mundev.ensure_guest(args.guest or "play", args.build).name

    def test_a_first_install_needs_nothing_more(self):
        self.build("d1221-142350")
        options, lines = self.suggested("d1221-142350")
        self.assertEqual((options, len(lines)), ([], 1))
        self.assertEqual(self.starts(options), "d1221-142350")

    def test_an_earlier_console_stays_and_the_download_starts_in_its_own(self):
        self.build("d1116-133852")
        self.guest("play", "d1116-133852")
        self.build("d1221-142350")
        options, lines = self.suggested("d1221-142350")
        self.assertEqual(self.starts(options), "d1221-142350")
        self.assertEqual(lines[1:], ["the console `play` stays as it is, on build d1116-133852"])
        self.assertEqual(mundev.guest_builds()["play"], "d1116-133852")
        # Got again, or got after playing it: the console it already has.
        self.assertEqual(self.starts(self.suggested("d1221-142350")[0]), "d1221-142350")
        self.assertEqual(len(mundev.guest_builds()), 2)

    def test_a_name_already_taken_is_never_suggested(self):
        for name in ("old", "d1221-142350"):
            self.build(name)
        self.guest("play", "old")
        self.guest("d1221-142350", "old")
        (self.root / "guests" / "d1221-14235-2").mkdir()   # what a destroyed console leaves
        options, _ = self.suggested("d1221-142350")
        self.assertEqual(self.starts(options), "d1221-142350")
        self.assertEqual(mundev.guest_builds()["d1221-142350"], "old")

    def test_a_newer_build_of_ones_own_does_not_take_its_place(self):
        self.build("d1221-142350")
        self.build("mine")
        for name, finished in (("d1221-142350", "2026-12-21T15:06:03Z"), ("mine", "2026-12-22T09:00:00Z")):
            record = self.root / "builds" / name / "BUILD-INFO.json"
            record.write_text(json.dumps(dict(json.loads(record.read_text()), built={"finished": finished})))
        self.assertEqual(mundev.builds()[-1].name, "mine")
        self.assertEqual(self.starts(self.suggested("d1221-142350")[0]), "d1221-142350")

    def test_a_console_whose_record_cannot_be_read_is_left_alone(self):
        self.build("d1221-142350")
        (self.root / "guests" / "play").mkdir(parents=True)
        (self.root / "guests" / "play" / "guest.json").write_text("{")
        self.assertEqual(self.starts(self.suggested("d1221-142350")[0]), "d1221-142350")

    def test_windows_is_told_its_own_command_and_the_card_when_there_is_one(self):
        self.build("d1221-142350")
        (self.root / "cards").mkdir()
        (self.root / "cards" / "collect.img").write_bytes(b"")
        self.assertEqual(self.suggested("d1221-142350", "windows")[0], ["--card", "collect"])


class LicenceTests(unittest.TestCase):
    def test_a_download_carries_the_texts_the_image_carries(self):
        texts = mundev.licence_texts()
        names = [text.name for text in texts]
        self.assertEqual(names[:3], ["LICENSE", "NOTICE", "NAME-AND-LOGO.txt"])
        self.assertTrue(any(name.endswith("-OFL.txt") for name in names), "and the typefaces' licences")
        for text in texts:
            self.assertTrue(text.is_file(), text)
            self.assertTrue(text.name in ("LICENSE", "NOTICE") or text.name.endswith(".txt"),
                            f"{text.name}: a name every version of ./mun get accepts")
        image = (ROOT / "os" / "mkosi" / "mkosi.build.chroot").read_text()
        for name in names[:3]:
            self.assertIn(f'"$MUN/{name}" "$DESTDIR/usr/share/doc/mun-os/{name}"', image)


class SmokeCardTests(Fixture):
    """`./mun dev smoke --bundle`: installing a bundle never replaces a card
    that exists, so the check may play a card that is not the bundle's."""

    BUNDLED = b"the bundle's card"

    def smoke(self, install):
        self.build("b1")
        said = io.StringIO()
        arguments = argparse.Namespace(bundle="https://example.invalid/bundle", build=None, card="collect",
                                       guest="smoke", motion=False, wait=1, card_timeout=1, play=0)
        # The check itself needs a guest: it is stopped where it would make one.
        with patch.object(vm, "CARD_ROOT", self.root / "cards"), patch.object(mundev, "install", side_effect=install), \
                patch.object(mundev, "bundled_card_digest", return_value=hashlib.sha256(self.BUNDLED).hexdigest()), \
                patch.object(mundev, "create_guest", side_effect=vm.LabError("no guest in host tests")), \
                contextlib.redirect_stdout(said), self.assertRaises(vm.LabError) as stopped:
            mundev.cmd_smoke(arguments)
        self.assertIn("no guest in host tests", str(stopped.exception))
        return said.getvalue()

    def card(self, data):
        (self.root / "cards").mkdir(exist_ok=True)
        (self.root / "cards" / "collect.img").write_bytes(data)

    def test_a_card_that_was_there_and_is_not_the_bundles_is_said_to_be_the_one_played(self):
        self.card(b"an earlier card, or the bundle's with saves on it")
        said = self.smoke(lambda source: self.root / "builds" / "b1")
        self.assertIn("card collect was already", said)
        self.assertIn("plays the card that was there", said)

    def test_a_card_that_was_there_and_is_the_bundles_byte_for_byte_is_not_remarked(self):
        # The second check of a release (the card dressed in Reef) runs after
        # the first has unpacked every card of the same bundle.
        self.card(self.BUNDLED)
        self.assertNotIn("already", self.smoke(lambda source: self.root / "builds" / "b1"))

    def test_a_card_the_bundle_brought_is_not_remarked(self):
        def install(source):
            self.card(self.BUNDLED)
            return self.root / "builds" / "b1"
        self.assertNotIn("already", self.smoke(install))

    def test_the_bundles_card_digest_comes_from_its_manifest(self):
        made = self.root / "bundle"
        made.mkdir()
        digest = hashlib.sha256(self.BUNDLED).hexdigest()
        image = {"name": "m.qcow2", "kind": "image", "size": 1, "sha256": "0" * 64}
        record = {"name": "BUILD-INFO.json", "kind": "build-info", "size": 1, "sha256": "0" * 64}
        card = {"name": "card-collect.img.xz", "kind": "card", "card": "collect", "size": 1, "sha256": "0" * 64,
                "image_size": len(self.BUNDLED), "image_sha256": digest}
        (made / "release.json").write_text(json.dumps({
            "format": "mun-bundle/1", "name": "MUN OS", "version": "0", "environment": "qemu-arm64", "release": False,
            "build_id": "20260929T123647Z-aee686f3d1fd", "files": [image, record, card]}))
        self.assertEqual(mundev.bundled_card_digest(str(made), "collect"), digest)
        self.assertIsNone(mundev.bundled_card_digest(str(made), "demo"), "a card the bundle does not carry")
        self.assertIsNone(mundev.bundled_card_digest(str(self.root / "nowhere"), "collect"), "a bundle that is not there")


class SmokeMotionTests(unittest.TestCase):
    """`./mun dev smoke --motion`: the shell's own words decide whether it plays
    the inserted card's motion (lines as services/mun-shell/src/motionscene.cpp
    writes them)."""

    def said(self, *outputs, timeout=30):
        answers = iter(outputs)
        with patch.object(vm, "guest_command",
                          side_effect=lambda *a, **k: subprocess.CompletedProcess(a, 0, next(answers), "")), \
                patch.object(mundev.time, "sleep"):
            return mundev.shell_plays_motion(timeout)

    def test_the_player_ready_passes_with_what_it_said(self):
        line = ("mun-shell: motion: backend graph, look 640x360 (whole pixels), 32 images, 20.8 MiB decoded, "
                "20 frames a second\n")
        self.assertEqual(self.said("", "", line), line.strip().split("motion: ", 1)[1],
                         "waited for the line while the images were decoded")

    def test_the_v1_look_instead_fails_saying_why(self):
        line = "mun-shell: motion: over its budget; nothing of it is drawn, the package's v1 look instead\n"
        with self.assertRaises(vm.LabError) as failed:
            self.said(line)
        self.assertIn("over its budget", str(failed.exception))

    def test_nothing_said_in_time_fails(self):
        with self.assertRaises(vm.LabError) as failed:
            self.said("", timeout=0)
        self.assertIn("said nothing", str(failed.exception))
        self.assertEqual(mundev.MOTION_SAID.count("-u mun-shell -b"), 1, "this boot's shell only")


class SmokeWorldTests(unittest.TestCase):
    """`./mun dev smoke --motion` takes the shell to the card's world as a
    player does (services/mun-shell/qml/stage/), since the shell shows a
    game's motion there only; a fake guest answers as the shell would."""

    def run_world(self, welcomed=False, rets_to_welcome=3, listed=True, began=("4.0 6.0",), timeout=60):
        pressed, sleeps, asked = [], [], []
        clock = [0.0]

        def command(text, timeout):
            asked.append(text)
            if text.startswith("python3 - <<'EOF'"):
                if listed:
                    return subprocess.CompletedProcess(text, 0, "", "")
                return subprocess.CompletedProcess(text, 1, '{"ok": false, "why": "the medium never became a '
                                                   'valid game"}\n', "")
            if text == mundev.SHELL_WELCOMED:
                return subprocess.CompletedProcess(text, 0 if welcomed else 1, "", "")
            if text == mundev.WELCOME_ENDED:
                ended = rets_to_welcome is not None and pressed.count(("ret",)) >= rets_to_welcome
                return subprocess.CompletedProcess(text, 0 if ended else 1, "1\n" if ended else "0\n", "")
            if text == mundev.START_UP_BEGAN:
                answer = began[min(len(asked_began), len(began) - 1)]
                asked_began.append(answer)
                return subprocess.CompletedProcess(text, 0, answer.replace(" ", "\n") + "\n", "")
            raise AssertionError(f"not a question the check asks: {text}")

        asked_began = []

        def main(argv):
            self.assertEqual(argv[:3], ["--instance", "smoke-reef", "send-key"])
            pressed.append(tuple(argv[3:]))
            return 0

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        with patch.object(vm, "guest_command", side_effect=command), patch.object(vm, "main", side_effect=main), \
                patch.object(mundev.time, "sleep", side_effect=sleep), \
                patch.object(mundev.time, "monotonic", side_effect=lambda: clock[0]):
            mundev.enter_card_world("smoke-reef", "0123ABCD", timeout)
        return pressed, sleeps, asked

    NAVIGATION = ("left", "left", "left", "left", "ret", "ret")

    def test_a_new_console_answers_the_welcome_one_a_at_a_time_then_opens_the_world(self):
        # The first A comes while the start-up holds the screen and does
        # nothing; the next two answer the language and the internet, and
        # the last leaves the welcome's closing screen.
        pressed, _, asked = self.run_world(rets_to_welcome=4)
        self.assertEqual(pressed, [("ret",)] * 4 + [self.NAVIGATION],
                         "no lone A after the welcome ended: it would be Home's action")
        listing = asked[0]
        self.assertIn('"0123ABCD"', listing)
        self.assertNotIn("SERIAL", listing)
        self.assertNotIn("SECONDS", listing)
        self.assertNotIn("launchd", listing, "listing the card launches nothing")

    def test_a_console_welcomed_before_waits_for_the_start_up_limit_then_presses_no_lone_a(self):
        # The start-up began at 4.0 s and the guest's clock says 6.0 s:
        # 4.0 + START_UP_LIMIT - 6.0 seconds remain.
        pressed, sleeps, asked = self.run_world(welcomed=True, began=("3.0", "4.0 6.0"))
        self.assertEqual(pressed, [self.NAVIGATION])
        self.assertEqual(sleeps[-1], 4.0 + mundev.START_UP_LIMIT - 6.0)
        self.assertNotIn(mundev.WELCOME_ENDED, asked)

    def test_a_start_up_past_its_limit_is_not_waited_for(self):
        pressed, sleeps, _ = self.run_world(welcomed=True, began=("4.0 90.0",))
        self.assertEqual(pressed, [self.NAVIGATION])
        self.assertEqual(sleeps, [0.0])

    def test_a_card_never_listed_fails_before_any_key(self):
        with self.assertRaises(vm.LabError) as failed:
            self.run_world(listed=False)
        self.assertIn("never became a valid game", str(failed.exception))

    def test_a_welcome_that_never_ends_fails(self):
        with self.assertRaises(vm.LabError) as failed:
            self.run_world(rets_to_welcome=None, timeout=10)
        self.assertIn("welcome did not end", str(failed.exception))

    def test_the_words_and_places_it_reads_are_the_shell_s(self):
        shell = ROOT / "services" / "mun-shell"
        welcome = (shell / "qml" / "stage" / "Welcome.qml").read_text()
        self.assertIn('console.info("mun-shell: welcome: over; welcomed")', welcome)
        self.assertIn("mun-shell: welcome: over; welcomed", mundev.WELCOME_ENDED)
        self.assertIn('console.info("mun-shell: start-up: waited "', (shell / "qml" / "BootLayer.qml").read_text())
        self.assertIn("readonly property int kReady: 20000", (shell / "qml" / "BootLayer.qml").read_text(),
                      "START_UP_LIMIT is the start-up's own limit")
        self.assertEqual(mundev.START_UP_LIMIT, 20000 / 1000)
        settings = (shell / "src" / "shellsettings.cpp").read_text()
        self.assertIn('kWelcomedKey = QStringLiteral("interface/welcomed")', settings)
        self.assertIn('QStringLiteral("/settings.ini")', settings)
        self.assertIn("StateDirectory=mun-shell", (shell / "deploy" / "mun-shell.service").read_text())
        self.assertIn("/var/lib/mun-shell/settings.ini", mundev.SHELL_WELCOMED)
        arc = (shell / "qml" / "stage" / "NavArc.qml").read_text()
        first = arc.index("{ key: ")
        self.assertTrue(arc.startswith('{ key: "games"', first), "Games is the arc's first destination")


if __name__ == "__main__":
    unittest.main()
