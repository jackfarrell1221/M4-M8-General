"""A part described as flat panels, bends and holes must equal the same part drawn in code."""
import json
import math
import tempfile
import unittest
from pathlib import Path

from core.family import ConfigError, load_family
from core.project import load_project
from core.sheet import Sheet, SheetPart, evaluate, flat_report
from modules.m4_concepts.templates import generate_concept
from schemas.pipeline import ConceptParameters

FAMILY = load_family("formed_bolted_bracket")
SIZES = [{}, {"thickness_mm": 2.0, "inside_bend_radius_mm": 5.0}, {"height_mm": 95.0, "base_width_mm": 80.0, "bolt_spacing_mm": 40.0}]


def l_params(template: str, **changes) -> ConceptParameters:
    base = load_project("equipment_bracket").reference_concept().model_dump()
    return ConceptParameters(**{**base, "template_name": template, **changes})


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
                coded, features, regions = FAMILY.builder("plain_L")(l_params("plain_L", **changes))
                described, new_features, new_regions = FAMILY.builder("plain_L_sheet")(l_params("plain_L_sheet", **changes))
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
        with tempfile.TemporaryDirectory() as folder:
            for changes in ({}, {"bolt_from_upright_mm": 15.0}, {"inside_bend_radius_mm": 2.0}):
                (a, coded), (b, described) = (generate_concept(l_params(name, **changes), Path(folder), project=project)
                                              for name in ("plain_L", "plain_L_sheet"))
                with self.subTest(changes=changes):
                    self.assertEqual((a.mass_g, a.bbox_mm), (b.mass_g, b.bbox_mm))
                    self.assertEqual(coded.model_dump(), described.model_dump())

    def test_flat_pattern_agrees_with_the_hand_calculation(self):
        sheet = FAMILY.sheets["plain_L_sheet"]
        flat = flat_report(sheet, l_params("plain_L_sheet"), 0.4)["flat"]
        # Flats 54 and 74 mm, and a quarter turn at radius 3 + 0.4 * 3 mm.
        self.assertAlmostEqual(flat["blank_mm"][0], 54.0 + 74.0 + math.pi / 2.0 * 4.2, places=3)
        self.assertEqual(flat["blank_mm"][1], 100.0)
        self.assertAlmostEqual(math.dist(*(hole["centre"] for hole in flat["holes"])), 60.0, places=3)

    def test_without_a_k_factor_the_blank_is_only_a_range(self):
        report = flat_report(FAMILY.sheets["plain_L_sheet"], l_params("plain_L_sheet"), None)
        self.assertEqual((report["status"], report["flat"]), ("NOT_EVALUATED", None))
        self.assertLess(report["blank_range_mm"]["low"][0], report["blank_range_mm"]["high"][0])
        with tempfile.TemporaryDirectory() as folder:
            generate_concept(l_params("plain_L_sheet"), Path(folder), project=load_project("equipment_bracket"))
            saved = json.loads(next(Path(folder).glob("*_flat.json")).read_text(encoding="utf-8"))
        self.assertEqual(saved, report)

    def test_a_z_bracket_needs_no_code(self):
        params = ConceptParameters(concept_id="Z", template_name="z_sheet", thickness_mm=2.5, inside_bend_radius_mm=3.0,
                                   height_mm=50.0, base_length_mm=60.0, base_width_mm=70.0, top_flange_length_mm=45.0,
                                   bolt_hole_dia_mm=9.0, bolt_spacing_mm=36.0)
        part, features, regions = FAMILY.builder("z_sheet")(params)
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
        params = l_params("plain_L_sheet")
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
