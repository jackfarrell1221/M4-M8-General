"""Can the concept be made by the stated route, and can a wrong foot be fitted? Geometry only, no strength.

The forming rules in dfm_check look at one feature at a time. These checks look at the whole part. A project
turns them on with a ``production`` block, and states the requirement that each one answers.
"""

from __future__ import annotations

import math
from itertools import permutations
from typing import Literal

from build123d import Plane, mirror, section
from pydantic import BaseModel

from core.features import Feature, RuleResult
from core.project import Project
from schemas.pipeline import ConceptParameters

SAME_VOLUME = 1e-4      # share of the volume that may differ between a part and its mirror image
SAME_PLACE_MM = 0.05    # two holes closer than this count as the same place


class ProductionCheck(BaseModel):
    name: str
    requirement: str
    status: Literal["PASS", "FAIL", "NOT_EVALUATED"]
    finding: str


def free_ends(face, thickness: float) -> int:
    """Sheet ends in one cut: straight edges as long as the thickness, between two edges that run the opposite way."""
    points = [(vertex.X, vertex.Y, vertex.Z) for vertex in (edge @ 0 for edge in face.outer_wire().order_edges())]
    count = len(points)
    steps = [tuple(b - a for a, b in zip(points[i], points[(i + 1) % count])) for i in range(count)]
    ends = 0
    for i, step in enumerate(steps):
        before, after = steps[i - 1], steps[(i + 1) % count]
        sizes = math.hypot(*before) * math.hypot(*after)
        if abs(math.hypot(*step) - thickness) < 0.02 * thickness and sizes:
            ends += sum(a * b for a, b in zip(before, after)) / sizes < -0.99
    return ends


def branch_height(solid, thickness: float) -> float | None:
    """A height where one connected cut through the part has more than two ends, so three walls meet in it.

    A sheet that is only bent is cut along a line with two ends. Heights within the flat top and bottom are left out.
    """
    box = solid.bounding_box()
    low, high = box.min.Z + 3.0 * thickness, box.max.Z - 3.0 * thickness
    for step in range(5):
        height = low + (high - low) * step / 4.0
        if high > low and any(free_ends(face, thickness) > 2
                              for face in section(solid, section_by=Plane.XY.offset(height)).faces()):
            return height
    return None


def one_sheet(params: ConceptParameters, solid, project: Project) -> tuple[str, str]:
    sheet = project.family.sheets.get(params.template_name)
    if sheet is None:
        height = branch_height(solid, params.thickness_mm)
        if height is not None:
            return "FAIL", (f"Three walls meet in a cut {height:.1f} mm above the floor. One bent sheet cannot give that, "
                            "so the part as drawn has no flat blank.")
        return "NOT_EVALUATED", "This shape is not described as a bent sheet, so it has no flat blank to check."
    if sheet.welds:
        pieces = 1 + sum(panel.stands_at is not None for panel in sheet.panels.values())
        return "FAIL", (f"Made of {pieces} piece{'s' if pieces > 1 else ''} with {len(sheet.welds)} structural welds. "
                        "The stated route welds only the nuts.")
    return "PASS", "One sheet with bends. It unfolds without overlapping. Cracking, thinning and the die are not checked."


def fits_mirrored(holes: list[Feature], allowance_mm: float) -> bool:
    """Whether the mirror-image part drops onto the same bolts and pins. Openings of one size can swap places."""
    places = [complex(*item.position_mm[:2]) for item in holes]
    mirrored = [place.conjugate() for place in places]
    middle, other = sum(places) / len(places), sum(mirrored) / len(mirrored)
    for order in permutations(range(len(holes))):
        if any(abs(holes[i].size_mm - holes[j].size_mm) > 1e-6 for i, j in enumerate(order)):
            continue
        turn = sum((mirrored[j] - other).conjugate() * (places[i] - middle) for i, j in enumerate(order))
        turn = turn / abs(turn) if abs(turn) > 1e-9 else 1.0
        if max(abs((mirrored[j] - other) * turn + middle - places[i]) for i, j in enumerate(order)) <= allowance_mm:
            return True
    return False


def is_symmetric(solid, features: list[Feature]) -> bool:
    """Whether the part is its own mirror image left to right, with every hole of the same kind."""
    holes = [item for item in features if item.kind in ("bolt_hole", "locating_hole", "slot")]
    for item in holes:
        x, y, z = item.position_mm
        if not any(other.kind == item.kind and math.dist(other.position_mm, (x, -y, z)) < SAME_PLACE_MM for other in holes):
            return False
    shared = solid & mirror(solid, about=Plane.XZ)
    return abs(shared.volume - solid.volume) <= SAME_VOLUME * solid.volume


def wrong_part(solid, features: list[Feature], project: Project) -> tuple[str, str]:
    use = project.spec.production.wrong_part
    holes = [item for item in features if item.tag in use.holes]
    if len(holes) != len(use.holes):
        return "NOT_EVALUATED", f"The concept lacks {', '.join(sorted(set(use.holes) - {item.tag for item in holes}))}."
    if is_symmetric(solid, features):
        return "PASS", (f"Left and right are the same part, so they cannot be swapped. {use.common_part} allows one part. "
                        "The customer has to agree to it.")
    if fits_mirrored(holes, use.allowance_mm):
        return "FAIL", "The mirror-image part drops onto the same bolts and pins, so a left part can be fitted on the right."
    return "PASS", "The mirror-image part does not drop onto the same bolts and pins."


def position_share(features: list[Feature], project: Project) -> dict | None:
    """Share of parts whose hole stays inside its position zone when only the bend angle scatters.

    The hole's own face is the first datum. A small error of the bend next to it then moves the hole, along that face,
    by the angle times the height between the two faces. Piercing scatter is left out, so the real share is lower.
    """
    use = project.spec.production.hole_position
    found = {item.tag: item for item in features}
    if use.hole not in found or use.datum not in found:
        return None
    height = abs(found[use.hole].position_mm[2] - found[use.datum].position_mm[2])
    sigma = height * math.radians(use.bend_tolerance_deg) / (3.0 * use.cpk)
    radius = float(project.lookup(use.zone_dia_mm)) / 2.0
    return {"requirement": use.requirement, "hole": use.hole, "datum": use.datum, "height_mm": round(height, 3),
            "bend_tolerance_deg": use.bend_tolerance_deg, "cpk": use.cpk, "zone_dia_mm": 2.0 * radius,
            "share_inside": round(math.erf(radius / (sigma * math.sqrt(2.0))), 4) if sigma else 1.0}


def tight_rules(rules: list[RuleResult], project: Project) -> list[str]:
    """Forming rules met with less room than the project asks for."""
    room = project.spec.production.little_room_mm
    return [f"{item.requirement}: {item.label} is met with only {abs(item.value_mm - item.limit_mm):.2f} mm to spare at "
            f"{item.feature} ({item.value_mm:.2f} mm, limit {item.limit_mm:.2f} mm)."
            for item in rules if item.status == "PASS" and item.value_mm is not None
            and abs(item.value_mm - item.limit_mm) < room - 1e-9]


def check_production(params: ConceptParameters, solid, features: list[Feature], rules: list[RuleResult],
                     project: Project) -> dict:
    """Run every check the project asks for. ``checks`` decide, ``notes`` only inform."""
    use = project.spec.production
    checks = []
    for name, requirement, result in (
            ("One sheet, no structural welds", use.one_sheet, lambda: one_sheet(params, solid, project)),
            ("Wrong side cannot be fitted", use.wrong_part.requirement, lambda: wrong_part(solid, features, project))):
        status, finding = result()
        checks.append(ProductionCheck(name=name, requirement=requirement, status=status, finding=finding))
    notes = tight_rules(rules, project)
    position = position_share(features, project)
    if position:
        notes.append(f"{position['requirement']}: if {position['hole']} is pierced before bending, bend scatter alone leaves "
                     f"{position['share_inside']:.0%} of parts inside the {position['zone_dia_mm']:g} mm zone. An estimate. "
                     f"{use.hole_position.note}".rstrip())
    return {"concept_id": params.concept_id, "checks": checks, "notes": [*notes, *use.open_items], "hole_position": position}
