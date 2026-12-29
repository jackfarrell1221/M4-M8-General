"""The M4 page must not call a concept clear when a check of the whole part failed or was not made."""

import json
import tempfile
import unittest
from pathlib import Path

from workbench.concept_view import rule_outcome, saved_concepts
from workbench.server import STATIC

DEVIATION = "OPEN DEVIATION from REQ-3, Hole-to-bend distance, at hole_1: 7.30 mm against 11.45 mm. ASSUMPTION. Not agreed yet."


def dfm(passed=True, violations=(), warnings=(), unevaluated=()):
    return {"passed": passed, "violations": list(violations), "warnings": list(warnings), "unevaluated_checks": list(unevaluated)}


def check(status, name="One sheet", finding="Made of 3 pieces."):
    return {"name": name, "requirement": "REQ-1", "status": status, "finding": finding}


class ConceptViewTests(unittest.TestCase):
    def test_a_failed_whole_part_check_is_named_although_the_forming_rules_pass(self):
        found = rule_outcome(dfm(warnings=["REQ-1: Made of 3 pieces."]), [check("FAIL"), check("PASS", "Wrong side", "It cannot.")])
        self.assertEqual((found["label"], found["tone"]), ("Fails a must-have check", "bad"))
        self.assertEqual(found["reasons"], ["Failed: One sheet (REQ-1). Made of 3 pieces."])
        self.assertEqual(found["failed"], ["REQ-1: Made of 3 pieces."])

    def test_only_a_concept_that_passes_everything_is_clear(self):
        found = rule_outcome(dfm(), [check("PASS")])
        self.assertEqual((found["label"], found["tone"], found["reasons"]), ("No rule broken", "good", []))

    def test_a_check_without_an_answer_is_never_a_pass(self):
        for checks in (None, [], [check("PASS"), check("NOT_EVALUATED", finding="No holes.")]):
            with self.subTest(checks=checks):
                found = rule_outcome(dfm(), checks)
                self.assertEqual((found["label"], found["tone"]), ("Whole part not checked", "warn"))
                self.assertTrue(found["reasons"][0].startswith("Not checked: "))
        self.assertEqual(rule_outcome(dfm(False, unevaluated=["Bend"]), [check("PASS")])["label"], "Rules not fully checked")

    def test_an_open_deviation_does_not_read_as_clear(self):
        found = rule_outcome(dfm(warnings=[DEVIATION]), [check("PASS")])
        self.assertEqual((found["label"], found["tone"]), ("Open deviation", "warn"))
        self.assertEqual(found["reasons"], [DEVIATION.split(". ")[0]])

    def test_a_broken_rule_does_not_hide_the_failed_check(self):
        found = rule_outcome(dfm(False, ["Hole too close."]), [check("FAIL")])
        self.assertEqual((found["label"], len(found["reasons"])), ("Breaks a rule", 2))

    def test_it_reads_what_the_run_saved_and_changes_no_file(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "m4_concepts"
            folder.mkdir()
            self.assertEqual(saved_concepts(Path(directory)), [])
            summary = [{"artifact": {"parameters": {"concept_id": cid}}, "dfm": dfm()} for cid in ("A", "B", "C")]
            (folder / "m4_summary.json").write_text(json.dumps(summary), encoding="utf-8")
            for cid, status in (("A", "FAIL"), ("B", "PASS")):
                (folder / f"{cid}_production.json").write_text(json.dumps({"checks": [check(status)]}), encoding="utf-8")
            before = {path.name: path.read_bytes() for path in folder.iterdir()}
            self.assertEqual([item["outcome"]["label"] for item in saved_concepts(Path(directory))],
                             ["Fails a must-have check", "No rule broken", "Whole part not checked"])
            self.assertEqual({path.name: path.read_bytes() for path in folder.iterdir()}, before)

    def test_the_page_shows_that_outcome_and_not_the_forming_flag(self):
        page = (STATIC / "workbench.js").read_text(encoding="utf-8")
        self.assertFalse("dfm.passed" in page)
        self.assertTrue("outcome.label" in page)


if __name__ == "__main__":
    unittest.main()
