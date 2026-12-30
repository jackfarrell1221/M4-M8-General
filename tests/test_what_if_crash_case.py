"""The what-if decks change one thing and say what they are."""

import unittest

from scripts.what_if_crash_case import HELD, TURNED, what_if_deck

DECK = """*RIGID BODY, NSET=A, REF NODE=1, ROT NODE=3
*RIGID BODY, NSET=B, REF NODE=2, ROT NODE=4
*BOUNDARY
1, 1, 3, 0.0
*TIME POINTS, NAME=LOAD_LEVELS
0.5
1
*STEP, NLGEOM, INC=100
*STATIC, SOLVER=PARDISO
0.1, 1.0, 1e-4, 0.2
*CLOAD
2, 1, 700.00
2, 2, 0.00
2, 3, 1200.00
4, 1, 0.00
*EL PRINT, ELSET=EALL, TIME POINTS=LOAD_LEVELS
S, PEEQ
*END STEP
** Remove all applied point loads and keep the existing fixtures.
*STEP, NLGEOM, INC=100
*END STEP
"""


class TestWhatIfDeck(unittest.TestCase):
    def test_holding_a_rotation_fixes_only_the_rotation_node_of_the_loaded_clamp(self):
        text, ref, rot = what_if_deck(DECK, 2, False)
        self.assertEqual((ref, rot), ("2", "4"))
        self.assertIn("4, 2, 2, 0.0\n1, 1, 3, 0.0\n", text)
        self.assertIn("2, 1, 700.00\n", text)
        self.assertTrue(text.startswith(f"** {HELD}"))
        self.assertIn("never a pass", HELD)

    def test_turning_round_changes_only_the_sign_of_the_force_along_x(self):
        text, *_ = what_if_deck(DECK, None, False)
        self.assertIn("2, 1, -700.00\n2, 2, 0.00\n2, 3, 1200.00\n", text)
        self.assertNotIn("4, 2, 2", text)
        self.assertEqual(text.count("*END STEP"), 2)               # the unloading stays, for the lasting bend
        self.assertTrue(text.startswith(f"** {TURNED}"))
        self.assertIn("never a pass", TURNED)

    def test_a_case_with_a_sideways_force_or_a_moment_cannot_be_turned_this_way(self):
        for old, new in (("2, 2, 0.00", "2, 2, 5.00"), ("4, 1, 0.00", "4, 1, 5.00")):
            with self.assertRaises(SystemExit):
                what_if_deck(DECK.replace(old, new), None, False)


if __name__ == "__main__":
    unittest.main()
