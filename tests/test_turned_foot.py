"""C10r: the sheet of C10 turned half round, with a wider clamp at the floor bolt that is assumed for this concept only."""

import json
import tempfile
import unittest
from copy import copy
from pathlib import Path

import numpy as np
from build123d import Axis

from core.basis import basis_report
from core.project import ProjectFile, Washer, load_project
from core.sheet import SheetPart
from modules.m10_optimisation.study import with_variant
from modules.m12_dfa.check import tool_access, tool_text
from modules.m4_concepts.dfm_check import run_rules
from modules.m4_concepts.templates import generate_concept
from modules.m5_screening.coarse_fea import run_coarse_c3d10_fea
from scripts.run_project import at_thickness

DRAWN, TURNED = "C10_folded_box_3p2", "C10r_folded_box_3p2"
AGREED = "ASSUMPTION, researched at Jack Farrell's request, agreed 30 December 2026"
RESEARCHED = {"turned", "belt_angle", "belt_load", "buckle_and_rail", "strain_guide", "steel_strength", "floor_plate", "floor_bolt", "price"}
HALF_TURN = np.array([-1.0, -1.0, 1.0])


class TurnedFootTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project("seat_riser")
        cls.feet = {item.concept_id: item for item in cls.project.concepts() if item.concept_id in (DRAWN, TURNED)}
        cls.parts = {name: SheetPart(cls.project.family.sheets[foot.template_name], foot) for name, foot in cls.feet.items()}

    def clamps(self, project, concept_id):
        return {item.id: item.clamp_radius_mm for item in project.for_concept(concept_id).coupled}

    def test_it_is_the_same_sheet(self):
        ours, drawn = (self.feet[name].model_dump() for name in (TURNED, DRAWN))
        for values in (ours, drawn):
            values.pop("concept_id"), values.pop("template_name")
        self.assertEqual(ours, drawn)
        self.assertEqual(self.parts[TURNED].flat(0.4)["blank_mm"], self.parts[DRAWN].flat(0.4)["blank_mm"])

    def test_the_whole_part_is_turned_not_mirrored(self):
        turned = self.parts[DRAWN].solid().part.rotate(Axis.Z, 180)
        solid = self.parts[TURNED].solid().part
        self.assertAlmostEqual((turned & solid).volume, solid.volume, places=3)
        for old, new in zip(self.parts[DRAWN].features(), self.parts[TURNED].features(), strict=True):
            self.assertEqual((old.tag, old.kind, old.size_mm), (new.tag, new.kind, new.size_mm))
            np.testing.assert_allclose(np.array(old.position_mm) * HALF_TURN, new.position_mm, atol=1e-9)
            for name, value in old.measures.items():
                self.assertAlmostEqual(value, new.measures[name], places=9)
        for old, new in zip(self.parts[DRAWN].regions(), self.parts[TURNED].regions(), strict=True):
            self.assertEqual(old.tag, new.tag)
            np.testing.assert_allclose(np.array(old.centroid_mm) * HALF_TURN, new.centroid_mm, atol=1e-6)

    def test_the_track_bolt_is_ahead_and_the_locators_behind(self):
        places = {item.tag: item.position_mm[0] for item in self.parts[TURNED].features()}
        self.assertAlmostEqual(places["track_mount_hole"] - places["floor_mount_hole"], 35.5)
        self.assertLess(places["locating_slot_C"], places["locating_hole_B"])
        self.assertLess(places["locating_hole_B"], places["floor_mount_hole"])
        self.assertGreater(self.project.load_case("LC4")["force_vector_N"][0], 0.0)     # the load is not turned

    def test_only_this_concept_has_the_wider_floor_clamp(self):
        for name in (TURNED, TURNED + "_at_2p85", TURNED + "_m10_03"):
            self.assertEqual(self.clamps(self.project, name), {"track": 10.0, "floor": 12.0}, name)
        for name in (DRAWN, DRAWN + "_at_2p85", "C5_gusseted_L_2p8", ""):
            self.assertIs(self.project.for_concept(name), self.project, name)
        self.assertEqual(self.clamps(self.project.with_saved_inputs(), "C5_gusseted_L_2p8"), {"track": 12.0, "floor": 12.0})
        self.assertEqual(self.project.with_saved_inputs().spec.concept_assumptions, ())

    def test_m5_uses_the_wider_clamp(self):
        plain = copy(self.project)
        plain.spec = self.project.spec.model_copy(update={"concept_assumptions": ()})
        with tempfile.TemporaryDirectory() as directory:
            thin, dfm = generate_concept(at_thickness(self.project, self.feet[TURNED], 2.85), Path(directory), project=self.project)
            wide, narrow = (run_coarse_c3d10_fea(thin, project)[1] for project in (self.project, plain))
        self.assertGreater(wide, narrow + 1.0)
        assumed = [text for text in dfm.warnings if text.startswith("ASSUMPTION, ")]
        self.assertEqual(len(assumed), len(self.project.assumptions_of(TURNED)))
        self.assertEqual(sum(text.startswith(f"{AGREED}, not from the RFQ: ") for text in assumed), 9)
        self.assertTrue(all("Open: " in text for text in assumed))

    def test_the_deviation_stays_open_also_for_its_m10_shapes(self):
        foot = self.feet[TURNED]
        variant = self.project.concept({**foot.model_dump(), "concept_id": TURNED + "_m10_00", "thickness_mm": 2.6})
        for params, project in ((foot, self.project), (variant, with_variant(self.project, foot, variant))):
            _, features, _ = project.family.builder(params.template_name)(params)
            rule = next(item for item in run_rules(params, features, project) if item.rule == "hole_to_bend")
            self.assertEqual(rule.status, "DEVIATION")
            self.assertEqual(sorted(rule.not_checked), ["floor_mount_hole", "floor_tab_hole", "track_mount_hole"])

    def test_the_sources_page_says_what_is_assumed(self):
        rows = {row["id"]: row for row in basis_report(self.project)["items"]}
        self.assertIn("ASSUMPTION, 30 December 2026", rows[f"assumption.floor_washer_thickness.{TURNED}"]["gap"])
        self.assertEqual({item.id for item in self.project.assumptions_of(TURNED)}, RESEARCHED | {"floor_washer", "floor_washer_thickness"})
        for name in (*RESEARCHED, "floor_washer"):
            row = rows[f"assumption.{name}.{TURNED}"]
            self.assertNotEqual(row["level"], "BACKED")
            self.assertTrue(row["not_from_document"])
            label = AGREED if name in RESEARCHED else "ASSUMPTION, chosen by Jack Farrell 30 December 2026"
            self.assertIn(f"{label}, not from the RFQ: ", row["gap"])
        self.assertIn(f"12 mm at floor for {TURNED}", rows["cae.bolt_clamp"]["value"])

    def test_what_is_only_recorded_changes_no_input(self):
        """The strain guide, price and the rest are text. Only the two washer records carry a value that a module reads."""
        for item in self.project.assumptions_of(TURNED):
            self.assertEqual(bool(item.clamp_radius_mm or item.washer), item.id.startswith("floor_washer"), item.id)
        plain = copy(self.project)
        plain.spec = self.project.spec.model_copy(update={"concept_assumptions": tuple(
            item for item in self.project.spec.concept_assumptions if item.id.startswith("floor_washer"))})
        self.assertEqual(self.project.for_concept(TURNED).coupled, plain.for_concept(TURNED).coupled)
        self.assertEqual(self.project.load_case("LC4"), plain.load_case("LC4"))
        guide = next(item for item in self.project.assumptions_of(TURNED) if item.id == "strain_guide")
        self.assertIn("no limit, no pass and no status", guide.value)
        self.assertAlmostEqual(0.7 * np.log(1.23), 0.145, places=3)

    def test_the_floor_plate_runs_across_a_locating_pin(self):
        """Centred on the bolt, the assumed 75 mm plate ends inside pin B and before pin C. The record has to say so."""
        plate = next(item for item in self.project.assumptions_of(TURNED) if item.id == "floor_plate")
        self.assertIn("75 x 75 mm and 4 mm thick", plate.value)
        self.assertIn("across locating pin B", plate.open_risks)
        features = {item.tag: item for item in self.parts[TURNED].features()}
        bolt = features["floor_mount_hole"].position_mm[0]
        near, far = (sorted(bolt - features[tag].position_mm[0] + side * 4.0 for side in (-1, 1))
                     for tag in ("locating_hole_B", "locating_slot_C"))
        self.assertTrue(near[0] < 37.5 < near[1])
        self.assertGreater(far[0], 37.5)

    def tool(self, thickness=None, width=24.0, name=TURNED, sheet=3.2):
        foot = self.feet[name] if sheet == 3.2 else at_thickness(self.project, self.feet[name], sheet)
        part = SheetPart(self.project.family.sheets[foot.template_name], foot)
        holes = [item for item in part.features() if item.kind == "bolt_hole"]
        hole = next(item for item in holes if item.tag == "floor_mount_hole")
        washer = Washer(width_mm=width, thickness_mm=thickness) if thickness else None
        return tool_access(part.solid().part, hole, (0, 0, 1), sheet, 32.0, 100.0, [item.position_mm for item in holes], washer)

    def test_a_washer_lifts_the_tool_over_the_bend(self):
        for sheet in (3.2, 2.85):
            for thickness, status, clear in ((None, "FAIL", 26.77), (2.0, "FAIL", 31.91), (2.5, "PASS", 32.0), (4.0, "PASS", 32.0)):
                with self.subTest(sheet=sheet, thickness=thickness):
                    found = self.tool(thickness, sheet=sheet)
                    self.assertEqual(found["status"], status)
                    self.assertAlmostEqual(found["largest_clear_diameter_mm"], clear, delta=0.03)
                    self.assertEqual("washer" in found, thickness is not None)

    def test_a_washer_that_is_too_wide_fails_although_the_tool_fits(self):
        found = self.tool(4.0, width=30.0)
        self.assertEqual((found["interference_mm3"], found["washer"]["status"], found["status"]), (0.0, "FAIL", "FAIL"))
        self.assertIn("runs into the part", tool_text(found))

    def test_only_this_foot_has_the_washer(self):
        washer = self.project.washer_at(TURNED + "_at_2p85", "floor_mount_hole")
        self.assertEqual((washer.width_mm, washer.thickness_mm), (24.0, 4.0))
        self.assertIn("with an assumed 24 x 4 mm washer", tool_text(self.tool(4.0)))
        self.assertIsNone(self.project.washer_at(TURNED, "track_mount_hole"))
        self.assertIsNone(self.project.washer_at(DRAWN, "floor_mount_hole"))
        self.assertIsNone(self.project.with_saved_inputs().washer_at(TURNED, "floor_mount_hole"))
        drawn = self.tool(name=DRAWN)
        self.assertEqual((drawn["status"], tool_text(drawn), "washer" in drawn), ("FAIL", "FAIL", False))

    def test_a_washer_narrower_than_the_clamp_is_refused(self):
        data = json.loads(self.project.spec.model_dump_json(by_alias=True, exclude_unset=True))
        for washer, message in (({"floor": {"width_mm": 20.0, "thickness_mm": 4.0}}, "narrower"),
                                ({"floor_pad": {"width_mm": 24.0, "thickness_mm": 4.0}}, "clamped interface")):
            data["concept_assumptions"][-1]["washer"] = washer
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                ProjectFile.model_validate(data)

    def test_a_wrong_assumption_is_refused(self):
        data = json.loads(self.project.spec.model_dump_json(by_alias=True, exclude_unset=True))
        for change, message in (({"concept": "no_such_foot"}, "not in the concept list"), ({"clamp_radius_mm": {"floor_pad": 12.0}}, "clamped interface"),
                                ({"clamp_radius_mm": {"floor": 0.0}}, "above 0"), ({"id": "turned"}, "two assumptions")):
            items = [dict(item) for item in data["concept_assumptions"]]
            items[2].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, message):
                ProjectFile.model_validate({**data, "concept_assumptions": items})


if __name__ == "__main__":
    unittest.main()
