"""What-if: solve one saved crash case again with one thing changed.

    python -m scripts.what_if_crash_case runs/<source run> <load case> --hold Y --out runs/<new folder> [--check]
    python -m scripts.what_if_crash_case runs/<source run> <load case> --turned --out runs/<new folder> [--check]

``--hold Y`` keeps the loaded clamp from tipping about Y. It stands in for a rail bolted to the loaded face. A real rail is not
perfectly stiff, so this is the most help it could give. ``--turned`` turns the part round on its floor bolt. The mesh stays as it
is and the force along X changes sign, which is the same thing for a case without a sideways force or a moment.

Both are assumptions, not requirements. The result is screening only and never a pass: this script writes no evidence record, and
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


def what_if_deck(text: str, axis: int | None, check: bool) -> tuple[str, str, str]:
    """The deck with one rotation of the loaded clamp fixed, or turned round when ``axis`` is None. Also its two loaded nodes."""
    label = HELD if axis else TURNED
    ref = re.search(r"\*CLOAD\n(\d+), 1,", text)[1]
    rot = re.search(rf"REF NODE={ref}, ROT NODE=(\d+)", text)[1]
    floor = re.findall(r"REF NODE=(\d+), ROT NODE=(\d+)", text)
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
    levels = "1\n" if check else "".join(f"{level:g}\n" for level in LEVELS)
    text = re.sub(r"(\*TIME POINTS, NAME=LOAD_LEVELS\n)(?:[\d.]+\n)+", rf"\g<1>{levels}", text)
    text = text.replace("INC=100", "INC=400")                         # room for the extra load levels
    text = text.replace("*EL PRINT", "*NODE PRINT, NSET=NSET_HELD_NODES, TIME POINTS=LOAD_LEVELS\nU, RF\n*EL PRINT", 1)
    text = re.sub(r"\*(?:NODE|EL) FILE[^\n]*\n[^\n]*\n", "", text)     # the text output holds everything that is read
    if check:
        text = re.sub(r"(\*STATIC[^\n]*\n)[^\n]*", r"\g<1>1.0, 1.0", text)
        text = re.sub(r"(?m)^(\d+, [123], )(-?[\d.]+)$", lambda row: f"{row[1]}{float(row[2]) / 100}"
                      if row.start() > text.index("*CLOAD") else row[0], text)
    return f"** {label}\n" + text, ref, rot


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
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--minutes", type=float, default=90.0)
    args = parser.parse_args()

    deck = next((args.source / "m8_cae").glob(f"*_{args.load_case}.inp"))
    text = deck.read_text(encoding="utf-8")
    end = float(re.search(r"\*PLASTIC[^\n]*\n(?:[^*\n]+\n)*?([^*\n]+)\n(?=\*)", text)[1].split(",")[1])
    folder = args.out / ("check" if args.check else "solve")
    folder.mkdir(parents=True)                                         # never over an earlier solve
    sources = [deck, *deck.parent.glob("*_mesh.inp"), *deck.parent.glob("*_sets.inp")]
    for path in sources[1:]:
        shutil.copy(path, folder)
    new, ref, rot = what_if_deck(text, "XYZ".index(args.hold) + 1 if args.hold else None, args.check)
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
            "loaded_node": ref, "rotation_node": rot, "curve_ends_at": end, "stopped_because": reason,
            "return_code": process.returncode, "seconds": round(time.monotonic() - started),
            "load_fraction_reached": load_fraction(dat.with_suffix(".sta")),
            "source_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sources},
            "deck_sha256": hashlib.sha256((folder / deck.name).read_bytes()).hexdigest()}
    (folder / "what_if.json").write_text(json.dumps(note, indent=2), encoding="utf-8")
    print(json.dumps(note, indent=2))


if __name__ == "__main__":
    main()
