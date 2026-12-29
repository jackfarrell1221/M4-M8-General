"""What the M4 page says about a concept. It reads the results that M4 saved and judges nothing itself."""

from __future__ import annotations

import json
from pathlib import Path

DEVIATION = "OPEN DEVIATION from "


def rule_outcome(dfm: dict, checks: list[dict] | None) -> dict:
    """One label for the forming rules and the whole-part checks together, worst first, with the reasons.

    ``checks`` are the saved whole-part checks, or None when the run has none. A check without an answer is never a pass.
    """
    failed = [item for item in checks or [] if item["status"] == "FAIL"]
    waiting = [item for item in checks or [] if item["status"] not in {"PASS", "FAIL"}]
    deviations = [text.split(". ")[0] for text in dfm["warnings"] if text.startswith(DEVIATION)]
    unevaluated = dfm.get("unevaluated_checks") or []
    if dfm["violations"]:
        label, tone = "Breaks a rule", "bad"
    elif failed:
        label, tone = "Fails a must-have check", "bad"
    elif unevaluated or not dfm["passed"]:
        label, tone = "Rules not fully checked", "warn"
    elif waiting or not checks:
        label, tone = "Whole part not checked", "warn"
    elif deviations:
        label, tone = "Open deviation", "warn"
    else:
        label, tone = "No rule broken", "good"
    named = [(f"{item['name']} ({item['requirement']})", item["finding"]) for item in [*failed, *waiting]]
    reasons = [*dfm["violations"],
               *(f"{'Failed' if number < len(failed) else 'Not checked'}: {name}. {finding}" for number, (name, finding) in enumerate(named)),
               *(f"Not checked: {text}" for text in unevaluated), *deviations]
    if not checks:
        reasons.append("Not checked: this run has no saved checks of the whole part.")
    # The same findings as they stand in the M4 warnings, so the page does not also list them as points to check by hand.
    return {"label": label, "tone": tone, "reasons": reasons, "failed": [f"{item['requirement']}: {item['finding']}" for item in failed]}


def saved_concepts(run: Path) -> list[dict]:
    """The concepts of a run, each with its outcome. The shared M4 summary stays as it is."""
    folder = run / "m4_concepts"
    summary = folder / "m4_summary.json"
    concepts = json.loads(summary.read_text(encoding="utf-8")) if summary.is_file() else []
    for item in concepts:
        file = folder / f"{item['artifact']['parameters']['concept_id']}_production.json"
        checks = json.loads(file.read_text(encoding="utf-8"))["checks"] if file.is_file() else None
        item["outcome"] = rule_outcome(item["dfm"], checks)
    return concepts
