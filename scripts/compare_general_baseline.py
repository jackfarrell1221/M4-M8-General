"""Compare all five seat riser concepts and one C5 run with baseline/general.

    python -m scripts.compare_general_baseline runs/<c5-run-id>
    python -m scripts.compare_general_baseline runs/<c5-run-id> --write

This covers what compare_c5_baseline leaves out: M4 and M5 results and DFMEA
text for C1 to C5, and hashes of the C5 mesh, node sets, decks, DFMEA table,
RTM and load-path image. Mesh hashes are only comparable on the platform that
wrote the reference. ``--write`` replaces the reference. Use it only when a
change has been approved. ``baseline/general/decisions.json`` lists changes that the
engineer decided on, with their exact new values. Exit code 0 means everything matched.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from core.project import load_project
from modules.m4_concepts.templates import generate_concept
from modules.m5_screening.screener import screen_concepts
from modules.m6_dfmea.dfmea_generator import generate_dfmea
from scripts.compare_c5_baseline import CONCEPT, DECKS, PATH_KEYS, AllowedDifference, _apply_allowed, _differences

BASELINE = Path(__file__).resolve().parents[1] / "baseline" / "general"
CONCEPTS_FILE = "concepts.json"
RUN_FILE = "c5_run_files.json"
DECISIONS_FILE = "decisions.json"
# The coarse M5 first mode repeats to about 2e-6 from run to run, because its solver starts from a random vector
# in the reference. Everything else is compared at 1e-6, and a pass or fail must always be identical.
SCREENING_TOLERANCE = 1e-5
RUN_FILES = (
    "m4_concepts/load_path.png", f"m6_dfmea/{CONCEPT}_dfmea.csv", f"m6_dfmea/{CONCEPT}_dfmea.json",
    f"m6_dfmea/{CONCEPT}_dfmea_method.json", "m7_dvp/rtm_v1.sdoc",
    f"m8_cae/{CONCEPT}_mesh.inp", f"m8_cae/{CONCEPT}_sets.inp",
    *(f"m8_cae/{CONCEPT}_{case}.inp" for case in DECKS),
)


def snapshot_concepts(only: set[str] | None = None) -> dict:
    """Build, check, screen and draft the DFMEA for the default concepts, or only for those named."""
    with TemporaryDirectory() as directory:
        out = Path(directory)
        # The reference was saved before missing locating features failed M4. The gate has its own tests.
        project = load_project().without_locator_gate()
        built = [generate_concept(params, out_dir=out, project=project) for params in project.concepts()
                 if only is None or params.concept_id in only]
        screening = screen_concepts(built, out_dir=out / "m5", project=project)
        return json.loads(json.dumps({
            "m4": [{"artifact": artifact.model_dump(exclude=PATH_KEYS), "dfm": dfm.model_dump()}
                   for artifact, dfm in built],
            "m5": screening.model_dump(),
            "m6": {artifact.parameters.concept_id: [row.model_dump() for row in generate_dfmea(artifact)]
                   for artifact, _ in built},
        }))


def _content_hash(path: Path) -> str:
    """Hash image pixels, or text without its platform-specific line endings."""
    data = Image.open(path).tobytes() if path.suffix == ".png" else path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def snapshot_run(run: Path) -> dict:
    """Hash the files of a C5 run and keep its mesh report. A missing file is recorded as None."""
    report = run / "m8_cae" / "mesh_report.json"
    mesh = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else None
    if mesh:
        mesh.pop("mesh_file")
    return {"platform": platform.system(), "mesh_report": mesh,
            "sha256": {name: _content_hash(run / name) if (run / name).is_file() else None for name in RUN_FILES}}


def _by_concept(snapshot: dict) -> dict:
    """Key the results by concept, so that a change in ranking does not hide which concept changed."""
    screening = {key: value for key, value in snapshot["m5"].items() if key != "scores"}
    scores = snapshot["m5"]["scores"]
    return {"m4": {item["artifact"]["parameters"]["concept_id"]: item for item in snapshot["m4"]},
            "m5": {**screening, "ranking": [item["concept_id"] for item in scores],
                   "scores": {item["concept_id"]: item for item in scores}},
            "m6": snapshot["m6"]}


def decided_differences(baseline: Path = BASELINE) -> tuple[AllowedDifference, ...]:
    """Changes the engineer decided after the reference was saved. The reference file itself stays as it was."""
    path = baseline / DECISIONS_FILE
    decisions = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    return tuple(AllowedDifference(CONCEPTS_FILE, where, value, item["reason"])
                 for item in decisions for where, value in item["values"].items())


def reference_ids(baseline: Path = BASELINE) -> set[str]:
    """Concepts in the reference. One added later is not compared, and must not change the others."""
    saved = json.loads((baseline / CONCEPTS_FILE).read_text(encoding="utf-8"))
    return {item["artifact"]["parameters"]["concept_id"] for item in saved["m4"]}


def compare_concepts(new: dict, baseline: Path = BASELINE,
                     allowed: tuple[AllowedDifference, ...] | None = None) -> list[str]:
    allowed = decided_differences(baseline) if allowed is None else allowed
    reference = _by_concept(json.loads((baseline / CONCEPTS_FILE).read_text(encoding="utf-8")))
    new = _by_concept(new)
    found = _apply_allowed(CONCEPTS_FILE, reference, new, allowed)
    for module, tolerance in (("m4", 1e-6), ("m5", SCREENING_TOLERANCE), ("m6", 1e-6)):
        found += _differences(reference[module], new[module], tolerance, f"/{module}", ignored=frozenset())
    return found


def compare_run(new: dict, baseline: Path = BASELINE) -> list[str]:
    reference = json.loads((baseline / RUN_FILE).read_text(encoding="utf-8"))
    missing = [f"{name}: missing from the new run" for name, digest in new["sha256"].items() if digest is None]
    return missing or _differences(reference, new, 0.0, ignored=frozenset())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path, help="C5 run directory")
    parser.add_argument("--write", action="store_true", help="Replace the reference with these results")
    args = parser.parse_args()
    concepts, run = snapshot_concepts(None if args.write else reference_ids()), snapshot_run(args.run)
    if args.write:
        if missing := [name for name, digest in run["sha256"].items() if digest is None]:
            parser.error(f"The run is incomplete: {missing}")
        BASELINE.mkdir(parents=True, exist_ok=True)
        for name, content in ((CONCEPTS_FILE, concepts), (RUN_FILE, run)):
            (BASELINE / name).write_text(json.dumps(content, indent=1) + "\n", encoding="utf-8", newline="\n")
            print(f"Wrote {BASELINE / name}")
        return 0
    failed = False
    for label, found in (("C1 to C5 concepts", compare_concepts(concepts)), ("C5 run files", compare_run(run))):
        failed |= bool(found)
        print(f"{'DIFFERENT' if found else 'MATCH':<10}{label}")
        for line in found[:20]:
            print(f"            {line}")
        if len(found) > 20:
            print(f"            and {len(found) - 20} more")
    for reason in dict.fromkeys(item.reason for item in decided_differences()):
        print(f"DECIDED   {reason}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
