"""One run of the main concept: its decks against the plan, both ends of the sheet tolerance, its own risks and its bends."""

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from core.features import Feature
from core.project import load_project
from modules.m4_concepts.templates import generate_concept
from modules.m5_screening import screener
from modules.m5_screening.screener import screen_concepts
from modules.m6_dfmea.dfmea_generator import generate_dfmea
from modules.m8_cae_prep.preflight import inspect_calculix_deck
from modules.m13_tolerancing.stack import lap_fit, sheet_paths
from orchestrator import run_m4_to_m8_pipeline
from scripts.run_project import at_thickness

MAIN = "C10r_folded_box_3p2"


class MainConceptRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project("seat_riser")
        cls.concept = next(item for item in cls.project.concepts() if item.concept_id == MAIN)
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.run_dir = Path(folder.name) / "run"
        with contextlib.redirect_stdout(io.StringIO()):
            run_m4_to_m8_pipeline(run_dir=cls.run_dir, concept_parameters=[cls.concept], project=cls.project)
        plan = json.loads((cls.run_dir / "m7_dvp/dvp_package.json").read_text(encoding="utf-8"))
        cls.cases = {case["load_case_id"]: case for case in plan["cae_load_cases"]}
        cls.score = json.loads((cls.run_dir / "m5_screening/screening_result.json").read_text(encoding="utf-8"))["scores"][0]

    # M8: the deck against the plan
    def issues(self, load_case, change=None, case=None):
        """Findings on one deck after ``change`` rewrote its text."""
        folder = self.run_dir / "m8_cae"
        deck = folder / f"{MAIN}_{load_case}.inp"
        text = deck.read_text(encoding="utf-8")
        changed = change(text) if change else text
        if change:
            self.assertNotEqual(changed, text)
        copy = folder / f"changed_{load_case}.inp"
        copy.write_text(changed, encoding="utf-8")
        self.addCleanup(copy.unlink, missing_ok=True)
        report = inspect_calculix_deck(copy, project=self.project.for_concept(MAIN), case=case or self.cases[load_case])
        return "\n".join(report["issues"])

    def test_every_deck_as_written_fits_the_plan(self):
        for name in self.cases:
            with self.subTest(case=name):
                self.assertEqual(self.issues(name), "")

    def test_a_wrong_load_is_found(self):
        for new, words in (("-25.00", "but the plan says -250 N"), ("250.00", "is 250 N, but the plan says -250 N")):
            with self.subTest(load=new):
                self.assertIn(words, self.issues("PER_WORK", lambda text: re.sub(r"(\d+, 3, )-250\.00", r"\g<1>" + new, text)))

    def test_a_load_along_another_axis_is_found(self):
        found = self.issues("PER_WORK", lambda text: re.sub(r"(\d+), 3, -250\.00", r"\1, 1, -250.00", text))
        self.assertIn("force along X", found)
        self.assertIn("force along Z", found)

    def test_wrong_steel_is_found(self):
        self.assertIn("stiffness and Poisson's ratio", self.issues("PER_WORK", lambda text: text.replace("210000.0, 0.300", "21000.0, 0.300")))
        self.assertIn("density", self.issues("PER_MODAL", lambda text: text.replace("7.8500e-09", "7.8500e-06")))

    def test_a_wrong_carried_mass_is_found(self):
        def half(text):
            return re.sub(r"(\*MASS[^\n]*\n)([^\n]+)", lambda m: f"{m[1]}{float(m[2].strip(' ,')) / 2:.6e}", text)
        self.assertIn("carried mass should be", self.issues("PER_MODAL", half))

    def test_a_clamp_of_another_size_is_found(self):
        report = inspect_calculix_deck(self.run_dir / f"m8_cae/{MAIN}_PER_WORK.inp", project=self.project, case=self.cases["PER_WORK"])
        self.assertIn("The clamp at floor should hold 10 mm", "\n".join(report["issues"]))     # the deck holds 12 mm

    def test_a_missing_unload_step_is_found(self):
        self.assertIn("load to be taken off again", self.issues("PER_STIFF_Z", case={**self.cases["PER_STIFF_Z"], "unload_after_load": True}))

    # M5: both ends of the sheet tolerance
    def test_the_run_also_checks_the_thinnest_and_thickest_sheet(self):
        checks = {check["name"]: check for check in self.score["gate_checks"]}
        thin = [check for name, check in checks.items() if name.endswith(", thinnest sheet")]
        self.assertEqual([check["status"] for check in thin], ["PASS"] * 4)
        self.assertLess(checks["Single-foot first mode, thinnest sheet"]["value"], checks["Single-foot first mode"]["value"] - 2)
        mass = checks["Mass, thickest sheet with nut"]
        self.assertEqual((mass["status"], mass["limit"]), ("PASS", 300.0))
        self.assertAlmostEqual(mass["value"], self.score["mass_g"] * 3.55 / 3.2 + 9.0, places=2)

    def test_the_fatigue_estimate_is_a_note_and_never_a_check(self):
        notes = [note for note in self.score["gate_notes"] if note.startswith("SRB-PER-002")]
        self.assertEqual(len(notes), 1)
        self.assertIn("never a pass", notes[0])
        self.assertFalse(any("fatigue" in check["name"].lower() for check in self.score["gate_checks"]))

    def screened(self, concept, *results):
        """Screen one concept with set results in place of the coarse model."""
        with tempfile.TemporaryDirectory() as folder, patch.object(screener, "run_coarse_c3d10_fea", side_effect=results):
            built = generate_concept(concept, Path(folder), project=self.project)
            return screen_concepts([built], Path(folder) / "m5", project=self.project, sheet_ends=True).scores[0]

    def test_a_foot_that_only_holds_in_nominal_sheet_is_flagged(self):
        score = self.screened(self.concept, (20.0, 27.0, 13.0, 8.0, "set"), (20.0, 19.0, 10.0, 6.0, "set"))
        failed = [check.name for check in score.gate_checks if check.status == "FAIL"]
        self.assertEqual((score.gate_status, failed), ("FLAGGED", ["Single-foot first mode, thinnest sheet"]))

    def test_thin_sheet_that_cannot_be_screened_is_never_a_pass(self):
        score = self.screened(self.concept, (20.0, 27.0, 13.0, 8.0, "set"), RuntimeError("no mesh"))
        self.assertEqual(score.gate_status, "NOT_EVALUATED")
        self.assertTrue(any("could not be screened: no mesh" in note for note in score.gate_notes))

    def test_a_thickness_without_a_tolerance_is_never_a_pass(self):
        other = self.project.concept({**self.concept.model_dump(), "thickness_mm": 3.0, "concept_id": MAIN})
        score = self.screened(other, (20.0, 27.0, 13.0, 8.0, "set"))
        self.assertNotEqual(score.gate_status, "ELIGIBLE")
        self.assertTrue(any("no thickness tolerance is given for 3 mm" in note for note in score.gate_notes))

    def test_a_run_in_an_assumed_sheet_is_not_checked_a_second_time(self):
        score = self.screened(at_thickness(self.project, self.concept, 2.85), (20.0, 23.0, 10.0, 6.0, "set"))
        self.assertFalse(any("thinnest" in check.name for check in score.gate_checks))

    # M6: risks of the assumed washer and floor plate
    def rows(self, concept, project=None):
        project = project or self.project
        with tempfile.TemporaryDirectory() as folder:
            built, _ = generate_concept(concept, Path(folder), project=project)
        return {row.item_id: row for row in generate_dfmea(built, project=project)}

    def test_the_washer_and_bolt_length_risks_are_only_for_the_concept_that_assumes_them(self):
        own = {"DFMEA-16", "DFMEA-17"}
        self.assertLessEqual(own, self.rows(self.concept).keys())
        self.assertLessEqual(own, self.rows(at_thickness(self.project, self.concept, 2.85)).keys())
        for name in ("C10_folded_box_3p2", "C5_gusseted_L_2p8"):
            other = next(item for item in self.project.concepts() if item.concept_id == name)
            self.assertFalse(own & self.rows(other).keys(), name)

    def test_no_risk_names_gussets_the_foot_does_not_have(self):
        self.assertNotIn("gusset", self.rows(self.concept)["DFMEA-03"].prevention_control)
        saved = self.project.with_saved_inputs()
        old = self.rows(saved.reference_concept(), saved)
        self.assertIn("gusset", old["DFMEA-03"].prevention_control)      # the saved C5 reference keeps its words
        self.assertFalse({"DFMEA-16", "DFMEA-17"} & old.keys())

    # M13: the bends an error passes through
    def test_bends_follow_the_sheet_and_not_the_distance(self):
        features = [Feature(**item) for item in
                    json.loads((self.run_dir / f"m4_concepts/{MAIN}_features.json").read_text(encoding="utf-8"))["features"]]
        sheet = self.project.family.sheets[self.concept.template_name]
        paths = sheet_paths(sheet, features, "locating_hole_B")
        crossed = {tag: [bend.tag for bend in bends] for tag, bends in paths.items()}
        self.assertEqual(crossed["floor_mount_hole"], [])
        self.assertEqual(crossed["track_mount_hole"], ["pad_bend", "left_bend"])
        self.assertEqual(crossed["floor_tab_hole"], ["pad_bend", "left_bend", "right_bend", "tab_bend"])

        tol, rng = {"hole_position_dia_mm": 0.0, "bend_angle_deg": 1.0}, np.random.default_rng(1)
        fit = lap_fit(features, paths, "floor_tab_hole", "floor_mount_hole", tol, 4.0, 11.0, 9.972, 20000, rng)
        self.assertEqual((fit["status"], fit["room_mm"]), ("INFORMATION", 1.028))
        self.assertGreater(fit["offset_p99_mm"], 0.3)
        none = lap_fit(features, paths, "floor_tab_hole", "floor_mount_hole", {**tol, "bend_angle_deg": 0.0}, 4.0, 11.0, 9.972, 100, rng)
        self.assertEqual((none["offset_p99_mm"], none["share_bolt_passes"]), (0.0, 1.0))


if __name__ == "__main__":
    unittest.main()
