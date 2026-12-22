"""Build a bent-sheet part from a description: flat panels joined by 90 degree bends, with holes cut through.

The first panel lies flat with its length along X and its width along Y. Every other panel hangs on an edge
of an earlier one. "bottom" and "top" name the two sides of the sheet and follow it round every bend.
The same description gives the solid, the measured features, the tagged faces and the flat pattern.
"""

from __future__ import annotations

import ast
import math
import operator
from typing import Literal

from pydantic import Field, model_validator

from core.family import ConfigError, Strict, parse
from core.features import Feature
from schemas.pipeline import ConceptParameters, TaggedRegion

Formula = str | float
OPERATIONS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
# The neutral line of a bend lies between these fractions of the thickness from the inside face. The upper
# bound is the middle of the sheet. The lower one is the air-forming minimum, (4 - pi) / pi.
K_RANGE = ((4.0 - math.pi) / math.pi, 0.5)


class Panel(Strict):
    """A flat rectangle. ``length`` and ``width`` are its flat sizes, without any bend."""
    length: Formula
    width: Formula | None = None          # the parent's edge length when it is left out
    joins: str | None = None
    edge: Literal["start", "end", "left", "right"] | None = None
    bend: Literal["up", "down"] | None = None
    bend_tag: str | None = None
    offset: Formula = 0.0                 # sideways shift along the parent's edge


class Hole(Strict):
    tag: str
    kind: Literal["bolt_hole", "locating_hole"] = "bolt_hole"
    panel: str
    at: tuple[Formula, Formula]           # from the middle of the panel's start edge: along, across
    diameter: Formula


class FaceTag(Strict):
    panel: str
    side: Literal["bottom", "top"]


class Sheet(Strict):
    thickness: Formula
    inside_radius: Formula
    at: tuple[Formula, Formula, Formula] = (0.0, 0.0, 0.0)
    panels: dict[str, Panel] = Field(min_length=1)
    holes: tuple[Hole, ...] = ()
    faces: dict[str, FaceTag] = {}

    @model_validator(mode="after")
    def panels_form_a_tree(self):
        used, seen = set(), []
        for name, panel in self.panels.items():
            joined = (panel.joins, panel.edge, panel.bend)
            if not seen:
                if any(joined) or panel.width is None:
                    raise ValueError(f"panel '{name}' comes first, so it needs a width and no 'joins', 'edge' or 'bend'")
            elif not all(joined) or panel.joins not in seen:
                raise ValueError(f"panel '{name}' needs 'edge', 'bend' and 'joins', which names an earlier panel")
            elif (panel.joins, panel.edge) in used or (panel.edge == "start" and self.panels[panel.joins].joins):
                raise ValueError(f"panel '{name}': the {panel.edge} edge of '{panel.joins}' already has a bend")
            used.add((panel.joins, panel.edge))
            seen.append(name)
        for item in [*self.holes, *self.faces.values()]:
            if item.panel not in self.panels:
                raise ValueError(f"unknown panel '{item.panel}'")
        tags = [item.tag for item in self.holes] + list(self.faces)
        if len(set(tags)) != len(tags):
            raise ValueError("two holes or faces have the same tag")
        return self

    def formulas(self) -> list[Formula]:
        return [self.thickness, self.inside_radius, *self.at,
                *(value for item in self.panels.values() for value in (item.length, item.width, item.offset) if value is not None),
                *(value for item in self.holes for value in (*item.at, item.diameter))]


def evaluate(formula: Formula, values: dict[str, float]) -> float:
    """Work out ``a - b / 2`` from named dimensions. Only numbers, names, + - * / and brackets are accepted."""
    def walk(node) -> float:
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in values:
            return values[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATIONS:
            return OPERATIONS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -walk(node.operand)
        raise ConfigError(f"'{formula}' is not a formula of the declared dimensions.")

    try:
        return walk(ast.parse(str(formula), mode="eval").body)
    except (SyntaxError, ZeroDivisionError) as exc:
        raise ConfigError(f"'{formula}' cannot be worked out: {exc}") from exc


def read_sheet(data: dict, parameters: tuple[str, ...], source) -> Sheet:
    """Check a description when the pack loads, so a misspelled dimension is named before anything is built."""
    sheet = parse(Sheet, data, source)
    known = {*parameters, "t", "R"}
    for formula in sheet.formulas():
        try:
            names = {node.id for node in ast.walk(ast.parse(str(formula), mode="eval")) if isinstance(node, ast.Name)}
        except SyntaxError as exc:
            raise ConfigError(f"{source}: '{formula}' is not a formula.") from exc
        if unknown := names - known:
            raise ConfigError(f"{source}: '{formula}' uses undeclared dimensions {', '.join(sorted(unknown))}.")
    return sheet


def _add(a, b, factor: float = 1.0):
    return tuple(x + factor * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


class _Placed:
    """A panel with its size and its position in the bent part. ``o`` is the middle of its start edge, bottom side."""

    def __init__(self, name, length, width, o, u, n):
        if length <= 0.0 or width <= 0.0:
            raise ValueError(f"Panel '{name}' has no flat part left: {length:.2f} by {width:.2f} mm.")
        self.name, self.length, self.width, self.o, self.u, self.n = name, length, width, o, u, n
        self.v = _cross(n, u)
        self.bends: dict[str, float] = {}        # edge -> length of the bend on it

    def point(self, along: float, across: float, up: float = 0.0):
        return _add(_add(_add(self.o, self.u, along), self.v, across), self.n, up)

    def edge(self, name: str):
        """Middle of an edge, the direction pointing out of the panel, and the edge length."""
        along, across, out, size = {
            "start": (0.0, 0.0, _add((0, 0, 0), self.u, -1.0), self.width),
            "end": (self.length, 0.0, self.u, self.width),
            "left": (self.length / 2.0, self.width / 2.0, self.v, self.length),
            "right": (self.length / 2.0, -self.width / 2.0, _add((0, 0, 0), self.v, -1.0), self.length),
        }[name]
        return (along, across), self.point(along, across), out, size

    def distances(self, along: float, across: float) -> dict[str, float]:
        return {"start": along, "end": self.length - along,
                "left": self.width / 2.0 - across, "right": self.width / 2.0 + across}


class SheetPart:
    """One description worked out for one set of dimensions."""

    def __init__(self, sheet: Sheet, params: ConceptParameters):
        self.sheet = sheet
        values = {key: value for key, value in params.model_dump().items() if isinstance(value, float)}
        self.t, self.r = evaluate(sheet.thickness, values), evaluate(sheet.inside_radius, values)
        self.value = lambda formula: evaluate(formula, {**values, "t": self.t, "R": self.r})
        self.panels: dict[str, _Placed] = {}
        for name, item in sheet.panels.items():
            if item.joins is None:
                self.panels[name] = _Placed(name, self.value(item.length), self.value(item.width),
                                            tuple(map(self.value, sheet.at)), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
                continue
            parent = self.panels[item.joins]
            _, middle, out, size = parent.edge(item.edge)
            width = size if item.width is None else self.value(item.width)
            offset = self.value(item.offset)
            if abs(offset) + width / 2.0 > size / 2.0 + 1e-9:
                raise ValueError(f"Panel '{name}' is wider than the edge of '{item.joins}' that it hangs on.")
            up = item.bend == "up"
            reach = self.r + self.t if up else self.r
            placed = _Placed(name, self.value(item.length), width,
                             _add(_add(middle, out, reach), parent.n, reach if up else -reach),
                             parent.n if up else _add((0, 0, 0), parent.n, -1.0), _add((0, 0, 0), out, -1.0) if up else out)
            placed.o = placed.point(0.0, offset)
            placed.bends["start"], parent.bends[item.edge] = width, width
            self.panels[name] = placed

    def solid(self):
        from build123d import Axis, BuildPart, Face, Plane, Solid, insert

        pieces = []
        for name, panel in self.panels.items():
            corner = Plane(panel.point(0.0, -panel.width / 2.0), x_dir=panel.u, z_dir=panel.n)
            pieces.append(Solid.make_box(panel.length, panel.width, self.t, corner))
            item = self.sheet.panels[name]
            if item.joins is None:
                continue
            parent, up = self.panels[item.joins], item.bend == "up"
            # The bend is the sheet's cross-section turned by 90 degrees about the centre of the bend.
            centre = _add(panel.o, panel.n, self.t + self.r if up else -self.r)
            towards = _add((0, 0, 0), parent.n, -1.0 if up else 1.0)
            out = _add((0, 0, 0), panel.n, -1.0) if up else panel.n
            section = Face.make_rect(panel.width, self.t, Plane(
                _add(centre, towards, self.r + self.t / 2.0), x_dir=panel.v, z_dir=out))
            pieces.append(Solid.revolve(section, 90.0, Axis(centre, _cross(towards, out))))
        whole = pieces[0].fuse(*pieces[1:]).clean() if len(pieces) > 1 else pieces[0]
        expected = sum(piece.volume for piece in pieces)
        if len(whole.solids()) != 1 or abs(whole.volume - expected) > 1e-6 * expected:
            raise ValueError("Two panels of this part run into each other when it is bent.")
        for tag, panel, along, across, diameter, _ in self.holes():
            tool = Solid.make_cylinder(diameter / 2.0, 3.0 * self.t, Plane(panel.point(along, across, -self.t), z_dir=panel.n))
            whole = whole.cut(tool)
        with BuildPart() as part:
            insert(whole)
        return part

    def holes(self):
        for item in self.sheet.holes:
            panel, (along, across) = self.panels[item.panel], map(self.value, item.at)
            if min(panel.distances(along, across).values()) <= 0.0:
                raise ValueError(f"Hole '{item.tag}' is centred outside panel '{item.panel}'.")
            yield item.tag, panel, along, across, self.value(item.diameter), item.kind

    def features(self) -> list[Feature]:
        holes, found = list(self.holes()), []
        for tag, panel, along, across, diameter, kind in holes:
            distances = panel.distances(along, across)
            sizes = {"start": panel.width, "end": panel.width, "left": panel.length, "right": panel.length}
            bends = [distances[edge] for edge in panel.bends]
            # An edge that a bend covers only in part still has a free part, so it counts as both.
            free = [value for edge, value in distances.items() if panel.bends.get(edge, 0.0) < sizes[edge] - 1e-9]
            others = [math.hypot(along - row[2], across - row[3]) for row in holes
                      if row[0] != tag and row[1] is panel and row[5] == kind == "bolt_hole"]
            measures = {}
            if free:
                measures.update(edge_mm=min(free) - diameter / 2.0, centre_to_edge_mm=min(free))
            if bends:
                measures.update(bend_mm=min(bends) - diameter / 2.0, tool_mm=min(bends) + self.r)
            if others:
                measures["spacing_mm"] = min(others)
            found.append(Feature(tag=tag, kind=kind, position_mm=panel.point(along, across, self.t / 2.0), axis=panel.n,
                                 size_mm=diameter, measures=measures))
        for name, panel in self.panels.items():
            if item := self.sheet.panels[name] if self.sheet.panels[name].joins else None:
                up = item.bend == "up"
                centre = _add(panel.o, panel.n, self.t + self.r if up else -self.r)
                radius = self.r + self.t / 2.0
                position = _add(_add(centre, panel.n, (-radius if up else radius) / math.sqrt(2.0)), panel.u, -radius / math.sqrt(2.0))
                found.append(Feature(tag=item.bend_tag or f"{name}_bend", kind="bend", position_mm=position,
                                     axis=panel.v, size_mm=self.r))
        found += [Feature(tag=f"{name}_flange", kind="flange", position_mm=panel.point(panel.length / 2.0, 0.0, self.t / 2.0),
                          axis=panel.u, size_mm=panel.length) for name, panel in self.panels.items()]
        return found

    def regions(self) -> list[TaggedRegion]:
        def region(tag, panel, along, across, half_u, half_v, low, high, centre, normal=None):
            corners = [panel.point(along + i * (half_u + 0.5), across + j * (half_v + 0.5), k)
                       for i in (-1, 1) for j in (-1, 1) for k in (low - 0.2, high + 0.2)]
            return TaggedRegion(tag=tag, entity_type="face", centroid_mm=panel.point(along, across, centre), normal=normal,
                                bbox_min_mm=tuple(map(min, zip(*corners))), bbox_max_mm=tuple(map(max, zip(*corners))))

        found = []
        for tag, item in self.sheet.faces.items():
            panel, level = self.panels[item.panel], self.t if item.side == "top" else 0.0
            found.append(region(tag, panel, panel.length / 2.0, 0.0, panel.length / 2.0, panel.width / 2.0, level, level, level,
                                panel.n if item.side == "top" else _add((0, 0, 0), panel.n, -1.0)))
        return found + [region(tag, panel, along, across, diameter / 2.0, diameter / 2.0, 0.0, self.t, self.t / 2.0)
                        for tag, panel, along, across, diameter, _ in self.holes()]

    def flat(self, k_factor: float) -> dict:
        """Unfold the part. Each bend becomes a strip as long as its neutral line."""
        strip = math.pi / 2.0 * (self.r + k_factor * self.t)
        placed, bends = {}, []
        for name, panel in self.panels.items():
            item = self.sheet.panels[name]
            if item.joins is None:
                placed[name] = ((0.0, 0.0), (1.0, 0.0))
                continue
            parent = self.panels[item.joins]
            (along, across), *_ = parent.edge(item.edge)
            _, (ux, uy) = placed[item.joins]
            out = {"start": (-ux, -uy), "end": (ux, uy), "left": (-uy, ux), "right": (uy, -ux)}[item.edge]
            side, offset = (-out[1], out[0]), self.value(item.offset)
            middle = _add(self._flat_point(placed[item.joins], along, across), side, offset)
            placed[name] = (_add(middle, out, strip), out)
            bends.append((item.bend_tag or f"{name}_bend", item.bend, self._corners((middle, out), strip, panel.width),
                          self._flat_point((middle, out), strip / 2.0, -panel.width / 2.0),
                          self._flat_point((middle, out), strip / 2.0, panel.width / 2.0)))
        areas = {**{name: self._corners(placed[name], panel.length, panel.width) for name, panel in self.panels.items()},
                 **{tag: corners for tag, _, corners, *_ in bends}}
        boxes = {name: (min(x for x, _ in c), min(y for _, y in c), max(x for x, _ in c), max(y for _, y in c))
                 for name, c in areas.items()}
        names = list(boxes)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                A, B = boxes[a], boxes[b]
                if min(A[2], B[2]) - max(A[0], B[0]) > 1e-6 and min(A[3], B[3]) - max(A[1], B[1]) > 1e-6:
                    raise ValueError(f"'{a}' and '{b}' overlap in the flat sheet, so this part cannot be cut from one blank.")
        low = [min(box[i] for box in boxes.values()) for i in (0, 1)]
        high = [max(box[i] for box in boxes.values()) for i in (2, 3)]
        shift = lambda p: (round(p[0] - low[0], 4), round(p[1] - low[1], 4))
        return {
            "k_factor": k_factor, "bend_strip_mm": round(strip, 4),
            "blank_mm": [round(high[0] - low[0], 3), round(high[1] - low[1], 3)],
            "panels": {name: [shift(p) for p in areas[name]] for name in self.panels},
            "bends": [{"tag": tag, "direction": direction, "strip": [shift(p) for p in corners], "line": [shift(a), shift(b)]}
                      for tag, direction, corners, a, b in bends],
            "holes": [{"tag": tag, "centre": shift(self._flat_point(placed[panel.name], along, across)), "diameter_mm": diameter}
                      for tag, panel, along, across, diameter, _ in self.holes()],
        }

    @staticmethod
    def _flat_point(frame, along, across):
        (x, y), (ux, uy) = frame
        return (x + along * ux - across * uy, y + along * uy + across * ux)

    def _corners(self, frame, length, width):
        return [self._flat_point(frame, a, b) for a, b in
                ((0.0, -width / 2.0), (length, -width / 2.0), (length, width / 2.0), (0.0, width / 2.0))]


def sheet_builder(sheet: Sheet):
    """A builder with the same result as a hand-written template."""
    def build(params: ConceptParameters):
        part = SheetPart(sheet, params)
        return part.solid(), part.features(), part.regions()
    return build


def flat_report(sheet: Sheet, params: ConceptParameters, k_factor: float | None) -> dict:
    """Flat pattern at the stated K-factor. Without one, only the range of blank sizes is known."""
    part = SheetPart(sheet, params)
    if k_factor is not None and not 0.0 < k_factor <= 0.5:
        raise ConfigError(f"K-factor {k_factor:g} is outside 0 to 0.5.")
    low, high = (part.flat(k)["blank_mm"] for k in K_RANGE)
    return {
        "concept_id": params.concept_id, "units": "mm",
        "status": "CALCULATED" if k_factor is not None else "NOT_EVALUATED",
        "note": "Bend relief is not modelled." + ("" if k_factor is not None else
                " No K-factor is stated for this sheet and press, so the blank size is only a range."),
        "blank_range_mm": {"k_factor": [round(k, 3) for k in K_RANGE], "low": low, "high": high},
        "flat": part.flat(k_factor) if k_factor is not None else None,
    }
