"""scripts/equivalence.py tells a tree from an altered one.

The check that code was moved without changing it is worth what it can
see. Here the services of this checkout are copied twice and one copy is
altered on purpose, one small thing at a time: each alteration must be
reported, and the unaltered copy and a plain move must not. A move that
forgets its import is run as well, through the code that uses what
moved, to show the failure the check stands for."""
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "scripts" / "equivalence.py"


def copy_of_the_services(tree):
    for service in ("mun-launchd", "mun-cardd"):
        (tree / "services" / service).mkdir(parents=True)
        for module in (ROOT / "services" / service).glob("*.py"):
            shutil.copy(module, tree / "services" / service / module.name)
    # What the card service imports from outside its directory.
    shutil.copytree(ROOT / "tools" / "mun-card", tree / "tools" / "mun-card",
                    ignore=shutil.ignore_patterns("__pycache__", "tests"))
    return tree


class Altering(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.after = copy_of_the_services(self.tmp / "after")

    def alter(self, old, new, service="mun-launchd"):
        """Replace `old`, which one module of the service holds once, in the copy."""
        holders = [path for path in (self.after / "services" / service).glob("*.py")
                   if old in path.read_text(encoding="utf-8")]
        self.assertEqual(len(holders), 1, f"{old!r} is in {[p.name for p in holders]}")
        text = holders[0].read_text(encoding="utf-8")
        self.assertEqual(text.count(old), 1, old)
        holders[0].write_text(text.replace(old, new), encoding="utf-8")
        return holders[0]


class AlteredTree(Altering):
    def setUp(self):
        super().setUp()
        self.before = copy_of_the_services(self.tmp / "before")

    def check(self, *options):
        done = subprocess.run([sys.executable, "-B", str(CHECKER), str(self.before), str(self.after), *options],
                              capture_output=True, text=True)
        self.assertIn(done.returncode, (0, 1), done.stderr)
        return done.returncode, done.stdout

    def refused(self, *options):
        """The run the checker does not start, and why."""
        done = subprocess.run([sys.executable, "-B", str(CHECKER), str(self.before), str(self.after), *options],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        return done.stderr

    def move_write_all(self, importing="from moved import _write_all\n", head="import os\n\n\n"):
        """Take `_write_all` out of the launcher's module that defines it
        into moved.py; `importing` is what that module gets in its place,
        and `head` what moved.py starts with (`{home}` is the module it
        left). The name of the module's file is returned."""
        (home,) = [path for path in (self.after / "services/mun-launchd").glob("*.py")
                   if "\ndef _write_all(" in path.read_text(encoding="utf-8")]
        text = home.read_text(encoding="utf-8")
        start = text.index("def _write_all(")
        end = text.find("\n\n\n", start)
        end = len(text) if end < 0 else end + 3
        moved = text[start:end]
        self.assertIn("os.write(", moved)
        (self.after / "services/mun-launchd/moved.py").write_text(head.replace("{home}", home.stem) + moved, encoding="utf-8")
        first = text.index("\nfrom ") + 1                # its first import of names
        home.write_text(text[:first] + importing + text[first:start] + text[end:], encoding="utf-8")
        return home.name

    def keep_synced(self):
        """Run, in the altered copy, a method that uses what moved: the
        launcher's own code writing a payload. (exit status, what it left, stderr)"""
        done = subprocess.run([sys.executable, "-I", "-B", "-c", """import sys, tempfile
sys.path.insert(0, sys.argv[1])
import launchd
from pathlib import Path
from types import SimpleNamespace
with tempfile.TemporaryDirectory() as tmp:
    launchd.DirectorySync._keep_synced(SimpleNamespace(sync_dir=Path(tmp)), b"kept bytes")
    print(sorted(path.read_bytes() for path in Path(tmp).iterdir()))
""", str(self.after / "services/mun-launchd")], capture_output=True, text=True)
        return done.returncode, done.stdout.strip(), done.stderr

    def assert_reported(self, case, *options):
        code, said = self.check(*options)
        self.assertEqual(code, 1, said)
        self.assertIn(f"{case}: DIFFERENT", said)
        return said

    def test_an_unaltered_copy_is_the_same(self):
        code, said = self.check()
        self.assertEqual(code, 0, said)
        self.assertNotIn("DIFFERENT", said)
        self.assertNotIn("so before too", said, "the services as they are have no name fault to carry")
        for case in ("names:mun-launchd", "names:mun-cardd", "display_hold", "card_wire", "card_link"):
            self.assertIn(f"{case}: the same", said)

    def test_a_plain_move_is_the_same(self):
        # A function taken out of a module of the launcher into a module of
        # its own and imported back under its name: what a move is.
        self.move_write_all()
        code, said = self.check()
        self.assertEqual(code, 0, said)
        self.assertNotIn("DIFFERENT", said)
        modules = len(list((ROOT / "services/mun-launchd").glob("*.py"))) + 1
        self.assertIn(f"names:mun-launchd: the same ({modules} modules)", said)
        self.assertIn("display_hold: the same", said)
        self.assertEqual(self.keep_synced()[:2], (0, "[b'kept bytes']"), "and its user still writes")

    def test_a_move_that_forgot_its_import(self):
        # Every definition is where it was or where it went, unchanged: the
        # definitions see nothing. The launcher's own code fails at the call.
        home = self.move_write_all(importing="")
        code, said = self.check()
        self.assertEqual(code, 1, said)
        self.assertIn("definitions:mun-launchd: the same", said)
        self.assertIn(f"names:mun-launchd: DIFFERENT: {home}: _write_all is used in", said)
        self.assertIn("DirectorySync._keep_synced", said, "and says where")
        self.assertIn("names:mun-cardd: the same", said)
        code, _, failure = self.keep_synced()
        self.assertEqual(code, 1)
        self.assertIn("NameError: name '_write_all' is not defined", failure)

    def test_a_moved_module_that_forgot_what_it_uses(self):
        self.move_write_all(head="")
        said = self.assert_reported("names:mun-launchd", "--case", "names:mun-launchd")
        self.assertIn("moved.py: os is used in _write_all and bound nowhere in the module", said)
        self.assertIn("NameError: name 'os' is not defined", self.keep_synced()[2])

    def test_an_import_of_a_name_its_module_does_not_have(self):
        home = self.move_write_all(importing="from moved import _write_all, _write_some\n")
        said = self.assert_reported("names:mun-launchd", "--case", "names:mun-launchd")
        self.assertIn(f"{home}: imports _write_some from moved.py, which does not bind it", said)
        self.assertIn("launchd.py cannot be imported: ImportError", said, "the service, whichever of its modules asked")

    def test_modules_that_import_each_other(self):
        home = self.move_write_all(head="import os\n\nimport {home}  # noqa: F401\n\n\n")
        said = self.assert_reported("names:mun-launchd", "--case", "names:mun-launchd")
        self.assertIn(f"imports go round: {home} -> moved.py -> {home}", said)

    def test_names_a_module_binds_in_other_ways_are_bound(self):
        # Bound by `global` in a function, by an import under another name,
        # by a loop: none is a fault. A name only a function binds is not
        # the module's, and using it elsewhere is one.
        (self.after / "services/mun-launchd/extra.py").write_text(
            "import os as system\n\n\ndef start():\n    global started\n    started = system.getpid()\n\n\n"
            "def ask():\n    return started, [n for n in range(3)], len(NAMES)\n\n\n"
            "for NAME in ('a', 'b'):\n    pass\nNAMES = [NAME]\n", encoding="utf-8")
        code, said = self.check("--case", "names:mun-launchd")
        self.assertEqual(code, 0, said)
        (self.after / "services/mun-launchd/extra.py").write_text(
            "def start():\n    started = 1\n    return started\n\n\ndef ask():\n    return started\n", encoding="utf-8")
        said = self.assert_reported("names:mun-launchd", "--case", "names:mun-launchd")
        self.assertIn("extra.py: started is used in ask and bound nowhere in the module", said)

    def test_a_fault_the_tree_had_before_is_shown_and_is_not_the_change(self):
        for tree in (self.before, self.after):
            (tree / "services/mun-cardd/old.py").write_text("def ask():\n    return missing\n", encoding="utf-8")
        code, said = self.check("--case", "names:mun-cardd")
        self.assertEqual(code, 0, said)
        self.assertIn("names:mun-cardd: so before too: old.py: missing is used in ask", said)

    def test_the_order_of_two_calls(self):
        self.alter("(DRM_RMFB, self.fb), (DRM_DESTROY_DUMB, self.handle)", "(DRM_DESTROY_DUMB, self.handle), (DRM_RMFB, self.fb)")
        said = self.assert_reported("display_hold", "--case", "display_hold")
        self.assertIn("/calls", said)

    def test_a_descriptor_left_open(self):
        self.alter("self.closer(self.holder)", "pass")
        self.assertIn("left open", self.assert_reported("display_hold", "--case", "display_hold"))

    def test_mastership_kept(self):
        holder = self.alter("""                try:
                    self.ioctl(self.holder, DRM_DROP_MASTER)
                except OSError as exc:
                    kept = exc""", "                pass")
        self.assertIn("DRM_SETCRTC", holder.read_text(encoding="utf-8"))
        self.assert_reported("display_hold", "--case", "display_hold")

    def test_the_flags_of_an_open(self):
        self.alter("self.opener(self.device, os.O_RDWR | os.O_CLOEXEC)", "self.opener(self.device, os.O_RDWR)")
        self.assert_reported("display_hold", "--case", "display_hold")

    def test_a_line_only_a_failure_logs(self):
        # Seen only because every call is made to fail in turn.
        self.alter("cannot free the black buffer", "could not free the black buffer")
        said = self.assert_reported("display_hold", "--case", "display_hold")
        self.assertIn("/log", said)
        self.assertNotIn("ordinary", said, "the ordinary runs never log it")

    def test_an_exception_no_longer_caught(self):
        self.alter("""        try:
            self.closer(self.holder)
        except OSError:
            pass""", "        self.closer(self.holder)")
        self.assertIn("raised", self.assert_reported("display_hold", "--case", "display_hold"))

    def test_a_constant_changed_is_a_definition_changed(self):
        self.alter("SAVE_TIMEOUT = 20.0", "SAVE_TIMEOUT = 21.0")
        said = self.assert_reported("definitions:mun-launchd")
        self.assertIn("SAVE_TIMEOUT: its definition differs", said)
        self.assertIn("definitions:mun-cardd: the same", said)
        self.assertIn("card_link: DIFFERENT: /limits/SAVE_TIMEOUT: 20.0 before, 21.0 after", said, "what it does differs too")
        # Declared, it is shown and does not fail as a definition; declaring
        # it is not a way to pass anything else, nor something that did not
        # change, nor what the code does with it.
        definitions = ("--case", "definitions:mun-launchd", "--case", "definitions:mun-cardd")
        code, said = self.check("--changed", "SAVE_TIMEOUT", *definitions)
        self.assertEqual(code, 0, said)
        self.assertIn("declared difference: SAVE_TIMEOUT", said)
        code, said = self.check("--changed", "SAVE_TIMEOUT")
        self.assertEqual(code, 1, said)
        self.assertIn("card_link: DIFFERENT", said)
        self.alter("READ_ONLY_RETRY = ", "READ_ONLY_RETRY = 1 + ", service="mun-cardd")
        code, said = self.check("--changed", "SAVE_TIMEOUT", *definitions)
        self.assertEqual(code, 1, said)
        self.assertIn("READ_ONLY_RETRY: its definition differs", said)

    def test_declaring_a_change_that_is_not_one_fails(self):
        code, said = self.check("--changed", "SAVE_TIMEOUT")
        self.assertEqual(code, 1, said)
        self.assertIn("--changed mun-launchd:SAVE_TIMEOUT: DIFFERENT: declared as changed, and it is not", said)
        self.assertIn("no definition of that name", self.refused("--changed", "NoSuchName"))
        self.assertIn("no service 'mun-shell'", self.refused("--changed", "mun-shell:main"))
        self.assertIn("no definition of that name in mun-cardd", self.refused("--changed", "mun-cardd:SAVE_TIMEOUT"))

    def test_a_name_both_services_define_is_declared_for_one(self):
        # `main` is in the launcher and in the card service. Declared for
        # the one that changed, it passes; it never excuses the other.
        self.alter("def main(argv=None) -> int:", "def main(argv=None) -> int:\n    pass")
        self.assertIn("say which: mun-launchd:main or mun-cardd:main", self.refused("--changed", "main"))
        code, said = self.check("--changed", "mun-launchd:main")
        self.assertEqual(code, 0, said)
        self.assertIn("definitions:mun-launchd: declared difference: main", said)
        self.assertIn("definitions:mun-cardd: the same", said)
        code, said = self.check("--changed", "mun-cardd:main")
        self.assertEqual(code, 1, said)
        self.assertIn("definitions:mun-launchd: DIFFERENT: main: its definition differs", said)
        self.assertIn("--changed mun-cardd:main: DIFFERENT: declared as changed, and it is not", said)
        # Both changed, one declared: the other is still a difference.
        self.alter("def main(argv=None) -> int:", "def main(argv=None) -> int:\n    pass", service="mun-cardd")
        code, said = self.check("--changed", "mun-launchd:main")
        self.assertEqual(code, 1, said)
        self.assertIn("definitions:mun-cardd: DIFFERENT: main: its definition differs", said)

    def test_a_name_lost_added_or_defined_twice(self):
        self.alter("def saves_place(", "def saves_place_renamed(")
        said = self.assert_reported("definitions:mun-launchd", "--case", "definitions:mun-launchd")
        self.assertIn("saves_place: defined in launchd.py before, nowhere after", said)
        self.assertIn("saves_place_renamed: new in launchd.py", said)
        shutil.copy(self.before / "services/mun-launchd/launchd.py", self.after / "services/mun-launchd/launchd.py")
        (self.after / "services/mun-launchd/copy.py").write_text("SAVE_TIMEOUT = 20.0\n", encoding="utf-8")
        said = self.assert_reported("definitions:mun-launchd", "--case", "definitions:mun-launchd")
        self.assertIn("SAVE_TIMEOUT: defined 1 time(s) before (card_link.py), 2 after (card_link.py, copy.py)", said)

    def test_a_name_added_or_removed_on_purpose_is_declared_like_a_change(self):
        self.alter("def saves_place(", "def saves_place_renamed(")
        code, said = self.check("--case", "definitions:mun-launchd", "--changed", "saves_place", "--changed", "saves_place_renamed")
        self.assertEqual(code, 0, said)
        self.assertIn("declared difference: saves_place: defined in launchd.py before, nowhere after", said)
        self.assertIn("declared difference: saves_place_renamed: new in launchd.py", said)
        code, said = self.check("--case", "definitions:mun-launchd", "--changed", "saves_place")
        self.assertEqual(code, 1, said)
        self.assertIn("DIFFERENT: saves_place_renamed: new in launchd.py", said)

    def test_a_body_changed_inside_a_class_is_a_definition_changed(self):
        self.alter("if self.holder is None:\n            return\n        for request, value in",
                   "if self.holder is None:\n            return None\n        for request, value in")
        said = self.assert_reported("definitions:mun-launchd", "--case", "definitions:mun-launchd")
        self.assertIn("DisplayHold: its definition differs", said)


class RunFromElsewhere(AlteredTree):
    """The checker finds its own cases, whatever directory it is run from
    and whatever that directory holds: an observation runs in an
    interpreter that looks nowhere by itself (`-I`)."""

    def setUp(self):
        super().setUp()
        # A directory with modules of the same names, which must not be the ones used.
        self.elsewhere = self.tmp / "elsewhere"
        (self.elsewhere / "equivalence_cases").mkdir(parents=True)
        for name in ("equivalence_cases/__init__.py", "equivalence.py", "launchd.py", "display_hold.py"):
            (self.elsewhere / name).write_text("raise SystemExit('the module of the working directory was imported')\n")

    def run_there(self, *options, isolated=True):
        return subprocess.run([sys.executable, *(["-I"] if isolated else []), "-B", str(CHECKER), *options],
                              capture_output=True, text=True, cwd=self.elsewhere,
                              env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(self.elsewhere)})

    def test_every_case_from_another_directory(self):
        for isolated in (True, False):
            with self.subTest(isolated=isolated):
                done = self.run_there(str(self.before), str(self.after), isolated=isolated)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertNotIn("DIFFERENT", done.stdout)
                for case in ("definitions:mun-launchd", "names:mun-cardd", "display_hold", "card_wire", "card_link",
                             "card_saves", "save_units", "directory_saves"):
                    self.assertIn(f"{case}: the same", done.stdout)

    def test_an_alteration_is_still_seen_from_there(self):
        self.alter("os.O_RDWR | os.O_CLOEXEC", "os.O_RDONLY | os.O_CLOEXEC")
        done = self.run_there(str(self.before), str(self.after), "--case", "display_hold")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("display_hold: DIFFERENT", done.stdout)

    def test_every_case_module_is_a_case_that_runs(self):
        spec = importlib.util.spec_from_file_location("equivalence", CHECKER)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        modules = sorted(path.stem for path in (ROOT / "scripts" / "equivalence_cases").glob("*.py") if path.stem != "__init__")
        self.assertTrue(set(modules) <= set(checker.BEHAVIOUR), "a case module no case runs")
        for case in checker.BEHAVIOUR:
            done = self.run_there("--observe", case, "--tree", str(self.after))
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(done.stdout.startswith("{"), done.stdout[:80])


class AlteredBehaviour(Altering):
    """One behaviour case: this checkout observed once, then a copy with
    one small thing altered at a time, each of which the observation must
    tell from it."""
    CASE = ""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("equivalence", CHECKER)
        cls.checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.checker)
        cls.reference = cls.checker.observed(cls.CASE, ROOT)

    def differences(self):
        return "\n".join(self.checker.differences(self.reference, self.checker.observed(self.CASE, self.after)))

    def assert_seen_in(self, scene):
        found = self.differences()
        self.assertIn(f"/{scene}", found, found[:2000] or "nothing differs")
        return found

    def each_seen(self, alterations):
        """Each alteration made alone in the copy, and seen in its scene."""
        for told, (old, new, scene) in alterations.items():
            with self.subTest(told):
                holder = self.alter(old, new)
                try:
                    found = self.differences()
                finally:
                    # From the original: the altered text may also be elsewhere in the module.
                    holder.write_text((ROOT / holder.relative_to(self.after)).read_text(encoding="utf-8"), encoding="utf-8")
                self.assertIn(f"/{scene}", found, found[:1500] or "nothing differs")


class AlteredCardSockets(AlteredBehaviour):
    """The card service's two sockets, observed through the servers the
    service's `main` makes."""
    CASE = "card_wire"

    def test_the_copy_as_it_is(self):
        self.assertEqual(self.differences(), "")
        scenes = [name for name, seen in self.reference.items() if isinstance(seen, dict) and "seen" in seen]
        self.assertEqual(len(scenes), 13)
        for name in scenes:
            # A scene that failed in the script itself would compare equal too.
            raised = [entry for entry in self.reference[name]["seen"] if entry[0] == "raised"]
            self.assertEqual(raised, [["raised", "RuntimeError", "the control socket is not listening"]]
                             if name.startswith("answers to a launcher") else [], name)

    def test_a_line_at_the_limit_and_not_ended_let_through(self):
        self.alter("too_long = len(buffer) >= CONTROL_LINE_MAX_BYTES if", "too_long = len(buffer) > CONTROL_LINE_MAX_BYTES if", "mun-cardd")
        self.assert_seen_in("a request line at its limit")

    def test_the_oldest_of_equals_dropped_in_place_of_the_newest(self):
        self.alter("max(reversed(list(self.pending)), key=", "max(list(self.pending), key=", "mun-cardd")
        found = self.assert_seen_in("more connections than are kept")
        self.assertIn("/all clients together leave too much unread/", found)

    def test_the_kernels_count_of_unread_bytes_ignored(self):
        self.alter("behind = self.outbox.most_behind() or self._behind_in_kernel()", "behind = self.outbox.most_behind()", "mun-cardd")
        self.assert_seen_in("more connections than are kept")

    def test_a_character_that_cannot_be_written_dropped_from_a_frame(self):
        self.alter('data = (json.dumps(_without_cover(message), ensure_ascii=False) + "\\n").encode("utf-8", "replace")',
                   'data = (json.dumps(_without_cover(message), ensure_ascii=False) + "\\n").encode("utf-8", "ignore")', "mun-cardd")
        self.assert_seen_in("frames at the limit of a line")

    def test_a_frame_one_byte_over_sent(self):
        self.alter("        if len(data) > MAX_FRAME_BYTES:\n            # Nothing the service tells",
                   "        if len(data) > MAX_FRAME_BYTES + 1:\n            # Nothing the service tells", "mun-cardd")
        self.assert_seen_in("frames at the limit of a line")

    def test_a_release_nobody_waits_for_not_told_to_the_manager(self):
        self.alter("            self.manager.release_abandoned(reply)", "            pass", "mun-cardd")
        self.assert_seen_in("every kind of request, and the launcher going")

    def test_a_failure_of_the_manager_answered_as_another_kind(self):
        self.alter('{"type": self.REPLIES.get(str(kind), "error"), "session": request.get("session"), "ok": False,',
                   '{"type": "error", "session": request.get("session"), "ok": False,', "mun-cardd")
        self.assert_seen_in("every kind of request, and the launcher going")

    def test_an_answer_too_long_left_unanswered(self):
        self.alter("""            frame = encode_frame({"type": message.get("type"), "session": message.get("session"), "ok": False,
                                  "error": {"code": "internal_error", "message": "Fallo interno del servicio de tarjetas"}}, self.log)""",
                   "            return", "mun-cardd")
        self.assert_seen_in("answers to a launcher that is slow, or gone")

    def test_the_control_socket_readable_by_its_group(self):
        self.alter("os.chmod(self.path, 0o600)", "os.chmod(self.path, 0o640)", "mun-cardd")
        self.assert_seen_in("the sockets as files, and one exchange over each")

    def test_a_line_of_the_journal(self):
        self.alter('log(f"refusing a connection: {len(self.clients)} clients already read card events")',
                   'log(f"refusing a connection: {len(self.clients)} clients")', "mun-cardd")
        self.assertIn("/more connections than are kept/log", self.differences())

    def test_a_server_given_another_journal_than_the_services(self):
        # The service's journal writes what UTF-8 cannot carry as "?"; a
        # server handed another one does not, and each has a scene for it.
        self.alter("server = Server(Path(args.socket), SOCKET_GROUP, log=log)",
                   "server = Server(Path(args.socket), SOCKET_GROUP, log=print)", "mun-cardd")
        found = self.assert_seen_in("frames at the limit of a line/log")
        self.assertNotIn("answers to a launcher", found)
        self.alter("control = ControlServer(CONTROL_SOCKET_PATH, manager, log=log)",
                   "control = ControlServer(CONTROL_SOCKET_PATH, manager, log=print)", "mun-cardd")
        self.assert_seen_in("answers to a launcher that is slow, or gone/log")

    def test_a_server_main_can_no_longer_make(self):
        self.alter("control = ControlServer(CONTROL_SOCKET_PATH, manager, log=log)",
                   "control = ControlServer(CONTROL_SOCKET_PATH, manager)", "mun-cardd")
        found = self.assert_seen_in("every kind of request, and the launcher going/seen")
        self.assertIn("missing 1 required keyword-only argument: 'log'", found)
        self.assertNotIn("/a client is told the state", found, "the public server is made as before")

    def test_a_client_that_went_kept(self):
        self.alter("""            if conn.recv(4096) == b"":
                raise OSError("closed")""", "            conn.recv(4096)", "mun-cardd")
        self.assert_seen_in("a client that reads slowly, stops, or goes")


class AlteredCardSaves(AlteredBehaviour):
    """The files of a save: written, kept as the previous copy, read back,
    and the launcher's payload read, with every call in its order."""
    CASE = "card_saves"
    SECOND = "write, an object save: the second keeps the first as the previous copy"

    def altered(self, old, new):
        self.alter(old, new, "mun-cardd")
        return self.differences()

    def test_the_copy_as_it_is(self):
        self.assertEqual(self.differences(), "")
        # The scenes did what they are named for, on this checkout at least.
        seen = self.reference
        steps = [entry[0] for entry in seen[self.SECOND]["calls"]]
        self.assertEqual(seen[self.SECOND]["returned"]["ok"], True)
        self.assertEqual((steps[0], steps[-1], steps.count("fsync")), ("remount", "remount", 2))
        self.assertLess(steps.index("fsync"), steps.index("link"), "the new save is safe before the old one gets a second name")
        self.assertEqual(steps[-3:-1], ["fsync", "close"], "the directory is synced after the rename")
        refused = {name: record for name, record in seen.items() if name.startswith("write refused at call")}
        self.assertGreater(len(refused), 40)
        for name, record in refused.items():
            self.assertNotIn("raised", record, name)
            self.assertEqual(record["writable afterwards"], False, name)
            self.assertNotIn("save.json.tmp", [entry[0].rsplit("/", 1)[-1] for entry in record["left"]], name)
        self.assertEqual(seen["read back: an object save: the current one missing, the previous handed out and marked"]
                         ["returned"]["recovered"], True)
        self.assertEqual(seen["payload: as the launcher leaves it"]["home"]["there once made again"], {"returned": False})
        self.assertEqual(seen["payload: as the launcher leaves it"]["home"]["there with another in its place"], {"returned": False})
        self.assertEqual(seen["payload: as the launcher leaves it"]["home"]["there once back in its place"], {"returned": True})
        self.assertEqual(seen["environment: the laboratory's pause"], {"status": 0, "pause": "0.125", "error": []})

    def test_the_new_save_not_synced_before_it_replaces_the_old(self):
        found = self.altered("""                written += os.write(fd, data[written:])
            os.fsync(fd)""", """                written += os.write(fd, data[written:])""")
        self.assertIn(f"/{self.SECOND}/calls", found)

    def test_the_directory_not_synced_after_the_rename(self):
        found = self.altered("""        os.replace("save.json.tmp", "save.json", src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        os.fsync(dir_fd)""", """        os.replace("save.json.tmp", "save.json", src_dir_fd=dir_fd, dst_dir_fd=dir_fd)""")
        self.assertIn(f"/{self.SECOND}/calls", found)

    def test_the_old_save_renamed_away_before_the_new_one_is_in_place(self):
        found = self.altered("""os.link("save.json", keep_as + ".tmp", src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False)""",
                             """os.replace("save.json", keep_as + ".tmp", src_dir_fd=dir_fd, dst_dir_fd=dir_fd)""")
        self.assertIn(f"/{self.SECOND}/calls", found)
        self.assertIn("/write refused at call", found, "and a failure after it leaves another card behind")

    def test_the_temporary_file_opened_over_what_is_there(self):
        found = self.altered("""os.open("save.json.tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=dir_fd)""",
                             """os.open("save.json.tmp", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=dir_fd)""")
        self.assertIn(f"/{self.SECOND}/calls", found)

    def test_a_damaged_save_made_the_previous_copy(self):
        found = self.altered("""keep_as = "save.json.prev" if (statmod.S_ISREG(st.st_mode) and _is_envelope(current, limit, info)) \\""",
                             """keep_as = "save.json.prev" if statmod.S_ISREG(st.st_mode) \\""")
        self.assertIn("/write: the current save is not an envelope, and is kept aside", found)

    def test_the_card_not_asked_again_while_it_is_written(self):
        found = self.altered("""        if current_generation() != generation:
            raise CardError("card_removed", "La tarjeta se retiró mientras se guardaba")""", """        if False:
            raise CardError("card_removed", "La tarjeta se retiró mientras se guardaba")""")
        self.assertIn("/write: the card was taken out while the temporary file was written", found)

    def test_no_space_answered_as_another_failure(self):
        found = self.altered("if exc.errno == errno.ENOSPC:", "if exc.errno == errno.ENOENT:")
        self.assertIn("with ENOSPC/refused", found)

    def test_the_card_left_writable_after_a_save(self):
        found = self.altered("""        mounter.remount(card, rw=False)
        card.writable = False""", """        mounter.remount(card, rw=False)""")
        self.assertIn(f"/{self.SECOND}/writable afterwards", found)

    def test_the_laboratorys_pause_read_under_another_name(self):
        found = self.altered('os.environ.get("MUN_CARDD_SAVE_DELAY", "0")', 'os.environ.get("MUN_CARDD_SAVE_WAIT", "0")')
        self.assertIn("/environment: the laboratory's pause", found)

    def test_the_previous_save_handed_out_unmarked(self):
        found = self.altered("""    document["recovered_from"] = "save.json.prev"\n""", "")
        self.assertIn("/read back: an object save: the current one missing, the previous handed out and marked", found)

    def test_one_byte_more_read_than_the_bound(self):
        found = self.altered("""data = _read_regular(dir_fd, "save.json", limit + 1)   # one byte over""",
                             """data = _read_regular(dir_fd, "save.json", limit + 2)   # one byte over""")
        self.assertIn("/read back: an object save: the only save/calls", found)

    def test_the_copy_for_the_session_written_through_what_is_there(self):
        found = self.altered("""os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=work)""",
                             """os.O_WRONLY | os.O_CREAT | os.O_CLOEXEC, 0o600, dir_fd=work)""")
        self.assertIn("/read back: an object save: the only save/calls", found)

    def test_a_save_of_the_other_generation_handed_out(self):
        found = self.altered("unusable = data is None or other or (", "unusable = data is None or (")
        self.assertIn("/read back: the current one of the other generation, with none", found)

    def test_a_payload_that_is_not_the_launchers_read(self):
        found = self.altered("or st.st_uid != PAYLOAD_OWNER_UID or st.st_size != size", "or st.st_size != size")
        self.assertIn("/payload: not the launcher's file/read", found)

    def test_a_directory_made_again_taken_for_the_sessions(self):
        found = self.altered("and (named.st_dev, named.st_ino) == (held.st_dev, held.st_ino))", "and True)")
        self.assertIn("/payload: as the launcher leaves it/home/there with another in its place", found)

    def test_a_line_of_the_journal(self):
        found = self.altered("handing out save.json.prev as the recovered save", "handing out the previous save")
        self.assertIn("/log", found)


class AlteredCardLink(AlteredBehaviour):
    """The launcher asking the card service, and its two commands."""
    CASE = "card_link"

    def test_the_copy_as_it_is(self):
        self.assertEqual(self.differences(), "")
        asked = self.reference["a request and its answer"]
        # The scenes did what they are named for, on this checkout at least.
        self.assertEqual(asked["save: answered"][0]["ok"], True)
        self.assertEqual(asked["save: never answered"][0]["error"]["code"], "save_timeout")
        self.assertEqual(asked["save: nobody listens"][0]["error"]["code"], "save_failed")
        self.assertEqual(asked["stage: never answered"][0]["error"]["code"], "prepare_failed")
        self.assertEqual([entry[0] for entry in self.reference["the release command"].values()].count([0, [
            '{"type": "released", "serial": "NPT-a", "ok": true}']]), 3)
        self.assertEqual(len(asked), 4 * 4 + 17, "four outcomes for each kind of request, and the other scenes")

    def test_a_save_that_may_have_been_written_said_to_have_failed(self):
        self.alter('else "save_timeout" if sent else "save_failed"', 'else "save_failed"')
        found = self.assert_seen_in("a request and its answer/save: never answered")
        self.assertNotIn("stage: never answered", found)

    def test_the_wait_of_a_save_given_to_a_stage(self):
        self.alter('PREPARE_TIMEOUT if request.get("type") == "stage" else SAVE_TIMEOUT', 'SAVE_TIMEOUT')
        found = self.assert_seen_in("a request and its answer/stage: answered")
        self.assertNotIn("save: answered", found)

    def test_a_request_escaped_into_ascii(self):
        self.alter('sock.sendall((json.dumps(request, ensure_ascii=False) + "\\n").encode("utf-8", "replace"))',
                   'sock.sendall((json.dumps(request) + "\\n").encode("utf-8", "replace"))')
        found = self.assert_seen_in("a request and its answer/what is sent")
        self.assertIn("a large save", found)

    def test_the_last_answer_taken_for_the_first(self):
        self.alter("reply(answers[0] if answers else", "reply(answers[-1] if answers else")
        self.assert_seen_in("a request and its answer/two answers: the first")

    def test_no_thread_answered_as_a_save_unanswered(self):
        self.alter('code = "save_failed" if request.get("type") == "save" else "prepare_failed"',
                   'code = "save_timeout" if request.get("type") == "save" else "prepare_failed"')
        self.assert_seen_in("a request and its answer/no thread to ask on")

    def test_an_insertion_passed_on_whole(self):
        self.alter('asked["insertion"] = insertion[:64]', 'asked["insertion"] = insertion')
        found = self.assert_seen_in("what a release asks")
        self.assertIn("the release command/with its insertion", found)

    def test_a_release_refused_reported_as_done(self):
        self.alter('return 0 if message.get("ok") else 1', "return 0")
        self.assert_seen_in("the release command/not released")

    def test_the_release_command_given_another_wait(self):
        self.alter("sock.settimeout(SAVE_TIMEOUT + 5)", "sock.settimeout(SAVE_TIMEOUT + 6)")
        self.assert_seen_in("the release command/released")

    def test_a_field_dropped_from_the_card_records(self):
        self.alter('CARD_RECORD_FIELDS = ("slot", "serial", "state", "insertion", "active", "device")',
                   'CARD_RECORD_FIELDS = ("slot", "serial", "state", "insertion", "active")')
        self.assert_seen_in("the cards command/a snapshot")

    def test_a_snapshot_awaited_after_the_service_closed(self):
        self.alter("""                if not data:
                    print(json.dumps({"ok": False, "error": {"code": "no_snapshot", "message": "card service closed the connection"}}))
                    return 1""", """                if not data:
                    return 1""")
        self.assert_seen_in("the cards command/closed before a snapshot")


class AlteredSaveUnits(AlteredBehaviour):
    """What the launcher accepts as a card's directory saves and as one
    complete unit of them, and what a card's generation makes of a session."""
    CASE = "save_units"

    def test_the_copy_as_it_is(self):
        self.assertEqual(self.differences(), "")
        # The scenes did what they are named for, on this checkout at least
        # (docs/saves.md: the checks, the limits and the two generations).
        seen = self.reference
        self.assertEqual(seen["declaration: as declared"]["returned"]["units"], ["slot-*.sav", "thumb.bin"])
        self.assertEqual(seen["declaration: a card with no directory saves"], {"returned": None})
        refused = [name for name, record in seen.items() if name.startswith("declaration:") and "raised" in record]
        self.assertGreater(len(refused), 25)
        self.assertEqual({seen[name]["raised"] for name in refused}, {"ValueError"})
        for check in ("zlib", "zlib-xml"):
            self.assertIsNone(seen[f"{check}: 1000 bytes within a limit of 1000"]["returned"])
            self.assertIsNotNone(seen[f"{check}: 1001 bytes within a limit of 1000"]["returned"])
            for told in ("a stream without its last three bytes", "a stream and one byte more", "a gzip stream"):
                self.assertIsNotNone(seen[f"{check}: {told}"]["returned"], told)
        self.assertIsNone(seen["xml: two elements side by side"]["returned"])
        self.assertIsNone(seen["xml: ended by one NUL"]["returned"])
        for told in ("ended by two NULs", "cut short inside a tag", "a document type", "an entity declared", "Shift-JIS", "UTF-16"):
            self.assertIsNotNone(seen[f"xml: {told}"]["returned"], told)
        steps = [step for name, record in seen.items() for step, _ in record.get("steps", ()) if step[0] == "inflate"]
        self.assertGreater(len(steps), 100)
        self.assertEqual({step[2] for step in steps}, {1 << 20}, "every step of an inflation is bounded")
        self.assertEqual(seen["generation: no generation named"], {"returned": "earlier"})
        earlier = seen["environment: linux-arm64-v0, earlier, saved by its own request"]["returned"]
        mun = seen["environment: linux-arm64-v0, mun, saved by its own request"]["returned"]
        self.assertEqual((earlier["NEPTUNE_SAVE_SOCKET"], earlier["MUN_SAVE_SOCKET"]), (mun["MUN_SAVE_SOCKET"],) * 2)
        self.assertEqual([name for name in mun if name.startswith("NEPTUNE_")], [])

    def test_the_declaration(self):
        self.each_seen({
            "a ninth segment": ("SAVE_DIRECTORY_SEGMENTS = 8", "SAVE_DIRECTORY_SEGMENTS = 9", "declaration: nine segments"),
            "the directory above": (' or p in (".", "..") for p in segments', " for p in segments", "declaration: the directory above"),
            "a segment that only starts well": ("not _SEGMENT.fullmatch(p)", "not _SEGMENT.match(p)", "declaration: a directory with a space"),
            "a longer segment": ('_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,128}")', '_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,129}")',
                                 "declaration: a segment of 129 characters"),
            "a ninth unit": ("not 1 <= len(units) <= 8", "not 1 <= len(units) <= 9", "declaration: nine units"),
            "a longer unit": ('[A-Za-z0-9._*-]{1,64}', '[A-Za-z0-9._*-]{1,65}', "declaration: a unit of 65 characters"),
            "a check nobody knows": (" \\\n            or any(c not in UNIT_CHECKS for c in checks)", "", "declaration: a check nobody knows"),
            "a smaller size": ("not 1024 <= max_bytes", "not 1023 <= max_bytes", "declaration: 1023 bytes"),
            "a size over the ceiling": ("max_bytes <= DIRECTORY_SAVES_MAX_BYTES", "max_bytes <= DIRECTORY_SAVES_MAX_BYTES + 1",
                                        "declaration: one byte over the ceiling"),
            "the record's own lists": ('"units": list(units), "checks": list(checks)', '"units": units, "checks": checks',
                                       "declaration: as declared/its own lists"),
        })

    def test_the_checks(self):
        self.each_seen({
            "a step with no bound": ("inflater.decompress(pending, 1 << 20)", "inflater.decompress(pending)", "zlib: a document, deflated/steps"),
            "one byte less allowed": ("if total > limit:", "if total >= limit:", "zlib: 1000 bytes within a limit of 1000/returned"),
            "a document's own limit": ("limit = min(limit, XML_INFLATE_LIMIT)", "pass", "zlib-xml: 16777217 bytes within the widest limit"),
            "a stream cut short": ("        if not inflater.eof:\n            return \"el flujo zlib está incompleto (escritura a medias)\"\n", "",
                                   "zlib: a stream without its last three bytes/returned"),
            "data after the stream": ("        if inflater.unused_data:\n            return \"hay datos después del flujo zlib\"\n", "",
                                      "zlib: a stream and one byte more/returned"),
            "the last NUL": ('end = len(data) - 1 if data.endswith(b"\\0") else len(data)', "end = len(data)", "xml: ended by one NUL/returned"),
            "the byte order mark": ('start = 3 if data.startswith(b"\\xef\\xbb\\xbf") else 0', "start = 0", "xml: a byte order mark and a declaration"),
            "a document type": ('data.find(b"<!DOCTYPE", body, end) >= 0 or ', "", "xml: a document type/returned"),
            "a parser made another way": ('expat.ParserCreate(None, "}")', "expat.ParserCreate()", "xml: a document/steps"),
            "an encoding the parser cannot read": ("except (LookupError, ValueError) as exc:", "except LookupError as exc:", "xml: Shift-JIS/raised"),
            "one root only": ('b"<mun-unit>", view[body:end]', 'b"", view[body:end]', "xml: two elements side by side"),
        })

    def test_the_limits_and_the_generation(self):
        self.each_seen({
            "no ceiling on a unit": ("return min(INFLATE_LIMIT, INFLATE_FACTOR * max_bytes)", "return INFLATE_FACTOR * max_bytes",
                                     "limits: how far a unit may inflate, by what the card declared"),
            "a share of one limit": ("INFLATE_TOTAL_FACTOR * limit // max(units, 1)", "limit // max(units, 1)",
                                     "limits: the share of units checked together"),
            "a figure": ("\nINFLATE_LIMIT = 64 * 1024 * 1024", "\nINFLATE_LIMIT = 32 * 1024 * 1024", "limits: the figures/INFLATE_LIMIT"),
            "the files of a snapshot": ("MAX_UNIT_FILES = 64 ", "MAX_UNIT_FILES = 65 ", "limits: the figures/MAX_UNIT_FILES"),
            "a card that names no generation": ('return naming if isinstance(naming, str) and naming in SAVE_FORMATS else "earlier"',
                                                'return naming if isinstance(naming, str) and naming in SAVE_FORMATS else "mun"',
                                                "generation: no generation named"),
            "the format of a generation": ('"earlier": "neptune-save/1", "mun": "mun-save/1"', '"earlier": "mun-save/1", "mun": "mun-save/1"',
                                           "limits: the figures/SAVE_FORMATS"),
            "the earlier names of the environment": ('"earlier": ("MUN_", "NEPTUNE_")', '"earlier": ("MUN_",)',
                                                     "environment: linux-arm64-v0, earlier, saved by its own request"),
        })


UNIT_OF_THE_SCENES = "save-0000.sav"


class AlteredDirectorySaves(AlteredBehaviour):
    """The save directory of a session, from the save restored to what
    the player is told: one session played step by step."""
    CASE = "directory_saves"

    def last(self, scene):
        """What was recorded after the last step of a scene."""
        steps = sorted(name for name in self.reference if name.startswith(scene + ": "))
        self.assertTrue(steps, scene)
        return self.reference[steps[-1]]

    def next_session_finds(self, scene):
        """The units a game started from the card as the scene left it is given."""
        (step,) = [name for name in self.reference if name.startswith(scene + ": ") and name.endswith(" next session")]
        return self.reference[step]["returned"]["finds"]

    def codes(self, scene, reason="exited"):
        return [note["code"] for note in self.last(scene)["then"]["told"][reason]["notes"]]

    def test_the_copy_as_it_is(self):
        self.assertEqual(self.differences(), "")
        # The scenes did what they are named for, on this checkout at least
        # (docs/saves.md): what the next session finds, what is kept and
        # what the player is told.
        seen = self.reference
        self.assertGreater(len(seen), 2300)
        bound = seen["figures"]["returned"]["stale payloads"]
        finds = {scene: self.next_session_finds(scene) for scene in (
            "a first save, the same again, a newer one at the end", "doubt: never answered by the deadline",
            "adopted: the unanswered write, then back to the confirmed state", "left behind: payloads that stop midway",
            "beside the witness: an older payload refused, adopted, nothing changed",
            "beside the witness: a newer payload in flight, adopted, back to the other")}
        self.assertEqual([found["save-0000.sav"] for found in finds.values()], ["B", "B", "A", "D", "B", "C"])
        self.assertEqual(self.codes("a first save, the same again, a newer one at the end"), ["saved"])
        self.assertEqual(self.codes("doubt: never answered by the deadline"), ["save_unconfirmed", "saved_earlier"])
        self.assertEqual(self.codes("doubt: other contents refused after the unanswered write"), ["not_saved", "earlier_unconfirmed"])
        self.assertEqual(self.codes("doubt: the card taken out with changes not captured", "card_removed"), ["lost_after"])
        # A payload that could not be finished or removed: never more kept
        # than the bound, and none of them a write in doubt.
        for scene in ("left behind: halves that cannot be removed", "left behind: refused payloads that cannot be removed"):
            states = [record["then"] for name, record in sorted(seen.items()) if name.startswith(scene + ": ")]
            self.assertEqual(max(len(state["stale"]) for state in states), bound, scene)
            self.assertEqual(max(len(state["kept"]) for state in states), bound + 1, scene)
            self.assertEqual({(state["unanswered"], tuple(state["evidence"])) for state in states}, {(False, ())}, scene)
            self.assertEqual(self.codes(scene), ["saved"])
        self.assertEqual(self.codes("left behind: a launcher stopped while it prepared a payload"), ["not_saved"])
        # An older payload beside the witness: both stand, and the end is
        # unconfirmed unless the last contents are in neither.
        for older in ("an older payload refused", "an older payload confirmed", "a newer payload in flight"):
            scene = f"beside the witness: {older}, adopted"
            state = self.last(f"{scene}, nothing changed")["then"]
            self.assertEqual((len(state["evidence"]), len(state["may be on the card"]), state["card known"]), (2, 2, False), older)
            for end in ("nothing changed", "back to the other", "the card taken out"):
                self.assertEqual(self.codes(f"{scene}, {end}")[0], "save_unconfirmed", (older, end))
            self.assertEqual(self.codes(f"{scene}, contents in neither"), ["not_saved", "earlier_unconfirmed"], older)
            self.assertEqual((self.codes(f"{scene}, a write confirmed"), list(self.last(f"{scene}, a write confirmed")["then"]["kept"])),
                             (["saved"], ["synced.json"]), older)
        refused = [name for name, record in seen.items() if "raised" in record]
        self.assertEqual(sorted(name.split(": ")[1] for name in refused),
                         ["a file where the save directory was", "a link where the save directory was", "for the first record"])

    def test_the_scenes_of_a_unit_carried_and_of_all_that_is_kept(self):
        # On this checkout at least (docs/saves.md). Two units, the first
        # A and the second B on the card; the first is then written as B
        # and removed from the game's directory, and the second saved as C.
        first, second = UNIT_OF_THE_SCENES, "save-0001.sav"
        for told, units, codes in (
                # This launcher was told the card holds B: it carries it.
                ("a confirmed write not recorded, by the launcher that was told", "BC", ["saved"]),
                ("a confirmed write recorded at the next tick, adopted", "BC", ["saved"]),
                # One that only finds the files asks the card service, which says B.
                ("a confirmed write not recorded, adopted", "BC", ["saved"]),
                ("a confirmed write not recorded, adopted, every unit in place", "BC", ["saved"]),
                ("an unanswered write the card made", "BC", ["saved"]),
                ("an unanswered write the card made, adopted", "BC", ["saved"]),
                # The card holds B, and no copy of it can be read: nothing is
                # written over it, and C, which the card does not hold, is not saved.
                ("an unanswered write that cannot be read back, adopted", "BB", ["not_saved", "earlier_unconfirmed"]),
                # The second unit was only in the unanswered write, and is removed: it is not left out,
                # also when that write's payload can no longer be read: the launcher kept it.
                ("a unit only the unanswered write held", "CB", ["saved"]),
                ("a unit only the unanswered write held, its payload since unreadable", "CB", ["saved"]),
                # Carried where nothing differs: the second is B in the record and in the write in doubt.
                ("in doubt, a unit the record and the write agree on", "CB", ["saved"]),
                ("a write refused before writing leaves the record's unit", "AC", ["saved"])):
            scene = f"carried: {told}"
            self.assertEqual((self.next_session_finds(scene), self.codes(scene)), ({first: units[0], second: units[1]}, codes), told)
        # Every kind of file at once: never more than the bound beside the
        # record, and saved once the faults stop.
        most = self.reference["figures"]["returned"]["kept in all"]
        for scene in ("kept: a failed write, payloads refused that cannot be removed, adopted again and again",
                      "kept: the same, and no payload can be set aside"):
            states = [record["then"] for name, record in sorted(self.reference.items()) if name.startswith(scene + ": ")]
            self.assertEqual(max(len(set(state["kept"]) - {"synced.json"}) for state in states), most, scene)
            self.assertEqual((self.next_session_finds(scene), self.codes(scene), list(states[-1]["kept"])),
                             ({first: "A"}, ["saved"], ["synced.json"]), scene)

    def test_the_scenes_of_what_the_card_holds_when_asked(self):
        # On this checkout at least (docs/saves.md). A confirmed, then B
        # on the card with no answer; the launcher asks before its next save.
        for told, finds, codes in (
                ("answered, and the next save written over what the card holds", "C", ["saved"]),
                # Not answered: nothing is written over the card, and the
                # player is told what is known of the game's own progress.
                ("the question out of reach, back at the unanswered state", "B", ["save_unconfirmed", "saved_earlier"]),
                ("the question refused, other contents", "B", ["not_saved", "earlier_unconfirmed"]),
                ("the question unanswered by the deadline", "B", ["not_saved", "earlier_unconfirmed"]),
                # The fault goes: the next capture asks again and saves.
                ("the question refused, then answered at the last capture", "C", ["saved"]),
                ("refused as changed, asked again once, and written at the last capture", "C", ["saved"]),
                ("a write in doubt again after an answer", "D", ["saved"])):
            scene = f"asked: {told}"
            self.assertEqual((self.next_session_finds(scene)[UNIT_OF_THE_SCENES], self.codes(scene)), (finds, codes), told)
        error = self.last("asked: the question refused, other contents")["then"]["error"]
        self.assertEqual(error["code"], "card_unverified")

    def test_what_the_card_holds_when_asked(self):
        self.each_seen({
            'the capture not kept for the answer': (
                '            self.captured = (gen, found)\n',
                '            self.captured = None\n',
                'asked: answered, and the next save written over what the card holds'),
            'the answer not waited for': (
                '        if self._card_unknown():\n',
                '        if False:\n',
                'asked: answered, and the next save written over what the card holds'),
            'the save not made over what the card holds': (
                'self._write(snapshot, carried, gen, {name: mark.hex() for name, mark in on_card.items()})',
                'self._write(snapshot, carried, gen, {})',
                'asked: answered, and the next save written over what the card holds'),
            'a refusal as changed not asked again': (
                '                    self.card_known, self.on_card = False, None\n                    if not self.changed_again:',
                '                    if not self.changed_again:',
                'asked: refused as changed, asked again once, and written at the last capture'),
            'a refusal as changed asked again without end': (
                '                        self.changed_again = self.pending = True\n',
                '                        self.pending = True\n',
                'asked: refused as changed, asked again once, and written at the last capture'),
            'what was told kept after another write in doubt': (
                '        self.card_known, self.on_card = False, None\n        if self.unanswered_snapshots is not None',
                '        self.card_known = False\n        if self.unanswered_snapshots is not None',
                'asked: a write in doubt again after an answer'),
            'a question refused not told apart': (
                '            self.newer_refused = captured is not None and self._other_than_unanswered(captured[1])\n'
                '            self.log(',
                '            self.newer_refused = False\n            self.log(',
                'asked: the question refused, other contents'),
            'a question given up not told apart': (
                '            self.newer_refused = captured is not None and self._other_than_unanswered(captured[1])\n'
                '        if self.in_flight is not None:',
                '            self.newer_refused = False\n        if self.in_flight is not None:',
                'asked: the question unanswered by the deadline'),
            'the last capture not waiting for the answer': (
                '            if self.in_flight is not None or self.asking:\n',
                '            if self.in_flight is not None:\n',
                'asked: the question unanswered by the deadline'),
            'a question refused taken for a card that holds nothing': (
                '        marks = self._marks(units)\n',
                '        marks = self._marks(units) if outcome.get("ok") else {}\n',
                'asked: the question refused, other contents'),
        })

    def test_a_unit_carried_and_all_that_is_kept(self):
        self.each_seen({
            'a record that cannot be read taken for an empty one': (
                '            self.unlisted = f"synced.json: {exc}"\n            return False\n',
                '            self.last_synced = {}\n',
                'adopted: the record of the last save damaged'),
            'a unit carried from the record whatever the card holds': (
                'on_card = _unit_marks(previous) if self.card_known else self.on_card',
                'on_card = _unit_marks(previous)',
                'carried: a confirmed write not recorded, adopted'),
            'a copy taken whatever its digest': (
                'if name in wanted and name not in found and hashlib.sha256(data).digest() == wanted[name]:',
                'if name in wanted and name not in found:',
                'carried: a confirmed write not recorded, adopted'),
            'a unit the card holds and no copy of left out': (
                '                snapshot[name] = copies[name]   # a deleted unit stays on the card in v0\n'
                '            else:\n                unsure.append(name)\n',
                '                snapshot[name] = copies[name]   # a deleted unit stays on the card in v0\n',
                'carried: an unanswered write that cannot be read back, adopted'),
            'a unit only a write in doubt held left out': (
                '        for files in self.unanswered_snapshots or []:\n            take(files)\n',
                '',
                'carried: a unit only the unanswered write held, its payload since unreadable'),
            'a save without the unit in doubt sent': (
                '        if unsure:\n',
                '        if False:\n',
                'carried: an unanswered write that cannot be read back, adopted'),
            'progress not told apart from what the card holds': (
                '            self.newer_refused = self.unanswered and any(',
                '            self.newer_refused = False and any(',
                'carried: an unanswered write that cannot be read back, adopted'),
            'the record of a confirmed write not tried again': (
                '            self._record_again()\n',
                '',
                'carried: a confirmed write recorded at the next tick, adopted'),
            'the bound on all that is kept not applied': (
                '        if len(self.stale) >= STALE_PAYLOADS_MAX or kept >= KEPT_PAYLOADS_MAX:\n',
                '        if len(self.stale) >= STALE_PAYLOADS_MAX:\n',
                'kept: the same, and no payload can be set aside'),
            'no room made for another payload': (
                '        if self._kept() >= KEPT_PAYLOADS_MAX and self.sync_dir / "others.json" in self.evidence:\n',
                '        if self._kept() < 0:\n',
                'kept: a failed write, payloads refused that cannot be removed, adopted again and again'),
            'room made down to none apart': (
                '            self._set_aside(apart=1)\n',
                '            self._set_aside(apart=0)\n',
                'kept: a failed write, payloads refused that cannot be removed, adopted again and again'),
        })

    def test_the_scenes_of_a_session_adopted_more_than_once(self):
        # On this checkout at least: what was not listed is not taken for
        # nothing, what may be on the card stays known to each launcher,
        # and a refusal is told of its own capture.
        seen = self.reference
        apart = seen["figures"]["returned"]["kept apart"]

        def found(scene):
            return self.next_session_finds(scene)[UNIT_OF_THE_SCENES]

        for how in ("on opening", "after 0", "after 1"):
            scene = f"not listed, {how}"
            self.assertEqual((found(f"{scene}: listed again and settled"), self.codes(f"{scene}: listed again and settled")),
                             ("A", ["saved"]), how)
            self.assertEqual((found(f"{scene}: listed only for the last capture"),
                              self.codes(f"{scene}: listed only for the last capture")), ("A", ["saved"]), how)
            self.assertEqual((found(f"{scene}: listed again, the card service refusing"),
                              self.codes(f"{scene}: listed again, the card service refusing")),
                             ("B", ["not_saved", "earlier_unconfirmed"]), how)
            never = self.last(f"{scene}: never listed")["then"]
            self.assertEqual((found(f"{scene}: never listed"), self.codes(f"{scene}: never listed"), never["not listed"],
                              sorted(never["kept"]), never["sent"]),
                             ("B", ["save_unconfirmed", "saved_earlier"], True, ["payload-2.json", "synced.json"], 2), how)
            self.assertEqual(self.codes(f"{scene}: never listed, the card taken out", "card_removed")[0], "save_unconfirmed", how)
            self.assertEqual((self.codes(f"{scene}: nothing in doubt"), self.last(f"{scene}: nothing in doubt")["then"]["sent"]),
                             (["saved"], 1), how)
        for adoptions in (1, 2, 3):
            scene = f"adopted again: {adoptions} time(s), the game at"
            self.assertEqual((found(f"{scene} B"), self.codes(f"{scene} B")), ("B", ["save_unconfirmed"]), adoptions)
            self.assertEqual((found(f"{scene} A"), self.codes(f"{scene} A")), ("B", ["not_saved", "earlier_unconfirmed"]), adoptions)
            self.assertEqual(len(self.last(f"{scene} B")["then"]["may be on the card"]), apart, adoptions)
        self.assertEqual((found("adopted again: 3 time(s), the card service back"),
                          self.codes("adopted again: 3 time(s), the card service back")), ("A", ["saved"]))
        for scene in ("adopted again: three unanswered, set aside", "adopted again: five unanswered, set aside",
                      "adopted again: three unanswered that cannot be set aside",
                      "two unanswered in one session: a third sets the first aside"):
            states = [record["then"] for name, record in sorted(seen.items()) if name.startswith(scene + ": ")]
            self.assertEqual((self.codes(scene), states[-1]["may be on the card"]), (["save_unconfirmed"], None), scene)
            self.assertIn("others.json", states[-1]["kept"], scene)
            # The record, those kept apart, the one name for the rest and,
            # for a moment, the payload of a write on its way.
            self.assertLessEqual(max(len(state["kept"]) for state in states), 1 + apart + 1 + 1, scene)
            self.assertLessEqual(max(len(state["may be on the card"] or []) for state in states), apart, scene)
        self.assertEqual((self.codes("adopted again: three unanswered, then one confirmed"),
                          list(self.last("adopted again: three unanswered, then one confirmed")["then"]["kept"])),
                         (["saved"], ["synced.json"]))
        for last, told in (("A", ["save_unconfirmed"]), ("B", ["save_unconfirmed"]), ("D", ["not_saved", "earlier_unconfirmed"])):
            scene = f"two unanswered in one session: the game at {last}"
            self.assertEqual((found(scene), self.codes(scene)), ("A", told), last)
        for exit_taken in ("sent and refused", "at the bound", "no payload can be finished", "no payload can be begun"):
            scene = f"a refusal and its capture: {exit_taken}"
            self.assertEqual((found(f"{scene}, back at the unanswered state"), self.codes(f"{scene}, back at the unanswered state")),
                             ("B", ["save_unconfirmed"]), exit_taken)
            self.assertEqual((found(f"{scene}, other contents"), self.codes(f"{scene}, other contents")),
                             ("B", ["not_saved", "earlier_unconfirmed"]), exit_taken)
        self.assertEqual(self.codes("a refusal and its capture: more units than a save may hold"), ["not_saved", "earlier_unconfirmed"])
        self.assertEqual(self.codes("a refusal and its capture: the units cannot be checked"), ["save_unconfirmed"])

    def test_what_was_kept_and_could_not_be_listed(self):
        self.each_seen({
            'a listing that failed taken for an empty directory': (
                '            self.unlisted = str(exc)\n            return False\n',
                '            names = set()\n',
                'not listed, on opening: never listed'),
            'a listing cut short taken for whole': (
                'names = {entry.name for entry in entries if entry.is_file(follow_symlinks=False)}\n        except OSError as exc:',
                'names = set()\n                for entry in entries:\n                    names.add(entry.name)\n'
                '        except ZeroDivisionError as exc:',
                'not listed, after 1: never listed'),
            'not listed again at the next tick': (
                'if self.unlisted is not None and not self._take_stock():',
                'if self.unlisted is not None and True:',
                'not listed, on opening: listed again and settled'),
            'captured before it was listed': (
                'if self.unlisted is not None and not self._take_stock():\n                return\n',
                'self.unlisted is not None and self._take_stock()\n',
                'not listed, after 0: never listed'),
            'not listed again before the last capture': (
                '        if self.unlisted is not None:\n            self._take_stock()\n',
                '',
                'not listed, on opening: listed only for the last capture'),
            'a last capture before it was listed': (
                'self.lost is None and self.unlisted is None\n',
                'self.lost is None and True\n',
                'not listed, on opening: never listed'),
            'called saved before it was listed': (
                'or self.unanswered or self.unlisted is not None\n',
                'or self.unanswered\n',
                'not listed, on opening: nothing in doubt, never listed'),
        })

    def test_what_the_card_may_hold_across_launchers(self):
        self.each_seen({
            'a payload beside the witness removed on adoption': (
                '        self.evidence.extend(numbered)\n',
                '        self.stale.extend(numbered)\n        self._clear_stale()\n',
                'adopted again: 2 time(s), the game at B'),
            'a second unanswered write in the place of the first': (
                '        if not already:\n',
                '        if not already or True:\n',
                'two unanswered in one session: the game at A'),
            'the same contents kept twice': (
                'if self.unanswered_snapshots is not None and snapshot in self.unanswered_snapshots:',
                'if False:',
                'two unanswered in one session: the same contents twice'),
            'one more kept apart': (
                'UNANSWERED_APART_MAX = 2',
                'UNANSWERED_APART_MAX = 3',
                'adopted again: three unanswered, set aside'),
            'the older ones gone without a trace': (
                '            os.replace(excess[-1], marker)\n',
                '            excess[-1].unlink()\n',
                'adopted again: three unanswered, set aside'),
            'set aside and still called known, on adoption': (
                'every_one_apart = self._set_aside() and not others',
                'every_one_apart = (self._set_aside(), not others)[1]',
                'adopted again: three unanswered, set aside'),
            'the name for the rest not read as more': (
                'every_one_apart = self._set_aside() and not others',
                'every_one_apart = self._set_aside()',
                'adopted again: five unanswered, set aside'),
            'set aside and still called known, in one launcher': (
                '        if not self._set_aside() or self.unanswered_snapshots is None:\n',
                '        self._set_aside()\n        if self.unanswered_snapshots is None:\n',
                'two unanswered in one session: a third sets the first aside'),
            'what cannot be set aside not counted': (
                '            self.stale.extend(path for path in excess if path not in self.stale)\n',
                '',
                'adopted again: three unanswered that cannot be set aside'),
            'what cannot be set aside not counted at the next save': (
                '        self._set_aside()\n        if self._kept() >= KEPT_PAYLOADS_MAX and',
                '        if self._kept() >= KEPT_PAYLOADS_MAX and',
                'adopted again: seven unanswered, never set aside'),
        })

    def test_a_refusal_and_the_capture_it_is_told_of(self):
        self.each_seen({
            'what an earlier capture was told kept': (
                '        self.newer_refused = False\n        started = time.monotonic()',
                '        started = time.monotonic()',
                'a refusal and its capture: the units cannot be checked'),
            'at the bound, not compared': (
                'no save is prepared until they can")\n            self._not_written(snapshot)\n',
                'no save is prepared until they can")\n',
                'a refusal and its capture: at the bound, other contents'),
            'a payload that could not be prepared, not compared': (
                '            self._remove(unfinished)\n            self._not_written(snapshot)\n            raise\n',
                '            self._remove(unfinished)\n            raise\n',
                'a refusal and its capture: no payload can be finished, other contents'),
            'more units than a save may hold, not compared': (
                'files; not written")\n            self._not_written(None)\n',
                'files; not written")\n',
                'a refusal and its capture: more units than a save may hold'),
        })

    def test_the_captures(self):
        self.each_seen({
            'a capture skipped whatever is known of the card': (
                'if snapshot == previous and self.card_known:',
                'if snapshot == previous:',
                'doubt: back to the confirmed state after an answer that never came'),
            'a deleted unit dropped from the card': (
                '                snapshot[name] = copies[name]   # a deleted unit stays on the card in v0\n',
                '                snapshot.pop(name, None)\n',
                'capture: a unit deleted stays on the card'),
            'a unit with a second name read': (
                'if not statmod.S_ISREG(st.st_mode) or st.st_nlink != 1:',
                'if not statmod.S_ISREG(st.st_mode):',
                'capture: a unit with a second name'),
            'no word of files that cannot be checked': (
                '                    self.last_error = dict(SAVE_UNVERIFIED)    # until a capture succeeds: summary()\n',
                '                    pass\n',
                'capture: open files cannot be checked'),
            'a game not frozen captured': (
                'if not self.host.freeze(self.sid):',
                'if self.host.freeze(self.sid) is None:',
                'capture: a game that cannot be frozen'),
            'one unit less within the bound': (
                'if sum(len(d) for d in snapshot.values()) > self.max_bytes or',
                'if sum(len(d) for d in snapshot.values()) >= self.max_bytes or',
                "bound: a unit of exactly the card's bound"),
            'an empty save made': (
                'if not snapshot and not on_card:',
                'if False:',
                'adopted: before the first save is confirmed, which did not land, nothing whole to save'),
            'lost events let go': (
                '                self.pending = True       # a close may be among the lost events: try once\n',
                '',
                'capture: events lost'),
            'a directory that is gone captured at the end': (
                'and self._final_write and self.lost is None and self.unlisted is None\n',
                'and self._final_write and self.unlisted is None\n',
                'capture: the directory deleted at the end'),
            'the units carried not named': (
                '"carried": sorted(carried)}',
                '"carried": []}',
                'capture: an incomplete unit keeps its previous version'),
            'a link followed on the way to the directory': (
                '        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC\n        fd = os.open(start, flags)',
                '        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC\n        fd = os.open(start, flags)',
                'adopted: a link where the save directory was'),
        })

    def test_the_restores(self):
        self.each_seen({
            'a save of another game restored': (
                'if document.get("game") != self.spec.get("card_id"):',
                'if False:',
                'restore: a save of another game'),
            'a size not compared': (
                'if len(data) != entry.get("size") or ',
                'if ',
                "restore: a size that is not the data's"),
            'a save of one blob unpacked': (
                'if document.get("payload_kind") != "files" or ',
                'if ',
                'restore: a save of one blob'),
            "the other generation's save restored": (
                '        if document.get("format") != SAVE_FORMATS[card_naming(self.spec)]:\n',
                '        if False:\n',
                'restore: a save of the other generation'),
            'the first record not marked as restored': (
                'self.wall(), restored=True))',
                'self.wall()))',
                'adopted: a restored save and nothing written'),
        })

    def test_the_writes_in_doubt(self):
        self.each_seen({
            'a refusal while another write is under way taken for a doubt': (
                'frozenset({"save_failed", "no_session", "save_busy", "save_changed"})',
                'frozenset({"save_failed", "no_session", "save_changed"})',
                'doubt: back to it after a write refused before writing'),
            'an answer that never came taken for a refusal': (
                'if code == "save_timeout":',
                'if code == "save-timeout":',
                'doubt: the same contents refused after the unanswered write'),
            'a later failure made the witness': (
                'if code not in NOTHING_WRITTEN and self.card_known:',
                'if code not in NOTHING_WRITTEN:',
                'doubt: a write that fails after the unanswered write'),
            'an unanswered write kept as a failed one': (
                'self.unanswered_snapshots = [snapshot]\n            self._in_doubt("unanswered", payload)',
                'self.unanswered_snapshots = [snapshot]\n            self._in_doubt("failed", payload)',
                'doubt: never answered by the deadline'),
            'a last capture for a card that is gone': (
                'not self._final_captured and self._final_write and',
                'not self._final_captured and',
                'doubt: the card taken out with changes not captured'),
            'a card taken out with a write unanswered said as lost': (
                'if reason in CARD_NOT_HELD and unsynced and unanswered:',
                'if False:',
                'doubt: the card taken out with a write unanswered'),
            'a write never sent left in flight': (
                'if self.in_flight is not None and self.in_flight.get("path") == path:',
                'if False:',
                'doubt: the card service out of reach'),
            'the same contents said to be lost': (
                'elif unanswered and self.newer_refused and self.in_flight is None and self.last_error is not None:',
                'elif unanswered and self.in_flight is None and self.last_error is not None:',
                'doubt: the same contents refused after the unanswered write'),
            'what the player is told': (
                '"No se pudo confirmar un guardado anterior de esta sesión"',
                '"No se pudo confirmar un guardado anterior"',
                'doubt: other contents refused after the unanswered write'),
            'a line of the journal': (
                "save written to the card ({outcome.get('bytes')} bytes)",
                "save on the card ({outcome.get('bytes')} bytes)",
                'a first save, the same again, a newer one at the end'),
        })

    def test_the_adoptions_and_the_record(self):
        self.each_seen({
            'closes before the restart taken as seen': (
                'self.event_gen, self.pending = 1, True   # closes before the restart went unseen',
                'self.event_gen, self.pending = 0, False',
                'adopted: a write in flight'),
            'the time of the last save forgotten': (
                'self.last_ok_at = os.stat(self.sync_dir / "synced.json").st_mtime',
                'self.last_ok_at = None',
                'adopted: nothing in doubt'),
            'a failed write no witness': (
                'WITNESSES = ("unanswered", "failed", "others")',
                'WITNESSES = ("unanswered", "others")',
                'adopted: a failed write and the card service refusing'),
            'a record that cannot be kept piles up': (
                'earlier, self.evidence = self.evidence, [flight["path"]]',
                'earlier, self.evidence = [], self.evidence + [flight["path"]]',
                'no room: for the record of a confirmed write'),
            'a doubt that cannot be renamed dropped': (
                '            witness = payload\n',
                '            return\n',
                'no room: for the witness of the unanswered write'),
        })

    def test_the_payloads_left_behind(self):
        self.each_seen({
            'one more payload that cannot be removed': (
                '\nSTALE_PAYLOADS_MAX = 2\n',
                '\nSTALE_PAYLOADS_MAX = 3\n',
                'left behind: halves that cannot be removed'),
            'a payload that cannot be removed not counted': (
                '            if path not in self.stale:\n                self.stale.append(path)\n',
                '',
                'no room: nor can a payload be removed'),
            'a half left where it stopped': (
                '        except OSError:\n            self._remove(unfinished)\n            self._not_written(snapshot)\n',
                '        except OSError:\n            self._not_written(snapshot)\n',
                'left behind: payloads that stop midway'),
            'a payload written under its own name': (
                'unfinished = path.with_name(path.name + PAYLOAD_UNFINISHED)',
                'unfinished = path.with_name(path.name + PAYLOAD_UNFINISHED); unfinished = path if not os.path.lexists(path) else unfinished',
                'left behind: halves that cannot be removed, adopted, the card service refusing'),
            'a refused payload removed without a look': (
                '                    self._remove(flight["path"])\n',
                '                    try:\n                        flight["path"].unlink()\n                    except OSError:\n                        pass\n',
                'left behind: refused payloads that cannot be removed'),
            'halves left to an adopting launcher': (
                '        for _, path in unfinished:\n            self._remove(path)\n',
                '',
                'left behind: a launcher stopped while it prepared a payload'),
            "a half's number given again": (
                'for number, _ in unfinished + leftovers], default=0)',
                'for number, _ in leftovers], default=0)',
                'left behind: stopped so, and the half cannot be removed'),
            'what cannot be removed not tried again': (
                '    def _write(self, snapshot: Dict[str, bytes], carried: List[str], gen: int, base: Dict[str, str]) -> None:\n'
                '        self._clear_stale()\n',
                '    def _write(self, snapshot: Dict[str, bytes], carried: List[str], gen: int, base: Dict[str, str]) -> None:\n',
                'left behind: refused payloads that cannot be removed'),
        })

    def test_a_payload_beside_the_witness(self):
        self.each_seen({
            'the newest payload renamed over the witness': (
                'if numbered and not self.evidence:',
                'if numbered:',
                'beside the witness: an older payload refused, adopted, nothing changed'),
            'only the witness of an unanswered write kept': (
                'if numbered and not self.evidence:',
                'if numbered and not named:',
                'beside the witness: a failed write and an older payload'),
            'one of the two compared': (
                'and snapshot not in self.unanswered_snapshots)',
                'and snapshot != self.unanswered_snapshots[0])',
                'beside the witness: an older payload refused, adopted, back to the other'),
            'the other order compared': (
                'and snapshot not in self.unanswered_snapshots)',
                'and snapshot != self.unanswered_snapshots[-1])',
                'beside the witness: a newer payload in flight, adopted, back to the other'),
            'one that cannot be read back left out': (
                'known if every_one_apart and len(known) == len(apart) else None',
                'known if every_one_apart else None',
                'beside the witness: the older payload unreadable'),
            'the older payloads not read back': (
                'if path.name == "unanswered.json" or path.name.startswith("payload-")]',
                'if path.name == "unanswered.json"]',
                'beside the witness: an older payload refused, adopted, back to the other'),
            'contents in neither not told apart': (
                'self.newer_refused = (self.unanswered and self.unanswered_snapshots is not None\n',
                'self.newer_refused = (False\n',
                'beside the witness: an older payload refused, adopted, contents in neither'),
        })


if __name__ == "__main__":
    unittest.main()
