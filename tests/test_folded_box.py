"""C10: one sheet folded into a box, with two layers under the floor bolt."""

import copy
import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from pydantic import ValidationError

from core.features import kinds_of
from core.project import load_project
from core.sheet import Sheet, SheetPart
from modules.m4_concepts.templates import generate_concept
from modules.m5_screening.coarse_fea import run_coarse_c3d10_fea
from modules.m5_screening.screener import screen_concepts
from modules.m6_dfmea.dfmea_generator import generate_dfmea
from modules.m6_dfmea.review import propose_review_ratings
from scripts.run_project import at_thickness, pierced_after_forming


class FoldedBoxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project("seat_riser")
        cls.foot = next(item for item in cls.project.concepts() if item.concept_id == "C10_folded_box_3p2")

    def built(self, foot, project):
        with tempfile.TemporaryDirectory() as directory:
            _, dfm = generate_concept(foot, Path(directory), project=project)
            read = lambda name: json.loads((Path(directory) / f"{foot.concept_id}_{name}.json").read_text(encoding="utf-8"))
            return dfm, next(item for item in read("features")["rules"] if item["rule"] == "hole_to_bend"), read("flat")

    def without_deviation(self):
        other = copy.copy(self.project)
        other.spec = self.project.spec.model_copy(update={"dfm": self.project.spec.dfm.model_copy(update={"deviations": ()})})
        return other

    def test_the_bolt_holes_are_an_open_deviation_and_never_a_plain_pass(self):
        for foot, limit in ((self.foot, 11.45), (at_thickness(self.project, self.foot, 2.85), 10.575)):
            with self.subTest(foot=foot.concept_id):
                dfm, rule, _ = self.built(foot, self.project)
                self.assertEqual((dfm.passed, dfm.violations, rule["status"]), (True, [], "DEVIATION"))
                self.assertEqual((rule["value_mm"], rule["limit_mm"]), (7.3, limit))
                self.assertEqual(sorted(rule["not_checked"]), ["floor_mount_hole", "floor_tab_hole", "track_mount_hole"])
                self.assertEqual(rule["checked"], ["locating_hole_B", "locating_slot_C"])
                for tag, text in rule["not_checked"].items():
                    for words in ("OPEN DEVIATION", "ASSUMPTION", "SRB-MFG-004", "toolmaker, who has not agreed yet"):
                        self.assertIn(words, text, tag)
                self.assertEqual(sum(item.startswith("OPEN DEVIATION from SRB-MFG-003") for item in dfm.warnings), 3)
                self.assertNotIn("deviations", dfm.model_dump())      # the shared M4 summary keeps its shape

    def test_the_deviation_covers_only_these_holes_down_to_the_drawn_distance(self):
        wider = self.project.concept({**self.foot.model_dump(), "base_width_mm": 32.3})     # the bolt holes come 0.1 mm closer
        self.assertIn("Hole-to-bend 7.20 mm", self.built(wider, self.project)[0].violations[0])
        renamed = self.project.concept({**self.foot.model_dump(), "concept_id": "another_foot"})
        dfm, rule, _ = self.built(renamed, self.project)
        self.assertEqual((dfm.passed, rule["status"]), (False, "FAIL"))
        near = self.project.concept({**self.foot.model_dump(), "locator_from_bolt_mm": 26.0})   # the locating hole nears the bend
        dfm, rule, _ = self.built(near, self.project)
        self.assertEqual((dfm.passed, rule["status"], rule["feature"]), (False, "FAIL", "locating_hole_B"))

    def test_a_hole_beside_the_end_of_a_bend_is_measured_to_that_end(self):
        features = {item.tag: item for item in SheetPart(self.project.family.sheets["folded_box"], self.foot).features()}
        # The pad bend ends at X = 24 and Y = 12.8. The hole is at (36.2, -2.1), and the slot at (50.2, 2.1), with 1 mm more each way in X.
        self.assertAlmostEqual(features["locating_hole_B"].measures["bend_mm"], math.hypot(12.2, 14.9) - 4.0, 6)
        self.assertAlmostEqual(features["locating_slot_C"].measures["bend_mm"], math.hypot(25.2, 10.7) - 4.0, 6)
        self.assertAlmostEqual(features["floor_mount_hole"].measures["bend_mm"], 7.3, 6)     # beside the bend, as before

    def test_only_a_lap_brings_the_lap_failure_mode_and_a_run_leaves_it_to_the_engineer(self):
        kinds = kinds_of(SheetPart(self.project.family.sheets["folded_box"], self.foot).features())
        self.assertIn("lap", kinds)
        rows = generate_dfmea(SimpleNamespace(parameters=self.foot), project=self.project, feature_kinds=kinds)
        lap = next(row for row in rows if row.item_id == "DFMEA-15")
        self.assertEqual((lap.severity, lap.occurrence, lap.detection, lap.linked_dvp_id), (10, None, None, "DVP-11-JOINT"))
        suggested = propose_review_ratings(lap.model_dump(), self.project)      # agreed by Jack Farrell, 29 December 2026
        self.assertEqual([suggested[name] for name in ("severity", "occurrence", "detection", "action_priority")], [10, 4, 7, "H"])
        others = generate_dfmea(SimpleNamespace(parameters=self.foot), project=self.project, feature_kinds=kinds - {"lap"})
        self.assertNotIn("DFMEA-15", [row.item_id for row in others])
        self.assertNotIn("DFMEA-15", [mode.item_id for mode in self.project.with_saved_inputs().failure_modes.modes])

    def test_only_the_hole_to_bend_rule_would_stop_it(self):
        dfm, _, flat = self.built(self.foot, self.without_deviation())
        later, rule, _ = self.built(self.foot, pierced_after_forming(self.without_deviation()))
        self.assertEqual(len(dfm.violations), 1)
        self.assertIn("Hole-to-bend", dfm.violations[0])
        self.assertEqual([item.status for item in dfm.production["checks"]], ["PASS", "PASS"])
        self.assertEqual((flat["welds"], "plates" in flat), ([], False))
        self.assertFalse([item for item in dfm.warnings if "to spare" in item])
        self.assertTrue(any("one bolt holds both layers" in item for item in dfm.warnings))
        # The assumption sets the rule aside with its reason. The project itself keeps the rule.
        self.assertEqual((later.violations, later.unevaluated_checks), ([], []))
        self.assertEqual(rule["status"], "NOT_APPLICABLE")
        self.assertIn("assumption", rule["not_checked"]["floor_mount_hole"])
        self.assertEqual(self.project.spec.dfm.rules["hole_to_bend"].not_checked, {})

    def test_it_passes_m5_in_thin_sheet_and_depends_on_the_bolt_holding_the_tab(self):
        project = self.project
        with tempfile.TemporaryDirectory() as directory:
            nominal, _ = generate_concept(self.foot, Path(directory), project=project)
            thin = generate_concept(at_thickness(project, self.foot, 2.85), Path(directory), project=project)
            score = screen_concepts([thin], Path(directory) / "m5", project=project).scores[0]
            loose = thin[0].model_copy(update={"tagged_regions": [item for item in thin[0].tagged_regions if "__layer" not in item.tag]})
            first_mode = run_coarse_c3d10_fea(loose, project)[1]
        self.assertEqual(score.gate_status, "ELIGIBLE")
        self.assertGreater(score.coarse_first_mode_Hz, 21.0)
        self.assertLess(first_mode, 6.0)
        self.assertLess(2 * nominal.mass_g - thin[0].mass_g, 300.0)

    def test_the_bolts_are_clear_of_the_other_layer(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact, _ = generate_concept(self.foot, Path(directory), project=self.project)
        regions = {item.tag: item for item in artifact.tagged_regions}
        floor, track = (regions[tag].centroid_mm[0] for tag in ("floor_mount_hole", "track_mount_hole"))
        self.assertGreaterEqual(floor - (regions["track_face_datum_A"].bbox_max_mm[0] - 0.5), 16.0)
        self.assertGreaterEqual(regions["floor_pad_bottom"].bbox_min_mm[0] + 0.5 - track, 16.0)

    def test_a_lap_needs_two_bolt_holes_in_line(self):
        sheet = self.project.family.sheets["folded_box"].model_dump()
        wrong = copy.deepcopy(sheet)
        wrong["laps"][0]["onto"] = "locating_hole_B"
        with self.assertRaisesRegex(ValidationError, "two bolt holes"):
            Sheet.model_validate(wrong)
        moved = copy.deepcopy(sheet)
        tab = next(item for item in moved["holes"] if item["tag"] == "floor_tab_hole")
        tab["at"] = (f"{tab['at'][0]} + 0.5", tab["at"][1])
        with self.assertRaisesRegex(ValueError, "0.50 mm beside it"):
            SheetPart(Sheet.model_validate(moved), self.foot)

    def test_a_start_corner_cut_stays_off_the_bend(self):
        sheet = self.project.family.sheets["folded_box"].model_dump()
        sheet["panels"]["left"]["cut"]["start_right"] = (10.0, 60.0)
        with self.assertRaisesRegex(ValueError, "runs into its bend"):
            SheetPart(Sheet.model_validate(sheet), self.foot)


if __name__ == "__main__":
    unittest.main()
