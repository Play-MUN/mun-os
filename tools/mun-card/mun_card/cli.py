"""mun-card: create, inspect and hash game packages and laboratory card images on the host (macOS or Linux)."""

import argparse
import contextlib
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

from . import convert, edition, ext4, image, shape, shapetools
from . import package as game_package
from .errors import CardError
from .source import DebugfsSource, DirectorySource
from .validate import COVER_MAX_BYTES, MENU_ICONS, validate_card
from .validate import directory_saves as validate_directory_saves

REPO_ROOT = Path(__file__).resolve().parents[3]
CARD_ROOT = REPO_ROOT / ".local" / "gamecards"
SHAPE_EXAMPLES = REPO_ROOT / "examples" / "shape"


def card_path(name_or_path: str, *, writing: bool = False) -> Path:
    """The image a name or a path stands for: an existing file or an explicit `.img` as given; a game package
    (`NAME.mun`, or `NAME.mundisk`) as the file it names, bare or in a path, if its base name follows the
    package rule (mun_card.package); a bare name otherwise, the laboratory's `<CARD_ROOT>/<name>.img`. A
    package that is not there never stands for a laboratory image. A package being written (`writing`: create,
    convert) follows the rule even over a file of that name: one the console would not read is never written."""
    candidate = Path(name_or_path)
    if writing and game_package.ending(candidate.name):
        _refuse_unread_package(candidate.name)
    if candidate.suffix == ".img" or candidate.exists():
        return candidate
    if game_package.ending(candidate.name):    # a package meant, in any case: never a laboratory image
        _refuse_unread_package(candidate.name)
        return candidate
    if "/" in name_or_path or name_or_path.startswith("."):
        raise CardError("name_invalid", "Nombre de tarjeta no válido", name_or_path)
    return CARD_ROOT / f"{name_or_path}.img"


def _refuse_unread_package(name: str) -> None:
    """name_invalid, with the rule's reason and a name it accepts, for a package name the library would skip."""
    problem = game_package.problem(name)
    if problem is not None:
        raise CardError("name_invalid", "Nombre de paquete del juego no válido",
                        f"{name}: {problem}; por ejemplo {game_package.suggested(name)}")


def cmd_package_name(args: argparse.Namespace) -> int:
    """Whether a file's base name is a game package's, by the one rule the console's library reads (exit 0 or
    1); with --json, the rule's facts too. A system that has this command reads `.mun`."""
    name = Path(args.name).name
    problem = game_package.problem(name)
    if args.json:
        print(json.dumps({"name": name, "valid": problem is None, "problem": problem,
                          "suggested": None if problem is None else game_package.suggested(name),
                          "suffixes": list(game_package.SUFFIXES), "written": game_package.WRITTEN,
                          "stem_max": game_package.STEM_MAX}, ensure_ascii=False))
    elif problem is None:
        print(f"{name}: a game package's name")
    else:
        print(f"{name}: not a game package's name: {problem}; for example {game_package.suggested(name)}")
    return 0 if problem is None else 1


def replacing(destination: Path):
    """What to hold while an existing image is replaced. A lab card
    (`<CARD_ROOT>/<name>.img`) is held in the attach registry, as a
    conversion holds its cards: refused while a live guest has it attached,
    and no guest can attach it until the new image is whole. The image is
    replaced by rename, so a guest attached to the old one would go on
    writing its saves to a file that no longer has a name. Any other path
    is not a card the registry knows."""
    if destination.exists() and destination.suffix == ".img" and not destination.name.startswith(".") \
            and destination.parent.resolve() == CARD_ROOT.resolve():
        return convert.reserved(CARD_ROOT, [destination.stem], purpose="create")
    return contextlib.nullcontext()


def _menu_entries(given):
    """--menu ID:LABEL[:ICON] values as (id, label, icon). The id ends at the first ":"; a label may hold ":" of its
    own, and a last ":ICON" is the icon when it names one of the console's (MENU_ICONS). The validator decides the
    rest, before the image is written (cmd_create)."""
    entries = []
    for value in given:
        ident, _, label = value.partition(":")
        icon = None
        head, _, last = label.rpartition(":")
        if head and (last in MENU_ICONS or not last):
            label, icon = head, last or None
        if not ident or not label:
            raise CardError("manifest_field", "--menu necesita ID:NOMBRE o ID:NOMBRE:ICONO", value)
        entries.append((ident, label, icon))
    return tuple(entries)


def _refuse_output_inside(destination: Path, inputs: "list[tuple[str, Optional[str]]]") -> None:
    """image_in_content when `destination` would be inside a directory the image is made from (`--content`,
    `--shape`): the run's own work and an earlier image there would be copied into the new one, and the edition
    would change from one build to the next. Compared by identity (os.path.samefile on the destination's existing
    ancestors), so a nested folder, a link, `..` or another spelling of the same directory is caught; checked
    before anything is created, with or without --force."""
    ancestors = [Path(os.path.realpath(destination)).parent]
    ancestors += list(ancestors[0].parents)
    for option, given in inputs:
        if not given or not Path(given).is_dir():
            continue
        for ancestor in ancestors:
            if ancestor.exists() and os.path.samefile(ancestor, given):
                raise CardError("image_in_content",
                                f"El paquete no puede escribirse dentro de {option} {given}: se copiaría en sí mismo",
                                f"{destination}; escríbelo fuera, por ejemplo: {option} assets build/demo.mun")


def _directory_saves_option(args: argparse.Namespace) -> Optional[Dict[str, Any]]:
    """The game's directory saves from --saves-directory, --saves-unit and --saves-max-bytes (docs/saves.md): all
    three or none, only of a card whose game brings its own data (image.PROFILE_VARIANTS), and held to the rules the console reads them by
    (validate.directory_saves) before anything is made. A declaration the console would refuse never becomes a
    package, so it never replaces one either, with or without --force, whatever the size."""
    given = {"--saves-directory": args.saves_directory is not None, "--saves-unit": bool(args.saves_unit),
             "--saves-max-bytes": args.saves_max_bytes is not None}
    if not any(given.values()):
        return None
    missing = [option for option, present in given.items() if not present]
    if missing:
        raise CardError("manifest_field",
                        "Las partidas de directorio necesitan --saves-directory, --saves-unit y --saves-max-bytes",
                        "falta " + ", ".join(missing))
    if args.variant not in image.PROFILE_VARIANTS:
        raise CardError("manifest_field", "Solo una tarjeta --variant "
                        + " o ".join(image.PROFILE_VARIANTS) + " declara partidas de directorio",
                        f"variante {args.variant}")
    if any(":" not in unit for unit in args.saves_unit):
        # No default check: "any" accepts a torn file, so it must be chosen, not implied.
        raise CardError("manifest_field", "--saves-unit necesita PATRÓN:COMPROBACIÓN", ", ".join(args.saves_unit))
    pairs = [unit.rsplit(":", 1) for unit in args.saves_unit]
    saves = {"directory": args.saves_directory, "units": [p[0] for p in pairs],
             "checks": [p[1] for p in pairs], "max_bytes": args.saves_max_bytes}
    validate_directory_saves(saves)
    return saves


def cmd_create(args: argparse.Namespace) -> int:
    destination = card_path(args.name, writing=True)
    _refuse_output_inside(destination, [("--content", args.content), ("--shape", args.shape)])
    saves = _directory_saves_option(args)
    if destination.exists() and not args.force:
        raise CardError("image_exists", f"{destination} ya existe; usa --force para sobrescribir")
    # Built in a directory of this run's own beside the destination, and published at the end in one operation
    # (image.publish): without --force, never over a file that has appeared since the check above.
    with replacing(destination), tempfile.TemporaryDirectory(prefix="mun-card-") as tmp, \
            image.private_workspace(destination) as work:
        staging = Path(tmp) / "card"
        staging.mkdir()
        spec = image.CardSpec(variant=args.variant, title=args.title, card_id=args.card_id,
                              version=args.version, naming="earlier" if args.earlier_names else "mun")
        game = image.GameFiles(binary=Path(args.game) if args.game else None,
                               directory=Path(args.content) if args.content else None, access=args.access)
        art = image.Presentation(cover=Path(args.cover) if args.cover else None,
                                 accent=args.accent, background=args.background, menu=_menu_entries(args.menu),
                                 front_display=args.front_display)
        image.stage_card(staging, spec, game, art, saves)
        if args.shape:
            _stage_shape(staging, Path(args.shape), args.shape_partial)
        if args.variant in image.PROFILE_VARIANTS:
            # The content as it will be on the card, the game's executable in it, held to the bounds the console
            # reads an edition within: an image it would refuse is never made.
            edition.check_tree(staging, "content")
        if args.menu or args.front_display:
            # The game's menu and its front display are read by the validator: one it refuses is said here, before
            # an image is written, not when the console reads the card.
            validate_card(DirectorySource(staging))
        built, info = image.build_image(work, staging, args.size, label=f"{image.CARD_LABEL_PREFIX}",
                                        saves_room_bytes=image.saves_room(saves["max_bytes"] if saves else None),
                                        saves_inodes_needed=image.saves_inodes(directory_saves=bool(saves)))
        if args.variant == "full":
            added = image.fill_to_capacity(built)
            info["sha256"] = image.sha256_file(built)
            print(f"  filled the last {added} blocks with debugfs; no free block is left")
        image.publish(built, destination, replace=args.force)
    print(f"created {destination} ({info['size_mib']} MiB{'' if args.size else ', fitted to its content'}, "
          f"variant {args.variant}, "
          f"{'earlier names: neptune.toml' if args.earlier_names else 'MUN names: mun.toml'})")
    print(f"  mke2fs: {info['version']} at {info['tool']}")
    print(f"  sha256: {info['sha256']}")
    if args.shape:
        # What the console will find on the card itself, read back from the image.
        source = DebugfsSource(destination, image.find_tool("debugfs"))
        try:
            card = validate_card(source)
        except CardError as exc:
            print(f"  MUN Shape en la tarjeta: sin comprobar, la tarjeta no es válida [{exc.code}]")
        else:
            result = shape.check_card(source, card.root, version=card.version)
            print(f"  MUN Shape en la tarjeta: {_STATE_WORDS[result.state]}")
    return 0


def _stage_shape(staging: Path, folder: Path, partial: bool) -> None:
    """Put the package in `folder` into the staged card's content/mun-shape/,
    refusing one the console would not use whole unless `partial`."""
    content = staging / "content"
    if content.is_symlink() or not content.is_dir():
        raise CardError("shape_no_content", "Esta variante no tiene una carpeta de contenido donde poner el paquete")
    result = shapetools.stage_package(folder, content / shape.PACKAGE_DIR)
    print(f"  MUN Shape de {folder}: {_STATE_WORDS[result.state]}")
    if result.state != "ready" and not partial:
        reasons = "; ".join(f"[{note.code}] {note.message}" + (f" ({note.where})" if note.where else "")
                            for note in result.notes if note.level in ("unused", "dropped", "fallback"))
        raise CardError("shape_not_ready",
                        "El paquete no se usaría entero: revísalo con ./mun card shape check, "
                        "o crea la tarjeta igualmente con --shape-partial", reasons)


def cmd_inspect(args: argparse.Namespace) -> int:
    path = card_path(args.card)
    if not path.is_file():
        raise CardError("image_missing", f"No existe {path}")
    report = {"image": str(path), "sha256": image.sha256_file(path)}
    try:
        fs = ext4.check_mountable(path)
        # errors_policy: what the superblock asks of a kernel on errors
        # ("continue", "remount-ro" or "panic"), when the check names it.
        report["filesystem"] = {"label": fs["label"], "uuid": fs["uuid"], "block_size": fs["block_size"],
                                "errors_policy": fs.get("errors_policy")}
        source = DebugfsSource(path, image.find_tool("debugfs"))
        info = validate_card(source)
        report["valid"] = True
        report["card"] = info.to_dict()
        report["shape"] = shape_summary(shape.check_card(source, info.root, version=info.version))
        # The content's own name, whatever holds it (docs/library.md).
        manifest = "mun.toml" if source.stat("mun.toml") is not None else "neptune.toml"
        report["edition"] = edition.of_image(path, image.find_tool("debugfs"), manifest, info.root, info.entry, info.cover)
    except CardError as exc:
        report["valid"] = False
        report["error"] = exc.to_dict()
    # Inspection must not modify the image: prove it by hashing again.
    report["sha256_after"] = image.sha256_file(path)
    report["unchanged"] = report["sha256"] == report["sha256_after"]
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"{path}")
        if report["valid"]:
            card = report["card"]
            print(f"  VÁLIDA  {card['title']} ({card['id']}) v{card['version']} · {card['kind']} · "
                  f"{card['arch']}/{card['profile']} · portada: {card['cover'] or 'no'} · "
                  f"{'declara ejecutable ' + card['entry'] if card['runnable'] else 'sin ejecutable'}")
            print(f"  nombres: {'MUN (mun.toml, partidas mun-save/1)' if card['naming'] == 'mun' else 'anteriores (neptune.toml, partidas neptune-save/1)'}")
            if card.get("saves_directory"):
                units = ", ".join(f"{u} ({c})" for u, c in zip(card["saves_units"], card["saves_checks"]))
                print(f"  partidas de carpeta: ~/{card['saves_directory']} · {units} · "
                      f"máximo {card['saves_max_bytes']} bytes")
            _print_shape_summary(report["shape"])
        else:
            err = report["error"]
            print(f"  INVÁLIDA  [{err['code']}] {err['message']}" + (f" — {err['detail']}" if err["detail"] else ""))
        if report.get("filesystem", {}).get("errors_policy") == "panic":
            # Said only for this one: the console mounts every card with its
            # own policy, but another system would honour the card's.
            print("  aviso: el sistema de archivos pide detener el sistema ante un error (errors=panic); "
                  "la consola lo ignora, otros sistemas pueden no hacerlo")
        print(f"  sha256 {report['sha256'][:16]}… · sin cambios tras inspección: {'sí' if report['unchanged'] else 'NO'}")
    return 0 if report["valid"] else 2


def cmd_hash(args: argparse.Namespace) -> int:
    path = card_path(args.card)
    if not args.files:
        print(f"{image.sha256_file(path)}  {path}")
        return 0
    # Per-file digests: once saves are written the image hash changes legitimately,
    # so the manifest, executable and content are compared file by file instead.
    source = DebugfsSource(path, image.find_tool("debugfs"))
    for relative, size in source.walk():
        if any(relative == prefix or relative.startswith(prefix.rstrip("/") + "/") for prefix in args.ignore):
            continue
        print(f"{hashlib.sha256(source.read(relative, size)[:size]).hexdigest()}  {relative}")
    return 0


def cmd_convert(args: argparse.Namespace) -> int:
    source, destination = card_path(args.source), card_path(args.destination, writing=True)
    result = convert.convert(source, destination, CARD_ROOT, args.game_supports_mun_names,
                             report=lambda line: print(f"  {line}"))
    print(f"convertida {result['destination']}")
    print(f"  origen sin cambios (sha256 {result['source_sha256'][:16]}…); "
          f"copia sha256 {result['destination_sha256'][:16]}…")
    print("  estructura verificada; compatibilidad del juego declarada, no comprobada.")
    print("  La conversión termina cuando el laboratorio recupera la partida de la copia en juego;")
    print("  hasta entonces la tarjeta en uso sigue siendo el original.")
    return 0


def cmd_variants(args: argparse.Namespace) -> int:
    for name, description in image.VARIANTS.items():
        print(f"{name:20s} {description}")
    return 0


def cmd_tools(args: argparse.Namespace) -> int:
    for name in ("mke2fs", "debugfs"):
        tool = image.find_tool(name)
        print(f"{name:8s} {image.tool_version(tool)}  ({tool})")
    return 0


# ------------------------------------------------------------------ shape

_STATE_WORDS = {
    "ready": "LISTO: la consola usaría todo lo declarado",
    "partial": "PARCIAL: la consola usaría una parte; el resto vuelve a MUN",
    "unused": "SIN USO: la consola no usaría el paquete; la tarjeta sigue siendo válida",
    "none": "sin paquete: la consola usaría el nivel de lectura de la portada o MUN",
}
_MEMORY_WORDS = {"frames": "fotogramas", "export": "exportación", "backdrop": "fondo", "layers": "capas",
                 "sprites": "figuras", "lights": "luces", "decode": "decodificación"}
_LEVEL_WORDS = ("completo", "sin texturas de luz", "fondo y capa cercana a 10 fps", "quieto (compuesto una vez)",
                "ninguno (la paleta sobre el mundo de MUN)")
_BLOCK_WORDS = {"palette": "paleta", "card": "objeto", "world": "mundo", "surfaces": "superficies",
                "transition": "transición", "sounds": "sonidos", "motion": "movimiento"}


def shape_summary(result) -> dict:
    """The package of a card in brief: its state, the contract version it
    declares, what happens to each block and the notes, for `inspect`."""
    summary = {"state": result.state}
    if result.state == "none":
        return summary
    dropped = {note.block: note for note in result.notes if note.level == "dropped" and note.block}
    summary["format"] = result.shape["declared_format"] if result.shape else None
    blocks = {}
    for name in shape.BLOCKS:
        if name in dropped:
            note = dropped[name]
            blocks[name] = {"state": "dropped", "code": note.code, "message": note.message, "detail": note.detail,
                            "where": note.where}
        elif result.shape is not None and name in result.shape and name != "surfaces":
            blocks[name] = {"state": "used"}
    # The motion (mun-shape/1.1, draft): used, or dropped with its reason.
    if "motion" in dropped:
        note = dropped["motion"]
        blocks["motion"] = {"state": "dropped", "code": note.code, "message": note.message, "detail": note.detail,
                            "where": note.where}
    elif result.shape is not None and "motion" in result.shape:
        blocks["motion"] = {"state": "used", "draft": result.shape["motion"]["draft"]}
    if result.shape is not None:
        colours = result.shape["surfaces"]["colours"]
        blocks["surfaces"] = blocks.get("surfaces") or {
            "state": "used" if colours["source"] == "shape" else "mun",
            "materials": {surface: result.shape["surfaces"][surface]["material"] for surface in ("entries", "panel")}}
    summary["blocks"] = blocks
    summary["notes"] = [note.to_dict() for note in result.notes if note.level != "dropped" or not note.block]
    return summary


def _print_shape_summary(summary: dict) -> None:
    if summary["state"] == "none":
        print(f"  MUN Shape: {_STATE_WORDS['none']}")
        return
    print(f"  MUN Shape: {summary.get('format') or 'formato no leído'} · {_STATE_WORDS[summary['state']]}")
    blocks = summary.get("blocks", {})
    used = [_BLOCK_WORDS[name] for name, block in blocks.items() if block["state"] == "used"]
    if used:
        print(f"    usados: {', '.join(used)}")
    if blocks.get("surfaces", {}).get("state") == "mun":
        print("    superficies con los colores de MUN (los del juego no mantienen el contraste)")
    for name, block in blocks.items():
        if block["state"] == "dropped":
            print(f"    descartado {_BLOCK_WORDS[name]} [{block['code']}] {block['message']}"
                  + (f" — {block['detail']}" if block["detail"] else "") + (f" ({block['where']})" if block["where"] else ""))
    for note in summary.get("notes", []):
        print(f"    nota [{note['code']}] {note['message']}" + (f" — {note['detail']}" if note.get("detail") else "")
              + (f" ({note['where']})" if note.get("where") else ""))


def _undeclared_files(folder: Path, result) -> list:
    """Files in the folder that the package does not name: never exported."""
    named = set(result.files) | {shape.MANIFEST, "README.md"}
    extra = []
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder).as_posix()
        if path.is_file() and not path.is_symlink() and relative not in named \
                and not any(part.startswith(".") for part in path.relative_to(folder).parts):
            extra.append(relative)
    return extra


def _describe_block(name: str, block: dict, files: dict) -> str:
    if name == "palette":
        return " ".join(f"{key} {block[key]}" for key in ("light", "mid", "deep", "plate", "text", "accent"))
    if name == "card":
        window = block.get("window")
        size = f" ({files[window]['width']}×{files[window]['height']})" if window else ""
        return (f"{block['shape']}, morph {block['morph']:g}, brillo {block.get('glow') or 'de la paleta'}, "
                f"ventana {window + size if window else 'la portada'}")
    if name == "world":
        backdrop = block["backdrop"]
        sprites = sum(emitter["count"] for emitter in block["emitters"])
        return (f"fondo {'imagen ' + backdrop['image'] if 'image' in backdrop else 'degradado ' + ' '.join(backdrop['gradient'])}, "
                f"capas {len(block['layers'])}, emisores {len(block['emitters'])} ({sprites} figuras), "
                f"luces {len(block['light'])} · {shape.world_class({'world': block})}")
    if name == "transition":
        return f"entra {block['in']}, sale {block['out']}, {block['seconds']:g} s"
    if name == "sounds":
        parts = []
        for key in ("move", "enter", "back", "insert"):
            if key in block:
                details = files[block[key]]
                peak = "silencio" if details["peak_dbfs"] is None else f"{details['peak_dbfs']:.1f} dBFS"
                parts.append(f"{key} {details['seconds']:.2f} s {peak}")
        return " · ".join(parts)
    return ""


def _print_shape(label: str, result, report: bool, read_level) -> None:
    print(label)
    print(f"  {_STATE_WORDS[result.state]}")
    notes_by_block = {}
    for note in result.notes:
        notes_by_block.setdefault(note.block, []).append(note)
    if result.shape is not None:
        for name in shape.BLOCKS:
            if name == "surfaces":
                continue
            dropped = [n for n in notes_by_block.get(name, []) if n.level == "dropped"]
            if name in result.shape:
                print(f"  {_BLOCK_WORDS[name]:12s} declarado   {_describe_block(name, result.shape[name], result.files)}")
            elif dropped:
                print(f"  {_BLOCK_WORDS[name]:12s} DESCARTADO  [{dropped[0].code}] {dropped[0].message}"
                      + (f" — {dropped[0].detail}" if dropped[0].detail else "")
                      + (f" ({dropped[0].where})" if dropped[0].where else ""))
            else:
                print(f"  {_BLOCK_WORDS[name]:12s} no declarado → MUN")
        moving = result.shape.get("motion")
        dropped = [n for n in notes_by_block.get("motion", []) if n.level == "dropped"]
        if moving is not None:
            look = moving["look"]
            res = f"{look['resolution'][0]}×{look['resolution'][1]}" if look["resolution"] else "la de la pantalla"
            print(f"  {'movimiento':12s} declarado   composición a {res}, {moving['rate']} pasos de simulación/s · "
                  f"planos {len(moving['planes'])}, personajes {len(moving['actors'])}, recorridos {len(moving['paths'])}, "
                  f"emisores {len(moving['emitters'])}, luces {len(moving['lights'])}, "
                  f"reacciones {', '.join(moving['react']) or 'ninguna'}")
        elif dropped:
            print(f"  {'movimiento':12s} DESCARTADO  [{dropped[0].code}] {dropped[0].message}"
                  + (f" — {dropped[0].detail}" if dropped[0].detail else "")
                  + (f" ({dropped[0].where})" if dropped[0].where else "") + "; queda el aspecto v1")
        surfaces = result.shape["surfaces"]
        colours = surfaces["colours"]
        origin = "del juego" if colours["source"] == "shape" else "de MUN"
        print(f"  {'superficies':12s} colores {origin}: placa {colours['plate']}, texto {colours['text']}, "
              f"foco {colours['focus']}")
        for surface, label in (("entries", "entradas"), ("panel", "panel"), ("bands", "franjas")):
            item = surfaces[surface]
            plan = item["plan"] + (f" por {item['bridge']}" if "bridge" in item else "")
            print(f"  {'':12s} {label:9s} {item['material']:6s} opacidad {item['opacity']:.3f} · transición {plan}")
        print(f"  {'':12s} elegida   barra {colours['bar']} con texto {colours['bar_text']} · transición {surfaces['bar']['plan']}")
    if report and result.shape is not None:
        colours = result.shape["surfaces"]["colours"]
        print("  contraste (placa opaca; con el mundo detrás se calcula la opacidad de arriba):")
        print(f"    texto/placa {shape.contrast_ratio(colours['text'], colours['plate']):.2f}:1 (mínimo {shape.TEXT_RATIO:g}) · "
              f"foco/placa {shape.contrast_ratio(colours['focus'], colours['plate']):.2f}:1 (mínimo {shape.FOCUS_RATIO:g}) · "
              f"placa de MUN a {shape.neutral_opacity():.3f}")
        print("  memoria del mundo en su pico, calculada como la consola antes de decodificar (no medida):")
        estimates = shape.memory_estimate(result)
        for display, values in estimates.items():
            if values["level"] == 4 and not values["levels"]:
                print(f"    {display}: sin mundo")
                continue
            parts = ", ".join(f"{_MEMORY_WORDS[key]} {value:g}" for key, value in values["categories"].items() if value)
            richer = (f"; el nivel completo pediría {values['levels'][0]:g} MiB" if values["level"] > 0 else "")
            print(f"    {display}: nivel {_LEVEL_WORDS[values['level']]}, {values['total']:g} MiB de "
                  f"{values['objective']} ({parts}){richer}")
        others = next(iter(estimates.values()))["others"]
        if others["window"] or others["sounds"]:
            print(f"    además, fuera del presupuesto del mundo: ventana {others['window']:g} MiB, "
                  f"sonidos {others['sounds']:g} MiB")
        if result.shape.get("motion") is not None:
            from . import motion
            cost = motion.estimate(result.shape["motion"], result.files)
            print(f"  movimiento, antes de decodificar (estimación; sus presupuestos aún no están medidos): "
                  f"imágenes {cost['decoded_bytes'] / 1048576:.1f} MiB decodificadas; "
                  f"{cost['drawn_per_frame'] / 1e6:.2f} Mpx por fotograma a {cost['resolution'][0]}×{cost['resolution'][1]}, "
                  f"{cost['drawn_per_second'] / 1e6:.1f} Mpx/s a {cost['display_rate']} fotogramas/s de pantalla "
                  f"({cost['steps_per_second']} pasos de simulación/s); cuenta lo que se dibuja, no el coste de cada backend")
            order = cost["keep"]["detail"] + cost["keep"]["ambient"]
            # keep is read and not acted on yet (shape_motion_not_drawn)
            print(f"    keep, sin efecto todavía (esta consola dibuja todo o nada): se quitarían antes "
                  f"{', '.join(order) or '—'}; se conservarían hasta el final "
                  f"{', '.join(cost['keep']['identity']) or '—'}")
    if read_level is not None:
        tokens = " ".join(f"{key} {value}" for key, value in read_level.items() if key not in ("focus", "plate_opacity"))
        print(f"  nivel de lectura de la portada: {tokens}")
        print(f"  {'':12s} sin paleta declarada: foco {read_level['focus']} sobre la placa de MUN "
              f"con opacidad {read_level['plate_opacity']:.3f}")
    for note in result.notes:
        # A dropped block's note is on its block's line above; when no block
        # survived there is no such line, and the note is printed here.
        if note.level == "dropped" and note.block is not None and result.shape is not None:
            continue
        label = f"descartado {_BLOCK_WORDS[note.block]}" if note.level == "dropped" and note.block else "nota"
        print(f"  {label} [{note.code}] {note.message}" + (f" — {note.detail}" if note.detail else "")
              + (f" ({note.where})" if note.where else ""))


def _read_level(cover: Optional[str]):
    if not cover:
        return None
    return _read_level_of(shapetools.read_cover(Path(cover)))


def _read_level_of(data: bytes):
    palette = shapetools.read_palette(data)
    palette["focus"], palette["plate_opacity"] = shape.lent_focus(palette["accent"])
    return palette


def cmd_shape_check(args: argparse.Namespace) -> int:
    folder = Path(args.target)
    card = None
    if folder.is_dir() and not folder.is_symlink():
        result = shape.check_package(DirectorySource(folder))
        read_level = _read_level(args.cover)
        extra = _undeclared_files(folder, result)
        label = str(folder / shape.MANIFEST)
    else:
        # A card image: the card first, as the console checks it, then its
        # package from the card's own content root, and the cover's palette.
        path = card_path(args.target)
        if not path.is_file():
            raise CardError("shape_target_missing", f"No existe la carpeta ni la tarjeta {args.target}")
        if args.cover:
            raise CardError("shape_cover_with_card", "--cover es para una carpeta: con una tarjeta se usa su portada")
        source = DebugfsSource(path, image.find_tool("debugfs"))
        info = validate_card(source)
        result = shape.check_card(source, info.root, version=info.version)
        cover = source.read(info.cover, COVER_MAX_BYTES) if info.cover else None
        read_level = _read_level_of(cover) if cover else None
        extra = []
        label = f"{path}: {info.root.strip('/')}/{shape.PACKAGE_DIR}/{shape.MANIFEST}"
        card = {"image": str(path), "root": info.root, "title": info.title, "id": info.id}
    if args.json:
        report = result.to_dict()
        if card is not None:
            report["card"] = card
        report["undeclared_files"] = extra
        report["world_class"] = shape.world_class(result.shape)
        if result.shape is not None:
            report["memory_estimate"] = shape.memory_estimate(result)
        if read_level is not None:
            report["read_level"] = read_level
        # Strict JSON: a value that is not finite is a bug here, not output.
        print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        _print_shape(label, result, args.report, read_level)
        if extra:
            print(f"  no se copiarían (shape.json no los nombra o su bloque se descarta): {', '.join(extra)}")
    return shape.exit_status(result)


def cmd_shape_init(args: argparse.Namespace) -> int:
    folder = Path(args.folder)
    example = None
    if args.example:
        example = SHAPE_EXAMPLES / args.example
        if not (example / shape.MANIFEST).is_file():
            raise CardError("shape_example_missing", f"No se encontró el ejemplo {args.example}", str(example))
    written = shapetools.init_package(folder, Path(args.cover) if args.cover else None, example, args.force)
    print(f"escrito en {folder}: {', '.join(written)}")
    result = shape.check_package(DirectorySource(folder))
    print(f"  {_STATE_WORDS[result.state]}")
    print(f"  siguiente paso: ./mun card shape check {folder} --report")
    return 0


def cmd_shape_variants(args: argparse.Namespace) -> int:
    if not args.out:
        for name, (description, code, block, _) in shapetools.FIXTURES.items():
            effect = "se usa todo, con una nota" if name in shapetools.FIXTURE_READY else \
                (f"descarta {block}" if block else "paquete sin uso")
            print(f"{name:18s} {description} → {code}, {effect}")
        return 0
    out = Path(args.out)
    for name in shapetools.FIXTURES:
        shapetools.write_fixture(out, name)
    print(f"{len(shapetools.FIXTURES)} paquetes defectuosos en {out}; compruébalos con ./mun card shape check {out}/<nombre>")
    return 0


def cmd_shape_export(args: argparse.Namespace) -> int:
    from . import shapeexport
    target = shapeexport.export(Path(args.package), Path(args.out), [Path(s) for s in args.sources], args.name)
    manifest = json.loads((target / shapeexport.MANIFEST).read_text(encoding="utf-8"))
    print(f"exportado en {target}: {len(manifest['files'])} archivos, commit {manifest['source']['commit'][:12]}")
    print(f"  identidad: {shapeexport.MANIFEST} sha256 {shapeexport.identity(target)}")
    # Said, not written: what this checkout knows, as information.
    result = shape.check_package(DirectorySource(target / "package"))
    where = shapeexport.context(Path(args.package))
    branches = ", ".join(where["remote_branches"]) or "ninguna"
    print(f"  paquete: {_STATE_WORDS[result.state]}")
    print(f"  según este checkout (información, no una autorización para publicar): origin {where['origin'] or '—'}; "
          f"ramas remotas con el commit: {branches}")
    return 0


def cmd_shape_verify_export(args: argparse.Namespace) -> int:
    from . import shapeexport
    problems = shapeexport.verify(Path(args.folder), args.expect)
    for problem in problems:
        print(f"  {problem}")
    if problems:
        print(f"{args.folder}: no es la exportación esperada, entera ({len(problems)} diferencias)")
        return 2
    print(f"{args.folder}: entera, como se exportó (identidad {shapeexport.identity(Path(args.folder))})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mun-card", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create", help="build an image: a game package NAME.mun where it is named, "
                                      "or a lab card image under .local/gamecards/ for a bare name")
    p.add_argument("name", help="a game package, NAME.mun (written as the file it names; NAME.mundisk too), a lab "
                                "card name (becomes .local/gamecards/<name>.img) or an explicit .img path")
    p.add_argument("--variant", default="valid", choices=sorted(image.VARIANTS), help="valid or a deliberate defect")
    p.add_argument("--title", default="MUN Test Card")
    p.add_argument("--id", dest="card_id", metavar="ID", help="card.id instead of the variant's (3-64 lowercase letters, digits, '.', '-', '_'); keep it for every edition of the same game")
    p.add_argument("--version", metavar="VERSION", help="content.version instead of 0.1.0, e.g. 1.2.0")
    p.add_argument("--game", metavar="EXECUTABLE", help="executable to embed for --variant game / game-gl / game-wayland")
    p.add_argument("--content", metavar="DIR", help="game-gl, game-wayland: data tree copied into content/ and read by the game during play (content.access = mount)")
    p.add_argument("--access", choices=("copy", "mount"), default=None, help="game-gl, game-wayland: content.access; --content implies mount")
    p.add_argument("--cover", metavar="PNG", help="cover image (PNG, at most 1 MiB and 1024x1024) instead of the generated one")
    p.add_argument("--accent", metavar="#RRGGBB", help="[presentation] accent colour the shell adopts while the card is active")
    p.add_argument("--menu", action="append", default=[], metavar="ID:LABEL[:ICON]",
                   help="an option of the game's menu besides Play, in order (docs/game-cards.md); "
                        "ICON one of the console's: achievements, gallery, settings")
    p.add_argument("--background", metavar="#RRGGBB", help="[presentation] glow colour the shell adopts while the card is active")
    p.add_argument("--front-display", action="store_const", const="mun-display/1", default=None,
                   help="the game puts frames on the front display: [front_display] api = \"mun-display/1\" (docs/front-display.md)")
    p.add_argument("--saves-directory", metavar="PATH", help="game-gl, game-wayland: directory saves, relative to the game's HOME (docs/saves.md)")
    p.add_argument("--saves-unit", action="append", default=[], metavar="PATTERN:CHECK",
                   help="a file name pattern that is one complete save, with its check (zlib-xml, zlib, xml, any); repeatable")
    p.add_argument("--saves-max-bytes", type=int, metavar="BYTES", help="bound on the sum of the saved files")
    p.add_argument("--size", type=int, default=None, metavar="MIB",
                   help="the image's size; by default the content's, with room kept free for its saves")
    p.add_argument("--shape", metavar="DIR", help="a MUN Shape package folder, copied to content/mun-shape/ "
                   "(shape.json and the files it names); refused unless the console would use it whole")
    p.add_argument("--shape-partial", action="store_true",
                   help="with --shape: make the card even if the console would drop part of the package, or all of it")
    p.add_argument("--earlier-names", action="store_true",
                   help="make a card of the earlier naming generation (neptune.toml, neptune-save/1), for compatibility tests")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_create)
    p = sub.add_parser("inspect", help="validate an image offline without mounting or modifying it")
    p.add_argument("card", help="a game package (NAME.mun, NAME.mundisk), an image file, or a lab card name")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_inspect)
    p = sub.add_parser("hash", help="print the SHA-256 of an image, or of every file on it")
    p.add_argument("card", help="a game package (NAME.mun, NAME.mundisk), an image file, or a lab card name")
    p.add_argument("--files", action="store_true", help="one line per regular file: sha256 and path")
    p.add_argument("--ignore", action="append", default=[], metavar="PREFIX",
                   help="with --files: skip this path or directory (e.g. saves)")
    p.set_defaults(func=cmd_hash)
    p = sub.add_parser("convert", help="copy a card of the earlier names to a new card with MUN names (docs/game-cards.md); "
                       "never modifies the source")
    p.add_argument("source", help="lab card name (or .local/gamecards/<name>.img) with neptune.toml")
    p.add_argument("destination", help="new lab card name; must not exist")
    p.add_argument("--game-supports-mun-names", action="store_true",
                   help="state that the card's game works with MUN names (MUN_*, mun-save/1, /run/mun/card), "
                        "e.g. a current build of a recipe in this repository; the tool cannot prove it")
    p.set_defaults(func=cmd_convert)
    p = sub.add_parser("package-name", help="check a game package's file name (NAME.mun) by the rule the console "
                                            "reads; exit 0 or 1")
    p.add_argument("name", metavar="NAME", help="a file name or a path; only its base name is checked")
    p.add_argument("--json", action="store_true", help="the result and the rule's facts as one JSON object")
    p.set_defaults(func=cmd_package_name)
    sub.add_parser("variants", help="list the test card variants").set_defaults(func=cmd_variants)
    sub.add_parser("tools", help="show the e2fsprogs binaries and versions in use").set_defaults(func=cmd_tools)
    p = sub.add_parser("shape", help="MUN Shape packages (docs/shape.md): template, check, defective fixtures")
    shape_sub = p.add_subparsers(dest="shape_command", required=True)
    s = shape_sub.add_parser("init", help="write a template package (or copy a sample) into a folder")
    s.add_argument("folder")
    s.add_argument("--cover", metavar="PNG", help="fill the palette with the one the console would read from this cover")
    s.add_argument("--example", choices=("sea", "paper", "reef"), help="start from one of the sample packages instead")
    s.add_argument("--force", action="store_true",
                   help="replace existing regular files at the names written (never links or folders; nothing else is touched)")
    s.set_defaults(func=cmd_shape_init)
    s = shape_sub.add_parser("check", help="check a package folder, or the package on a card image, as a console "
                             "would; exit 0 all used, 2 otherwise")
    s.add_argument("target", help="a package folder, or a card: a name in .local/gamecards/ or an .img path")
    s.add_argument("--cover", metavar="PNG", help="for a folder: also show the palette the console would read "
                   "from this cover (a card's own cover is read)")
    s.add_argument("--report", action="store_true", help="add contrast ratios and the memory estimate")
    s.add_argument("--json", action="store_true", help="the normalised package, files, notes and estimates as JSON")
    s.set_defaults(func=cmd_shape_check)
    s = shape_sub.add_parser("variants", help="list the defective packages, or write them all into OUT")
    s.add_argument("out", nargs="?")
    s.set_defaults(func=cmd_shape_variants)
    s = shape_sub.add_parser("export", help="export a package and its sources at the current commit, every file "
                             "listed with its SHA-256 (docs/shape.md, \"Exporting a package\")")
    s.add_argument("package", help="the package folder, in a Git checkout, its changes committed")
    s.add_argument("out", help="where to write <name>-<commit>/")
    s.add_argument("--sources", action="append", default=[], metavar="PATH",
                   help="a folder or file that makes the package, exported by its path in the repository (repeatable)")
    s.add_argument("--name", help="the export's name (default: the package folder's)")
    s.set_defaults(func=cmd_shape_export)
    s = shape_sub.add_parser("verify-export", help="check that an export is whole, as it was made; exit 0 or 2")
    s.add_argument("folder")
    s.add_argument("--expect", metavar="SHA256", help="the identity pinned (the SHA-256 of its export.json)")
    s.set_defaults(func=cmd_shape_verify_export)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if sys.platform == "win32":
        # e2fsprogs does not run on Windows, and the lab's process and lock
        # checks here are POSIX ones.
        print("error [host_unsupported]: mun-card necesita e2fsprogs (mke2fs, debugfs, e2fsck) y no funciona en "
              "Windows; úsalo dentro de WSL 2. La imagen descargada trae sus tarjetas ya creadas.", file=sys.stderr)
        return 1
    try:
        return args.func(args)
    except CardError as exc:
        print(f"error [{exc.code}]: {exc.message}" + (f" ({exc.detail})" if exc.detail else ""), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
