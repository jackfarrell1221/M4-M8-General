"""Reproduce the C5 demonstrator and optionally run one exploratory CalculiX case."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path

from modules.m4_concepts.templates import default_rear_inboard_concepts
from modules.m7_dvp.evidence import read_plan, solve_and_record
from modules.m9_results.assess import REPORT_PATH, assess_run, format_report
from orchestrator import run_m4_to_m8_pipeline
from workbench.server import refresh_manifest_artifact, write_json


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("runs/c5-example"),
                        help="New run directory (default: runs/c5-example)")
    parser.add_argument("--solve", choices=["DVP-04-WORK", "DVP-04-STIFF-X", "DVP-04-STIFF-Z", "all"],
                        help="Run one nominal, exploratory case, or all eight, with the installed CalculiX "
                             "executable, then write the M9 report")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out} already exists. Pass a new path with --out.")

    concept = next(item for item in default_rear_inboard_concepts() if item.concept_id == "C5_gusseted_L_2p8")
    started = datetime.now(timezone.utc).isoformat()
    run_m4_to_m8_pipeline(run_dir=args.out, concept_parameters=[concept])
    request = args.out / "workbench_request.json"
    write_json(request, {"created_at": started, "gated": False})
    refresh_manifest_artifact(args.out, request)

    if args.solve:
        plan, _ = read_plan(args.out)
        activities = ([case["dvp_id"] for case in plan["cae_load_cases"]] if args.solve == "all" else [args.solve])
        completed = True
        for activity in activities:
            started_case = datetime.now(timezone.utc)
            record = solve_and_record(args.out, activity, allow_exploratory=True, timeout_s=3600)
            for name in [record["file"], *record.get("output_files", [])]:
                refresh_manifest_artifact(args.out, args.out / name)
            seconds = (datetime.now(timezone.utc) - started_case).total_seconds()
            print(f"{activity}: {record['outcome']} in {seconds:.0f} s -> {args.out / record['file']}", flush=True)
            completed &= bool((record.get("solver_result") or {}).get("completed"))
        report = assess_run(args.out)
        refresh_manifest_artifact(args.out, args.out / REPORT_PATH)
        print(format_report(report))
        return 0 if completed else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
