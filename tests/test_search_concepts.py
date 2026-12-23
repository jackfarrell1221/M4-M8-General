"""The concept search: even draws, honest ranking, and the same numbers as M5."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import yaml

from core.project import PROJECTS, load_project
from modules.m4_concepts.templates import generate_concept
from modules.m5_screening.screener import screen_concepts
from scripts.run_project import at_thickness
from scripts.search_concepts import around, build, closeness, draw, front, report, route, screen


class SearchTests(unittest.TestCase):
    def test_draws_fill_every_range_evenly_and_repeat(self):
        ranges = {"a": [0.0, 100.0], "b": [10.0, 20.0], "held": 3.2}
        rows = draw(ranges, 10, np.random.default_rng(1))
        self.assertEqual(sorted(min(int(row["a"] // 10), 9) for row in rows), list(range(10)))
        self.assertTrue(all(10 <= row["b"] <= 20 and row["held"] == 3.2 for row in rows))
        self.assertEqual(rows, draw(ranges, 10, np.random.default_rng(1)))
        self.assertEqual(around(ranges, {"a": 5.0, "b": 15.0}, 0.1), {"a": [0.0, 15.0], "b": [14.0, 16.0], "held": 3.2})

    def test_closeness_is_the_worst_limit(self):
        self.assertEqual(closeness([{"value": 10, "limit": 5, "operator": ">="}, {"value": 100, "limit": 50, "operator": "<"}]), 0.5)

    def test_the_front_keeps_only_candidates_that_nothing_beats(self):
        rows = [{"mass_g": m, "closeness": c} for m, c in ((250, 1.0), (260, 1.2), (255, 0.9), (270, 1.1))]
        self.assertEqual([row["mass_g"] for row in front(rows)], [250, 260])

    def test_the_search_file_uses_real_shapes_and_sizes(self):
        project = load_project("seat_riser")
        plan = yaml.safe_load((PROJECTS / "seat_riser" / "search.yaml").read_text(encoding="utf-8"))
        for shape, own in plan["shapes"].items():
            sizes = {**plan["common"], **(own or {})}
            middle = {name: sum(value) / 2 if isinstance(value, list) else value for name, value in sizes.items()}
            project.concept({**middle, "concept_id": shape, "template_name": shape})
        self.assertLessEqual(set(plan["control"]), {item.concept_id for item in project.concepts()})

    def test_the_search_gives_the_same_numbers_as_m5(self):
        project = load_project("seat_riser")
        concept = next(item for item in project.concepts() if item.concept_id == "C8_side_plates_3p2")
        row = screen("seat_riser", 2.85, build("seat_riser", 3.55, 2.85, concept.model_dump()))
        with tempfile.TemporaryDirectory() as directory:
            built = generate_concept(at_thickness(project, concept, 2.85), Path(directory), project=project)
            score = screen_concepts([built], Path(directory) / "m5", project=project).scores[0]
        self.assertEqual({item["name"]: item["value"] for item in row["checks"]}["Single-foot first mode"], score.coarse_first_mode_Hz)
        self.assertEqual(route(row), "breaks: One sheet, no structural welds")
        self.assertIn("No candidate that follows the stated production route",
                      report({"candidates": [row], "control": [], "shortlist": [row]}))

    def test_a_shape_that_cannot_be_built_is_kept_with_its_reason(self):
        sizes = {"concept_id": "x", "template_name": "Z_strip", "thickness_mm": 3.2, "height_mm": 10.0}
        self.assertTrue(build("seat_riser", 3.55, 2.85, sizes)["why"][0].startswith("Not buildable"))


if __name__ == "__main__":
    unittest.main()
