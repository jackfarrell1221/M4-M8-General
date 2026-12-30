"""Checks of the solver output itself: do the forces balance, where is the highest stress, was a finer mesh tried?

The decks clamp each bolt with a rigid body, so CalculiX prints no reactions. The force that every node carries is worked
out from the saved stresses instead: the internal force of an element is the integral of stress times the gradient of its
shape functions, summed over its four integration points. In a solved static case the clamp that carries the load must add
up to the applied force, the supports to the opposite force, and every other node to nothing.
"""

from __future__ import annotations

import hashlib
import io
import json
import mmap
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import numpy as np

from core.probes import probes_of, read_probe
from schemas.pipeline import Interface, M9ForceBalance, M9MeshCase, M9MeshChange, M9MeshCheck, M9MeshSize, M9PeakStress, M9Plasticity, M9StressPoint

# ECSS-E-ST-32-03C clause 5.5 and NASA CR-4675 section 3.4.3 ask that loads and reactions agree, and give no percentage.
# This limit is ours. It is on the Sources page as m9.force_balance.
FORCE_BALANCE_PERCENT = 1.0
# Stress within this distance outside a bolt clamp is read as the edge of the rigid clamp (HANDOFF section 24).
CLAMP_EDGE_MM = 2.0

A, B = 0.138196601125011, 0.585410196624968
POINTS = np.array([(A, A, A), (B, A, A), (A, B, A), (A, A, B)])      # integration points of a C3D10, each with weight 1/24
MIDSIDES = ((0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3))
# Cards that neither add a force nor tie nodes together in another way than the rigid clamps do.
KNOWN_CARDS = {"HEADING", "INCLUDE", "NODE", "ELEMENT", "NSET", "ELSET", "RIGID BODY", "MATERIAL", "ELASTIC", "PLASTIC",
               "DENSITY", "SOLID SECTION", "BOUNDARY", "STEP", "STATIC", "CLOAD", "NODE PRINT", "EL PRINT", "NODE FILE",
               "EL FILE", "END STEP", "TIME POINTS", "CONTROLS"}


class NotCheckable(ValueError):
    """The saved files do not allow the check. The reason is shown, and nothing is guessed."""


def shape(point: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Values and local gradients of the ten shape functions at one point of the element."""
    corner = np.array([1.0 - point.sum(), *point])
    slope = np.array([[-1.0, -1.0, -1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    values = [*(corner * (2.0 * corner - 1.0)), *(4.0 * corner[i] * corner[j] for i, j in MIDSIDES)]
    slopes = [*((4.0 * corner[i] - 1.0) * slope[i] for i in range(4)),
              *(4.0 * (corner[i] * slope[j] + corner[j] * slope[i]) for i, j in MIDSIDES)]
    return np.array(values), np.array(slopes)


def _numbers(text: str, columns: int) -> np.ndarray:
    """A block of numbers as rows. A line that is cut short or holds text is refused, never skipped."""
    if not text.strip():
        return np.empty((0, columns))
    try:
        found = np.loadtxt(io.StringIO(text), dtype=float, ndmin=2, comments=None)
    except ValueError as error:
        raise NotCheckable("A table in the saved files cannot be read to its end.") from error
    if found.shape[1] != columns:
        raise NotCheckable("A table in the saved files has the wrong number of columns.")
    return found


def _blocks(text: str):
    """Each card of an Abaqus file with its options and its data lines, without comments."""
    for part in re.split(r"(?m)^(?=\*[^*])", text):
        head, _, body = part.partition("\n")
        if not head.startswith("*") or head.startswith("**"):
            continue
        name, *options = [item.strip() for item in head[1:].split(",")]
        yield name.upper(), dict((key.strip().upper(), value.strip()) for key, _, value in
                                 (item.partition("=") for item in options)), re.sub(r"(?m)^\*\*.*\n?", "", body)


@dataclass
class Mesh:
    node_ids: np.ndarray
    xyz: np.ndarray
    element_ids: np.ndarray
    elements: np.ndarray                 # rows of node positions in xyz, not node numbers
    _position: np.ndarray = field(repr=False)

    @classmethod
    def read(cls, path: Path) -> "Mesh":
        nodes = elements = None
        for name, options, body in _blocks(path.read_text(encoding="utf-8", errors="ignore")):
            if name == "NODE":
                nodes = _numbers(body.replace(",", " "), 4)
            elif name == "ELEMENT":
                if options.get("TYPE", "").upper() != "C3D10" or elements is not None:
                    raise NotCheckable("The check reads meshes of one block of C3D10 elements only.")
                elements = _numbers(body.replace(",", " "), 11).astype(np.int64)
        if nodes is None or elements is None or not len(nodes) or not len(elements):
            raise NotCheckable("The mesh file has no nodes or no elements.")
        ids = nodes[:, 0].astype(np.int64)
        position = np.full(max(int(ids.max()), int(elements[:, 1:].max())) + 1, -1, dtype=np.int64)
        position[ids] = np.arange(len(ids))
        rows = position[elements[:, 1:]]
        if (rows < 0).any():
            raise NotCheckable("The mesh file has elements with unknown nodes.")
        return cls(ids, nodes[:, 1:], elements[:, 0], rows, position)

    def mask(self, node_ids) -> np.ndarray:
        """Which mesh nodes are in this list. Numbers outside the mesh, such as reference nodes, are left out."""
        wanted = np.asarray(sorted(node_ids), dtype=np.int64)
        wanted = wanted[(wanted >= 0) & (wanted < len(self._position))]
        found = self._position[wanted] if len(wanted) else wanted
        chosen = np.zeros(len(self.xyz), dtype=bool)
        chosen[found[found >= 0]] = True
        return chosen

    @cached_property
    def slopes(self) -> list[np.ndarray]:
        """For each integration point: global shape-function gradients times the volume that the point stands for."""
        corners, out = self.xyz[self.elements], []
        for point in POINTS:
            local = shape(point)[1]
            jacobian = np.einsum("ni,enj->eij", local, corners)
            volume = np.linalg.det(jacobian)
            if (volume <= 0).any():
                raise NotCheckable("The mesh has an element that is turned inside out.")
            out.append(np.einsum("ni,eji->enj", local, np.linalg.inv(jacobian)) * (volume / 24.0)[:, None, None])
        return out

    @cached_property
    def points(self) -> np.ndarray:
        """Position of every integration point, as (element, point, xyz)."""
        corners = self.xyz[self.elements]
        return np.stack([np.einsum("n,enj->ej", shape(point)[0], corners) for point in POINTS], axis=1)


def stress_table(path: Path, at: float | None = None) -> tuple[np.ndarray, np.ndarray, float]:
    """The last stress table of step 1, or the one saved at the step time ``at``: stresses as (element, point, component), the element numbers and the step time."""
    with path.open("rb") as stream:
        if not path.stat().st_size:
            raise NotCheckable("The solver output file is empty.")
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as text:
            first = end = None
            place = text.find(b"S T E P")
            while place >= 0 and end is None:
                number = int((text[place + 7:place + 40].split() or [b"0"])[0])
                if number == 1 and first is None:
                    first = place
                elif number != 1 and first is not None:
                    end = place
                place = text.find(b"S T E P", place + 7)
            if first is None:
                raise NotCheckable("The solver output has no first load step.")
            end = len(text) if end is None else end
            start = text.rfind(b"stresses (", first, end)
            while at is not None and start >= 0 and float(text[start:text.find(b"\n", start)].split()[-1]) != at:
                start = text.rfind(b"stresses (", first, start)
            if start < 0:
                raise NotCheckable("The solver output has no stresses for the loaded step.")
            line_end = text.find(b"\n", start, end)
            heading = text[start:line_end].decode("ascii", "replace")
            # The table runs from the first row to the next blank line.
            body = text[line_end:end].replace(b"\r", b"").lstrip()
            table = _numbers(body[:body.find(b"\n\n")].decode("ascii", "replace") if b"\n\n" in body
                             else body.decode("ascii", "replace"), 8)
            time = float(heading.split()[-1])
    if not len(table) or len(table) % 4 or not np.isfinite(table).all():
        raise NotCheckable("The saved stresses are incomplete.")
    elements = table[:, 0].reshape(-1, 4)
    if (elements != elements[:, :1]).any() or (table[:, 1].reshape(-1, 4) != [1, 2, 3, 4]).any():
        raise NotCheckable("The saved stresses do not have four points for every element.")
    return table[:, 2:].reshape(-1, 4, 6), elements[:, 0].astype(np.int64), time


def plastic_tables(path: Path) -> list[tuple[np.ndarray, np.ndarray, float]]:
    """Every table of plastic strain in step 1: values as (element, point), the element numbers and the step time.

    A solver that is stopped leaves its last table cut short. That one table is left out, so the level before it is the last.
    """
    data = path.read_bytes().replace(b"\r", b"")
    steps = [place.start() for place in re.finditer(rb"S T E P +\d+", data)]
    end = steps[1] if len(steps) > 1 else len(data)
    heads = [place.start() for place in re.finditer(rb"equivalent plastic strain \(", data[:end])]
    if not steps or not heads:
        raise NotCheckable("The solver output has no plastic strain for the loaded step.")
    found = []
    for start in heads:
        head, _, body = data[start:end].partition(b"\n")
        rows, blank, _ = body.lstrip().partition(b"\n\n")
        if not blank and len(steps) == 1:
            break
        table = _numbers(rows.decode("ascii", "replace"), 3)
        if not len(table) or len(table) % 4 or not np.isfinite(table).all() or (table[:, 1].reshape(-1, 4) != [1, 2, 3, 4]).any():
            raise NotCheckable("The saved plastic strains are incomplete.")
        found.append((table[:, 2].reshape(-1, 4), table[::4, 0].astype(np.int64), float(head.split()[-1])))
    if not found:
        raise NotCheckable("The solver was stopped before it saved one complete table of plastic strain.")
    return found


def last_displacement(path: Path, at: float | None = None) -> list[float] | None:
    """The last printed movement of a reference point in step 1, or the one at the step time ``at``."""
    data = path.read_bytes().replace(b"\r", b"")
    steps = [place.start() for place in re.finditer(rb"S T E P +\d+", data)]
    start = data.rfind(b"displacements (", 0, steps[1] if len(steps) > 1 else len(data))
    while at is not None and start >= 0 and float(data[start:data.find(b"\n", start)].split()[-1]) != at:
        start = data.rfind(b"displacements (", 0, start)
    row = data[start:].partition(b"\n")[2].split(maxsplit=4)[1:4] if start >= 0 else []
    return [float(value) for value in row] if len(row) == 3 else None


def plasticity(mesh_file: Path, dat_path: Path | None, curve_ends_at: float | None, meshes: dict) -> M9Plasticity:
    """The largest plastic strain, its place, and how much of the part has yielded or gone past the end of the steel curve."""
    try:
        if dat_path is None or not mesh_file.is_file():
            raise NotCheckable("The mesh or the solver output is not saved with this run.")
        if mesh_file not in meshes:
            meshes[mesh_file] = Mesh.read(mesh_file)
        mesh = meshes[mesh_file]
        levels = plastic_tables(dat_path)
        strain, elements, time = levels[-1]
        if len(elements) != len(mesh.element_ids) or (elements != mesh.element_ids).any():
            raise NotCheckable("The saved plastic strains do not cover every element of the mesh.")
        stresses, _, _ = stress_table(dat_path, at=time)
    except NotCheckable as error:
        return M9Plasticity(status="NOT_AVAILABLE", reason=str(error))
    corners = mesh.xyz[mesh.elements]
    volume = np.stack([np.linalg.det(np.einsum("ni,enj->eij", shape(point)[1], corners)) / 24.0 for point in POINTS], axis=1)
    place = np.unravel_index(int(strain.argmax()), strain.shape)
    beyond = strain > curve_ends_at if curve_ends_at is not None else None
    peak = float(strain[place])
    first = next((number for number, level in enumerate(levels) if curve_ends_at is not None and level[0].max() > curve_ends_at), None)
    return M9Plasticity(
        status="LOCATED", load_fraction=round(time, 6), max_plastic_strain=peak, curve_ends_at=curve_ends_at,
        element=int(mesh.element_ids[place[0]]) if peak > 0 else None,
        position_mm=[round(float(value), 2) for value in mesh.points[place]] if peak > 0 else None,
        yielded_volume_percent=round(100.0 * float(volume[strain > 0].sum() / volume.sum()), 4),
        beyond_curve_volume_mm3=None if beyond is None else round(float(volume[beyond].sum()), 4),
        beyond_curve_elements=None if beyond is None else int(beyond.any(axis=1).sum()),
        max_von_mises_MPa=round(float(von_mises(stresses).max()), 3), displacement_mm=last_displacement(dat_path, at=time),
        beyond_curve_from=None if first is None else round(levels[first][2], 6),
        within_curve_up_to=None if first is None else round(levels[first - 1][2], 6) if first else 0.0)


def _matching(mesh: Mesh, stresses: np.ndarray, elements: np.ndarray) -> None:
    if len(elements) != len(mesh.element_ids) or (elements != mesh.element_ids).any():
        raise NotCheckable("The saved stresses do not cover every element of the mesh.")


def element_forces(mesh: Mesh, stresses: np.ndarray) -> np.ndarray:
    """Force that the stressed elements put on every node. CalculiX prints the stresses as xx yy zz xy xz yz."""
    forces = np.zeros_like(mesh.xyz)
    nodes = mesh.elements.ravel()
    for number, slopes in enumerate(mesh.slopes):
        tensor = stresses[:, number][:, [0, 3, 4, 3, 1, 5, 4, 5, 2]].reshape(-1, 3, 3)
        part = np.einsum("eij,enj->eni", tensor, slopes)
        for axis in range(3):
            forces[:, axis] += np.bincount(nodes, part[:, :, axis].ravel(), len(mesh.xyz))
    return forces


def von_mises(stresses: np.ndarray) -> np.ndarray:
    x, y, z, xy, xz, yz = np.moveaxis(stresses, -1, 0)
    return np.sqrt(((x - y) ** 2 + (y - z) ** 2 + (z - x) ** 2) / 2.0 + 3.0 * (xy ** 2 + xz ** 2 + yz ** 2))


@dataclass
class Deck:
    """The node sets of one deck that carry its load and its supports."""
    mesh_file: Path
    loaded: set[int]
    fixed: set[int]
    clamped: set[int]
    sets: dict[str, set[int]]
    centres: dict[str, tuple[float, ...]]     # where the reference node of each rigid clamp sits


def read_deck(path: Path) -> Deck:
    if not path.is_file():
        raise NotCheckable("The deck of this case is not saved.")
    sets: dict[str, set[int]] = {}
    bodies, loads, supports, meshes, places = [], [], [], [], {}
    centres: dict[str, tuple[float, ...]] = {}
    steps = 0

    def take(file: Path) -> None:
        nonlocal steps
        for name, options, body in _blocks(file.read_text(encoding="utf-8", errors="ignore")):
            if name not in KNOWN_CARDS:
                raise NotCheckable(f"The deck uses *{name}, which this check does not cover.")
            rows = [[item.strip() for item in line.split(",") if item.strip()] for line in body.splitlines() if line.strip()] \
                if name in {"NODE", "NSET", "RIGID BODY", "BOUNDARY", "CLOAD"} else []
            if name == "INCLUDE":
                included = file.parent / Path(options.get("INPUT", "")).name
                if not included.is_file():
                    raise NotCheckable("A file that the deck includes is not saved.")
                if "_mesh" in included.name:
                    meshes.append(included)
                else:
                    take(included)
            elif name == "NODE":
                places.update({row[0]: tuple(map(float, row[1:4])) for row in rows})
            elif name == "NSET":
                if "GENERATE" in options:
                    raise NotCheckable("The deck uses a generated node set, which this check does not cover.")
                known = sets.setdefault(options["NSET"].upper(), set())
                for item in (item for row in rows for item in row):
                    known |= {int(item)} if item.isdigit() else sets.get(item.upper(), set())
            elif name == "RIGID BODY":
                bodies.append((options["NSET"].upper(), {int(options[key]) for key in ("REF NODE", "ROT NODE") if key in options}))
                centres[options["NSET"].upper()] = places.get(options["REF NODE"])
            elif name == "STEP":
                steps += 1
                if steps == 1 and "NLGEOM" in options:
                    raise NotCheckable("Large-movement case. The stresses belong to the moved shape, which is not saved with them.")
            elif name == "BOUNDARY" and steps <= 1:
                supports.extend(rows)
            elif name == "CLOAD" and steps == 1:
                loads.extend(rows)

    take(path)
    if len(meshes) != 1:
        raise NotCheckable("The deck does not include one mesh file.")

    def nodes_of(name: str) -> set[int]:
        """The mesh nodes behind a node number or a set name. A reference node stands for the nodes of its rigid clamp."""
        direct = {int(name)} if name.isdigit() else sets.get(name.upper(), set())
        return direct.union(*(sets.get(group, set()) for group, references in bodies if references & direct))

    loaded = set().union(*(nodes_of(row[0]) for row in loads if len(row) > 2 and float(row[2])))
    fixed = set().union(*(nodes_of(row[0]) for row in supports))
    if not loaded or not fixed or loaded & fixed:
        raise NotCheckable("The deck does not show separate loaded and fixed nodes.")
    return Deck(meshes[0], loaded, fixed, set().union(*(sets.get(group, set()) for group, _ in bodies)),
                sets, {name: place for name, place in centres.items() if place})


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _round(vector) -> list[float]:
    return [round(float(value), 6) + 0.0 for value in vector]


def balance_of(deck: Deck, mesh: Mesh, stresses: np.ndarray, applied: np.ndarray, digest: str) -> M9ForceBalance:
    """Compare the forces in the loaded clamp, in the supports and in every free node with the applied force."""
    forces = element_forces(mesh, stresses)
    loaded, fixed = mesh.mask(deck.loaded), mesh.mask(deck.fixed)
    free = ~loaded & ~fixed
    # The nodes of an unloaded, unfixed clamp share forces with each other, so only their sum has to vanish.
    single = free & ~mesh.mask(deck.clamped)
    into, out, rest = forces[loaded].sum(axis=0), forces[fixed].sum(axis=0), forces[free].sum(axis=0)
    largest = float(np.linalg.norm(forces[single], axis=1).max()) if single.any() else 0.0
    size = float(np.linalg.norm(applied))
    # The free nodes cancel in the sum whenever the other two agree, so the largest single one is held to the limit too.
    errors = {"loaded": np.linalg.norm(into - applied), "fixed": np.linalg.norm(out + applied),
              "free": max(np.linalg.norm(rest), largest)}
    percent = {name: round(100.0 * float(value) / size, 6) for name, value in errors.items()}
    worst = max(percent, key=percent.get)
    balanced = percent[worst] <= FORCE_BALANCE_PERCENT
    where = {"loaded": "The force in the loaded clamp", "fixed": "The force in the supports", "free": "The force left in free nodes"}
    return M9ForceBalance(
        status="BALANCED" if balanced else "UNBALANCED", applied_N=_round(applied), loaded_N=_round(into), fixed_N=_round(out),
        free_N=_round(rest), largest_free_node_N=round(largest, 6), error_percent=percent, worst_error_percent=percent[worst],
        limit_percent=FORCE_BALANCE_PERCENT, output_sha256=digest,
        reason="" if balanced else f"{where[worst]} is off by {percent[worst]:.2f}% of the applied force, more than the "
                                   f"{FORCE_BALANCE_PERCENT:g}% allowed. The result does not count.")


def applied_force(activity: dict) -> np.ndarray:
    force = np.array(activity.get("force_vector_N") or (0.0, 0.0, 0.0), dtype=float)
    if not np.linalg.norm(force):
        raise NotCheckable("The case has no applied force to compare with.")
    return force


def force_balance(deck_path: Path, dat_path: Path, activity: dict) -> M9ForceBalance:
    """The force balance of one saved case on its own, without a run folder."""
    return CaseOutput(deck_path, dat_path, activity).balance()


@dataclass
class CaseOutput:
    """The saved output of one case. The big files are read once, and the mesh is shared between cases."""
    deck_path: Path
    dat_path: Path | None
    activity: dict
    meshes: dict = field(default_factory=dict)

    @cached_property
    def deck(self) -> Deck:
        return read_deck(self.deck_path)

    @cached_property
    def mesh(self) -> Mesh:
        file = self.deck.mesh_file
        if file not in self.meshes:
            self.meshes[file] = Mesh.read(file)
        return self.meshes[file]

    @cached_property
    def stresses(self) -> np.ndarray:
        if self.dat_path is None or not self.dat_path.is_file():
            raise NotCheckable("The solver output file (.dat) is not saved with this run.")
        stresses, elements, time = stress_table(self.dat_path)
        if abs(time - 1.0) > 1e-6:
            raise NotCheckable(f"The last saved stresses are at step time {time:g}, before the full load.")
        _matching(self.mesh, stresses, elements)
        return stresses

    def balance(self) -> M9ForceBalance:
        if self.activity.get("analysis_type") == "modal":
            return M9ForceBalance(status="NOT_APPLICABLE", reason="A vibration case has no applied force.")
        try:
            applied = applied_force(self.activity)
            self.deck                                   # a case that cannot be checked is refused before the big files are read
            return balance_of(self.deck, self.mesh, self.stresses, applied, sha256(self.dat_path))
        except NotCheckable as error:
            return M9ForceBalance(status="NOT_CHECKED", reason=str(error))

    def checks(self, recorded: float | None, interfaces: list[Interface]) -> tuple[M9ForceBalance, M9PeakStress | None]:
        """Force balance and peak stress, once the file is shown to hold the peak stress that was recorded.

        The file is not tied to its record by hash, so a different peak means that it comes from another solve.
        """
        balance = self.balance()
        if balance.status in {"BALANCED", "UNBALANCED"} and recorded is not None:
            found = float(von_mises(self.stresses).max())
            if abs(found - recorded) > max(0.01, 1e-3 * abs(recorded)):
                return M9ForceBalance(status="NOT_CHECKED", reason=f"The saved output file peaks at {found:.3f} MPa and the record at "
                                                                   f"{recorded:.3f} MPa, so they are not from the same solve."), None
        return balance, self.peak_stress(interfaces)

    def bolt(self, interface: Interface) -> tuple[np.ndarray, np.ndarray]:
        """Centre and axis of one bolt clamp. The axis is square to the flat face that the clamp grips."""
        centre = self.deck.centres.get(f"{interface.set_name}_COUPLED")
        face = self.mesh.xyz[self.mesh.mask(self.deck.sets.get(f"NSET_{interface.clamp_face}".upper(), set()))]
        if centre is None or len(face) < 3:
            raise NotCheckable("The saved deck does not say where its bolt clamps are.")
        spread, axes = np.linalg.svd(face - face.mean(axis=0), full_matrices=False)[1:]
        if spread[2] > 1e-3 * spread[1]:
            raise NotCheckable("A clamp face is not flat, so the bolt axis is not known.")
        return np.array(centre), axes[2]

    def peak_stress(self, interfaces: list[Interface]) -> M9PeakStress:
        """Highest stress anywhere, and highest one clear of every bolt clamp. For reading only: no limit judges it."""
        clamps = [item for item in interfaces if item.clamp_radius_mm and item.clamp_face]
        try:
            if not clamps:
                raise NotCheckable("The project gives no bolt clamps with a radius.")
            self.deck
            values, points = von_mises(self.stresses), self.mesh.points
            bolts = [(item.id, *self.bolt(item), item.clamp_radius_mm) for item in clamps]
        except NotCheckable as error:
            return M9PeakStress(status="NOT_AVAILABLE", reason=str(error))
        clear, distance = np.ones(values.shape, dtype=bool), {}
        for name, centre, axis, radius in bolts:
            offset = points - centre
            radial = np.linalg.norm(offset - (offset @ axis)[..., None] * axis, axis=-1)
            clear &= radial > radius + CLAMP_EDGE_MM
            distance[name] = radius + CLAMP_EDGE_MM

        def highest(allowed: np.ndarray) -> M9StressPoint | None:
            if not allowed.any():
                return None
            place = np.unravel_index(int(np.where(allowed, values, -1.0).argmax()), values.shape)
            return M9StressPoint(von_mises_MPa=round(float(values[place]), 3), element=int(self.mesh.element_ids[place[0]]),
                                 position_mm=[round(float(value), 2) for value in points[place]])
        return M9PeakStress(
            status="LOCATED", anywhere=highest(np.ones(values.shape, dtype=bool)), away_from_bolts=highest(clear),
            left_out_radius_mm=distance,
            reason="The peak at a bolt sits where the rigid clamp ends and depends on the mesh. No limit judges either value here."
                   + ("" if any(probe["unit"] == "MPa" for probe in self.activity.get("acceptance_checks", [])) else
                      " This case has no stress limit, so its stress is not a strength result."))


def mesh_files(run: Path) -> list[Path]:
    return sorted((run / "mesh_check").glob("*.json"))


def meets(value: float, operator: str, limit: float) -> bool:
    return {"<": value < limit, "<=": value <= limit, ">": value > limit, ">=": value >= limit}[operator]


def mesh_check(run: Path, plan: dict, values: list[tuple[str, dict[str, float]]], nodes: int | None, *,
               concept: str | None = None, interfaces: list[Interface] = ()) -> M9MeshCheck:
    """What a repeat on another mesh changed. It never changes a pass or a fail.

    With ``concept`` the kept solver output of each repeat is checked too. A repeat whose forces do not balance gives no value.
    """
    cases = {case["dvp_id"]: case for case in plan.get("cae_load_cases", [])}
    sizes = []
    for path in mesh_files(run):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            changes, checked = [], []
            meshes: dict = {}
            for dvp_id, normal in values:
                case = cases[dvp_id]
                other = saved["cases"].get(case["load_case_id"]) or {}
                if not other.get("completed"):
                    continue
                if concept:
                    stem = path.with_suffix("") / f"{concept}_{case['load_case_id']}"
                    output = CaseOutput(stem.with_name(stem.name + ".inp"), stem.with_name(stem.name + ".dat"), case, meshes)
                    balance, peak = output.checks(other.get("max_von_mises_MPa"), interfaces)
                    checked.append(M9MeshCase(dvp_id=dvp_id, force_balance=balance,
                                              peak_stress=None if balance.status == "NOT_APPLICABLE" else peak))
                    if balance.status == "UNBALANCED":
                        continue
                limits = {item["metric"]: item for item in case.get("acceptance_checks") or []}
                for probe in probes_of(case):
                    value = read_probe(probe, frequencies_hz=other.get("frequencies_hz") or [],
                                       displacement_mm=other.get("displacement_mm"), force_vector_N=case.get("force_vector_N"),
                                       max_von_mises_MPa=other.get("max_von_mises_MPa"))
                    before = normal.get(probe.name)
                    if value is None or not before:
                        continue
                    check = limits.get(probe.name)
                    judged = {"operator": check["operator"], "limit": check["limit"],
                              "meets_limit": meets(value, check["operator"], check["limit"])} if check else {}
                    changes.append(M9MeshChange(dvp_id=dvp_id, metric=probe.name, unit=probe.unit, normal_mesh=before, other_mesh=value,
                                                change_percent=round(100.0 * (value / before - 1.0), 3), **judged))
            sizes.append(M9MeshSize(file=path.relative_to(run).as_posix(), sha256=sha256(path), size_mm=saved["size_mm"],
                                    nodes=saved["nodes"], finer=bool(nodes and saved["nodes"] > nodes), changes=changes, cases=checked))
        except (KeyError, TypeError, ValueError, OSError):
            sizes.append(M9MeshSize(file=path.relative_to(run).as_posix(), sha256=sha256(path), note="This file cannot be read."))
    if any(item.finer and item.changes for item in sizes):
        outside = [f"{change.dvp_id} {change.metric}" for item in sizes if item.finer for change in item.changes
                   if change.meets_limit is False]
        return M9MeshCheck(status="RUN", sizes=sizes, message=(
            "Finer mesh run. The change of each value is listed. It does not change a pass or a fail, and the file is not tied to "
            "the deck by hash." + (f" On the finer mesh this value is outside its limit: {', '.join(outside)}." if outside else "")))
    return M9MeshCheck(status="NOT_RUN", sizes=sizes, message="Finer mesh not run.")
