"""M5 points for margin, and weights from an order of importance."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.project import MarginScoring, load_project
from modules.m4_concepts.templates import generate_concept
from modules.m5_screening.scoring import MARGIN_NOTE, check_ranking, margin_note, margin_points, margin_score
from modules.m5_screening.screener import screen_concepts

LIMITS = {"stress": 355.0, "stiffness_z": 5.0, "stiffness_x": 2.0, "first_mode": 20.0}


class MarginScoringTests(unittest.TestCase):
    def setUp(self):
        self.equal = MarginScoring(full_margin=0.5, order=[["mass", "stiffness", "modal", "stress"]])

    def earned(self, mass=300.0, **values):
        return margin_points(self.equal, LIMITS, 300.0, mass,
                             {"stress": 355.0, "stiffness_z": 5.0, "stiffness_x": 2.0, "first_mode": 20.0, **values})

    def test_points_run_from_the_limit_to_the_full_margin(self):
        self.assertEqual(set(self.earned().values()), {0.0})
        self.assertEqual(self.earned(mass=150.0)["mass"], 100.0)
        self.assertAlmostEqual(self.earned(first_mode=25.0)["modal"], 50.0)
        self.assertEqual(self.earned(first_mode=60.0)["modal"], 100.0)      # never above 100
        self.assertEqual(self.earned(first_mode=10.0)["modal"], 0.0)        # never below 0
        self.assertAlmostEqual(self.earned(stiffness_z=7.5, stiffness_x=2.5)["stiffness"], 50.0)     # the weaker one counts

    def test_weights_from_an_order(self):
        self.assertEqual(set(self.equal.weights().values()), {0.25})
        ranked = MarginScoring(full_margin=0.5, order=[["modal"], ["mass"], ["stiffness"], ["stress"]]).weights()
        self.assertEqual(ranked, {"modal": 0.4375, "mass": 0.3125, "stiffness": 0.1875, "stress": 0.0625})
        tied = MarginScoring(full_margin=0.5, order=[["modal", "mass"], ["stiffness", "stress"]]).weights()
        self.assertEqual((tied["modal"], tied["mass"], tied["stress"]), (0.375, 0.375, 0.125))
        with self.assertRaises(ValueError):
            MarginScoring(full_margin=0.5, order=[["modal"], ["modal", "mass"]])

    def test_less_first_mode_can_cost_more_than_the_mass_it_saves(self):
        thick = self.earned(mass=257.2, stiffness_z=10.35, stiffness_x=6.76, first_mode=24.0, stress=20.6)
        thin = self.earned(mass=230.0, stiffness_z=7.75, stiffness_x=4.99, first_mode=20.4, stress=24.3)
        self.assertGreater(margin_score(self.equal, thick), margin_score(self.equal, thin))

    def test_the_seat_uses_the_order_that_jack_set(self):
        method = load_project("seat_riser").spec.screening.scoring
        self.assertEqual(method.order, (("modal",), ("mass",), ("stiffness",), ("stress",)))
        self.assertIn("set by Jack Farrell", margin_note(method))

    def test_m5_uses_it_and_says_when_the_weights_are_provisional(self):
        project = load_project("seat_riser").without_locator_gate()      # a copy
        project.spec = project.spec.model_copy(update={"screening": project.spec.screening.model_copy(update={"scoring": self.equal})})
        with tempfile.TemporaryDirectory() as directory, patch(
                "modules.m5_screening.screener.run_coarse_c3d10_fea", return_value=(177.5, 25.0, 10.0, 4.0, "fixture")):
            # The two methods happen to give C10 the same score with these made-up values, so this uses C7b.
            foot = next(item for item in project.concepts() if item.concept_id == "C7b_sloped_L_3p2")
            built = generate_concept(foot, Path(directory), project=project)
            result = screen_concepts([built], Path(directory) / "new", project=project)
            old = screen_concepts([built], Path(directory) / "old", project=project.with_saved_inputs())
        mass = (1 - built[0].mass_g / 300) / 0.5 * 100
        self.assertAlmostEqual(result.scores[0].weighted_score, (mass + 100 + 50 + 100) / 4, 1)
        self.assertTrue(any(note.startswith(MARGIN_NOTE) and "PROVISIONAL" in note for note in result.methodology_notes))
        self.assertTrue(any("provisional" in item for item in check_ranking(result, project)["findings"]))
        self.assertFalse(any(note.startswith(MARGIN_NOTE) for note in old.methodology_notes))
        self.assertNotEqual(old.scores[0].weighted_score, result.scores[0].weighted_score)
        # A run made before this method keeps its own explanation.
        self.assertFalse(any("provisional" in item for item in check_ranking(old, project)["findings"]))

    def test_the_order_has_to_name_every_group(self):
        project = load_project("seat_riser")
        project = project.without_locator_gate()      # a copy
        project.spec = project.spec.model_copy(update={"screening": project.spec.screening.model_copy(
            update={"scoring": MarginScoring(full_margin=0.5, order=[["mass", "stress"]])})})
        with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, "order of importance"):
            screen_concepts([], Path(directory), project=project)


if __name__ == "__main__":
    unittest.main()
