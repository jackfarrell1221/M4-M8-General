"""M9: read two solved runs of one concept, at two sheet thicknesses, as one worst case.

    uv run --no-sync python -m modules.m9_results.thickness runs/<run> runs/<other thickness>

Nothing is solved here. Each criterion takes the worse of the two saved values and names the sheet it came from. It is
NOT_EVALUATED when either run has no current value. The file goes into the first run; the second is only read.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from core.project import run_project
from modules.m7_dvp.evidence import read_plan
from modules.m9_results.assess import REPORT_PATH, assess_run
from modules.m9_results.checks import meets, sha256
from schemas.pipeline import M9FinerWorst, M9Report, M9ThicknessRun, M9WorstThickness, M9WorstValue
from schemas.versions import M9_WORST_THICKNESS, schema_tag

WORST_PATH = Path("m9_results") / "worst_thickness.json"
USED = ("m7_dvp/*.json", "m8_cae/*.inp", "m8_cae/*.json", "verification_evidence/*.json", REPORT_PATH.as_posix())


class NotComparable(ValueError):
    """The two runs are not the same part at two thicknesses."""


def base_concept(concept_id: str) -> str:
    """The concept without its thickness suffix."""
    return concept_id.split("_at_")[0]


def _metadata(run: Path, concept_id: str) -> Path:
    return run / "m4_concepts" / f"{concept_id}_metadata.json"


def _files(run: Path, concept_id: str) -> dict[str, str]:
    paths = {path for pattern in USED for path in run.glob(pattern)} | {_metadata(run, concept_id)}
    return {path.relative_to(run).as_posix(): sha256(path) for path in sorted(paths) if path.is_file()}


def _read(run: Path) -> tuple[M9Report, dict]:
    path = run / REPORT_PATH
    if not path.is_file():
        raise NotComparable(f"{run.name} has no M9 report. Run M9 on it first.")
    report = M9Report.model_validate_json(path.read_text(encoding="utf-8"))
    if any(case.solver_status == "COMPLETED" and case.force_balance is None for case in report.cases):
        raise NotComparable(f"The M9 report of {run.name} was made before the force balance check. Run M9 on it again.")
    metadata = _metadata(run, report.concept_id or "")
    if not metadata.is_file():
        raise NotComparable(f"{run.name} has no saved part data for {report.concept_id}.")
    return report, json.loads(metadata.read_text(encoding="utf-8"))


def _values(run: Path, report: M9Report) -> dict[tuple[str, str], tuple[float | None, str, str]]:
    """Value, status and reason per criterion. Whether each result is still current is worked out again here."""
    fresh = {case.dvp_id: case for case in assess_run(run, write=False, check_output=False).cases}
    found = {}
    for case in report.cases:
        now = fresh.get(case.dvp_id)
        for item in case.criteria:
            if now is None or now.solver_status != "COMPLETED":
                value, status, reason = None, "NOT_EVALUATED", "not solved"
            elif now.model_currency != "CURRENT":
                value, status, reason = None, "NOT_EVALUATED", "the result is out of date"
            elif now.evidence_id != case.evidence_id:
                value, status, reason = None, "NOT_EVALUATED", "solved again since its M9 report; run M9 on it again"
            elif item.status not in {"PASS", "FAIL"} or item.value is None:
                value, status, reason = None, "NOT_EVALUATED", item.reason or "no value"
            else:
                value, status, reason = item.value, item.status, ""
            found[case.dvp_id, item.metric] = value, status, reason
    return found


def _finer(report: M9Report) -> dict[tuple[str, str], tuple[float, float]]:
    """Mesh size and value of each criterion on the finest mesh that was tried."""
    found = {}
    for size in sorted((s for s in (report.mesh_check.sizes if report.mesh_check else []) if s.finer and s.size_mm),
                       key=lambda s: -s.size_mm):
        found.update({(item.dvp_id, item.metric): (size.size_mm, item.other_mesh) for item in size.changes})
    return found


def combine(run: Path, other: Path, *, write: bool = True) -> M9WorstThickness:
    """The worse value of each criterion over two runs of the same concept."""
    pair = [(path, *_read(path)) for path in (run, other)]
    parts = [dict(metadata["parameters"]) for _, _, metadata in pair]
    names = [part.pop("concept_id") for part in parts]
    sheets = [part.pop("thickness_mm") for part in parts]
    if base_concept(names[0]) != base_concept(names[1]):
        raise NotComparable(f"{run.name} is {names[0]} and {other.name} is {names[1]}.")
    if sheets[0] == sheets[1]:
        raise NotComparable(f"Both runs use {sheets[0]:g} mm sheet.")
    changed = sorted(key for key in parts[0].keys() | parts[1].keys() if parts[0].get(key) != parts[1].get(key))
    if changed:
        raise NotComparable("The two parts differ in more than thickness: " + ", ".join(changed) + ".")
    limits = [{(case.dvp_id, item.metric): (item.operator, item.limit, item.unit, case.screening_only)
               for case in report.cases for item in case.criteria} for _, report, _ in pair]
    if limits[0] != limits[1]:
        raise NotComparable("The two runs were not judged against the same checks and limits.")

    found = [_values(path, report) for path, report, _ in pair]
    finer = [_finer(report) for _, report, _ in pair]
    labels = [f"{sheet:g} mm" for sheet in sheets]
    criteria = []
    for key, (operator, limit, unit, screening) in limits[0].items():
        sides = [values[key] for values in found]
        value = sheet = None
        missing = [f"{label}: {reason}" for label, (_, status, reason) in zip(labels, sides) if status == "NOT_EVALUATED"]
        if missing:
            status = "NOT_EVALUATED"
            if len({side[1:] for side in sides}) == 1:
                missing = [f"both: {sides[0][2]}"]
            missing += [f"{label}: already FAILS alone" for label, side in zip(labels, sides) if side[1] == "FAIL"]
        else:
            index = (max if operator in {"<", "<="} else min)((0, 1), key=lambda i: sides[i][0])
            value, sheet = sides[index][0], sheets[index]
            status = "FAIL" if any(side[1] == "FAIL" for side in sides) else "PASS"
        repeats, beside = [values.get(key) for values in finer], None
        if value is not None and all(repeats) and repeats[0][0] == repeats[1][0]:
            index = (max if operator in {"<", "<="} else min)((0, 1), key=lambda i: repeats[i][1])
            beside = M9FinerWorst(size_mm=repeats[index][0], value=repeats[index][1], thickness_mm=sheets[index],
                                  meets_limit=meets(repeats[index][1], operator, limit))
        criteria.append(M9WorstValue(
            finer_mesh=beside, dvp_id=key[0], metric=key[1], operator=operator, limit=limit, unit=unit, status=status, value=value,
            thickness_mm=sheet, values={label: side[0] for label, side in zip(labels, sides)}, screening_only=screening,
            reason="; ".join(missing)))
    masses = [float(metadata["mass_g"]) for _, _, metadata in pair]
    limit = run_project(run).mass_limit_g
    if limit is not None:
        heavier = max((0, 1), key=lambda i: masses[i])
        criteria.append(M9WorstValue(
            dvp_id="CAD", metric="mass_g", operator="<=", limit=limit, unit="g", value=masses[heavier],
            thickness_mm=sheets[heavier], status="PASS" if masses[heavier] <= limit else "FAIL",
            values=dict(zip(labels, masses)), reason="From the CAD volume, not weighed."))
    result = M9WorstThickness(
        **schema_tag(M9_WORST_THICKNESS), concept_id=base_concept(names[0]), created_at=datetime.now(timezone.utc),
        runs=[M9ThicknessRun(run_id=path.name, concept_id=name, thickness_mm=sheet, mass_g=mass,
                             m9_report_sha256=sha256(path / REPORT_PATH), files=_files(path, name))
              for (path, _, _), name, sheet, mass in zip(pair, names, sheets, masses)],
        criteria=criteria)
    if write:
        (run / WORST_PATH).write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result


def read_worst(run: Path) -> M9WorstThickness | None:
    path = run / WORST_PATH
    return M9WorstThickness.model_validate_json(path.read_text(encoding="utf-8")) if path.is_file() else None


def out_of_date(run: Path, saved: M9WorstThickness) -> list[str]:
    """Why the saved comparison no longer holds. Empty when every file it used is unchanged."""
    reasons = []
    for part in saved.runs:
        folder = run.parent / part.run_id if part.run_id != run.name else run
        now = _files(folder, part.concept_id)
        changed = sorted(name for name in now.keys() | part.files.keys() if now.get(name) != part.files.get(name))
        if changed:
            reasons.append(f"{part.run_id} changed: " + ", ".join(changed[:3]) + (" and more" if len(changed) > 3 else ""))
    return reasons


def evidence(run: Path) -> dict[str, str]:
    """Hashes of what the M9 page shows beside the cases, so that an approval covers it, new files included."""
    paths = [*run.glob("m9_results/*.json"), *run.glob("mesh_check/*.json")]
    found = {path.relative_to(run).as_posix(): sha256(path) for path in sorted(paths)}
    saved = read_worst(run)
    return {**found, "worst_thickness": "OUT OF DATE" if out_of_date(run, saved) else "current"} if saved else found


def partners(run: Path) -> list[Path]:
    """Runs beside this one that hold the same concept at another thickness."""
    found = []
    try:
        report, metadata = _read(run)
    except (NotComparable, ValueError):
        return []
    for path in sorted(run.parent.glob("*/" + REPORT_PATH.as_posix())):
        other = path.parents[1]
        if other == run:
            continue
        try:
            theirs, their_data = _read(other)
        except (NotComparable, ValueError, OSError):
            continue
        if (base_concept(theirs.concept_id) == base_concept(report.concept_id)
                and their_data["parameters"]["thickness_mm"] != metadata["parameters"]["thickness_mm"]):
            found.append(other)
    return found


def refresh(run: Path) -> dict:
    """Compare again with the run used last time, or with the only one there is. For the M9 page."""
    saved = read_worst(run)
    others = [run.parent / part.run_id for part in saved.runs if part.run_id != run.name] if saved else partners(run)
    if len(others) != 1:
        return {"status": "NOT_RUN", "reason": "No run of this concept at another sheet thickness was found." if not others
                else "Several runs could be compared (" + ", ".join(path.name for path in others)
                + "). Choose one with python -m modules.m9_results.thickness."}
    try:
        return {"status": "COMPARED", **combine(run, others[0]).model_dump(mode="json")}
    except (NotComparable, OSError) as error:
        return {"status": "NOT_COMPARED", "reason": str(error)}


def finer_text(item: M9WorstValue) -> str:
    """The worse value on the finer mesh in a few words."""
    finer = item.finer_mesh
    if finer is None:
        return ""
    return (f"{finer.value:.4g} {item.unit} at {finer.thickness_mm:g} mm sheet on the {finer.size_mm:g} mm mesh"
            + ("" if finer.meets_limit else ", OUTSIDE ITS LIMIT"))


def format_worst(result: M9WorstThickness) -> str:
    names = " and ".join(f"{part.run_id} ({part.thickness_mm:g} mm)" for part in result.runs)
    lines = [f"Worst thickness for {result.concept_id}, from {names}"]
    for item in result.criteria:
        value = "no value" if item.value is None else f"{item.value:.2f} at {item.thickness_mm:g} mm sheet"
        note = f" ({item.reason})" if item.reason else ""
        if item.finer_mesh:
            note += f"; {finer_text(item)}"
        lines.append(f"  {item.dvp_id:<15} {item.metric:<26} {value:<26} {item.operator} {item.limit:g} {item.unit}: "
                     f"{item.status}{' [screening]' if item.screening_only else ''}{note}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path, help="Run that keeps the comparison")
    parser.add_argument("other", type=Path, nargs="?", help="Same concept at another thickness; leave out to show the saved one")
    args = parser.parse_args(argv)
    run = args.run.resolve()
    try:
        result = combine(run, args.other.resolve()) if args.other else read_worst(run)
    except NotComparable as error:
        print(error)
        return 2
    if result is None:
        print(f"{run.name} has no saved comparison.")
        return 2
    print(format_worst(result))
    for part in result.runs:
        print(f"  {part.run_id} M9 report sha256 {part.m9_report_sha256}")
    old = out_of_date(run, result)
    print("  OUT OF DATE. " + "; ".join(old) if old else "  Up to date with both runs.")
    return 1 if old else 0


if __name__ == "__main__":
    sys.exit(main())