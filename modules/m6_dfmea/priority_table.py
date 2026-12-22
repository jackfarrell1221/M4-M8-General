"""The published AIAG and VDA Action Priority table for a design FMEA, to compare with the demonstration formula.

Read in the Relyence white paper of 2020. A 2021 journal paper prints the same values wherever severity is 4 or more.
For severity 2 to 3 with occurrence 8 to 10 the two copies seem to differ, so check the table against a licensed
handbook before it is used. The pipeline still shows calculate_action_priority until the engineer approves a change.
"""

from __future__ import annotations

from core.project import Project
from modules.m6_dfmea.dfmea_generator import calculate_action_priority

DETECTION = ((7, 10), (5, 6), (2, 4), (1, 1))
# Severity range, then occurrence range, then one letter for each detection range above.
TABLE = {
    (9, 10): {(8, 10): "HHHH", (6, 7): "HHHH", (4, 5): "HHHM", (2, 3): "HMLL", (1, 1): "LLLL"},
    (7, 8): {(8, 10): "HHHH", (6, 7): "HHHM", (4, 5): "HMMM", (2, 3): "MMLL", (1, 1): "LLLL"},
    (4, 6): {(8, 10): "HHMM", (6, 7): "MMML", (4, 5): "MLLL", (2, 3): "LLLL", (1, 1): "LLLL"},
    (2, 3): {(8, 10): "MMLL", (6, 7): "LLLL", (4, 5): "LLLL", (2, 3): "LLLL", (1, 1): "LLLL"},
    (1, 1): {(1, 10): "LLLL"},
}


def _row(table: dict, rating: int):
    return next(value for (low, high), value in table.items() if low <= rating <= high)


def published_priority(severity: int, occurrence: int, detection: int) -> str:
    """H, M or L from the published table."""
    if not all(1 <= rating <= 10 for rating in (severity, occurrence, detection)):
        raise ValueError("Ratings run from 1 to 10.")
    column = next(index for index, (low, high) in enumerate(DETECTION) if low <= detection <= high)
    return _row(_row(TABLE, severity), occurrence)[column]


def compare_priorities(project: Project) -> dict:
    """The starting ratings of the project's failure modes, with the priority from the formula and from the table."""
    rows = []
    for mode in project.failure_modes.modes:
        if mode.severity is None or mode.starting_ratings is None:
            continue
        ratings = (mode.severity, mode.starting_ratings.occurrence, mode.starting_ratings.detection)
        rows.append({"item_id": mode.item_id, "ratings": list(ratings), "formula": calculate_action_priority(*ratings),
                     "published": published_priority(*ratings)})
    names = {"H": "High", "M": "Medium", "L": "Low"}
    changed = [f"{row['item_id']} ({names[row['formula']]} to {names[row['published']]})" for row in rows if row["formula"] != row["published"]]
    if not rows:
        findings = ["No failure mode has starting ratings, so there is nothing to compare."]
    elif changed:
        findings = ["With the published table, the suggested priority would change for " + ", ".join(changed) + ".",
                    "The table was read in published copies. Check it against a licensed handbook before using it."]
    else:
        findings = ["The formula and the published table agree for every starting rating here."]
    return {"rows": rows, "findings": findings}
