"""M10 to M13 checks with known answers. No CAD build and no solve."""

import copy
import math
import unittest
from types import SimpleNamespace

import numpy as np

from core.features import Deviation, Feature
from core.project import load_project
from modules.m10_optimisation.study import _margin, _passes, design_points, requirement_status, with_variant
from modules.m4_concepts.dfm_check import run_rules
from modules.m12_dfa.check import mistake_proofing, socket_information, top_layer
from modules.m13_tolerancing.stack import _rotate, floor_fastener_fit, hole_position_stack
from scripts.requirement_status import ORDER


def hole(tag, kind, x, y, size, z=1.6):
    return Feature(tag=tag, kind=kind, position_mm=(x, y, z), axis=(0.0, 0.0, 1.0), size_mm=size)


LOCATORS = ["floor_mount_hole", "locating_hole_B", "locating_slot_C"]


class MistakeProofing(unittest.TestCase):
    def test_side_by_side_locators_fit_the_mirror_image(self):
        feats = [hole("floor_mount_hole", "bolt_hole", 21.5, 0, 11), hole("locating_hole_B", "locating_hole", 42, -8.7, 8),
                 hole("locating_slot_C", "slot", 42, 8.7, 8)]
        result = mistake_proofing(feats, LOCATORS)
        self.assertTrue(result["mirror_fits"])
        self.assertFalse(result["turned_fits"])
        self.assertEqual(result["status"], "FAIL")

    def test_offset_slot_stops_the_mirror_image(self):
        feats = [hole("floor_mount_hole", "bolt_hole", 21.5, 0, 11), hole("locating_hole_B", "locating_hole", 42, -8.7, 8),
                 hole("locating_slot_C", "slot", 48, 5.0, 8)]
        self.assertEqual(mistake_proofing(feats, LOCATORS)["status"], "PASS")

    def test_pattern_symmetric_about_the_bolt_fits_turned(self):
        feats = [hole("floor_mount_hole", "bolt_hole", 0, 0, 11), hole("locating_hole_B", "locating_hole", 20, 5, 8),
                 hole("locating_slot_C", "slot", -20, -5, 8)]
        self.assertTrue(mistake_proofing(feats, LOCATORS)["turned_fits"])


class ToolStart(unittest.TestCase):
    def test_tool_starts_on_the_top_layer_of_a_folded_tab(self):
        layers = [(0, 0, 1.6), (0, 0, 4.9), (-35.5, 0, 53.4)]
        self.assertEqual(top_layer(layers, (0, 0, 1.6), (0, 0, 1), 3.2).tolist(), [0, 0, 4.9])

    def test_a_far_or_offset_hole_is_not_part_of_the_stack(self):
        layers = [(0, 0, 1.6), (0, 0, 53.4), (5, 0, 4.9)]
        self.assertEqual(top_layer(layers, (0, 0, 1.6), (0, 0, 1), 3.2).tolist(), [0, 0, 1.6])


class SocketInformation(unittest.TestCase):
    def test_a_smaller_socket_is_listed_and_the_tool_still_fails(self):
        access = [{"hole": "floor", "tool_diameter_mm": 32.0, "largest_clear_diameter_mm": 26.8, "status": "FAIL"}]
        found = socket_information([{"name": "socket", "diameter_mm": 21.4}, {"name": "big", "diameter_mm": 30.0}], access)
        self.assertEqual([item["space_left_mm"]["floor"] for item in found], [5.4, -3.2])
        self.assertEqual({item["status"] for item in found}, {"INFORMATION"})
        self.assertEqual(access[0]["status"], "FAIL")


class Tolerancing(unittest.TestCase):
    def test_rotation_about_a_line(self):
        moved = _rotate(np.array([[1.0, 0.0, 0.0]]), np.zeros(3), np.array([0.0, 0.0, 1.0]), np.array([math.pi / 2]))
        np.testing.assert_allclose(moved[0], [0.0, 1.0, 0.0], atol=1e-12)

    def test_fixed_fastener_budget(self):
        spec = {"hole_dia_mm": [11.0, 11.27], "bolt_dia_mm": [9.760, 9.972]}
        fit = floor_fastener_fit(spec, {"hole_position_dia_mm": 0.5}, 4.0, 20000, np.random.default_rng(0))
        self.assertAlmostEqual(fit["floor_budget_dia_mm"], 0.528)
        self.assertTrue(fit["worst_case_ok"])

    def test_flat_hole_meets_position_at_the_stated_capability(self):
        feats = [hole("locating_hole_B", "locating_hole", 0, 0, 8), hole("locating_slot_C", "slot", 10, 0, 8),
                 hole("floor_mount_hole", "bolt_hole", 30, 0, 11)]
        frame = {"origin": np.zeros(3) + [0, 0, 1.6], "u": np.array([1.0, 0, 0]), "v": np.array([0, 1.0, 0]),
                 "n": np.array([0, 0, 1.0]), "a_level": 55.0}
        tol = {"hole_position_dia_mm": 0.5, "bend_angle_deg": 1.0}
        row = hole_position_stack(feats, frame, ["floor_mount_hole"], tol, 4.0, 200000, np.random.default_rng(1))[0]
        self.assertEqual(row["bends_between"], [])
        self.assertAlmostEqual(row["share_within_tolerance"], 1 - math.exp(-8), places=3)

    def test_a_bend_between_datum_and_hole_moves_the_hole(self):
        feats = [hole("locating_hole_B", "locating_hole", 40, 0, 8), hole("locating_slot_C", "slot", 50, 0, 8),
                 Feature(tag="bend", kind="bend", position_mm=(0, 0, 1.6), axis=(0, 1, 0), size_mm=3.2),
                 hole("track_mount_hole", "bolt_hole", -20, 0, 10.5, z=53.4)]
        frame = {"origin": np.array([40.0, 0, 1.6]), "u": np.array([1.0, 0, 0]), "v": np.array([0, 1.0, 0]),
                 "n": np.array([0, 0, 1.0]), "a_level": 55.0}
        row = hole_position_stack(feats, frame, ["track_mount_hole"], {"hole_position_dia_mm": 0.5, "bend_angle_deg": 1.0},
                                  4.0, 50000, np.random.default_rng(2))[0]
        self.assertEqual(row["bends_between"], ["bend"])
        self.assertEqual(row["status"], "FAIL")
        self.assertLess(row["bend_tolerance_needed_deg"], 1.0)


class Optimisation(unittest.TestCase):
    def test_design_points_stay_in_the_box(self):
        study = {"seed": 3, "points": 12, "variables": {"thickness_mm": {"low": 2.1, "high": 3.2},
                                                        "bolt_from_web_mm": {"low": 19.5, "high": 24.0}}}
        points = design_points(study)
        self.assertEqual(len(points), 12)
        for p in points:
            self.assertTrue(2.1 <= p["thickness_mm"] <= 3.2 and 19.5 <= p["bolt_from_web_mm"] <= 24.0)

    def test_margin_sign(self):
        self.assertGreater(_margin(8.0, ">=", 5.0), 0)
        self.assertLess(_margin(320.0, "<=", 300.0), 0)
        self.assertTrue(bool(_passes(np.array(299.0), "<=", 300.0)))


class VariantDeviation(unittest.TestCase):
    """The open deviation of the folded box also covers its M10 shapes, and only those."""

    @classmethod
    def setUpClass(cls):
        cls.project = load_project("seat_riser")
        cls.base = next(item for item in cls.project.concepts() if item.concept_id == "C10_folded_box_3p2")

    def rule(self, project=None, **changes):
        params = self.project.concept({**self.base.model_dump(), "concept_id": "C10_folded_box_3p2_m10_00", **changes})
        project = with_variant(project or self.project, self.base, params)
        _, features, _ = project.family.builder(params.template_name)(params)
        return next(item for item in run_rules(params, features, project) if item.rule == "hole_to_bend")

    def test_a_variant_with_the_same_bolts_is_an_open_deviation_never_a_pass(self):
        for changes in ({"thickness_mm": 2.6}, {"wall_edge_flat_mm": 15.0}, {"top_flange_length_mm": 48.0}):
            with self.subTest(changes=changes):
                found = self.rule(**changes)
                self.assertEqual(found.status, "DEVIATION")
                self.assertTrue(all("OPEN DEVIATION" in text for text in found.not_checked.values()))

    def test_a_moved_bolt_a_closer_hole_or_another_template_still_fails(self):
        self.assertEqual(self.rule(bolt_step_mm=36.0).status, "FAIL")
        self.assertEqual(self.rule(base_width_mm=32.3).status, "FAIL")
        other = next(item for item in self.project.concepts() if item.template_name != self.base.template_name)
        self.assertIs(with_variant(self.project, self.base, other), self.project)

    def test_it_is_off_unless_the_project_says_so(self):
        self.assertFalse(Deviation.model_fields["optimisation_variants"].default)
        dfm = self.project.spec.dfm
        closed = copy.copy(self.project)
        closed.spec = self.project.spec.model_copy(update={"dfm": dfm.model_copy(update={"deviations": tuple(
            item.model_copy(update={"optimisation_variants": False}) for item in dfm.deviations)})})
        self.assertEqual(self.rule(closed).status, "FAIL")

    def test_the_project_itself_is_not_changed(self):
        self.rule()
        self.assertIsNone(self.project.deviation("C10_folded_box_3p2_m10_00", "hole_to_bend"))

    def test_the_requirement_stays_open(self):
        shape = {"dfm_pass": True, "open_deviations": ["OPEN DEVIATION from X"]}
        rows = requirement_status({"requirements": {"DFM": ["R-1"]}}, {"nominal": shape, "thinnest_sheet": shape, "checks": []})
        self.assertEqual(rows[0]["status"], "OPEN")
        self.assertIn("OPEN DEVIATION", rows[0]["evidence"])


class WorkbenchJobs(unittest.TestCase):
    def test_unknown_module_is_refused_before_anything_runs(self):
        from pathlib import Path
        from workbench.downstream_view import start
        with self.assertRaises(ValueError):
            start(Path("no-such-run"), "M99", {})


class RequirementStatus(unittest.TestCase):
    def test_fail_outranks_a_pass(self):
        self.assertLess(ORDER.index("FAIL"), ORDER.index("PASS"))
        self.assertLess(ORDER.index("NOT_EVALUATED"), ORDER.index("SCREENED_PASS"))


if __name__ == "__main__":
    unittest.main()
