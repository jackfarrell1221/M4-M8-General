"""Checks of the solver output itself, on one tetrahedron whose nodal forces are known by hand."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from modules.m9_results.checks import Mesh, element_forces, force_balance, mesh_check, stress_table

# One ten-node tetrahedron with straight edges and corners at the origin and 10 mm along each axis.
CORNERS = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]], dtype=float)
PAIRS = [(0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3)]
NODES = np.vstack([CORNERS, [(CORNERS[a] + CORNERS[b]) / 2 for a, b in PAIRS]])
CASE = {"dvp_id": "T-1", "load_case_id": "PULL", "analysis_type": "linear_static", "force_vector_N": [0.0, 0.0, 100.0]}

MESH = "*NODE, NSET=NALL\n" + "".join(f"{i}, {x:.4f}, {y:.4f}, {z:.4f}\n" for i, (x, y, z) in enumerate(NODES, 1)) \
    + "*ELEMENT, TYPE=C3D10, ELSET=EALL\n1, " + ", ".join(map(str, range(1, 11))) + "\n"
# The slanted face carries the load and the bottom face (z = 0) is fixed. Every other node is free.
TOP, BOTTOM = "4, 8, 9, 10", "1, 2, 3, 5, 6, 7"
SETS = f"*NSET, NSET=NSET_TOP_COUPLED\n{TOP}\n*NSET, NSET=NSET_BOTTOM_COUPLED\n{BOTTOM}\n"
DECK = """** test deck
*INCLUDE, INPUT=T_mesh.inp
*INCLUDE, INPUT=T_sets.inp
*NODE, NSET=NREF_NODES
901, 0, 0, 0
902, 0, 0, 10
903, 0, 0, 0
904, 0, 0, 0
*RIGID BODY, NSET=NSET_BOTTOM_COUPLED, REF NODE=901, ROT NODE=903
*RIGID BODY, NSET=NSET_TOP_COUPLED, REF NODE=902, ROT NODE=904
*MATERIAL, NAME=S
*ELASTIC
210000.0, 0.3
*SOLID SECTION, ELSET=EALL, MATERIAL=S
*BOUNDARY
901, 1, 3, 0.0
903, 1, 3, 0.0
*STEP
*STATIC
*CLOAD
902, 3, 100.0
*NODE PRINT, NSET=NSET_TOP_REF
U
*EL PRINT, ELSET=EALL
S
*END STEP
"""


def dat(szz=2.0, points=4, step=1):
    """Uniform tension along z. On the 50 mm2 bottom face, 2 MPa is exactly 100 N."""
    rows = "".join(f"         1   {p}  0.000000E+00  0.000000E+00  {szz:.6E}  0.000000E+00  0.000000E+00  0.000000E+00\n"
                   for p in range(1, points + 1))
    return (f"\n                        S T E P       {step}\n\n\n                                INCREMENT     1\n\n\n"
            " displacements (vx,vy,vz) for set NSET_TOP_REF and time  0.1000000E+01\n\n       902  0.000000E+00  0.000000E+00  1.0E-04\n\n"
            " stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  0.1000000E+01\n\n" + rows + "\n")


class ForceBalanceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.write("T_mesh.inp", MESH)
        self.write("T_sets.inp", SETS)
        self.deck, self.dat = self.write("T_PULL.inp", DECK), self.write("T.dat", dat())

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def balance(self, case=CASE):
        return force_balance(self.deck, self.dat, case)

    def test_uniform_stress_gives_the_forces_worked_out_by_hand(self):
        """Uniform stress on a flat face loads only its mid-side nodes, a third of the face force each."""
        mesh = Mesh.read(self.dir / "T_mesh.inp")
        forces = element_forces(mesh, stress_table(self.dat)[0])
        np.testing.assert_allclose(forces[[0, 1, 2]], 0.0, atol=1e-9)              # corners of the bottom face
        # The slanted face carries +100 N along z in thirds on nodes 6, 9 and 10. Node 6 also lies on the bottom face.
        np.testing.assert_allclose(forces[[4, 6], 2], -100 / 3, atol=1e-6)
        np.testing.assert_allclose(forces[[8, 9], 2], 100 / 3, atol=1e-6)
        np.testing.assert_allclose(forces[5, 2], 0.0, atol=1e-6)
        np.testing.assert_allclose(forces.sum(axis=0), 0.0, atol=1e-9)

    def test_forces_in_and_out_agree(self):
        # The top set holds two thirds of the slanted face, so 150 N of face force puts 100 N into it.
        self.dat.write_text(dat(szz=3.0), encoding="utf-8")
        result = self.balance()
        self.assertEqual(result.status, "BALANCED", result.reason)
        np.testing.assert_allclose(result.loaded_N, [0, 0, 100], atol=1e-6)
        np.testing.assert_allclose(result.fixed_N, [0, 0, -100], atol=1e-6)
        self.assertLess(result.worst_error_percent, 1e-6)
        self.assertEqual(result.limit_percent, 1.0)
        self.assertEqual(len(result.output_sha256), 64)

    def test_a_wrong_load_is_caught(self):
        self.dat.write_text(dat(szz=3.0 * 1.02), encoding="utf-8")
        result = self.balance()
        self.assertEqual(result.status, "UNBALANCED")
        self.assertAlmostEqual(result.worst_error_percent, 2.0, places=3)
        self.assertIn("1%", result.reason)

    def test_just_inside_one_percent_still_counts(self):
        self.dat.write_text(dat(szz=3.0 * 1.009), encoding="utf-8")
        self.assertEqual(self.balance().status, "BALANCED")

    def test_a_free_node_that_carries_force_is_caught(self):
        """The sums over the clamps can agree while a node between them does not balance."""
        self.dat.write_text(dat(szz=3.0), encoding="utf-8")
        self.write("T_sets.inp", SETS.replace(BOTTOM, "1, 2, 3, 5, 6"))   # node 7 is no longer held
        result = self.balance()
        self.assertEqual(result.status, "UNBALANCED")
        self.assertAlmostEqual(result.largest_free_node_N, 50.0, places=4)

    def test_what_cannot_be_checked_says_so(self):
        cases = {
            "no output file": lambda: self.dat.unlink(),
            "a missing integration point": lambda: self.dat.write_text(dat(points=3), encoding="utf-8"),
            "no stresses": lambda: self.dat.write_text("\n S T E P 1\n", encoding="utf-8"),
            "only a second step": lambda: self.dat.write_text(dat(step=2), encoding="utf-8"),
            "large movement": lambda: self.deck.write_text(DECK.replace("*STEP", "*STEP, NLGEOM", 1), encoding="utf-8"),
            "a card that adds force": lambda: self.deck.write_text(DECK.replace("*CLOAD", "*DLOAD\nEALL, GRAV, 9810, 0, 0, -1\n*CLOAD"), encoding="utf-8"),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.deck.write_text(DECK, encoding="utf-8")
                self.dat.write_text(dat(), encoding="utf-8")
                change()
                result = self.balance()
                self.assertEqual(result.status, "NOT_CHECKED")
                self.assertTrue(result.reason)

    def test_a_modal_case_has_no_applied_force(self):
        self.assertEqual(self.balance({**CASE, "analysis_type": "modal"}).status, "NOT_APPLICABLE")

    def test_the_load_is_read_from_the_first_step_only(self):
        self.dat.write_text(dat(szz=3.0) + dat(szz=0.0, step=2), encoding="utf-8")
        self.assertEqual(self.balance().status, "BALANCED")


class MeshCheckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.run = Path(folder.name)

    def test_a_run_without_a_finer_mesh_says_so(self):
        result = mesh_check(self.run, {"cae_load_cases": []}, [], 1000)
        self.assertEqual((result.status, result.message), ("NOT_RUN", "Finer mesh not run."))

    def test_the_change_of_each_value_is_listed(self):
        probe = {"name": "first_frequency_Hz", "kind": "first_frequency", "unit": "Hz"}
        plan = {"cae_load_cases": [{"dvp_id": "M-1", "load_case_id": "PER_MODAL", "probes": [probe]}]}
        folder = self.run / "mesh_check"
        folder.mkdir()
        (folder / "1.2mm.json").write_text(json.dumps({"size_mm": 1.2, "nodes": 2000, "elements": 900, "cases": {
            "PER_MODAL": {"completed": True, "frequencies_hz": [19.8], "displacement_mm": None, "max_von_mises_MPa": None}}}))
        result = mesh_check(self.run, plan, [("M-1", {"first_frequency_Hz": 20.0})], 1000)
        self.assertEqual(result.status, "RUN")
        self.assertAlmostEqual(result.sizes[0].changes[0].change_percent, -1.0)
        coarser = mesh_check(self.run, plan, [("M-1", {"first_frequency_Hz": 20.0})], 5000)
        self.assertEqual(coarser.status, "NOT_RUN")
        self.assertEqual(len(coarser.sizes), 1)


class FinerMeshOutputTests(ForceBalanceTests):
    """The finer mesh is held to the same force balance, and its values are shown beside the limit."""

    CHECKS = [{"metric": "max_von_mises_MPa", "operator": "<", "limit": 355.0, "unit": "MPa"}]

    def finer(self, szz=3.0, saved=3.0, limit=355.0, keep=True, normal=2.9):
        folder = self.dir / "mesh_check" / "1.2mm"
        folder.mkdir(parents=True, exist_ok=True)
        for name, text in (("T_mesh.inp", MESH), ("T_sets.inp", SETS), ("T_PULL.inp", DECK)):
            (folder / name).write_text(text, encoding="utf-8")
        if keep:
            (folder / "T_PULL.dat").write_text(dat(szz=szz), encoding="utf-8")
        (self.dir / "mesh_check" / "1.2mm.json").write_text(json.dumps({"size_mm": 1.2, "nodes": 10, "cases": {
            "PULL": {"completed": True, "frequencies_hz": [], "displacement_mm": [0, 0, 0.1], "max_von_mises_MPa": saved}}}), encoding="utf-8")
        probe = {"name": "max_von_mises_MPa", "kind": "peak_von_mises", "unit": "MPa"}
        case = {**CASE, "probes": [probe], "acceptance_checks": [{**self.CHECKS[0], "limit": limit}]}
        return mesh_check(self.dir, {"cae_load_cases": [case]}, [("T-1", {"max_von_mises_MPa": normal})], 5, concept="T")

    def test_the_finer_case_is_balanced_and_compared_with_the_limit(self):
        size = self.finer().sizes[0]
        self.assertEqual(size.cases[0].force_balance.status, "BALANCED", size.cases[0].force_balance.reason)
        self.assertEqual((size.changes[0].limit, size.changes[0].meets_limit), (355.0, True))

    def test_a_finer_value_past_its_limit_is_named(self):
        result = self.finer(limit=2.95)
        self.assertFalse(result.sizes[0].changes[0].meets_limit)
        self.assertIn("T-1 max_von_mises_MPa", result.message)
        self.assertIn("outside its limit", result.message)

    def test_an_unbalanced_finer_case_gives_no_value(self):
        result = self.finer(szz=2.0, saved=2.0)
        self.assertEqual(result.sizes[0].cases[0].force_balance.status, "UNBALANCED")
        self.assertEqual((result.sizes[0].changes, result.status), ([], "NOT_RUN"))

    def test_an_output_file_of_another_solve_is_not_checked(self):
        found = self.finer(saved=9.0).sizes[0].cases[0].force_balance
        self.assertEqual(found.status, "NOT_CHECKED")
        self.assertIn("not from the same solve", found.reason)

    def test_without_the_output_file_the_change_is_still_listed(self):
        size = self.finer(keep=False).sizes[0]
        self.assertEqual(size.cases[0].force_balance.status, "NOT_CHECKED")
        self.assertEqual(len(size.changes), 1)


if __name__ == "__main__":
    unittest.main()
