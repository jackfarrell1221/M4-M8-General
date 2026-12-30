"""What-if: solve one saved crash case again with one thing changed.

    python -m scripts.what_if_crash_case runs/<source run> <load case> --hold Y --out runs/<new folder> [--check]
    python -m scripts.what_if_crash_case runs/<source run> <load case> --turned --out runs/<new folder> [--check]
        [--force <along X> <along Z> --because "<where the two values come from>" --level 0.8333]

``--hold Y`` keeps the loaded clamp from tipping about Y. It stands in for a rail bolted to the loaded face. A real rail is not
perfectly stiff, so this is the most help it could give. ``--turned`` turns the part round on its floor bolt. The mesh stays as it
is and the force along X changes sign, which is the same thing for a case without a sideways force or a moment.

``--force`` puts another load, in newtons, in place of the one in the deck, as it acts before the part is turned round. ``--level``
saves one more share of the load.

``--washer 12 --washer-set <coupled set> --washer-face <face set> [<face set> ...]`` makes one rigid clamp wider, in mm from the
bolt axis, on the same mesh. The faces are flat and square to the bolt. The wider washer is taken as perfectly stiff.

All of these are assumptions, not requirements. The result is screening only and never a pass: this script writes no evidence record, and
nothing in the pipeline reads its folder. ``--check`` solves 1% of the load once, to see that the model does what is intended.
Otherwise the solve stops when the plastic strain passes the end of the steel curve, or at the time limit.
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np

from modules.m8_cae_prep.ccx_runner import find_ccx_binary, load_fraction, solver_environment

HELD = "WHAT-IF: rail stops tipping. Assumption, not from the RFQ. Screening only, published test data, never a pass."
TURNED = ("WHAT-IF: part turned round. Screening only, published test data, never a pass. "
          "Fit to the floor bolts of the car is not confirmed.")
LEVELS = [0.1, *(round(0.2 + 0.02 * number, 2) for number in range(41))]


def what_if_deck(text: str, axis: int | None, check: bool, new_force: tuple[float, float] | None = None,
                 because: str = "", more_levels: tuple[float, ...] = ()) -> tuple[str, str, str]:
    """The deck with one rotation of the loaded clamp fixed, or turned round when ``axis`` is None. Also its two loaded nodes."""
    label = HELD if axis else TURNED
    if new_force:
        label += f" Load changed, assumption: {because}."
    ref = re.search(r"\*CLOAD\n(\d+), 1,", text)[1]
    rot = re.search(rf"REF NODE={ref}, ROT NODE=(\d+)", text)[1]
    floor = re.findall(r"REF NODE=(\d+), ROT NODE=(\d+)", text)
    if new_force:
        for number, value in zip("13", new_force):
            text, changed = re.subn(rf"(?m)(\*CLOAD\n(?:\d+, [12], [^\n]*\n)*?{ref}, {number}, )[^\n]*", rf"\g<1>{value:.2f}", text, count=1)
            if not changed:
                raise SystemExit("The force was not found in the deck.")
    if axis or check:
        text = text[:text.index("** Remove all applied point loads")]  # the loading step only
    if axis:
        text = text.replace("*BOUNDARY\n", f"*BOUNDARY\n** {label}\n{rot}, {axis}, {axis}, 0.0\n", 1)
    else:
        force = {number: float(value) for number, value in re.findall(rf"(?m)^{ref}, ([123]), (-?[\d.]+)$", text)[:3]}
        moment = [float(value) for value in re.findall(rf"(?m)^{rot}, [123], (-?[\d.]+)$", text)]
        if force["2"] or any(moment):
            raise SystemExit("Only a case without a sideways force or a moment can be turned round this way.")
        text = text.replace(f"*CLOAD\n{ref}, 1, {force['1']:.2f}\n", f"*CLOAD\n{ref}, 1, {-force['1']:.2f}\n", 1)
        if f"{ref}, 1, {-force['1']:.2f}\n" not in text:
            raise SystemExit("The force along X was not found in the deck.")
    nodes = "\n".join(sorted({node for pair in floor for node in pair}))
    text = text.replace("*TIME POINTS", f"*NSET, NSET=NSET_HELD_NODES\n{nodes}\n*TIME POINTS", 1)
    levels = "1\n" if check else "".join(f"{level:.7g}\n" for level in sorted({*LEVELS, *more_levels}))
    text = re.sub(r"(\*TIME POINTS, NAME=LOAD_LEVELS\n)(?:[\d.]+\n)+", rf"\g<1>{levels}", text)
    text = text.replace("INC=100", "INC=400")                         # room for the extra load levels
    text = text.replace("*EL PRINT", "*NODE PRINT, NSET=NSET_HELD_NODES, TIME POINTS=LOAD_LEVELS\nU, RF\n*EL PRINT", 1)
    text = re.sub(r"\*(?:NODE|EL) FILE[^\n]*\n[^\n]*\n", "", text)     # the text output holds everything that is read
    if check:
        text = re.sub(r"(\*STATIC[^\n]*\n)[^\n]*", r"\g<1>1.0, 1.0", text)
        text = re.sub(r"(?m)^(\d+, [123], )(-?[\d.]+)$", lambda row: f"{row[1]}{float(row[2]) / 100}"
                      if row.start() > text.index("*CLOAD") else row[0], text)
    return f"** {label}\n" + text, ref, rot


def read_mesh_sets(mesh: str, sets: str) -> tuple[dict[int, tuple[float, ...]], dict[str, set[int]]]:
    """Node positions and named node sets of the two files that a deck includes."""
    rows = mesh[mesh.index("\n", mesh.index("*NODE")) + 1:mesh.index("*ELEMENT")].splitlines()
    nodes = {int(row[0]): tuple(map(float, row[1:4])) for row in (line.split(",") for line in rows if line[:1] not in ("", "*"))}
    groups: dict[str, set[int]] = {}
    for block in sets.split("*NSET, NSET=")[1:]:
        name, _, body = block.partition("\n")
        groups[name.strip()] = {int(number) for line in body.splitlines() if line[:1] not in ("", "*")
                                for number in line.split(",") if number.strip()}
    return nodes, groups


def wider_clamp(mesh: str, sets: str, name: str, faces: list[str], centre: tuple[float, ...], radius: float) -> tuple[str, dict]:
    """The sets file with every node of ``faces`` within ``radius`` of the bolt axis added to the clamp ``name``."""
    nodes, groups = read_mesh_sets(mesh, sets)
    old, added, reach = groups[name], set(), {}
    for face in faces:
        numbers = sorted(groups[face])
        points = np.array([nodes[number] for number in numbers])
        middle = points - points.mean(axis=0)
        spread, axes = np.linalg.eigh(middle.T @ middle)               # smallest first: the direction square to the face
        if spread[0] > 1e-9 * spread[2]:
            raise SystemExit(f"{face} is not flat.")
        offset = points - np.array(centre)
        away = np.linalg.norm(offset - np.outer(offset @ axes[:, 0], axes[:, 0]), axis=1)
        inside = {number for number, distance in zip(numbers, away) if distance <= radius + 1e-6}
        before = [float(distance) for number, distance in zip(numbers, away) if number in old]
        reach[face] = {"nodes_before": len(before), "nodes_now": len(inside | (old & set(numbers))),
                       "furthest_before_mm": round(max(before), 3),
                       "furthest_now_mm": round(max(float(d) for n, d in zip(numbers, away) if n in inside), 3)}
        added |= inside
    if not added - old:
        raise SystemExit("The wider clamp picks up no more nodes.")
    heading = f"*NSET, NSET={name}\n"
    if sets.count(heading) != 1:
        raise SystemExit(f"{name} was not found once in the sets file.")
    start = sets.index(heading) + len(heading)
    end = sets.find("*", start)
    members = sorted(old | added)
    body = "".join(", ".join(map(str, members[at:at + 10])) + "\n" for at in range(0, len(members), 10))
    return sets[:start] + body + (sets[end:] if end >= 0 else ""), reach


def largest_complete_strain(path: Path, start: int) -> tuple[float | None, int]:
    """The largest plastic strain in the tables finished since byte ``start``, and the byte to go on from."""
    with path.open("rb") as stream:
        stream.seek(start)
        data = stream.read()
    largest, done = None, 0
    for found in re.finditer(rb"equivalent plastic strain \([^\n]*\n\s*\n(.*?)\r?\n\r?\n", data, re.S):
        largest = max(largest or 0.0, float(np.loadtxt(found[1].decode().splitlines(), usecols=2).max()))
        done = found.end()
    return largest, start + done


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("load_case")
    change = parser.add_mutually_exclusive_group(required=True)
    change.add_argument("--hold", choices="XYZ")
    change.add_argument("--turned", action="store_true")
    parser.add_argument("--force", type=float, nargs=2, metavar=("X", "Z"))
    parser.add_argument("--because", default="")
    parser.add_argument("--level", type=float, action="append", default=[])
    parser.add_argument("--washer", type=float, metavar="RADIUS")
    parser.add_argument("--washer-set")
    parser.add_argument("--washer-face", nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--minutes", type=float, default=90.0)
    args = parser.parse_args()
    if args.force and not args.because:
        parser.error("--force needs --because, so that the label says where the load comes from")

    if args.washer and not (args.washer_set and args.washer_face):
        parser.error("--washer needs --washer-set and --washer-face")

    deck = next((args.source / "m8_cae").glob(f"*_{args.load_case}.inp"))
    text = deck.read_text(encoding="utf-8")
    end = float(re.search(r"\*PLASTIC[^\n]*\n(?:[^*\n]+\n)*?([^*\n]+)\n(?=\*)", text)[1].split(",")[1])
    folder = args.out / ("check" if args.check else "solve")
    folder.mkdir(parents=True)                                         # never over an earlier solve
    sources = [deck, *deck.parent.glob("*_mesh.inp"), *deck.parent.glob("*_sets.inp")]
    for path in sources[1:]:
        shutil.copy(path, folder)
    new, ref, rot = what_if_deck(text, "XYZ".index(args.hold) + 1 if args.hold else None, args.check,
                                 args.force, args.because, tuple(args.level))
    washer = None
    if args.washer:
        bolt = re.search(rf"NSET={args.washer_set}, REF NODE=(\d+)", text)[1]
        centre = tuple(map(float, re.search(rf"(?m)^{bolt}, ([^\n]+)$", text)[1].split(",")))
        path = folder / sources[2].name
        wider, reach = wider_clamp(sources[1].read_text(encoding="utf-8"), path.read_text(encoding="utf-8"),
                                   args.washer_set, args.washer_face, centre, args.washer)
        path.write_text(wider, encoding="utf-8")
        washer = {"radius_mm": args.washer, "set": args.washer_set, "faces": reach, "mesh": "unchanged",
                  "note": "Assumption, not from the RFQ: the washer is perfectly stiff, and the floor supports the part over the same circle."}
        new = f"** WHAT-IF: clamp {args.washer_set} widened to {args.washer:g} mm radius. {washer['note']}\n" + new
        print(json.dumps(washer, indent=2), flush=True)
    (folder / deck.name).write_text(new, encoding="utf-8")

    dat, started, reason = folder / f"{deck.stem}.dat", time.monotonic(), "finished"
    with (folder / "solver.log").open("wb") as log:
        process = subprocess.Popen([find_ccx_binary(), "-i", deck.stem], cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                                   env=solver_environment(), creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        size = place = 0
        while process.poll() is None:
            time.sleep(5)
            if time.monotonic() - started > 60 * args.minutes:
                reason = "time limit"
            elif dat.is_file() and dat.stat().st_size > size + 1_000_000:
                size = dat.stat().st_size
                strain, place = largest_complete_strain(dat, place)
                print(f"{time.monotonic() - started:5.0f} s  load {load_fraction(dat.with_suffix('.sta'))}  strain {strain}", flush=True)
                if strain is not None and strain > end:
                    reason = "plastic strain passed the end of the curve"
            if reason != "finished":
                process.terminate()
                process.wait()
    note = {"label": HELD if args.hold else TURNED, "source_run": args.source.name, "load_case": args.load_case, "held_rotation": args.hold, "turned_round": args.turned,
            "force_before_turning_N": args.force, "force_from": args.because or None,
            "wider_washer": washer,
            "loaded_node": ref, "rotation_node": rot, "curve_ends_at": end, "stopped_because": reason,
            "return_code": process.returncode, "seconds": round(time.monotonic() - started),
            "load_fraction_reached": load_fraction(dat.with_suffix(".sta")),
            "source_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sources},
            "deck_sha256": hashlib.sha256((folder / deck.name).read_bytes()).hexdigest()}
    (folder / "what_if.json").write_text(json.dumps(note, indent=2), encoding="utf-8")
    print(json.dumps(note, indent=2))


if __name__ == "__main__":
    main()
