"""A part described as flat panels, bends and holes must equal the same part drawn in code."""
import json
import math
import tempfile
import unittest
from pathlib import Path

from core.family import ConfigError, load_family
from core.project import load_project
from core.sheet import Sheet, SheetPart, evaluate, flat_report
from modules.m4_concepts.dfm_check import run_rules
from modules.m4_concepts.templates import generate_concept
from schemas.pipeline import ConceptParameters
from tests.coded_plain_l import build_plain_l

FAMILY = load_family("formed_bolted_bracket")
SIZES = [{}, {"thickness_mm": 2.0, "inside_bend_radius_mm": 5.0}, {"height_mm": 95.0, "base_width_mm": 80.0, "bolt_spacing_mm": 40.0}]


def l_params(template: str, **changes) -> ConceptParameters:
    base = load_project("equipment_bracket").reference_concept().model_dump()
    return ConceptParameters(**{**base, "template_name": template, **changes})


def simple(front=None, holes=(), relief=None, extra=None, face="base") -> Sheet:
    """A 60 by 40 mm base of 2 mm sheet with one 20 mm flange on its far edge, bent at 3 mm radius."""
    return Sheet.model_validate({
        "thickness": 2, "inside_radius": 3, "holes": list(holes), "faces": {"face": {"panel": face, "side": "bottom"}},
        "panels": {"base": {"length": 60, "width": 40},
                   "front": {"joins": "base", "edge": "end", "bend": "up", "length": 20, **(front or {})}, **(extra or {})},
        **({"relief": {"width": relief[0], "depth": relief[1]}} if relief else {})})


class TestSheet(unittest.TestCase):
    def assertClose(self, a, b, where=""):
        if isinstance(a, dict):
            self.assertEqual(a.keys(), b.keys(), where)
            for key in a:
                self.assertClose(a[key], b[key], f"{where}/{key}")
        elif isinstance(a, (list, tuple)):
            self.assertEqual(len(a), len(b), where)
            for i, pair in enumerate(zip(a, b)):
                self.assertClose(*pair, f"{where}[{i}]")
        elif isinstance(a, float):
            self.assertAlmostEqual(a, b, places=6, msg=where)
        else:
            self.assertEqual(a, b, where)

    def test_the_described_l_is_the_same_solid_as_the_coded_one(self):
        for changes in SIZES:
            with self.subTest(changes=changes):
                coded, features, regions = build_plain_l(l_params("plain_L", **changes))
                described, new_features, new_regions = FAMILY.builder("plain_L")(l_params("plain_L", **changes))
                a, b = coded.part, described.part
                self.assertAlmostEqual(a.volume, b.volume, delta=1e-6 * a.volume)
                self.assertLess((a - b).volume + (b - a).volume, 1e-6 * a.volume)
                self.assertEqual((len(a.faces()), len(a.edges())), (len(b.faces()), len(b.edges())))
                # The coded builder places a bend at the sharp corner. The description uses the middle of its arc.
                strip = lambda rows: {row.tag: row.model_dump(exclude={"position_mm", "axis"} if row.kind == "bend" else set())
                                      for row in rows}
                self.assertClose(strip(features), strip(new_features))
                self.assertClose({row.tag: row.model_dump() for row in regions}, {row.tag: row.model_dump() for row in new_regions})

    def test_forming_checks_give_the_same_answer(self):
        project = load_project("equipment_bracket")
        for changes in ({}, {"bolt_from_upright_mm": 15.0}, {"inside_bend_radius_mm": 2.0}):
            params = l_params("plain_L", **changes)
            coded, described = (run_rules(params, build(params)[1], project)
                                for build in (build_plain_l, FAMILY.builder("plain_L")))
            with self.subTest(changes=changes):
                self.assertEqual([row.model_dump() for row in coded], [row.model_dump() for row in described])

    def test_flat_pattern_agrees_with_the_hand_calculation(self):
        sheet = FAMILY.sheets["plain_L"]
        flat = flat_report(sheet, l_params("plain_L"), 0.4)["flat"]
        # Flats 54 and 74 mm, and a quarter turn at radius 3 + 0.4 * 3 mm.
        self.assertAlmostEqual(flat["blank_mm"][0], 54.0 + 74.0 + math.pi / 2.0 * 4.2, places=3)
        self.assertEqual(flat["blank_mm"][1], 100.0)
        self.assertAlmostEqual(math.dist(*(hole["centre"] for hole in flat["holes"])), 60.0, places=3)

    def test_without_a_k_factor_the_blank_is_only_a_range(self):
        report = flat_report(FAMILY.sheets["plain_L"], l_params("plain_L"), None)
        self.assertEqual((report["status"], report["flat"]), ("NOT_EVALUATED", None))
        self.assertLess(report["blank_range_mm"]["low"][0], report["blank_range_mm"]["high"][0])
        with tempfile.TemporaryDirectory() as folder:
            generate_concept(l_params("plain_L"), Path(folder), project=load_project("equipment_bracket"))
            saved = json.loads(next(Path(folder).glob("*_flat.json")).read_text(encoding="utf-8"))
        self.assertEqual(saved, report)

    def test_a_z_bracket_needs_no_code(self):
        params = ConceptParameters(concept_id="Z", template_name="z_bracket", thickness_mm=2.5, inside_bend_radius_mm=3.0,
                                   height_mm=50.0, base_length_mm=60.0, base_width_mm=70.0, top_flange_length_mm=45.0,
                                   bolt_hole_dia_mm=9.0, bolt_spacing_mm=36.0)
        part, features, regions = FAMILY.builder("z_bracket")(params)
        t, r = 2.5, 3.0
        flats = (60 - t - r) + (50 - 2 * t - 2 * r) + (45 - t - r)
        area = t * flats + 2 * math.pi / 4 * ((r + t) ** 2 - r ** 2)
        self.assertAlmostEqual(part.part.volume, area * 70 - 4 * math.pi * 4.5 ** 2 * t, delta=1e-3)
        size = part.part.bounding_box().size
        self.assertClose((round(size.X, 6), round(size.Y, 6), round(size.Z, 6)), (60 + 45 - t, 70.0, 50.0))
        self.assertEqual([row.kind for row in features].count("bend"), 2)
        for tag in ("base_bottom", "top_face"):
            box = next(row for row in regions if row.tag == tag)
            inside = [face for face in part.part.faces() if all(
                low <= getattr(corner, axis) <= high for corner in (face.bounding_box().min, face.bounding_box().max)
                for axis, low, high in zip("XYZ", box.bbox_min_mm, box.bbox_max_mm))]
            self.assertEqual(len(inside), 1, tag)
        rows = {row.tag: row.measures for row in features if row.kind == "bolt_hole"}
        self.assertAlmostEqual(rows["base_hole_left"]["spacing_mm"], 36.0)

    def test_side_flanges_unfold_and_a_collision_is_refused(self):
        params = l_params("plain_L")
        def tray(front_width, side_length):
            return Sheet.model_validate({"thickness": 2, "inside_radius": 3, "panels": {
                "base": {"length": 60, "width": 40},
                "front": {"joins": "base", "edge": "end", "bend": "up", "length": 20, "width": front_width},
                "left": {"joins": "base", "edge": "left", "bend": "up", "length": side_length, "width": 60},
                "lip": {"joins": "left", "edge": "end", "bend": "down", "length": 10}}})
        good = SheetPart(tray(40, 20), params)
        corner = math.pi / 4 * (5 ** 2 - 3 ** 2)
        self.assertAlmostEqual(good.solid().part.volume,
                               2 * (60 * 40 + 20 * 40 + 20 * 60 + 10 * 60) + corner * (40 + 60 + 60), delta=1e-3)
        strip = math.pi / 2 * (3 + 0.4 * 2)
        self.assertClose(good.flat(0.4)["blank_mm"], [round(60 + strip + 20, 3), round(40 + 2 * strip + 20 + 10, 3)])
        bad = Sheet.model_validate({"thickness": 2, "inside_radius": 3, "panels": {
            "base": {"length": 30, "width": 40},
            "front": {"joins": "base", "edge": "end", "bend": "up", "length": 20},
            "back": {"joins": "base", "edge": "start", "bend": "up", "length": 30},
            "roof": {"joins": "front", "edge": "end", "bend": "up", "length": 40}}})
        with self.assertRaisesRegex(ValueError, "run into each other"):
            SheetPart(bad, params).solid()

    def test_an_angled_bend_agrees_with_the_hand_calculation(self):
        for bend, angle in (("up", 30.0), ("up", 60.0), ("down", 45.0), ("up", 120.0)):
            with self.subTest(bend=bend, angle=angle):
                part = SheetPart(simple(front={"bend": bend, "angle": angle}), l_params("plain_L"))
                a = math.radians(angle)
                self.assertAlmostEqual(part.solid().part.volume, 40 * (2 * (60 + 20) + a / 2 * (5 ** 2 - 3 ** 2)), delta=1e-3)
                size = part.solid().part.bounding_box().size
                # Height: the outside of the bend, then the flat, then the sheet edge if it points up.
                height = 5 - 5 * math.cos(a) + 20 * math.sin(a) + max(0.0, 2 * math.cos(a)) if bend == "up" else None
                if height:
                    self.assertAlmostEqual(size.Z, height, places=4)
                flat = part.flat(0.4)
                self.assertAlmostEqual(flat["blank_mm"][0], 80 + a * 3.8, places=3)
                self.assertEqual(flat["bends"][0]["angle_deg"], angle)

    def test_the_tool_clearance_is_not_stated_under_a_leaning_panel(self):
        for angle, stated in ((90.0, True), (120.0, False)):
            part = SheetPart(simple(front={"angle": angle}, holes=[
                {"tag": "a", "panel": "base", "at": [30, 0], "diameter": 8}]), l_params("plain_L"))
            self.assertEqual("tool_mm" in part.features()[0].measures, stated)

    def test_a_slot_is_measured_from_its_rim_and_unfolds(self):
        slot = {"tag": "s", "kind": "slot", "panel": "base", "at": [30, 5], "diameter": 8, "length": 14}
        for runs, edge, bend in (("along", 20 - 5 - 4, 60 - 30 - 7), ("across", 20 - 5 - 7, 60 - 30 - 4)):
            with self.subTest(runs=runs):
                part = SheetPart(simple(holes=[{**slot, "runs": runs}]), l_params("plain_L"))
                plain = SheetPart(simple(), l_params("plain_L")).solid().part.volume
                self.assertAlmostEqual(plain - part.solid().part.volume, 2 * (math.pi * 16 + 6 * 8), delta=1e-3)
                row = part.features()[0]
                self.assertEqual((row.kind, row.size_mm, row.measures["edge_mm"], row.measures["bend_mm"]), ("slot", 8, edge, bend))
                self.assertAlmostEqual(math.dist(*part.flat(0.4)["holes"][0]["slot_ends"]), 6.0)
        for wrong in ({**slot, "length": None}, {**slot, "kind": "locating_hole"}):
            with self.assertRaisesRegex(ValueError, "slot"):
                simple(holes=[wrong])
        # A slotted bolt hole counts as a bolt, at the worst place along its slot: 3 mm from the middle.
        bolt = {**slot, "kind": "bolt_hole", "runs": "across"}
        row = SheetPart(simple(holes=[bolt, {"tag": "r", "panel": "base", "at": [30, -15], "diameter": 8}]),
                        l_params("plain_L")).features()[0]
        self.assertEqual((row.measures["spacing_mm"], row.measures["centre_to_edge_mm"], row.measures["tool_mm"]), (17, 12, 33))
        with self.assertRaisesRegex(ValueError, "longer than it is wide"):
            SheetPart(simple(holes=[{**slot, "length": 8}]), l_params("plain_L"))

    def test_relief_is_cut_beside_a_narrow_flange_and_checked(self):
        def reliefs(part):
            return {row.tag: (row.size_mm, row.measures["depth_mm"]) for row in part.features() if row.kind == "relief"}

        project, params = load_project("equipment_bracket"), l_params("plain_L", thickness_mm=2.0)
        narrow = {"width": 24}
        none, cut = SheetPart(simple(front=narrow), params), SheetPart(simple(front=narrow, relief=(3, 6)), params)
        self.assertEqual(reliefs(none), {"front_bend_relief_1": (0, 0), "front_bend_relief_2": (0, 0)})
        self.assertEqual(reliefs(cut), {"front_bend_relief_1": (3, 6), "front_bend_relief_2": (3, 6)})
        self.assertAlmostEqual(none.solid().part.volume - cut.solid().part.volume, 2 * 2 * 3 * 6, delta=1e-3)
        self.assertEqual(len(cut.flat(0.4)["reliefs"]), 2)
        self.assertEqual(reliefs(SheetPart(simple(), params)), {})
        # Limits for 2 mm sheet with a 3 mm radius: width 1.5t = 3 mm, depth t + R = 5 mm.
        for part, status in ((none, "FAIL"), (cut, "PASS")):
            rules = {row.rule: row for row in run_rules(params, part.features(), project)}
            self.assertEqual((rules["relief_width"].status, rules["relief_depth"].status), (status, status))
            self.assertEqual((rules["relief_width"].limit_mm, rules["relief_depth"].limit_mm), (3.0, 5.0))
        # A hole near the notch is measured to the notch: its corner is at along 54, across 15.
        near = SheetPart(simple(front=narrow, relief=(3, 6), holes=[
            {"tag": "a", "panel": "base", "at": [50, 9], "diameter": 4}]), params)
        self.assertAlmostEqual(near.features()[0].measures["edge_mm"], 3.0)

    def test_bends_that_meet_at_a_corner_need_relief(self):
        side = {"joins": "base", "edge": "left", "bend": "up", "length": 20}
        full = SheetPart(simple(extra={"left": side}), l_params("plain_L"))
        self.assertEqual({row.tag for row in full.features() if row.kind == "relief" and row.size_mm == 0},
                         {"front_bend_relief_2", "left_bend_relief_1"})
        with self.assertRaisesRegex(ValueError, "cuts into another bend"):
            SheetPart(simple(front={"width": 34, "offset": -3}, extra={"left": side}, relief=(6, 6)), l_params("plain_L"))
        both = SheetPart(simple(front={"width": 34, "offset": -3}, relief=(6, 6), extra={
            "left": {**side, "width": 53, "offset": 3.5}}), l_params("plain_L"))
        self.assertTrue(all(row.size_mm == 6 for row in both.features() if row.kind == "relief"))
        both.solid()

    def test_a_tilted_face_selects_only_itself(self):
        import gmsh
        from build123d import export_step
        from modules.m8_cae_prep.couplings import surfaces_in

        part = SheetPart(simple(front={"angle": 40, "width": 30}, relief=(3, 6), holes=[
            {"tag": "a", "panel": "front", "at": [10, 0], "diameter": 8}], face="front"), l_params("plain_L"))
        regions = {row.tag: row for row in part.regions()}
        with tempfile.TemporaryDirectory() as folder:
            export_step(part.solid().part, str(Path(folder) / "a.step"))
            gmsh.initialize()
            try:
                gmsh.option.setNumber("General.Terminal", 0)
                gmsh.model.occ.importShapes(str(Path(folder) / "a.step"))
                gmsh.model.occ.synchronize()
                box = regions["face"]
                self.assertGreater(len(gmsh.model.getEntitiesInBoundingBox(*box.bbox_min_mm, *box.bbox_max_mm, dim=2)), 1)
                face, hole = surfaces_in(box), surfaces_in(regions["a"])
                self.assertEqual([gmsh.model.getType(2, item).lower() for item in face], ["plane"])
                self.assertAlmostEqual(gmsh.model.occ.getMass(2, face[0]), 30 * 20 - math.pi * 16, places=3)
                self.assertEqual([gmsh.model.getType(2, item).lower() for item in hole], ["cylinder"])
            finally:
                gmsh.finalize()

    def test_only_formulas_of_declared_dimensions_are_accepted(self):
        self.assertEqual(evaluate("(a - 2) / 4 * -1", {"a": 10.0}), -2.0)
        for text in ("a ** 2", "__import__('os')", "b + 1", "a.real", "1 / 0", "a +"):
            with self.subTest(text=text), self.assertRaises(ConfigError):
                evaluate(text, {"a": 1.0})

    def test_a_wrong_description_is_refused(self):
        base = {"length": 10, "width": 10}
        side = {"joins": "base", "edge": "end", "bend": "up", "length": 10}
        for panels in ({"base": {"length": 10}}, {"base": base, "a": {**side, "joins": "x"}}, {"base": base, "a": side, "b": side},
                       {"base": base, "a": side, "b": {**side, "joins": "a", "edge": "start"}}):
            with self.subTest(panels=panels), self.assertRaises(ValueError):
                Sheet.model_validate({"thickness": 2, "inside_radius": 2, "panels": panels})


if __name__ == "__main__":
    unittest.main()
