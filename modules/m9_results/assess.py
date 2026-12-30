"""M9: read M8 solver evidence and report criterion-level status for every CAE case.

Four statuses stay separate:

* ``solver_status``: did CalculiX run to completion?
* ``model_currency``: does the result still describe the saved plan and deck inputs?
* ``acceptance_outcome``: do the captured values meet the configured checks?
* ``engineering_validity``: is the model fit for sign-off (copied from the solver record)?

A missing result is never a pass. Screening cases are reported, but flagged. Neither is a result whose forces do not
balance: ``checks.py`` works that out from the saved stresses.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from core.probes import loaded_set, probes_of, read_probe
from core.project import run_project
from modules.m7_dvp.evidence import apply_working_load_acceptance, case_model_inputs, read_plan, withhold_passes
from modules.m8_cae_prep.ccx_runner import (
    LOADED_REF, UNLOAD_REF, _parse_ccx_text, _reference_displacements, evaluate_acceptance, load_fraction,
)
from modules.m8_cae_prep.deck_builder import PUBLISHED_LABEL, PUBLISHED_TEST
from modules.m8_cae_prep.deck_manifest import MANIFEST_NAME, is_screening_case, read_deck_manifest
from modules.m8_cae_prep.working_load import reviewed_assembly
from modules.m9_results.checks import CaseOutput, mesh_check, plasticity
from schemas.pipeline import AcceptanceCheck, M9CaseReport, M9CriterionResult, M9ForceBalance, M9PeakStress, M9Plasticity, M9Report
from schemas.versions import M9_CASE_REPORT, VERIFICATION_EVIDENCE, check_schema, schema_tag

REPORT_PATH = Path("m9_results") / "m9_report.json"


def results_from_dat(text: str, *, has_unload: bool, loaded_ref: str = LOADED_REF) -> dict[str, float | tuple | list | None]:
    """Extract numeric results from CalculiX .dat text for a generated (non-assembly) deck."""
    steps = [line for line in text.splitlines() if line.replace(" ", "").upper().startswith("STEP2")]
    split = text.find(steps[0]) if has_unload and steps else -1
    loaded = text[:split] if split >= 0 else text
    freqs, displacement, max_vm, peeq = _parse_ccx_text(loaded, loaded_ref)
    residual = None
    if split >= 0:
        for vector in _reference_displacements(text[split:], UNLOAD_REF):
            residual = sum(value * value for value in vector) ** 0.5
    return {"frequencies_hz": freqs, "displacement_mm": displacement, "max_von_mises_MPa": max_vm,
            "max_plastic_strain": peeq, "residual_displacement_mm": residual}


def assess_dat(dat_path: Path, activity: dict) -> M9CaseReport:
    """Assess one raw .dat file against a DVP case without a saved evidence record."""
    checks = [AcceptanceCheck.model_validate(check) for check in activity.get("acceptance_checks", [])]
    if not dat_path.is_file():
        return _case(activity, solver_status="NOT_RUN", currency="NO_EVIDENCE", solver={},
                     notes=["No solver output file was found."])
    probes = probes_of(activity)
    values = results_from_dat(dat_path.read_text(encoding="utf-8", errors="ignore"),
                              has_unload=bool(activity.get("unload_after_load")),
                              loaded_ref=loaded_set(probes) or LOADED_REF)
    status, results = evaluate_acceptance(
        checks, completed=True, frequencies_hz=values["frequencies_hz"],
        displacement_mm=values["displacement_mm"], max_von_mises_MPa=values["max_von_mises_MPa"],
        force_vector_N=tuple(activity.get("force_vector_N") or (0.0, 0.0, 0.0)),
        residual_displacement_mm=values["residual_displacement_mm"],
        max_plastic_strain=values["max_plastic_strain"], probes=probes,
    )
    displacement = values["displacement_mm"]
    solver = {
        "completed": True, "acceptance_results": results,
        "eigenvalues_hz": values["frequencies_hz"],
        "max_displacement_mm": sum(v * v for v in displacement) ** 0.5 if displacement else None,
        "displacement_vector_mm": displacement,
        "residual_displacement_mm": values["residual_displacement_mm"],
        "max_von_mises_MPa": values["max_von_mises_MPa"],
        "max_plastic_strain": values["max_plastic_strain"],
        # A bare .dat file carries no material provenance.
        "elastic_only": True, "engineering_validity": "NOT_ASSESSED",
    }
    return _case(activity, solver_status="COMPLETED", currency="NO_EVIDENCE", solver=solver,
                 notes=["Assessed from a raw .dat file without a saved evidence record."],
                 balance=M9ForceBalance(status="NOT_CHECKED", reason="A raw .dat file has no saved deck and mesh to check it with."))


def _no_response(activity: dict, solver: dict) -> bool:
    """A loaded static case whose displacement and stress are all zero did not really solve."""
    if activity.get("analysis_type") == "modal":
        return False
    load = [abs(float(v)) for v in (activity.get("force_vector_N") or []) + (activity.get("moment_vector_Nm") or [])]
    if not any(load):
        return False
    moved = [abs(float(v)) for v in (solver.get("displacement_vector_mm") or [])]
    if solver.get("max_displacement_mm") is not None:
        moved.append(abs(float(solver["max_displacement_mm"])))
    stress = solver.get("max_von_mises_MPa")
    return bool(moved) and not any(moved) and (stress is None or float(stress) == 0.0)


def _case(activity: dict, *, solver_status: str, currency: str, solver: dict,
          evidence_id: str | None = None, notes: list[str] | None = None,
          balance: M9ForceBalance | None = None, peak_stress: M9PeakStress | None = None,
          plastic: M9Plasticity | None = None) -> M9CaseReport:
    notes = list(notes or [])
    checks = activity.get("acceptance_checks", [])
    screening = is_screening_case(activity)
    record = {"activity_id": activity["dvp_id"], "solver_result": copy.deepcopy(solver)}
    if activity.get("unload_after_load") and solver.get("completed"):
        apply_working_load_acceptance(record, activity)
    withhold_passes(record)
    published = solver.get("material_status") == PUBLISHED_TEST
    reached = solver.get("load_fraction_reached")
    if published:
        notes.append(f"{PUBLISHED_LABEL}. Every number of this case is indicative and can never be a pass.")
        if solver_status not in {"COMPLETED", "CANCELLED"} and reached is not None:
            ending = ("The time limit stopped it there." if solver_status == "TIMED_OUT" else "It found none beyond that.")
            notes.append(f"The solver found an answer up to {100 * reached:.4g}% of the load. {ending} "
                         "Not shown to carry the load." if reached < 1 else
                         "The solver found an answer for the full load, but none for the unloading.")
        if plastic and plastic.status == "LOCATED" and solver_status == "COMPLETED":
            plastic.permanent_set_mm = solver.get("residual_displacement_mm")
        if plastic and plastic.beyond_curve_elements:
            notes.append(f"Plastic strain passes the end of the steel curve ({plastic.curve_ends_at:g}) in "
                         f"{plastic.beyond_curve_elements} elements at {100 * plastic.load_fraction:g}% of the load, and first between "
                         f"{100 * plastic.within_curve_up_to:g}% and {100 * plastic.beyond_curve_from:g}%. "
                         "Not shown to survive there. The stress is held flat beyond that end, which is an assumption.")
    captured = {item["metric"]: item for item in record["solver_result"].get("acceptance_results", [])}
    completed = solver_status == "COMPLETED"
    empty = completed and _no_response(activity, solver)
    if empty:
        notes.append("The solver finished but reported no displacement or stress under a non-zero load, so the result is "
                     "not used. This happens when the equation solver runs out of memory. Solve the case again.")
    unbalanced = completed and balance is not None and balance.status == "UNBALANCED"
    if unbalanced:
        notes.append("Forces do not balance. " + balance.reason)
    criteria = []
    for check in checks:
        result = captured.get(check["metric"])
        if unbalanced:
            status, value, reason = "NOT_EVALUATED", None, balance.reason
        elif empty:
            status, value, reason = "NOT_EVALUATED", None, "The solver reported no response to the applied load."
        elif not completed:
            status, value, reason = "NOT_EVALUATED", None, "The solver did not produce a completed result."
        elif result is None:
            status, value, reason = "NOT_AVAILABLE", None, "The solver output did not contain this value."
        else:
            status, value, reason = result["status"], result.get("value"), result.get("reason", "")
            if status == "NOT_AVAILABLE" and not reason:
                reason = "The solver output did not contain this value."
        criteria.append(M9CriterionResult(metric=check["metric"], operator=check["operator"], limit=check["limit"],
                                          unit=check["unit"], value=value, status=status, reason=reason))

    if not checks:
        outcome = "NOT_CONFIGURED"
        notes.append("No numeric acceptance checks are configured for this case.")
    elif not completed or unbalanced:
        outcome = "NOT_EVALUATED"
    elif currency in {"STALE_MODEL", "STALE_PLAN"}:
        outcome = "NOT_EVALUATED"
        notes.append("The result predates the current plan or deck inputs. Run the case again.")
    elif any(item.status == "FAIL" for item in criteria):
        outcome = "FAIL"
    elif all(item.status == "PASS" for item in criteria):
        outcome = "PASS"
    elif all(item.status in {"PASS", "INDICATIVE"} for item in criteria):
        outcome = "INDICATIVE"
    else:
        outcome = "INCOMPLETE"
    if screening:
        notes.append("Screening evidence only. Use the linked installed-system or physical activity for sign-off.")

    # Every number is read by its probe name. The value a check was judged on wins over the rounded summary.
    numeric, units = {}, {}
    for probe in [] if unbalanced else probes_of(activity):
        if probe.name in captured:
            value = captured[probe.name].get("value")
        elif probe.kind == "displacement" and probe.direction == "magnitude":
            value = solver.get("max_displacement_mm")
        else:
            value = read_probe(
                probe, frequencies_hz=solver.get("eigenvalues_hz") or [],
                displacement_mm=solver.get("displacement_vector_mm"), force_vector_N=activity.get("force_vector_N"),
                residual_displacement_mm=solver.get("residual_displacement_mm"),
                max_von_mises_MPa=solver.get("max_von_mises_MPa"), max_plastic_strain=solver.get("max_plastic_strain"))
        if value is not None:
            numeric[probe.name], units[probe.name] = value, probe.unit
    return M9CaseReport(
        dvp_id=activity["dvp_id"], load_case_id=activity["load_case_id"], analysis_type=activity["analysis_type"],
        req_ids=list(activity["req_ids"]), screening_only=screening, evidence_id=evidence_id,
        solver_status=solver_status, model_currency=currency, numeric_results=numeric,
        numeric_units=units, criteria=criteria, acceptance_outcome=outcome,
        engineering_validity=solver.get("engineering_validity", "NOT_ASSESSED"), notes=notes,
        force_balance=balance, peak_stress=peak_stress, plasticity=plastic,
        material_status=PUBLISHED_TEST if published else None, load_fraction_reached=reached if published else None,
    )


def _load_records(run: Path) -> list[dict]:
    records = []
    for path in sorted((run / "verification_evidence").glob("*.json")):
        if path.is_symlink():
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("run_id") != run.name or record.get("source") != "CALCULIX":
            continue
        check_schema(record, VERIFICATION_EVIDENCE)
        records.append(record)
    return records


def _solver_status(record: dict) -> str:
    solver = record.get("solver_result") or {}
    if solver.get("completed"):
        return "COMPLETED"
    if record.get("outcome") == "CANCELLED" or solver.get("execution_status") == "CANCELLED":
        return "CANCELLED"
    if solver.get("execution_status") == "TIMED_OUT":
        return "TIMED_OUT"
    return "BLOCKED" if record.get("outcome") == "BLOCKED" else "FAILED"


def output_file(run: Path, record: dict) -> Path | None:
    """The saved CalculiX .dat file of one evidence record, if it is still in the run."""
    for name in record.get("output_files", []):
        path = (run / str(name).replace("\\", "/")).resolve()
        if path.suffix == ".dat" and path.is_file() and path.is_relative_to(run.resolve()):
            return path
    return None


def _output_checks(run: Path, concept: str, activity: dict, record: dict, currency: str, screening: bool,
                   interfaces: list, meshes: dict) -> tuple[M9ForceBalance, M9PeakStress | None]:
    """Force balance and peak stress of one completed case, from its saved output."""
    if activity["analysis_type"] == "modal":
        return M9ForceBalance(status="NOT_APPLICABLE", reason="A vibration case has no applied force."), None
    if currency != "CURRENT":
        return M9ForceBalance(status="NOT_CHECKED", reason="The deck or mesh changed after this case was solved."), None
    if record.get("working_load_assembly"):
        return M9ForceBalance(status="NOT_CHECKED", reason="The reviewed bolted assembly has contact and preload, which this "
                                                           "check does not cover."), None
    output = CaseOutput(run / "m8_cae" / f"{concept}_{activity['load_case_id']}.inp", output_file(run, record), activity, meshes)
    balance, peak = output.checks((record.get("solver_result") or {}).get("max_von_mises_MPa"), [] if screening else interfaces)
    return balance, None if screening else peak


def assess_run(run: Path, *, write: bool = True, check_output: bool = True) -> M9Report:
    """Build the M9 report for a run from its DVP, deck manifest and solver evidence.

    ``check_output=False`` skips the checks that read the big output files. Such a report is never saved.
    """
    if write and not check_output:
        raise ValueError("A saved M9 report needs the checks of the solver output.")
    plan, digest = read_plan(run)
    if not plan:
        raise ValueError(f"{run} has no M7 verification plan.")
    mesh_report = run / "m8_cae" / "mesh_report.json"
    concept = json.loads(mesh_report.read_text(encoding="utf-8")).get("concept_id") if mesh_report.is_file() else None
    manifest = read_deck_manifest(run)
    manifest_path = run / "m8_cae" / MANIFEST_NAME
    assembly = None
    hashes: dict[str, str | None] = {}
    by_activity: dict[str, list[dict]] = {}
    for record in _load_records(run):
        by_activity.setdefault(record["activity_id"], []).append(record)

    interfaces, curve_end = [], None
    try:
        if check_output:
            project = run_project(run)
            interfaces = project.for_concept(concept or "").coupled
            curve = project.spec.material.published_curve
            curve_end = curve.largest_plastic_strain if curve else None
    except (OSError, ValueError, KeyError):
        pass
    meshes: dict = {}
    cases = []
    for activity in plan.get("cae_load_cases", []):
        records = sorted(by_activity.get(activity["dvp_id"], []), key=lambda item: (item["recorded_at"], item["id"]))
        completed = [item for item in records if (item.get("solver_result") or {}).get("completed")]
        # A later blocked or cancelled attempt does not erase a completed result.
        record = (completed or records or [None])[-1]
        if record is None:
            cases.append(_case(activity, solver_status="NOT_RUN", currency="NO_EVIDENCE", solver={},
                               notes=["No solver evidence has been recorded for this case."]))
            continue
        if record["plan_sha256"] != digest:
            currency = "STALE_PLAN"
        else:
            reviewed = bool(record.get("working_load_assembly"))
            if reviewed and assembly is None:
                assembly = reviewed_assembly(run) or {}
            current = case_model_inputs(run, concept, activity["load_case_id"], file_hashes=hashes,
                                        assembly=assembly if reviewed else None) if concept else {}
            saved = {item["file"].replace("\\", "/"): item["sha256"] for item in record.get("inputs", [])}
            stale = not current or None in current.values() or saved != current or (reviewed and not assembly)
            currency = "STALE_MODEL" if stale else "CURRENT"
        notes = []
        if record["outcome"] == "BLOCKED" and not (record.get("solver_result") or {}).get("completed"):
            notes.append(record.get("observed_result", "")[:500])
        balance = peak = plastic = None
        if (check_output and concept and currency == "CURRENT"
                and (record.get("solver_result") or {}).get("material_status") == PUBLISHED_TEST):
            if record["solver_result"].get("load_fraction_reached") is None and output_file(run, record):
                record["solver_result"]["load_fraction_reached"] = load_fraction(output_file(run, record).with_suffix(".sta"))
            plastic = plasticity(run / "m8_cae" / f"{concept}_mesh.inp", output_file(run, record), curve_end, meshes)
        if check_output and concept and _solver_status(record) == "COMPLETED":
            balance, peak = _output_checks(run, concept, activity, record, currency, is_screening_case(activity), interfaces, meshes)
        cases.append(_case(activity, solver_status=_solver_status(record), currency=currency,
                           solver=record.get("solver_result") or {}, evidence_id=record["id"], notes=notes,
                           balance=balance, peak_stress=peak, plastic=plastic))

    summary: dict[str, int] = {"cases": len(cases)}
    for case in cases:
        for key in (f"solver_{case.solver_status.lower()}", f"acceptance_{case.acceptance_outcome.lower()}"):
            summary[key] = summary.get(key, 0) + 1
        if case.force_balance:
            key = f"balance_{case.force_balance.status.lower()}"
            summary[key] = summary.get(key, 0) + 1
    nodes = json.loads(mesh_report.read_text(encoding="utf-8")).get("node_count") if concept else None
    report = M9Report(
        **schema_tag(M9_CASE_REPORT),
        run_id=run.name, concept_id=concept, created_at=datetime.now(timezone.utc), plan_sha256=digest,
        deck_manifest_sha256=(hashlib.sha256(manifest_path.read_bytes()).hexdigest() if manifest else None),
        summary=summary, cases=cases,
        mesh_check=mesh_check(run, plan, [(case.dvp_id, case.numeric_results) for case in cases], nodes,
                              concept=concept if check_output else None, interfaces=interfaces),
    )
    if write:
        path = run / REPORT_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return report


def balance_text(balance: M9ForceBalance | None) -> str:
    """The force balance of one case in a few words."""
    if balance is None or balance.status == "NOT_APPLICABLE":
        return "not applicable" if balance else ""
    if balance.status == "NOT_CHECKED":
        return "NOT CHECKED: " + balance.reason
    size = sum(value * value for value in balance.applied_N) ** 0.5
    return (f"{balance.status}: {size:g} N applied, largest difference {balance.worst_error_percent:.4f}% "
            f"(limit {balance.limit_percent:g}%)")


def peak_text(peak: M9PeakStress | None) -> str:
    """Both stress values of one case, or why there are none."""
    if peak is None:
        return ""
    if peak.status != "LOCATED":
        return "not available: " + peak.reason
    away = f"{peak.away_from_bolts.von_mises_MPa:.1f} MPa" if peak.away_from_bolts else "no value"
    apart = ", ".join(f"{name} {radius:g} mm" for name, radius in peak.left_out_radius_mm.items())
    return f"{peak.anywhere.von_mises_MPa:.1f} MPa anywhere, {away} away from the bolts (outside {apart} of the bolt axis)"


def plasticity_text(case: M9CaseReport) -> str:
    """Where a case with a published steel curve yields, in one line."""
    found = case.plasticity
    if not found or found.status != "LOCATED":
        return found.reason if found else ""
    place = "" if not found.position_mm else " at x {:g}, y {:g}, z {:g} mm".format(*found.position_mm)
    text = (f"largest plastic strain {found.max_plastic_strain:.4g}{place}, at {100 * found.load_fraction:g}% of the load; "
            f"{found.yielded_volume_percent:.3g}% of the part yielded")
    text += f"; highest stress {found.max_von_mises_MPa:.1f} MPa"
    if found.displacement_mm:
        text += f"; moves {math.dist(found.displacement_mm, (0, 0, 0)):.3f} mm"
    if found.permanent_set_mm is not None:
        text += f", {found.permanent_set_mm:.3f} mm of it stays"
    if found.beyond_curve_elements:
        text += f"; {found.beyond_curve_elements} elements past the end of the curve ({found.curve_ends_at:g})"
    return text


def format_report(report: M9Report) -> str:
    lines = [f"M9 report for {report.run_id} ({report.concept_id})"]
    for case in report.cases:
        checks = "; ".join(
            f"{item.metric} {item.value if item.value is None else round(item.value, 3)} {item.operator} "
            f"{item.limit} {item.unit}: {item.status}" for item in case.criteria) or "no numeric checks"
        flag = " [screening]" if case.screening_only else ""
        lines.append(f"  {case.dvp_id:<15} solver={case.solver_status:<9} model={case.model_currency:<11} "
                     f"acceptance={case.acceptance_outcome:<14}{flag} | {checks}")
        if case.force_balance:
            lines.append(f"  {'':<15} force balance {balance_text(case.force_balance)}")
        if case.material_status:
            lines.append(f"  {'':<15} {PUBLISHED_LABEL}: indicative only, never a pass")
        if text := plasticity_text(case):
            lines.append(f"  {'':<15} {text}")
        if case.peak_stress:
            lines.append(f"  {'':<15} highest stress {peak_text(case.peak_stress)}")
    if report.mesh_check:
        lines.append(f"  Mesh check: {report.mesh_check.message}")
        for size in report.mesh_check.sizes:
            lines += [f"    {size.size_mm:g} mm mesh, {item.dvp_id} {item.metric}: {item.normal_mesh:.4g} to "
                      f"{item.other_mesh:.4g} {item.unit} ({item.change_percent:+.2f}%)"
                      + (" OUTSIDE ITS LIMIT" if item.meets_limit is False else "") for item in size.changes]
            for item in size.cases:
                lines.append(f"    {size.size_mm:g} mm mesh, {item.dvp_id} force balance {balance_text(item.force_balance)}")
                if item.peak_stress:
                    lines.append(f"    {size.size_mm:g} mm mesh, {item.dvp_id} highest stress {peak_text(item.peak_stress)}")
    return "\n".join(lines)
