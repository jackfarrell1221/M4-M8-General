"""The assistant without a model: it says what M4 and M5 saved, and never calls a concept passed on the forming rules alone."""

from __future__ import annotations

import unittest

from core.project import load_project
from workbench.assistant import bracket_context, offline_answer
from workbench.concept_view import rule_outcome

PASSED = {"passed": True, "violations": [], "warnings": [], "unevaluated_checks": []}
OPEN = {**PASSED, "warnings": ["OPEN DEVIATION from REQ-3, Hole-to-bend distance, at hole_1: 7.30 mm against 11.45 mm. Pierced later."]}
GOOD_PART = [{"name": "One sheet", "requirement": "REQ-1", "status": "PASS", "finding": "One blank."}]
BAD_PART = [{"name": "One sheet", "requirement": "REQ-1", "status": "FAIL", "finding": "It cannot be made from one sheet."}]
GATES = [{"name": "DFM", "status": "PASS", "value": None, "operator": None, "limit": None, "unit": ""},
         {"name": "First mode", "status": "PASS", "value": 24.7, "operator": ">=", "limit": 20.0, "unit": "Hz"}]


class OfflineAnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project()
        cls.params = cls.project.concepts()[0]

    def ask(self, dfm, production, gates=GATES, gate_status="ELIGIBLE", question="Did this concept pass?", **score):
        concept = {"artifact": {"parameters": self.params.model_dump(), "mass_g": 260.0, "bbox_mm": [1, 2, 3]}, "dfm": dfm}
        if production != "missing outcome":
            concept["outcome"] = rule_outcome(dfm, production)
        scores = [] if gates is None else [{"concept_id": self.params.concept_id, "gate_status": gate_status, "gate_checks": gates, **score}]
        context = bracket_context({"screening": {"scores": scores}}, concept, {}, self.project)
        return offline_answer(question, context, self.project)[0]

    def test_a_whole_part_failure_is_said(self):
        failed = [*GATES, {"name": "One sheet", "status": "FAIL", "value": None, "operator": None, "limit": None, "unit": ""}]
        reply = self.ask(PASSED, BAD_PART, failed, "FLAGGED")
        for words in ("Fails a must-have check", "It cannot be made from one sheet", "M5 must-have checks: failed", "One sheet"):
            self.assertIn(words, reply)
        self.assertNotIn("passed the configured DFM checks", reply)

    def test_an_open_deviation_is_said(self):
        reply = self.ask(OPEN, GOOD_PART)
        for words in ("Open deviation", "OPEN DEVIATION from REQ-3", "all 2 passed", "open deviation above still has to be agreed"):
            self.assertIn(words, reply)

    def test_a_failed_value_comes_with_its_limit(self):
        low = [{**GATES[1], "status": "FAIL", "value": 18.2}]
        self.assertIn("First mode 18.2 Hz, limit >= 20 Hz", self.ask(PASSED, GOOD_PART, low, "FLAGGED"))

    def test_missing_results_are_said_and_are_never_a_pass(self):
        reply = self.ask(PASSED, None, None)
        self.assertIn("Whole part not checked", reply)
        self.assertIn("no saved M5 result", reply)
        self.assertIn("no saved M4 outcome", self.ask(PASSED, "missing outcome", None))
        waiting = [{**GATES[1], "status": "NOT_EVALUATED", "value": None}]
        self.assertIn("not evaluated: First mode", self.ask(PASSED, GOOD_PART, waiting, "NOT_EVALUATED"))

    def test_a_clean_concept_reads_as_clean(self):
        reply = self.ask(PASSED, GOOD_PART)
        self.assertIn("No rule broken", reply)
        self.assertNotIn("deviation", reply)

    def test_an_older_run_without_a_newer_dimension_is_still_answered(self):
        concept = {"artifact": {"parameters": {k: v for k, v in self.params.model_dump().items() if k != "height_mm"},
                                "mass_g": 260.0, "bbox_mm": [1, 2, 3]}, "dfm": PASSED}
        saved = bracket_context({}, concept, {}, self.project)["active_concept"]["saved_dimensions_mm"]
        self.assertNotIn("height_mm", saved)
        self.assertIn("thickness_mm", saved)

    def test_pass_and_fail_questions_reach_this_answer(self):
        for question in ("Why did it fail?", "is C10 ok to use, any deviations?", "which checks failed", "What does it weigh?"):
            with self.subTest(question=question):
                self.assertIn("Fails a must-have check", self.ask(PASSED, BAD_PART, question=question))


if __name__ == "__main__":
    unittest.main()
