"""Whole-part checks: one sheet, no wrong side, hole position, and forming rules met with little room."""

import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.features import Feature
from core.project import load_project
from modules.m4_concepts.production_check import fits_mirrored, position_share
from modules.m4_concepts.templates import generate_concept
from orchestrator import run_m4_to_m8_pipeline

SIZES = {"thickness_mm": 3.2, "height_mm": 55.0, "base_length_mm": 108.0, "base_width_mm": 36.0, "top_flange_length_mm": 44.0,
         "inside_bend_radius_mm": 3.2, "bolt_from_web_mm": 21.6, "locator_from_web_mm": 37.0, "locator_spacing_mm": 14.0,
         "slot_length_mm": 10.0}
WALLS = {"Z_strip": {}, "Z_pad_walls": {"side_flange_height_mm": 40.0}, "Z_top_walls": {"top_wall_height_mm": 40.0},
         "Z_pad_top_walls": {"side_flange_height_mm": 25.0, "top_wall_height_mm": 25.0}, "Z_web_walls": {"web_wall_length_mm": 40.0},
         "Z_web_walls_each_way": {"web_wall_length_mm": 40.0}}


def hole(x, y, size=8.0):
    return Feature(tag="h", kind="bolt_hole", position_mm=(x, y, 0.0), axis=(0, 0, 1), size_mm=size)


class ProductionCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project("seat_riser")
        cls.c7b = next(item for item in cls.project.concepts() if item.concept_id == "C7b_sloped_L_3p2")

    def checks(self, concept):
        with tempfile.TemporaryDirectory() as directory:
            _, dfm = generate_concept(concept, Path(directory), project=self.project)
            saved = json.loads((Path(directory) / f"{concept.concept_id}_production.json").read_text(encoding="utf-8"))
        self.assertEqual([item["status"] for item in saved["checks"]], [item.status for item in dfm.production["checks"]])
        self.assertNotIn("production", dfm.model_dump())      # the shared M4 summary keeps its shape
        return dfm, [item.status for item in dfm.production["checks"]]

    def test_the_feet_in_the_project(self):
        expected = {"C3_flanged_L_2p5": ["NOT_EVALUATED", "NOT_EVALUATED"], "C7b_sloped_L_3p2": ["FAIL", "FAIL"],
                    "C8_side_plates_3p2": ["FAIL", "PASS"], "C9_side_plates_roomy_3p2": ["FAIL", "PASS"]}
        for concept in self.project.concepts():
            if concept.concept_id in expected:
                self.assertEqual(self.checks(concept)[1], expected[concept.concept_id], concept.concept_id)

    def test_shapes_bent_from_one_sheet_pass_and_only_the_lopsided_one_can_be_swapped(self):
        for name, extra in WALLS.items():
            dfm, statuses = self.checks(self.project.concept({**SIZES, **extra, "concept_id": name, "template_name": name}))
            self.assertEqual(dfm.violations + dfm.unevaluated_checks, [], name)
            self.assertEqual(statuses, ["PASS", "FAIL" if name == "Z_web_walls_each_way" else "PASS"], name)

    def test_a_rule_met_with_no_room_is_named(self):
        dfm, _ = self.checks(self.c7b)
        self.assertTrue(any("Inside bend radius is met with only 0.00 mm to spare" in item for item in dfm.warnings))
        roomy = self.project.concept({**SIZES, "base_length_mm": 110.0, "inside_bend_radius_mm": 3.5, "bolt_from_web_mm": 23.0,
                                      "concept_id": "roomy", "template_name": "Z_strip"})
        self.assertFalse([item for item in self.checks(roomy)[0].warnings if "to spare" in item])

    def test_mirrored_holes(self):
        self.assertTrue(fits_mirrored([hole(0, 0), hole(20, 5), hole(20, -5)], 0.1))            # symmetric
        self.assertFalse(fits_mirrored([hole(0, 0), hole(30, 0), hole(10, 8)], 0.1))            # a scalene triangle
        self.assertTrue(fits_mirrored([hole(0, 0), hole(30, 0), hole(10, 0.4)], 1.0))           # within the play
        self.assertFalse(fits_mirrored([hole(0, 0), hole(20, 5, 8.0), hole(20, -5, 11.0)], 0.1))  # sizes tell the sides apart

    def test_hole_position_share_follows_the_bend_scatter(self):
        def feature(tag, z):
            return Feature(tag=tag, kind="bolt_hole", position_mm=(0, 0, z), axis=(0, 0, 1), size_mm=8.0)
        found = position_share([feature("track_mount_hole", 51.8), feature("locating_hole_B", 0.0)], self.project)
        sigma = 51.8 * math.radians(1.0) / (3 * 1.33)
        self.assertAlmostEqual(found["share_inside"], math.erf(0.25 / sigma / math.sqrt(2)), 4)
        self.assertIsNone(position_share([feature("track_mount_hole", 51.8)], self.project))

    def test_the_saved_inputs_have_none_of_these_checks(self):
        saved = self.project.with_saved_inputs()
        self.assertIsNone(saved.spec.production)
        self.assertNotIn("relief_width", saved.spec.dfm.rules)

    def test_a_run_without_a_reviewer_goes_on_but_m5_stays_failed(self):
        class Stop(Exception):
            pass
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "run"
            values = (30.0, 24.0, 10.0, 6.0, "fixture")
            with patch("modules.m5_screening.screener.run_coarse_c3d10_fea", return_value=values), \
                    patch("orchestrator.generate_dfmea", side_effect=Stop):
                with self.assertRaises(Stop):
                    run_m4_to_m8_pipeline(run_dir=run, concept_parameters=[self.c7b], project=self.project)
                result = json.loads((run / "m5_screening/screening_result.json").read_text(encoding="utf-8"))
                self.assertEqual((result["recommended_concept_id"], result["selected_concept_id"]), (None, "C7b_sloped_L_3p2"))
                self.assertIn("EXPLORATORY", result["selection_rationale"])
                with self.assertRaisesRegex(ValueError, "no eligible concept"):      # with a reviewer, a person has to choose
                    run_m4_to_m8_pipeline(run_dir=Path(directory) / "gated", concept_parameters=[self.c7b],
                                          project=self.project, review_stage=lambda stage: {})
            with patch("modules.m5_screening.screener.run_coarse_c3d10_fea", return_value=(30.0, 12.0, 10.0, 6.0, "fixture")):
                with self.assertRaisesRegex(ValueError, "no eligible concept"):      # a failed M5 limit still stops the run
                    run_m4_to_m8_pipeline(run_dir=Path(directory) / "soft", concept_parameters=[self.c7b],
                                          project=self.project)


if __name__ == "__main__":
    unittest.main()
