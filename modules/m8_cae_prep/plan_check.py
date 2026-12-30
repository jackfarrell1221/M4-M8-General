"""Compare what a solver deck says with the test plan and the project.

The constraint preflight asks whether a deck can be solved. This asks whether it is the right deck: the planned load, the
approved steel, the carried mass and the clamp size, each read back from the files that CalculiX will read.
"""

from __future__ import annotations

import math

import numpy as np

from core.project import Project
from modules.m8_cae_prep.couplings import within_clamp
from schemas.pipeline import LAYER

PRINTED = 0.006      # loads are written to 0.01 N and 0.01 N mm


def _numbers(cards, keyword: str) -> list[list[float]]:
    return [[float(token) for token in row if token] for card in cards if card.keyword == keyword for row in card.rows]


def _same(found: float, expected: float, relative: float = 1e-3) -> bool:
    return math.isclose(found, expected, rel_tol=relative, abs_tol=1e-15)


def _load_issues(case: dict, project: Project, steps: list, rigid: dict) -> list[str]:
    target = next((item for item in project.interfaces("loaded") if item.region_tag == case["load_target_tag"]), None)
    coupling = rigid.get(f"{target.set_name}_COUPLED") if target else None
    if not coupling:
        return [f"The planned load target {case['load_target_tag']} has no rigid coupling in the deck."]
    _, ref, rot = coupling
    modal = case["analysis_type"] == "modal"
    if (steps[0][0] == "FREQUENCY") != modal:
        return [f"The plan asks for {case['analysis_type']}, but the first step is *{steps[0][0]}."]
    if modal:
        return []
    issues = []
    planned = {**{(ref, dof): value for dof, value in enumerate(case["force_vector_N"], 1)},
               **{(rot, dof): value * 1000.0 for dof, value in enumerate(case["moment_vector_Nm"], 1)}}
    applied = steps[0][2]
    for (node, dof), value in planned.items():
        found = applied.get((node, dof), 0.0)
        if abs(found - value) > PRINTED:
            kind, unit = ("force", "N") if node == ref else ("moment", "N mm")
            issues.append(f"The {kind} along {'XYZ'[dof - 1]} at {target.id} is {found:g} {unit}, but the plan says {value:g} {unit}.")
    if extra := sorted(key for key, value in applied.items() if value and key not in planned):
        issues.append(f"The deck has a load that the plan does not have, at node {extra[0][0]}, DOF {extra[0][1]}.")
    if case.get("unload_after_load") and (len(steps) < 2 or any(steps[-1][2].values())):
        issues.append("The plan asks for the load to be taken off again, but the last step still carries load.")
    return issues


def _material_issues(case: dict, project: Project, cards) -> list[str]:
    steel, issues = project.material, []
    names = [card.options.get("NAME", "").upper() for card in cards if card.keyword == "MATERIAL"]
    wanted = project.spec.material.deck_name.upper()
    if names != [wanted]:
        issues.append(f"The deck must define one material, {wanted}. It defines {', '.join(names) or 'none'}.")
    sections = [card.options.get("MATERIAL", "").upper() for card in cards if card.keyword == "SOLID SECTION"]
    if not sections or set(sections) != {wanted}:
        issues.append(f"Every solid section must use {wanted}. The deck has {', '.join(sections) or 'none'}.")
    for keyword, expected, label in (("ELASTIC", (float(steel["E_MPa"]), float(steel["nu"])), "stiffness and Poisson's ratio"),
                                     ("DENSITY", (float(steel["density_kg_m3"]) * 1e-12,), "density")):
        rows = _numbers(cards, keyword)
        if len(rows) != 1 or len(rows[0]) < len(expected) or not all(_same(a, b) for a, b in zip(rows[0], expected)):
            issues.append(f"The {label} of the steel should be {', '.join(f'{value:g}' for value in expected)}. "
                          f"The deck has {'; '.join(', '.join(f'{value:g}' for value in row) for row in rows) or 'none'}.")
    can_yield = case["analysis_type"] == "nonlinear_static" or case.get("unload_after_load")
    model = project.sop["material_model"]
    curve = ()
    if can_yield and model.get("plastic_curve_validated"):
        curve = model["plastic_curve_true_stress_MPa_plastic_strain"]
    elif can_yield and project.published_steel and project.spec.material.published_curve:
        curve = project.spec.material.published_curve.true_stress_MPa_plastic_strain
    rows = _numbers(cards, "PLASTIC")
    if len(rows) != len(curve) or not all(_same(a[0], float(b[0])) and abs(a[1] - float(b[1])) < 1e-6 for a, b in zip(rows, curve)):
        issues.append("The yielding curve of the deck is not the one this run is set up with." if curve else
                      "The deck has a yielding curve, but this run is set up without one.")
    return issues


def _mass_issues(project: Project, cards, rigid: dict, where: dict, resolve) -> list[str]:
    mass = project.spec.carried_mass
    holder = next(item for item in project.coupled if item.id == mass.interface)
    ref, issues = rigid[f"{holder.set_name}_COUPLED"][1], []
    rows = _numbers(cards, "MASS")
    if len(rows) != 1 or not _same(rows[0][0], project.carried_mass_tonne()):
        issues.append(f"The carried mass should be {project.carried_mass_tonne() * 1000:g} kg. The deck has "
                      f"{', '.join(f'{row[0] * 1000:g} kg' for row in rows) or 'none'}.")
    planned = project.mass_position(where[ref])
    for node in resolve(mass.set_name):
        if math.dist(where[node], planned) > 0.01:
            issues.append(f"The carried mass sits at {where[node]}, but the plan puts it at {tuple(round(value, 3) for value in planned)}.")
    return issues


def _clamp_issues(project: Project, rigid: dict, where: dict, sets: set[str], resolve) -> list[str]:
    """On each clamped face, the nodes inside the clamp radius must be held and no others."""
    issues = []
    for item in project.coupled:
        coupling = rigid.get(f"{item.set_name}_COUPLED")
        if not item.clamp_radius_mm or not coupling:
            continue
        members, ref, _ = coupling
        layers = sorted(name for name in sets if name.startswith(f"NSET_{item.region_tag}{LAYER}".upper()) and name.endswith("_FACE"))
        for name in (f"NSET_{item.clamp_face}".upper(), *layers):
            face = sorted(resolve(name))
            points = np.array([where[node] for node in face])
            axis = np.linalg.svd(points - points.mean(axis=0), full_matrices=False)[2][2]     # square to the flat face
            inside = within_clamp(points, where[ref], axis, item.clamp_radius_mm)
            # Nodes on the hole edge belong to the hole, so only nodes that are held or free the wrong way round count.
            wrong = [node for node, held in zip(face, inside) if (node in members) != bool(held)]
            if wrong:
                issues.append(f"The clamp at {item.id} should hold {item.clamp_radius_mm:g} mm round the bolt on {name}, "
                              f"but {len(wrong)} nodes do not fit that.")
    return issues


def plan_issues(case: dict, project: Project, cards, steps: list, rigid: dict, where: dict, sets: set[str], resolve) -> list[str]:
    """Every way this deck differs from its line in the plan. ``project`` carries the clamp sizes of the concept."""
    issues = _load_issues(case, project, steps, rigid) + _material_issues(case, project, cards)
    if case["analysis_type"] == "modal" and project.spec.carried_mass:
        issues += _mass_issues(project, cards, rigid, where, resolve)
    return issues + _clamp_issues(project, rigid, where, sets, resolve)
