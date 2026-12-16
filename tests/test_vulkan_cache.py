import hashlib
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import sys
import subprocess

TOOL = Path(__file__).resolve().parents[1] / "tools" / "vulkan"
sys.path.insert(0, str(TOOL))
try:
    import shader_cache as cache
finally:
    sys.path.pop(0)

PINS = [hashlib.sha256(x).hexdigest() for x in (b"test pack", b"test engine", b"test ICD")]


def identity():
    return (
        "\n".join(
            [
                "lab-vulkan-mobile-v1",
                *PINS,
                "device=lab driver=12",
                "cache_uuid=" + "1234" * 8,
            ]
        )
        + "\n"
    ).encode()


MESA = "mesa/mesa_shader_cache_db/part0/mesa_cache.db"
USER = "data/godot/app_userdata/Name with spaces"
SHADER = USER + "/shader_cache/Canvas/a/b.vulkan.cache"
PIPE = USER + "/vulkan/pipelines.2.cache"


@unittest.skipUnless(os.name == "posix", "POSIX cache worker")
class Cache(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.store = self.base / "store"
        self.store.mkdir()
        self.src = self.base / "game"
        self.root = self.src / "graphics"
        self.dst = self.base / "next"
        self.dst.mkdir()
        self.key = cache.key_for(identity())
        self.blob = self.store / (self.key.hex() + ".bin")
        for name in [
            MESA,
            SHADER,
            PIPE,
            USER + "/settings.cfg",
            USER + "/save.dat",
            USER + "/logs/a",
            USER + "/shader_cache/save.dat",
            USER + "/vulkan/save.dat",
            "mesa/notes",
            "data/save.bak",
        ]:
            f = self.root / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(name.encode())

    def save(self):
        return cache.save(self.store, self.src, self.key)

    def load(self):
        return cache.load(self.store, self.dst, self.key)

    def test_only_graphics_survive(self):
        self.assertEqual(self.save(), 3)
        self.assertEqual(self.load(), dict(mesa=1, shaders=1, pipelines=1))
        root = self.dst / "graphics"
        files = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
        self.assertEqual(files, {p: p.encode() for p in [MESA, SHADER, PIPE]})

    def test_namespace(self):
        for token in [*PINS, "lab driver", "12\n", "1234"]:
            modified = identity().replace(
                token.encode(),
                (b"b" if token[0] != "b" else b"c") + token.encode()[1:],
                1,
            )
            if token == "12\n":
                modified = identity().replace(b"driver=12", b"driver=13")
            if token == "1234":
                modified = identity().replace(b"cache_uuid=12", b"cache_uuid=ff")
            self.assertNotEqual(modified, identity())
            self.assertNotEqual(cache.key_for(modified), self.key)

    def test_missing_identity(self):
        for raw in (
            b"",
            identity().split(b"cache_uuid")[0],
            identity().replace(b"1234" * 8, b"0" * 32),
        ):
            with self.assertRaises(ValueError):
                cache.key_for(raw)

    def test_link_does_not_leave_snapshot(self):
        f = self.root / MESA
        f.unlink()
        f.symlink_to(self.root / SHADER)
        with self.assertRaises(ValueError):
            self.save()
        self.assertFalse(list(self.store.iterdir()))

    def test_hardlink(self):
        os.link(self.root / PIPE, self.src / "copy")
        with self.assertRaises(ValueError):
            self.save()

    def test_corruption_reverts_to_cold(self):
        self.save()
        data = self.blob.read_bytes()
        for damaged in (
            b"",
            data[:-25],
            data[:-1] + bytes([data[-1] ^ 1]),
            data + b"x",
        ):
            self.blob.write_bytes(damaged)
            with self.assertRaises(ValueError):
                self.load()
            self.assertFalse(list(self.dst.iterdir()))

    def test_no_escape_even_with_correct_digest(self):
        for raw in (
            b"/a",
            b"../a",
            b"data/godot/app_userdata/../vulkan/pipelines.1.cache",
            b"data/godot/app_userdata/game/settings.cfg",
            b"mesa//mesa_shader_cache/index",
        ):
            content = cache.MAGIC + self.key + struct.pack(">HI", len(raw), 1) + raw + b"t"
            self.blob.write_bytes(content + hashlib.sha256(content).digest())
            with self.assertRaises(ValueError):
                self.load()
            self.assertFalse(list(self.dst.iterdir()))

    def test_wrong_key_in_file(self):
        self.save()
        self.blob.write_bytes(self.blob.read_bytes().replace(self.key, bytes(32), 1))
        with self.assertRaises(ValueError):
            self.load()

    def test_disk_full_keeps_previous(self):
        self.save()
        previous = self.blob.read_bytes()
        (self.root / MESA).write_bytes(b"new")
        with patch("os.fsync", side_effect=OSError("full")), self.assertRaises(OSError):
            self.save()
        self.assertEqual(previous, self.blob.read_bytes())
        self.assertFalse((self.store / ".pending").exists())

    def test_max_bytes(self):
        with patch.object(cache, "MAX_BLOB", 50), self.assertRaises(ValueError):
            self.save()

    def test_max_files(self):
        with patch.object(cache, "MAX_FILES", 2), self.assertRaises(ValueError):
            self.save()

    def test_low_space(self):
        self.save()
        with patch.object(cache, "RESERVE", 1 << 60):
            for operation in (self.load, self.save):
                with self.assertRaises(ValueError):
                    operation()
        self.assertFalse(list(self.dst.iterdir()))

    def test_never_merge_homes(self):
        self.save()
        self.load()
        with self.assertRaises(ValueError):
            self.load()

    def test_rotates_only_cache_files(self):
        sentinel = self.store / "untouched.txt"
        sentinel.touch()
        for i in range(cache.SLOTS + 3):
            cache.save(self.store, self.src, hashlib.sha256(bytes([i])).digest())
            self.assertLessEqual(len(list(self.store.glob("*.bin"))), cache.SLOTS)
        self.assertTrue(sentinel.exists())


@unittest.skipUnless(os.name == "posix", "POSIX cache worker")
class CacheWrites(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.store = base / "store"
        self.store.mkdir()
        self.home = base / "home"
        self.file = self.home / "graphics/mesa/mesa_shader_cache_db/part0/mesa_cache.db"
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b"a" * 262160)
        self.key = hashlib.sha256(b"title").digest()
        self.entry = self.store / (self.key.hex() + ".bin")
        self.assertEqual(cache.save(self.store, self.home, self.key), 1)

    def test_identical_skips_payload_writes(self):
        stamp = self.entry.stat()
        with (
            patch("os.fsync", side_effect=AssertionError("unnecessary write")),
            patch.object(Path, "replace", side_effect=AssertionError("replaced")),
        ):
            self.assertEqual(cache.save(self.store, self.home, self.key), 1)
        self.assertEqual(self.entry.stat().st_mtime_ns, stamp.st_mtime_ns)
        self.assertEqual(self.entry.stat().st_ino, stamp.st_ino)

    def test_renew_oldest_only_if_reused(self):
        for letter in (b"a", b"b", b"c"):
            cache.save(self.store, self.home, hashlib.sha256(letter).digest())
        os.utime(self.entry, (1, 1))
        inode = self.entry.stat().st_ino
        cache.save(self.store, self.home, self.key)
        cache.save(self.store, self.home, hashlib.sha256(b"d").digest())
        self.assertEqual(inode, self.entry.stat().st_ino)

    def test_actual_content_change_same_length(self):
        self.file.write_bytes(b"a" * 262159 + b"b")
        cache.save(self.store, self.home, self.key)
        out = self.home.parent / "out"
        out.mkdir()
        cache.load(self.store, out, self.key)
        self.assertEqual(
            (out / self.file.relative_to(self.home)).read_bytes(),
            self.file.read_bytes(),
        )

    def test_damaged_entry_with_right_trailer_is_not_a_hit(self):
        saved = self.entry.read_bytes()
        self.entry.write_bytes(saved[:220] + b"x" + saved[221:])
        cache.save(self.store, self.home, self.key)
        self.assertEqual(self.entry.read_bytes(), saved)
        self.entry.write_bytes(saved + b"x")
        cache.save(self.store, self.home, self.key)
        self.assertEqual(self.entry.read_bytes(), saved)

    def test_ignored_files_do_not_dirty_graphics(self):
        (self.home / "graphics/user-save").write_text("progress")
        with patch("os.fsync", side_effect=AssertionError("unnecessary rewrite")):
            self.assertEqual(cache.save(self.store, self.home, self.key), 1)

    def test_different_package_is_cold(self):
        other = self.home.parent / "empty"
        other.mkdir()
        with self.assertRaises(FileNotFoundError):
            cache.load(self.store, other, hashlib.sha256(b"other").digest())
        self.assertFalse((other / "graphics").exists())


@unittest.skipUnless(os.name == "posix", "the worker uses POSIX locks")
class Worker(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.store = base / "store"
        self.store.mkdir(mode=0o700)
        self.home = base / "a"
        self.home.mkdir(mode=0o700)
        self.empty = base / "b"
        self.empty.mkdir(mode=0o700)
        self.shader = self.home / "graphics" / SHADER
        self.shader.parent.mkdir(parents=True)
        self.shader.write_bytes(b"compiled")
        self.profile = base / "identity"
        self.profile.write_bytes(identity())

    def worker(self, code, action, home, *flags):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(TOOL / "shader_cache.py"),
                action,
                str(home),
                str(self.profile),
                "--store",
                str(self.store),
                *flags,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        self.assertNotIn("Traceback", result.stderr)

    def test_rejected_run_does_not_create_cache(self):
        for flags in (
            [],
            ["--gpu-ok"],
            ["--exit-code", "0"],
            ["--exit-code", "91", "--gpu-ok"],
        ):
            self.worker(2, "save", self.home, *flags)
        self.assertEqual(list(self.store.iterdir()), [])

    def test_clean_exit_and_distinct_home(self):
        if os.geteuid() == 0:
            self.worker(2, "save", self.home, "--exit-code", "0", "--gpu-ok")
            self.assertEqual(list(self.store.iterdir()), [])
            return
        self.worker(2, "load", self.empty)
        self.assertFalse((self.empty / "graphics").exists())
        self.worker(0, "save", self.home, "--exit-code", "0", "--gpu-ok")
        self.worker(0, "load", self.empty)
        self.assertEqual((self.empty / "graphics" / SHADER).read_bytes(), b"compiled")
        self.shader.write_bytes(b"faulted")
        self.worker(2, "save", self.home, "--exit-code", "91", "--gpu-ok")
        other = self.home.parent / "c"
        other.mkdir(mode=0o700)
        self.worker(0, "load", other)
        self.assertEqual((other / "graphics" / SHADER).read_bytes(), b"compiled")

    def test_store_outside_home_and_no_links(self):
        original = self.store
        for target in (self.home, self.home / "graphics", self.home.parent):
            self.store = target
            self.worker(2, "save", self.home, "--exit-code", "0", "--gpu-ok")
            self.assertFalse((target / "vulkan-v1").exists())
        self.store = original
        (self.store / "vulkan-v1").symlink_to(self.empty, target_is_directory=True)
        self.worker(2, "save", self.home, "--exit-code", "0", "--gpu-ok")
        self.assertEqual(list(self.empty.iterdir()), [])

    def test_concurrent_access_skips_the_store(self):
        import fcntl

        target = self.store / "vulkan-v1"
        target.mkdir(mode=0o700)
        fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.worker(2, "save", self.home, "--exit-code", "0", "--gpu-ok")
        finally:
            os.close(fd)
        self.assertEqual(list(target.iterdir()), [])
