"""The worst of two sheet thicknesses, an unbalanced case, and what an M9 approval covers."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from modules.downstream import common
from modules.downstream.contracts import Settings
from modules.m9_results import thickness
from modules.m9_results.assess import _case
from schemas.pipeline import M9ForceBalance, M9MeshChange, M9MeshCheck, M9MeshSize, M9Report

CHECKS = [{"metric": "stiffness", "operator": ">=", "limit": 5.0, "unit": "kN/mm"},
          {"metric": "max_von_mises_MPa", "operator": "<", "limit": 355.0, "unit": "MPa"}]
ACTIVITY = {"dvp_id": "CASE-1", "load_case_id": "WORK", "analysis_type": "static", "req_ids": ["R-1"],
            "acceptance_checks": CHECKS, "force_vector_N": [0, 0, -100.0]}


def case(stiffness, stress, balance="BALANCED", currency="CURRENT", solver="COMPLETED"):
    results = [{"metric": name, "value": value, "status": "PASS" if good else "FAIL"}
               for name, value, good in (("stiffness", stiffness, stiffness >= 5), ("max_von_mises_MPa", stress, stress < 355))]
    return _case(ACTIVITY, solver_status=solver, currency=currency, evidence_id="E-1",
                 solver={"completed": True, "acceptance_results": results, "max_von_mises_MPa": stress},
                 balance=M9ForceBalance(status=balance, reason="The supports carry 90 N of 100 N."))


class UnbalancedCaseTests(unittest.TestCase):
    def test_an_unbalanced_case_is_not_evaluated_and_shows_no_value(self):
        found = case(9.0, 100.0, balance="UNBALANCED")
        self.assertEqual(found.acceptance_outcome, "NOT_EVALUATED")
        self.assertTrue(all(item.status == "NOT_EVALUATED" and item.value is None for item in found.criteria))
        self.assertEqual(found.numeric_results, {})
        self.assertIn("90 N of 100 N", " ".join(found.notes))

    def test_a_case_that_could_not_be_checked_keeps_its_outcome(self):
        self.assertEqual(case(9.0, 100.0, balance="NOT_CHECKED").acceptance_outcome, "PASS")


class Runs(unittest.TestCase):
    """Two small runs whose reports are written by hand. Only the currency check is replaced."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.reports = {}
        self.thick = self.make("thick", 3.2, case(9.0, 95.0), mass=260.0)
        self.thin = self.make("thin", 2.85, case(6.9, 102.0), mass=233.0)
        self.replace(thickness, "assess_run", lambda run, **_: self.reports[run.name])
        self.replace(thickness, "run_project", lambda run: SimpleNamespace(mass_limit_g=300.0))

    def replace(self, owner, name, value):
        change = patch.object(owner, name, value)
        change.start()
        self.addCleanup(change.stop)

    def make(self, name, sheet, result, mass, concept="P1", **parameters):
        run = self.root / name
        concept_id = concept if sheet == 3.2 else f"{concept}_at_{sheet:g}".replace(".", "p")
        report = M9Report(run_id=name, concept_id=concept_id, created_at="2026-01-01T00:00:00Z", plan_sha256="x",
                          summary={"cases": 1}, cases=[result])
        self.reports[name] = report
        metadata = {"mass_g": mass, "parameters": {"concept_id": concept_id, "thickness_mm": sheet, "width_mm": 30, **parameters}}
        for path, text in ((thickness.REPORT_PATH, report.model_dump_json()),
                           (Path("m4_concepts") / f"{concept_id}_metadata.json", json.dumps(metadata)),
                           (Path("verification_evidence") / "E-1.json", "{}")):
            (run / path).parent.mkdir(parents=True, exist_ok=True)
            (run / path).write_text(text, encoding="utf-8")
        return run


class WorstThicknessTests(Runs):
    def rows(self):
        return {item.metric: item for item in thickness.combine(self.thick, self.thin).criteria}

    def test_each_value_is_the_worse_one_and_names_its_sheet(self):
        rows = self.rows()
        self.assertEqual((rows["stiffness"].value, rows["stiffness"].thickness_mm), (6.9, 2.85))
        self.assertEqual((rows["max_von_mises_MPa"].value, rows["max_von_mises_MPa"].thickness_mm), (102.0, 2.85))
        self.assertEqual((rows["mass_g"].value, rows["mass_g"].thickness_mm), (260.0, 3.2))
        self.assertTrue(all(item.status == "PASS" for item in rows.values()))

    def test_one_failing_sheet_fails_the_pair(self):
        self.make("thin", 2.85, case(4.0, 102.0), mass=233.0)
        self.assertEqual((self.rows()["stiffness"].status, self.rows()["stiffness"].value), ("FAIL", 4.0))

    def test_a_missing_or_old_result_in_one_run_is_not_evaluated(self):
        for change, words in (({"currency": "STALE_MODEL"}, "2.85 mm: the result is out of date"),
                              ({"solver": "NOT_RUN"}, "2.85 mm: not solved"),
                              ({"balance": "UNBALANCED"}, "90 N of 100 N")):
            with self.subTest(change=change):
                self.make("thin", 2.85, case(6.9, 102.0, **change), mass=233.0)
                item = self.rows()["stiffness"]
                self.assertEqual((item.status, item.value, item.thickness_mm), ("NOT_EVALUATED", None, None))
                self.assertIn(words, item.reason)

    def test_a_different_part_or_the_same_sheet_is_refused(self):
        for change in ({"concept": "P2"}, {"width_mm": 31}):
            with self.subTest(change=change):
                other = self.make("other_" + "_".join(change), 2.85, case(6.9, 102.0), 233.0, **change)
                with self.assertRaises(thickness.NotComparable):
                    thickness.combine(self.thick, other)
        with self.assertRaises(thickness.NotComparable):
            thickness.combine(self.thick, self.make("same", 3.2, case(6.9, 102.0), 233.0))

    def test_a_report_without_the_force_balance_is_refused(self):
        self.make("thin", 2.85, case(6.9, 102.0).model_copy(update={"force_balance": None}), mass=233.0)
        with self.assertRaisesRegex(thickness.NotComparable, "Run M9 on it again"):
            thickness.combine(self.thick, self.thin)

    def test_a_changed_report_or_result_in_either_run_makes_it_out_of_date(self):
        saved = thickness.combine(self.thick, self.thin)
        self.assertEqual(thickness.out_of_date(self.thick, saved), [])
        self.assertEqual(saved.runs[1].m9_report_sha256, thickness.sha256(self.thin / thickness.REPORT_PATH))
        (self.thin / "verification_evidence" / "E-1.json").write_text('{"changed": 1}', encoding="utf-8")
        self.assertIn("thin changed", thickness.out_of_date(self.thick, saved)[0])

    def test_the_page_finds_the_only_partner_and_never_guesses_between_two(self):
        self.assertEqual(thickness.refresh(self.thick)["status"], "COMPARED")
        (self.thick / thickness.WORST_PATH).unlink()
        self.make("thin2", 2.8, case(6.8, 103.0), mass=230.0)
        found = thickness.refresh(self.thick)
        self.assertEqual(found["status"], "NOT_RUN")
        self.assertIn("thin, thin2", found["reason"])


class ApprovalTests(Runs):
    def setUp(self):
        super().setUp()
        project = SimpleNamespace(input_files=lambda: [])
        self.replace(common, "ROOT", self.root)
        self.replace(common, "source", lambda run: (project, None))
        thickness.combine(self.thick, self.thin)
        common.save_report(self.thick, "M9", Settings(), {"review_ready": True, "cases": []},
                           [self.thick / thickness.REPORT_PATH])
        common.review(self.thick, "M9", "approved", "Engineer", "REVIEW-01")

    def assert_void_after(self, path, text):
        self.assertTrue(common.gate_current(self.thick, "M9"))
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.assertFalse(common.gate_current(self.thick, "M9"))

    def test_a_changed_m9_report_voids_the_approval(self):
        path = self.thick / thickness.REPORT_PATH
        self.assert_void_after(path, path.read_text(encoding="utf-8") + " ")

    def test_a_changed_worst_thickness_file_voids_the_approval(self):
        path = self.thick / thickness.WORST_PATH
        self.assert_void_after(path, path.read_text(encoding="utf-8") + " ")

    def test_a_change_in_the_other_run_voids_the_approval(self):
        path = self.thin / thickness.REPORT_PATH
        self.assert_void_after(path, path.read_text(encoding="utf-8") + " ")

    def finer(self, run, value, size=1.2, metric="max_von_mises_MPa", finer=True):
        report = self.reports[run.name]
        change = M9MeshChange(dvp_id="CASE-1", metric=metric, unit="MPa", normal_mesh=100.0, other_mesh=value, change_percent=1.0)
        report.mesh_check = M9MeshCheck(status="RUN", message="", sizes=[
            M9MeshSize(file="f", sha256="x", size_mm=size, nodes=9, finer=finer, changes=[change])])
        (run / thickness.REPORT_PATH).write_text(report.model_dump_json(), encoding="utf-8")

    def stress_row(self):
        return next(item for item in thickness.combine(self.thick, self.thin).criteria if item.metric == "max_von_mises_MPa")

    def test_the_worst_value_on_the_finer_mesh_stands_beside_the_normal_one(self):
        self.finer(self.thick, 101.0)
        self.finer(self.thin, 356.0)
        row = self.stress_row()
        self.assertEqual((row.value, row.status), (102.0, "PASS"))                 # the normal mesh stays the result
        self.assertEqual((row.finer_mesh.value, row.finer_mesh.thickness_mm, row.finer_mesh.size_mm), (356.0, 2.85, 1.2))
        self.assertFalse(row.finer_mesh.meets_limit)

    def test_one_sheet_or_two_sizes_give_no_worst_value_on_the_finer_mesh(self):
        self.finer(self.thin, 110.0)
        self.assertIsNone(self.stress_row().finer_mesh)
        self.finer(self.thick, 101.0, size=1.35)
        self.assertIsNone(self.stress_row().finer_mesh)
        self.finer(self.thick, 101.0, finer=False)
        self.assertIsNone(self.stress_row().finer_mesh)

    def test_a_new_mesh_check_voids_the_approval(self):
        self.assert_void_after(self.thick / "mesh_check" / "1p2mm.json", "{}")


if __name__ == "__main__":
    unittest.main()
