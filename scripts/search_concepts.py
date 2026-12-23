"""Search the dimensions of several shapes with M4 and M5. No CalculiX solve, and no limit is changed.

    python -m scripts.search_concepts seat_riser --out runs/<name>

Draws candidates in the ranges of projects/<id>/search.yaml, builds and checks each one with M4, and screens those that
pass with M5 in the thinnest sheet. Every candidate is kept in search.json with the reason it was dropped.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from copy import copy
from functools import partial
from pathlib import Path

import numpy as np
import yaml

from core.project import PROJECTS, Project, load_project
from modules.m4_concepts.templates import generate_concept
from modules.m5_screening.screener import screen_concepts
from orchestrator import hash_files, source_files
from scripts.run_project import at_thickness


def spread(rng: np.random.Generator, count: int, size: int) -> np.ndarray:
    """Latin hypercube: each dimension is cut into ``count`` equal parts, and each part is used once."""
    return (np.stack([rng.permutation(count) for _ in range(size)], axis=1) + rng.random((count, size))) / count


def draw(ranges: dict, count: int, rng: np.random.Generator) -> list[dict]:
    """Candidates with every range filled evenly, to 0.1 mm. A single number is held."""
    names = [name for name, value in ranges.items() if isinstance(value, list)]
    held = {name: value for name, value in ranges.items() if name not in names}
    low, high = (np.array([ranges[name][i] for name in names]) for i in (0, 1))
    return [{**held, **{name: round(float(value), 1) for name, value in zip(names, row)}}
            for row in low + spread(rng, count, len(names)) * (high - low)]


def around(ranges: dict, best: dict, share: float) -> dict:
    """The part of each range that lies close to one candidate."""
    return {name: [max(value[0], best[name] - share * (value[1] - value[0])), min(value[1], best[name] + share * (value[1] - value[0]))]
            if isinstance(value, list) else value for name, value in ranges.items()}


def closeness(checks: list[dict]) -> float | None:
    """The worst of the M5 limits as a ratio. 1 is on the limit and more is inside it."""
    ratios = [item["value"] / item["limit"] if item["operator"] == ">=" else item["limit"] / max(item["value"], 1e-9)
              for item in checks]
    return round(min(ratios), 4) if ratios else None


def front(rows: list[dict]) -> list[dict]:
    """Candidates that no other one beats on both mass and closeness, lightest first."""
    kept, best = [], -1.0
    for row in sorted(rows, key=lambda item: (item["mass_g"], -item["closeness"])):
        if row["closeness"] > best:
            kept.append(row)
            best = row["closeness"]
    return kept


def with_clamp(project: Project, radius: float) -> Project:
    other = copy(project)
    other.spec = project.spec.model_copy(update={"interfaces": tuple(
        item.model_copy(update={"clamp_radius_mm": radius}) if item.clamp_radius_mm else item for item in project.spec.interfaces)})
    return other


def build(project_id: str, thickest: float, thinnest: float, sizes: dict) -> dict:
    """M4 at the nominal and thinnest sheet, and the mass in the thickest."""
    project, row = load_project(project_id), {"concept_id": sizes["concept_id"], "shape": sizes["template_name"], "sizes": sizes}
    with tempfile.TemporaryDirectory() as directory:
        try:
            concept = project.concept(sizes)
            made, dfm = generate_concept(concept, Path(directory), project=project)
            thin, thin_dfm = generate_concept(at_thickness(project, concept, thinnest), Path(directory), project=project)
        except ValueError as error:      # the builder names what cannot be made
            return {**row, "stage": "M4", "why": [f"Not buildable: {error}"]}
    # Mass rises with thickness by nearly the same step, and the thickest sheet is above the allowed nominal range.
    heavy = made.mass_g + (made.mass_g - thin.mass_g) * (thickest - concept.thickness_mm) / (concept.thickness_mm - thinnest)
    why = list(dfm.violations) + [f"Not checked: {item}" for item in dfm.unevaluated_checks]
    why += [f"At {thinnest:g} mm: {item}" for item in thin_dfm.violations]
    if heavy > project.mass_limit_g:
        why.append(f"{project.spec.dfm.mass_requirement}: {heavy:.1f} g in {thickest:g} mm sheet exceeds {project.mass_limit_g:.1f} g")
    production = [item.model_dump() for item in dfm.production["checks"]] if dfm.production else []
    room = [note for note in (dfm.production or {}).get("notes", []) if "to spare" in note]
    return {**row, "stage": "M4", "why": why, "mass_g": made.mass_g, "mass_thickest_g": round(heavy, 2),
            "production": production, "little_room": room}


def screen(project_id: str, thinnest: float, row: dict, clamp: float | None = None) -> dict:
    """M5 in the thinnest sheet."""
    project = load_project(project_id)
    project = with_clamp(project, clamp) if clamp else project
    with tempfile.TemporaryDirectory() as directory:
        concept = at_thickness(project, project.concept(row["sizes"]), thinnest)
        try:
            score = screen_concepts([generate_concept(concept, Path(directory), project=project)], Path(directory) / "m5",
                                    project=project).scores[0]
        except Exception as error:       # gmsh raises plain exceptions. One mesh that fails must not end the search
            return {**row, "stage": "M5", "checks": [], "closeness": None, "finer_mesh": None,
                    "why": [*row["why"], f"M5 did not finish: {error}"]}
    names = {item.name for item in project.spec.screening.checks}
    checks = [item.model_dump() for item in score.gate_checks if item.name in names]
    done = all(item["value"] is not None for item in checks)
    finer = score.mesh_sensitivity.status if score.mesh_sensitivity else None
    return {**row, "stage": "M5", "checks": checks, "closeness": closeness(checks) if done else None, "finer_mesh": finer,
            "why": row["why"] + [f"{item['name']}: {item['value']:.2f} {item['unit']}, limit {item['limit']:g}" if done
                                 else f"{item['name']}: not evaluated" for item in checks if item["status"] != "PASS"]}


def route(row: dict) -> str:
    """Whether the shape follows the stated production route."""
    failed = [item["name"] for item in row.get("production", []) if item["status"] != "PASS"]
    return "breaks: " + ", ".join(failed) if failed else "as stated"


def quiet() -> None:
    """Let other programs go first."""
    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x4000)      # below normal
    else:
        os.nice(5)


def search(project_id: str, plan: dict, pool) -> dict:
    project, rng = load_project(project_id), np.random.default_rng(plan["seed"])
    thin, thick = plan["thinnest_mm"], plan["thickest_mm"]
    ranges = {shape: {**plan["common"], **(own or {})} for shape, own in plan["shapes"].items()}
    rows: list[dict] = []

    def run(drawn: list[dict], keep: int | None) -> None:
        """Build all, then screen the first ``keep`` of each shape that pass M4."""
        built = list(pool.map(partial(build, project_id, thick, thin), drawn))
        taken, chosen = Counter(), []
        for row in built:
            if row["why"]:
                rows.append(row)
            elif keep is not None and taken[row["shape"]] >= keep:
                rows.append({**row, "why": ["Passed M4. Not screened, because enough of this shape were."]})
            else:
                taken[row["shape"]] += 1
                chosen.append(row)
        rows.extend(pool.map(partial(screen, project_id, thin), chosen))
        print(f"{len(drawn)} built, {len(chosen)} screened", flush=True)

    def named(shape: str, sizes: list[dict], mark: str) -> list[dict]:
        return [{"concept_id": f"{shape}_{mark}{i:03d}", "template_name": shape, **item} for i, item in enumerate(sizes, 1)]

    run([item for shape in ranges for item in named(shape, draw(ranges[shape], plan["tries"], rng), "a")], plan["screen"])
    refine = plan["refine"]
    screened = [row for row in rows if row.get("closeness") is not None]
    close = []
    for kind in sorted({route(row) for row in screened}):
        best = sorted((row for row in screened if route(row) == kind),
                      key=lambda row: (bool(row["little_room"]), -row["closeness"]))[:refine["best"]]
        close += [item for n, row in enumerate(best, 1) for item in named(
            row["shape"], draw(around(ranges[row["shape"]], row["sizes"], refine["share_of_range"]), refine["around"], rng),
            f"{'b' if kind == 'as stated' else 'w'}{n}")]
    run(close, None)

    control = [screen(project_id, thin, {**build(project_id, thick, thin, item.model_dump())}) for item in project.concepts()
               if item.concept_id in plan["control"]]
    passed = [row for row in rows if row["stage"] == "M5" and not row["why"] and row["finer_mesh"] != "OUTCOME_CHANGED"]
    shortlist = []
    for kind in sorted({route(row) for row in passed}):
        # A candidate that only just meets a forming rule is what this search is meant to replace.
        roomy = front([row for row in passed if route(row) == kind and not row["little_room"]])
        shortlist += [roomy[i] for i in sorted({0, len(roomy) // 2, len(roomy) - 1})] if roomy else []
    def clamps(row: dict) -> dict:
        tried = {f"{radius:g}": screen(project_id, thin, row, radius) for radius in plan["clamp_radii_mm"]}
        return {**row, "clamp": {radius: {key: item[key] for key in ("checks", "closeness", "why")} for radius, item in tried.items()}}

    control, shortlist = [clamps(row) for row in control], [clamps(row) for row in shortlist]
    return {"candidates": rows, "control": control, "shortlist": shortlist}


def report(found: dict) -> str:
    lines = ["shape                  drawn  pass M4  in M5  pass M5  closest  limit that stops it"]
    for shape in dict.fromkeys(row["shape"] for row in found["candidates"]):
        rows = [row for row in found["candidates"] if row["shape"] == shape]
        in_m5 = [row for row in rows if row["stage"] == "M5"]
        best = max((row for row in in_m5 if row["closeness"] is not None), key=lambda row: row["closeness"], default=None)
        stops = Counter(reason.split(":")[0] for row in in_m5 for reason in row["why"]).most_common(1)
        built = sum(row["stage"] == "M5" or row["why"][0].startswith("Passed M4") for row in rows)
        lines.append(f"{shape:22s} {len(rows):5d}  {built:7d}  {len(in_m5):5d}  {sum(not row['why'] for row in in_m5):7d}  "
                     f"{best['closeness'] if best else 0:7.2f}  {stops[0][0] if stops else ''}   [{route(best) if best else 'not screened'}]")
        if best:
            lines.append("    " + ", ".join(f"{item['name']} {item['value']:.2f} {item['unit']} ({item['operator']} {item['limit']:g})"
                                             for item in best["checks"]))
    for title, rows in (("Control", found["control"]), ("Shortlist", found["shortlist"])):
        lines.append(f"\n{title}:" + ("" if rows else " none"))
        for row in rows:
            lines.append(f"  {row['concept_id']}: {row['mass_g']:.1f} g, {row['mass_thickest_g']:.1f} g in the thickest sheet, closest limit "
                         f"{row['closeness']}, {route(row)}, {len(row['little_room'])} forming rules with little room, "
                         + ("passes" if not row["why"] else "; ".join(row["why"])))
            lines += [f"    clamp radius {radius} mm: closest limit {item['closeness']}, {'passes' if not item['why'] else '; '.join(item['why'])}"
                      for radius, item in row.get("clamp", {}).items()]
    if not any(route(row) == "as stated" for row in found["shortlist"]):
        lines.append("\nNo candidate that follows the stated production route passed every check with room to spare.")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", help="Folder name under projects/")
    parser.add_argument("--out", type=Path, required=True, help="New run directory")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--only", metavar="SHAPE", help="Search one shape of the file")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out} already exists. Pass a new path with --out.")
    source = PROJECTS / args.project / "search.yaml"
    plan = yaml.safe_load(source.read_text(encoding="utf-8"))
    if args.only:
        if args.only not in plan["shapes"]:
            parser.error(f"{args.only} is not a shape of {source.name}. Use one of: {', '.join(plan['shapes'])}.")
        plan["shapes"] = {args.only: plan["shapes"][args.only]}
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
    # Recorded before the search, so a later edit cannot be mistaken for what was used.
    inputs, code = hash_files([source, *load_project(args.project).input_files()]), hash_files([Path(__file__), *source_files()])
    with ProcessPoolExecutor(args.workers, initializer=quiet) as pool:
        found = search(args.project, plan, pool)
    args.out.mkdir(parents=True)
    (args.out / "search.json").write_text(json.dumps(
        {"project": args.project, "status": "SCREENING_ONLY", "plan": plan, "source_inputs": inputs,
         "source_code": code, **found}, indent=1), encoding="utf-8")
    text = report(found)
    (args.out / "search.txt").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
