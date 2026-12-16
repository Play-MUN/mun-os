#!/usr/bin/env python3
"""Compare a service before and after code moves between its modules.

    scripts/equivalence.py BEFORE [AFTER] [--case NAME]... [--changed [SERVICE:]NAME]...

BEFORE and AFTER are each a Git revision of this repository or a directory
holding a tree of it; AFTER defaults to the working tree. A revision is
exported with `git archive` into a temporary directory, so neither side
reads the other's files.

Three kinds of comparison, all between the two trees and never against
values written here:

- **Definitions** (`definitions:<service>`): every top-level function,
  class and constant of the service's modules, wherever it lives. A name
  that is gone, defined twice, new, or whose definition differs is a
  difference. A move leaves every definition as it was; a definition the
  change is meant to alter, add or remove is named with `--changed`, and
  is then shown as a declared difference, with its diff, instead of
  failing the run.
  A name more than one service defines is declared for one of them
  (`--changed mun-launchd:main`): what is declared for a service says
  nothing of another.
- **Names** (`names:<service>`): what the definitions cannot see, a
  definition that moved and left its users behind. Every name a module
  uses and does not bind in a function is bound in that module (defined,
  assigned or imported) or is a builtin; every name imported from another
  module of the service is bound there; the modules do not import each
  other in a circle; and the service imports in an interpreter of its
  own. A fault the tree before did not have is a difference.
- **Behaviour** (the other cases): the same scripted inputs are given to
  the code of each tree in a separate interpreter (`-I`, nothing
  inherited), and what it did is compared: calls made, values returned,
  lines logged, descriptors left open. Each case is a module of
  `equivalence_cases/`, beside this file, with its stand-ins: for the
  kernel they are written from the kernel's own numbers, and they are the
  same for both trees.

Exit status 0 when nothing differs but what was declared, 1 otherwise.
"""
import argparse
import ast
import builtins
import contextlib
import difflib
import inspect
import json
import subprocess
import symtable
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
SERVICES = {"mun-launchd": "launchd", "mun-cardd": "cardd"}
# The cases are beside this file. An interpreter started with `-I`, as the
# observations are, does not look there by itself.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from equivalence_cases import BEHAVIOUR  # noqa: E402


# ------------------------------------------------------------- definitions
def definitions(tree: Path, service: str) -> dict:
    """{name: [[module, kind, source]]} for the top level of every module
    of the service. Source is the definition as the parser reads it back:
    comments and layout do not count, every token does."""
    found: Dict[str, list] = {}
    for path in sorted((tree / "services" / service).glob("*.py")):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names, kind = [node.name], type(node).__name__
            elif isinstance(node, ast.Assign):
                names = [leaf.id for target in node.targets for leaf in ast.walk(target) if isinstance(leaf, ast.Name)]
                kind = "Assign"
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names, kind = [node.target.id], "Assign"
            else:
                continue                  # imports, the module's text, `if __name__`
            for name in names:
                found.setdefault(name, []).append([path.name, kind, ast.unparse(node)])
    return found


def compare_definitions(before: dict, after: dict, changed: List[str]) -> "tuple[List[str], List[str]]":
    problems, declared = [], []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name, []), after.get(name, [])
        if len(old) > 1 and len(new) > 1 and [d[1:] for d in old] == [d[1:] for d in new]:
            continue                      # bound more than once in one module, before as after
        if not new:
            (declared if name in changed else problems).append(f"{name}: defined in {old[0][0]} before, nowhere after")
        elif not old:
            (declared if name in changed else problems).append(f"{name}: new in {new[0][0]}")
        elif len(new) != len(old):
            problems.append(f"{name}: defined {len(old)} time(s) before ({', '.join(d[0] for d in old)}), "
                            f"{len(new)} after ({', '.join(d[0] for d in new)})")
        elif [d[1:] for d in old] != [d[1:] for d in new]:
            diff = "\n".join(difflib.unified_diff(old[0][2].splitlines(), new[0][2].splitlines(),
                                                  f"before/{old[0][0]}", f"after/{new[0][0]}", lineterm="", n=1))
            (declared if name in changed else problems).append(f"{name}: its definition differs\n{diff}")
    return problems, declared


# -------------------------------------------------------------------- names
# What the interpreter binds in every module before its first line runs.
MODULE_NAMES = {"__name__", "__file__", "__doc__", "__spec__", "__package__", "__loader__", "__builtins__"}


def _scopes(table: symtable.SymbolTable, path: str = ""):
    yield path, table
    for child in table.get_children():
        yield from _scopes(child, f"{path}.{child.get_name()}" if path else child.get_name())


def _module_names(text: str, filename: str) -> "tuple[set, Dict[str, set]]":
    """(names the module binds at its top level, {name looked up there: the
    scopes that use it}), as the compiler resolves them: a name a function
    binds itself, or takes from a function around it, is not a lookup in
    the module."""
    bound: set = set()
    wanted: Dict[str, set] = {}
    for where, scope in _scopes(symtable.symtable(text, filename, "exec")):
        top = scope.get_type() == "module"
        for symbol in scope.get_symbols():
            in_module = top or symbol.is_global()
            if in_module and (symbol.is_assigned() or symbol.is_imported() or symbol.is_namespace()):
                bound.add(symbol.get_name())      # `global name` in a function binds it in the module too
            if in_module and symbol.is_referenced():
                wanted.setdefault(symbol.get_name(), set()).add(where or "the module")
    return bound, wanted


def _circle(imports: Dict[str, set]) -> Optional[List[str]]:
    """One circle of imports among the modules, or None."""
    done: set = set()

    def follow(module: str, path: List[str]) -> Optional[List[str]]:
        if module in path:
            return path[path.index(module):] + [module]
        if module in done:
            return None
        for other in sorted(imports.get(module, ())):
            found = follow(other, path + [module])
            if found:
                return found
        done.add(module)
        return None

    for module in sorted(imports):
        found = follow(module, [])
        if found:
            return found
    return None


def name_faults(tree: Path, service: str) -> List[str]:
    """What would fail when the service's code runs, for want of a name."""
    folder = tree / "services" / service
    sources = {path.stem: path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.py"))}
    resolved = {module: _module_names(text, f"{module}.py") for module, text in sources.items()}
    faults: List[str] = []
    imports: Dict[str, set] = {module: set() for module in sources}
    for module, text in sources.items():
        bound, wanted = resolved[module]
        for name in sorted(set(wanted) - bound - MODULE_NAMES - set(dir(builtins))):
            faults.append(f"{module}.py: {name} is used in {', '.join(sorted(wanted[name]))} and bound nowhere in the module")
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Import):
                imports[module].update(alias.name for alias in node.names if alias.name in sources)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in sources:
                imports[module].add(node.module)
                for alias in node.names:
                    if alias.name == "*":
                        faults.append(f"{module}.py: takes every name of {node.module}.py, so its names cannot be followed")
                    elif alias.name not in resolved[node.module][0]:
                        faults.append(f"{module}.py: imports {alias.name} from {node.module}.py, which does not bind it")
    circle = _circle(imports)
    if circle:
        faults.append("imports go round: " + " -> ".join(f"{module}.py" for module in circle))
    done = subprocess.run([sys.executable, "-I", "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); __import__(sys.argv[2])",
                           str(folder), SERVICES[service]], capture_output=True, text=True)
    if done.returncode != 0:
        faults.append(f"{SERVICES[service]}.py cannot be imported: {(done.stderr.strip().splitlines() or ['no reason given'])[-1]}")
    return faults


# ------------------------------------------------------------------ running
def observe(case: str, tree: Path) -> None:
    """In an interpreter of its own: import the tree's service and print what it did."""
    service_dir, function = BEHAVIOUR[case]
    sys.path.insert(0, str(tree / "services" / service_dir))
    service = __import__(SERVICES[service_dir])
    origin = Path(inspect.getfile(service)).resolve()
    if tree.resolve() not in origin.parents:
        raise SystemExit(f"{SERVICES[service_dir]} was imported from {origin}, outside {tree}")
    sys.__stdout__.write(json.dumps(function(service), sort_keys=True))


def observed(case: str, tree: Path) -> dict:
    done = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--observe", case, "--tree", str(tree)],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"{case}: the code of {tree} could not be observed\n{done.stderr.strip()}")
    return json.loads(done.stdout)


def differences(before, after, where: str = "") -> List[str]:
    if type(before) is not type(after):
        return [f"{where}: {before!r} before, {after!r} after"]
    if isinstance(before, dict):
        found = []
        for key in sorted(set(before) | set(after)):
            if key not in before or key not in after:
                found.append(f"{where}/{key}: only {'after' if key not in before else 'before'}")
            else:
                found.extend(differences(before[key], after[key], f"{where}/{key}"))
        return found
    if isinstance(before, list):
        if len(before) != len(after):
            return [f"{where}: {len(before)} item(s) before, {len(after)} after\n  before {before!r}\n  after  {after!r}"]
        return [line for n, (a, b) in enumerate(zip(before, after)) for line in differences(a, b, f"{where}[{n}]")]
    return [] if before == after else [f"{where}: {before!r} before, {after!r} after"]


def tree_of(spec: str, stack: contextlib.ExitStack) -> Path:
    if Path(spec).is_dir():
        return Path(spec).resolve()
    target = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="equivalence-")))
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", spec], capture_output=True)
    if archive.returncode != 0:
        raise SystemExit(f"{spec} is neither a directory nor a revision: {archive.stderr.decode().strip()}")
    subprocess.run(["tar", "-x", "-C", str(target)], input=archive.stdout, check=True)
    return target


def declarations(given: List[str], before: Path, after: Path) -> Dict[str, List[str]]:
    """{service: the names declared as changed in it}. A bare name belongs
    to the one service that defines it; a name two services define has to
    say which, so that declaring one never excuses the other."""
    defined = {service: set(definitions(before, service)) | set(definitions(after, service)) for service in SERVICES}
    changed: Dict[str, List[str]] = {service: [] for service in SERVICES}
    for spec in given:
        service, colon, name = spec.rpartition(":")
        if colon and service not in SERVICES:
            raise ValueError(f"--changed {spec}: no service {service!r} (one of {', '.join(SERVICES)})")
        holders = [service] if colon else [s for s in SERVICES if name in defined[s]]
        if not holders or name not in defined[holders[0]]:
            raise ValueError(f"--changed {spec}: no definition of that name" + (f" in {service}" if colon else ""))
        if len(holders) > 1:
            raise ValueError(f"--changed {name}: defined in more than one service; say which: "
                             + " or ".join(f"{s}:{name}" for s in holders))
        changed[holders[0]].append(name)
    return changed


def main(argv: Optional[List[str]] = None) -> int:
    cases = [f"{kind}:{service}" for kind in ("definitions", "names") for service in SERVICES] + list(BEHAVIOUR)
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("before", nargs="?")
    parser.add_argument("after", nargs="?", default=str(ROOT))
    parser.add_argument("--case", action="append", choices=cases, help="default: every case")
    parser.add_argument("--changed", action="append", default=[], metavar="[SERVICE:]NAME",
                        help="a definition this change is meant to alter; SERVICE when more than one defines NAME")
    parser.add_argument("--observe", choices=list(BEHAVIOUR), help=argparse.SUPPRESS)
    parser.add_argument("--tree", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.observe:
        observe(args.observe, args.tree)
        return 0
    if not args.before:
        parser.error("BEFORE is required")
    failed = False
    with contextlib.ExitStack() as stack:
        before, after = tree_of(args.before, stack), tree_of(args.after, stack)
        try:
            changed = declarations(args.changed, before, after)
        except ValueError as exc:
            parser.error(str(exc))
        unchanged = {(service, name) for service, names in changed.items() for name in names}
        for case in args.case or cases:
            declared: List[str] = []
            if case.startswith("definitions:"):
                service = case.split(":", 1)[1]
                old, new = definitions(before, service), definitions(after, service)
                problems, declared = compare_definitions(old, new, changed[service])
                unchanged -= {(service, line.split(":", 1)[0]) for line in declared}
                counted = f"{len(old)} names"
            elif case.startswith("names:"):
                service = case.split(":", 1)[1]
                already, now = name_faults(before, service), name_faults(after, service)
                problems = [fault for fault in now if fault not in already]
                for fault in now:
                    if fault in already:
                        print(f"{case}: so before too: {fault}")
                counted = f"{len(list((after / 'services' / service).glob('*.py')))} modules"
            else:
                seen = observed(case, before)
                problems = differences(seen, observed(case, after))
                counted = f"{len(seen)} observations"
            for line in declared:
                print(f"{case}: declared difference: {line}")
            for line in problems[:40]:
                print(f"{case}: DIFFERENT: {line}")
            if len(problems) > 40:
                print(f"{case}: … and {len(problems) - 40} more")
            print(f"{case}: {'DIFFERENT' if problems else 'the same'} ({counted}"
                  + (f", {len(declared)} declared difference(s)" if declared else "") + ")")
            failed = failed or bool(problems)
        # A declaration is a claim too: one that names nothing that changed
        # in its service fails the run, when that service was compared.
        compared = {case.split(":", 1)[1] for case in args.case or cases if case.startswith("definitions:")}
        for service, name in sorted(unchanged):
            if service in compared:
                print(f"--changed {service}:{name}: DIFFERENT: declared as changed, and it is not")
                failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
