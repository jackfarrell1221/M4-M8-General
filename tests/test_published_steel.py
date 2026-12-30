"""A published tensile test may shape a result, but it may never pass one."""

import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from core.project import PublishedCurve, load_project, run_project
from modules.m7_dvp.dvp_generator import generate_dvp_from_spec
from modules.m7_dvp.evidence import EvidenceSubmission, evidence_view, fast_settings, read_plan, record_report, solve_and_record
from modules.m8_cae_prep.ccx_runner import CcxRunResult, load_fraction, run_calculix_deck
from modules.m8_cae_prep.deck_builder import build_calculix_deck
from modules.m8_cae_prep.deck_manifest import read_deck_manifest, write_deck_manifest
from modules.m9_results.assess import assess_run, format_report
from modules.m9_results.checks import NotCheckable, last_displacement, plastic_tables, stress_table
from schemas.pipeline import MeshQualityReport, TaggedRegion
from tests.test_m8_preflight import write_preflight_deck

LABEL = "Published test data, not our coupon"


def regions(project):
    return [TaggedRegion(tag=item.region_tag, entity_type="face", centroid_mm=(0.0, 0.0, 10.0 * number),
                         bbox_min_mm=(0, 0, 0), bbox_max_mm=(1, 1, 1))
            for number, item in enumerate(project.spec.interfaces)]


class TestPublishedSteel(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.run = Path(workspace.name)
        self.project = load_project("seat_riser")
        self.published = self.project.with_published_steel()
        self.dvp = generate_dvp_from_spec(out_dir=self.run / "m7_dvp")
        self.plan, _ = read_plan(self.run)

    def deck(self, project, load_case):
        (self.run / "sets.inp").write_text("*NSET, NSET=NSET_FLOOR_PAD_BOTTOM\n70, 71\n*NSET, NSET=NSET_FLOOR_COUPLED\n70\n"
                                           "*NSET, NSET=NSET_TRACK_COUPLED\n72\n", encoding="utf-8")
        report = MeshQualityReport(concept_id="X", mesh_file="mesh.inp", element_type="C3D10", node_count=1, element_count=1,
                                   min_jacobian=0.3, max_aspect_ratio=3.0, sop_compliant=True)
        case = next(item for item in self.dvp.cae_load_cases if item.load_case_id == load_case)
        path = self.run / f"{load_case}.inp"
        build_calculix_deck(case, "X", self.run / "mesh.inp", self.run / "sets.inp", regions(project), report, path, project)
        return path.read_text(encoding="utf-8")

    def test_the_curve_is_off_unless_it_is_asked_for(self):
        self.assertFalse(self.project.published_steel)
        for case in ("LC1", "LC4", "PER_WORK"):
            text = self.deck(self.project, case)
            self.assertNotIn("*PLASTIC", text)
            self.assertIn("MATERIAL_MODEL_STATUS: UNVALIDATED", text)
        self.assertFalse(self.published.sop["material_model"]["plastic_curve_validated"])

    def test_decks_carry_the_curve_its_label_and_an_unloading_step(self):
        curve = self.project.spec.material.published_curve
        for case in ("LC1", "LC2", "LC4", "LC7", "PER_WORK"):
            with self.subTest(case=case):
                text = self.deck(self.published, case)
                self.assertIn("** MATERIAL_MODEL_STATUS: PUBLISHED_TEST", text)
                self.assertIn(LABEL, text)
                rows = re.search(r"\*PLASTIC\n((?:[\d.]+, [\d.]+\n)+)", text)[1].splitlines()
                self.assertEqual([tuple(map(float, row.split(","))) for row in rows], list(curve.true_stress_MPa_plastic_strain))
                self.assertEqual(text.count("*END STEP"), 2)
                self.assertIn("*CLOAD, OP=NEW", text)
        text = self.deck(self.published, "LC4")
        self.assertEqual(text.count("*STEP, NLGEOM"), 2)       # unloading keeps the moved shape
        self.assertIn("*TIME POINTS, NAME=LOAD_LEVELS\n0.1\n0.2\n0.22\n", text)
        self.assertIn("*TIME POINTS, NAME=LOAD_LEVELS\n0.25\n0.5\n0.75\n1\n", self.deck(self.published, "LC1"))
        self.assertIn("0.1, 1.0, 1e-4, 0.2\n*CONTROLS, PARAMETERS=TIME INCREMENTATION\n", text)
        self.assertNotIn("1.0, 1.0, 0.0001", fast_settings(text)[0])   # the fast setting must not take the load in one go

    def test_cases_that_stay_elastic_by_design_are_unchanged(self):
        for case in ("PER_STIFF_X", "PER_STIFF_Z"):
            self.assertEqual(self.deck(self.published, case), self.deck(self.project, case))

    def test_a_curve_that_is_not_labelled_or_does_not_rise_is_refused(self):
        curve = self.project.spec.material.published_curve
        self.assertEqual((curve.status, curve.largest_plastic_strain), ("PUBLISHED_TEST", 0.1211))
        for change in ({"status": "VALIDATED"}, {"true_stress_MPa_plastic_strain": [[355.0, 0.0], [350.0, 0.01]]},
                       {"saved_load_levels": {"LC4": [0.5, 0.2, 1.0]}}, {"saved_load_levels": {"LC4": [0.5]}}):
            with self.assertRaises(ValueError):
                PublishedCurve(**{**curve.model_dump(), **change})

    def test_a_run_remembers_the_choice(self):
        (self.run / "run_manifest.json").write_text(json.dumps({"project": {"id": "seat_riser", "published_steel": True}}), encoding="utf-8")
        self.assertTrue(run_project(self.run).published_steel)

    def solver_result(self, stress=100.0, residual=0.01):
        """Run the real reader on made-up solver files."""
        deck = self.run / "job.inp"
        deck.write_text("** MATERIAL_MODEL_STATUS: PUBLISHED_TEST\n*NODE PRINT, NSET=NSET_TRACK_UNLOAD_REF\n", encoding="utf-8")
        dat = ("\n S T E P       1\n\n displacements (vx,vy,vz) for set NSET_TRACK_REF and time  0.1000000E+01\n\n 900002 0.0 0.0 0.1\n\n"
               f" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  0.1000000E+01\n\n 1 1 {stress} 0.0 0.0 0.0 0.0 0.0\n\n"
               " equivalent plastic strain (elem, integ.pnt.,pe) for set EALL and time  0.1000000E+01\n\n 1 1 0.002\n\n"
               f" S T E P       2\n\n displacements (vx,vy,vz) for set NSET_TRACK_UNLOAD_REF and time  0.2000000E+01\n\n 900002 0.0 0.0 {residual}\n")

        def solve(command, **options):
            for suffix, text in ((".dat", dat), (".frd", "x")):
                deck.with_suffix(suffix).write_text(text, encoding="utf-8")
                os.utime(deck.with_suffix(suffix), (time.time() + 5,) * 2)   # the reader refuses files older than its start
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        work = next(item for item in self.dvp.cae_load_cases if item.load_case_id == "PER_WORK")
        with patch("modules.m8_cae_prep.ccx_runner.find_ccx_binary", return_value="ccx"), \
                patch("modules.m8_cae_prep.ccx_runner.subprocess.run", side_effect=solve):
            return run_calculix_deck(deck, acceptance_checks=work.acceptance_checks, force_vector_N=tuple(work.force_vector_N),
                                     allow_unvalidated_material=True, probes=work.probes)

    def test_a_value_inside_its_limit_is_indicative_and_one_outside_fails(self):
        result = self.solver_result()
        self.assertEqual((result.material_status, result.engineering_validity), ("PUBLISHED_TEST", "EXPLORATORY_PUBLISHED_TEST_MATERIAL"))
        self.assertEqual({item["status"] for item in result.acceptance_results}, {"INDICATIVE"})
        self.assertEqual(result.max_plastic_strain, 0.002)
        failed = {item["metric"]: item["status"] for item in self.solver_result(residual=0.5).acceptance_results}
        self.assertEqual(failed, {"max_von_mises_MPa": "INDICATIVE", "residual_displacement_mm": "FAIL"})

    def report(self, statuses, **extra):
        """M9 on a saved record, even one that wrongly says PASS."""
        mesh = self.run / "m8_cae"
        mesh.mkdir(exist_ok=True)
        (mesh / "mesh_report.json").write_text('{"concept_id":"C5"}', encoding="utf-8")
        deck = write_preflight_deck(mesh)
        curve = "".join(f"{stress},{strain}\n" for stress, strain in
                        self.project.spec.material.published_curve.true_stress_MPa_plastic_strain)
        deck.write_text(deck.read_text(encoding="utf-8").replace("*DENSITY", f"*PLASTIC\n{curve}*DENSITY"), encoding="utf-8")
        (self.run / "run_manifest.json").write_text('{"project":{"id":"seat_riser","published_steel":true}}', encoding="utf-8")
        work = next(item for item in self.plan["cae_load_cases"] if item["dvp_id"] == "DVP-04-WORK")
        checks = [{**check, "value": 0.0 if check["unit"] == "mm" else 100.0, "status": status}
                  for check, status in zip(work["acceptance_checks"], statuses)]
        result = CcxRunResult(job_name="C5_PER_WORK", ccx_available=True, **{"completed": True, "max_von_mises_MPa": 100.0,
                              "material_status": "PUBLISHED_TEST", "engineering_validity": "EXPLORATORY_PUBLISHED_TEST_MATERIAL",
                              "acceptance_results": checks, **extra})
        with patch("modules.m7_dvp.evidence.run_calculix_deck", return_value=result):
            solve_and_record(self.run, "DVP-04-WORK", allow_exploratory=True)
        report = assess_run(self.run, write=False)
        return next(case for case in report.cases if case.dvp_id == "DVP-04-WORK"), report

    def test_no_saved_record_with_this_steel_can_pass_in_m9(self):
        for statuses in (("INDICATIVE", "INDICATIVE"), ("PASS", "PASS"), ("PASS", "INDICATIVE")):
            with self.subTest(statuses=statuses):
                case, report = self.report(statuses)
                self.assertEqual(case.acceptance_outcome, "INDICATIVE")
                self.assertNotIn("PASS", {item.status for item in case.criteria})
                self.assertTrue(all(LABEL in item.reason for item in case.criteria))
                self.assertEqual(case.material_status, "PUBLISHED_TEST")
                self.assertNotIn("acceptance_pass", report.summary)
                self.assertIn(LABEL, format_report(report))
        self.assertEqual(self.report(("PASS", "FAIL"))[0].acceptance_outcome, "FAIL")

    def test_it_closes_no_requirement(self):
        self.report(("PASS", "PASS"))
        plan, digest = read_plan(self.run)
        view = evidence_view(self.run, plan, digest)
        state = view["requirements"]["SRB-PER-001"]
        self.assertFalse(state["can_sign_off"])
        self.assertNotIn("PASSED", {item["status"] for item in state["criteria"]})
        self.assertNotIn("PASS", {check["status"] for record in view["records"].values()
                                  for check in record["solver_result"]["acceptance_results"]})
        with self.assertRaises(ValueError):
            record_report(self.run, EvidenceSubmission(activity_id="DVP-04-WORK", requirement_id="SRB-PER-001", outcome="PASSED",
                                                       criterion_id="max_von_mises_MPa", recorded_by="A",
                                                       report_reference="R", observed_result="x"))

    def test_a_case_that_stops_early_reports_the_load_it_carried(self):
        sta = self.run / "job.sta"
        sta.write_text("SUMMARY OF JOB INFORMATION\n  STEP      INC     ATT  ITRS     TOT TIME     STEP TIME      INC TIME\n"
                       "     1         1     1     4     0.100000E+00     0.100000E+00     0.100000E+00\n"
                       "     1         2     1     9     0.250000E+00     0.250000E+00     0.150000E+00\n"
                       "     1         3    1U     9     0.250000E+00     0.250000E+00     0.150000E+00\n", encoding="utf-8")
        self.assertEqual(load_fraction(sta), 0.25)
        self.assertIsNone(load_fraction(self.run / "absent.sta"))
        case, _ = self.report((), completed=False, execution_status="FAILED", load_fraction_reached=0.25)
        self.assertEqual(case.acceptance_outcome, "NOT_EVALUATED")
        self.assertIn("25% of the load", " ".join(case.notes))
        self.assertIn("not shown to carry the load", " ".join(case.notes).lower())

    def test_plastic_strain_table_is_read_at_the_last_level_of_the_load_step(self):
        dat = self.run / "x.dat"
        head = " equivalent plastic strain (elem, integ.pnt.,pe) for set EALL and time  "
        dat.write_text("\n S T E P       1\n\n" + head + "0.5000000E+00\n\n 7 1 0.0\n 7 2 0.0\n 7 3 0.0\n 7 4 0.0\n\n"
                       + head + "0.1000000E+01\n\n 7 1 0.0\n 7 2 0.2\n 7 3 0.01\n 7 4 0.0\n\n S T E P       2\n\n", encoding="utf-8")
        values, elements, time = plastic_tables(dat)[-1]
        np.testing.assert_allclose(values, [[0.0, 0.2, 0.01, 0.0]])
        self.assertEqual((list(elements), time), ([7], 1.0))

    def test_a_table_cut_short_by_the_time_limit_is_left_out(self):
        dat = self.run / "cut.dat"
        strain = " equivalent plastic strain (elem, integ.pnt.,pe) for set EALL and time  "
        stress = " stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  "
        rows = "".join(f" 7 {point} {{0}} 0 0 0 0 0\n" for point in (1, 2, 3, 4))
        whole = (" S T E P       1\n\n" + stress + "0.4000000E+00\n\n" + rows.format(400) + "\n"
                 + strain + "0.4000000E+00\n\n 7 1 0.1\n 7 2 0.1\n 7 3 0.1\n 7 4 0.1\n\n"
                 + stress + "0.5000000E+00\n\n" + rows.format(490) + "\n")
        dat.write_text(whole + strain + "0.5000000E+00\n\n 7 1 0.3\n 7 2 0.", encoding="utf-8")
        self.assertEqual([level[2] for level in plastic_tables(dat)], [0.4])
        self.assertEqual(stress_table(dat, at=0.4)[0][0, 0, 0], 400)
        dat.write_text(whole.replace(" 7 3 0.1\n", ""), encoding="utf-8")      # a gap that is not the end is refused
        with self.assertRaises(NotCheckable):
            plastic_tables(dat)

    def test_movement_is_read_from_the_load_step_not_from_the_unloading(self):
        dat = self.run / "u.dat"
        head = " displacements (vx,vy,vz) for set NSET_TRACK_REF and time  "
        dat.write_text("\n S T E P       1\n\n" + head + "0.5000000E+00\n\n 900002 0.1 0.0 0.1\n\n"
                       + head + "0.1000000E+01\n\n 900002 0.3 0.0 0.4\n\n S T E P       2\n\n"
                       + head + "0.2000000E+01\n\n 900002 0.01 0.0 0.0\n", encoding="utf-8")
        self.assertEqual(last_displacement(dat), [0.3, 0.0, 0.4])
        dat.write_text("\n S T E P       1\n", encoding="utf-8")
        self.assertIsNone(last_displacement(dat))

    def test_the_manifest_names_the_steel_only_when_it_is_used(self):
        mesh = self.run / "m8_cae"
        mesh.mkdir()
        (mesh / "mesh_report.json").write_text('{"concept_id":"C5"}', encoding="utf-8")
        write_preflight_deck(mesh)
        deck = mesh / "C5_PER_WORK.inp"
        cases = [case for case in self.plan["cae_load_cases"] if case["load_case_id"] == "PER_WORK"]
        write_deck_manifest(self.run, "C5", cases)
        self.assertNotIn("material_status", (mesh / "deck_manifest.json").read_text(encoding="utf-8"))
        deck.write_text("** MATERIAL_MODEL_STATUS: PUBLISHED_TEST\n" + deck.read_text(encoding="utf-8"), encoding="utf-8")
        write_deck_manifest(self.run, "C5", cases)
        self.assertEqual(read_deck_manifest(self.run).decks[0].material_status, "PUBLISHED_TEST")


if __name__ == "__main__":
    unittest.main()
