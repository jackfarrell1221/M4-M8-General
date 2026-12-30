"""Load a project file: one part, its concepts and where its approved inputs are."""

from __future__ import annotations

import hashlib
import json
import re
from copy import copy
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, model_validator

from core.content import FILES, FailureModeFile, ForceRule, LoadCaseFile, VerificationFile, fill, force_vector, pull_vector, read_content
from core.features import Deviation, RuleUse
from core.family import (
    FAMILIES, IDENTITY, ROOT, ConfigError, Control, Family, Limits, Strict, load_family, parse, read_yaml,
)
from schemas.pipeline import ConceptParameters, Interface

PROJECTS = ROOT / "projects"
APPROVED_LINES = "approved_lines.json"   # a run's own copy of the approved lines it used


class ProjectParameter(Limits):
    """Narrow a pack parameter, or declare a text label when choices are given."""
    label: str | None = None
    aliases: tuple[str, ...] = ()
    choices: tuple[str, ...] = ()
    default: str | None = None
    control: Control | None = None


class AssumedCurve(Strict):
    """A steel curve an engineer assumed. No deck and no check reads it, because only approved coupon data can do that."""
    status: Literal["ASSUMPTION"]
    approved_by: str
    source: str
    true_stress_MPa_plastic_strain: tuple[tuple[float, float], ...] = Field(min_length=2)
    beyond_last_point: str    # what may be said about a larger plastic strain. Never a pass

    @model_validator(mode="after")
    def rises(self):
        points = self.true_stress_MPa_plastic_strain
        if points[0][0] <= 0 or points[0][1] != 0:
            raise ValueError("the curve starts at a positive yield stress and zero plastic strain")
        if any(b[0] < a[0] or b[1] <= a[1] for a, b in zip(points, points[1:])):
            raise ValueError("stress must not fall and plastic strain must rise from point to point")
        return self

    @property
    def largest_plastic_strain(self) -> float:
        return self.true_stress_MPa_plastic_strain[-1][1]


class PublishedCurve(AssumedCurve):
    """A curve from someone else's published tensile test. Decks use it only when a run asks for it, and it never gives a pass."""
    status: Literal["PUBLISHED_TEST"]
    processing: tuple[str, ...] = Field(min_length=1)    # what was changed or added to the published numbers
    saved_load_levels: dict[str, tuple[float, ...]] = {}  # by load case: shares of the load at which stresses are saved

    @model_validator(mode="after")
    def levels_rise_to_the_full_load(self):
        for case, levels in self.saved_load_levels.items():
            if not levels or levels[0] <= 0 or levels[-1] != 1.0 or any(b <= a for a, b in zip(levels, levels[1:])):
                raise ValueError(f"the saved load levels of {case} must rise and end at the full load, 1.0")
        return self


class Material(Strict):
    source: str       # path to the material block in the requirements file
    deck_name: str    # material name written in the solver decks
    assumed_curve: AssumedCurve | None = None
    published_curve: PublishedCurve | None = None


class Support(Strict):
    columns: tuple[int, int]
    label: str


class LoadPath(Strict):
    case: str
    force: str
    envelope: str
    load_at: tuple[float, float]
    supports: tuple[Support, ...] = Field(min_length=1)


class CadReview(Strict):
    locating_features: tuple[str, ...] = ()
    missing_locators: str | None = None
    locators_required: bool = False
    draft_locators: str | None = None
    open_items: tuple[str, ...] = ()


class Envelope(Strict):
    """Largest X, Y and Z size. ``limit_by`` picks another limit from a text parameter such as a position."""
    requirement: str
    limit: str
    place: str | None = None
    limit_by: dict[str, dict[str, str]] = {}


class WeldNut(Strict):
    """Size of the weld nut at one hole. Its corners are taken to point at the nearest edge."""
    across_flats_mm: float = Field(gt=0.0)

    @property
    def corner_radius_mm(self) -> float:
        return self.across_flats_mm / 3 ** 0.5


class Dfm(Strict):
    thickness_requirement: str
    envelope: Envelope
    mass_requirement: str
    mass_basis: str = ""
    weld_nuts: dict[str, WeldNut] = {}   # by the tag of the hole
    rules: dict[str, RuleUse]
    deviations: tuple[Deviation, ...] = ()

    @model_validator(mode="after")
    def deviations_name_a_used_rule(self):
        keys = [(item.concept, item.rule) for item in self.deviations]
        if len(set(keys)) != len(keys):
            raise ValueError("a concept has two deviations from one rule")
        if unknown := sorted({item.rule for item in self.deviations} - self.rules.keys()):
            raise ValueError(f"a deviation names the rule '{unknown[0]}', which the project does not use")
        return self


class WrongPart(Strict):
    """The holes that decide whether the mirror-image part can be fitted by mistake."""
    requirement: str
    common_part: str                         # the requirement that allows one part for both sides
    holes: tuple[str, ...] = Field(min_length=2)
    allowance_mm: float = Field(gt=0.0)      # play between a hole and its bolt or pin


class HolePosition(Strict):
    """A hole whose place depends on the angle of a bend."""
    requirement: str
    hole: str
    datum: str
    zone_dia_mm: str                         # path in the requirements file
    bend_tolerance_deg: float = Field(gt=0.0)
    cpk: float = Field(gt=0.0)
    note: str = ""


class Production(Strict):
    """Checks of the whole part against its production route and assembly."""
    one_sheet: str                           # the requirement that asks for one pressed sheet
    wrong_part: WrongPart
    hole_position: HolePosition
    little_room_mm: float = Field(ge=0.0)    # a forming rule met with less room than this is named
    open_items: tuple[str, ...] = ()


class ScreeningLimit(Strict):
    """One structural screen. A metric without a limit is reported, not judged."""
    name: str
    metric: Literal["stress", "stiffness_z", "stiffness_x", "first_mode"]
    operator: Literal["<", "<=", ">="]
    limit: str
    unit: str


Criterion = Literal["mass", "stress", "stiffness", "modal"]


class MarginScoring(Strict):
    """Points for how far a concept is inside each limit, and weights from an order of importance."""
    full_margin: float = Field(gt=0.0, lt=1.0)      # full points this far inside a limit, as a share of the limit
    order: tuple[tuple[Criterion, ...], ...]        # most important first. Criteria in one group count the same
    decided_by: str | None = None                   # the engineer who set the order

    @model_validator(mode="after")
    def each_criterion_once(self):
        names = [name for group in self.order for name in group]
        if not names or len(set(names)) != len(names):
            raise ValueError("the order of importance needs each criterion once")
        return self

    def weights(self) -> dict[str, float]:
        """Compare every pair: 1 for the more important, a half for equal. Each criterion also ties with itself, so
        that the least important one keeps a small weight."""
        place = {name: i for i, group in enumerate(self.order) for name in group}
        points = {name: sum(1.0 if place[name] < place[other] else 0.5 if place[name] == place[other] else 0.0
                            for other in place) for name in place}
        return {name: value / sum(points.values()) for name, value in points.items()}


class SheetEnds(Strict):
    """The thinnest and thickest sheet a mill may deliver, and what the finished part carries beyond the sheet."""
    requirement: str
    plus_minus_mm: dict[float, float]         # by nominal thickness, both ways. A thickness that is not listed is not checked
    added_mass_g: float = Field(default=0.0, ge=0.0)
    added_mass_note: str = ""

    def tolerance(self, thickness_mm: float) -> float | None:
        return next((value for size, value in self.plus_minus_mm.items() if abs(size - thickness_mm) < 1e-9), None)


class FatigueCycle(Strict):
    """A repeated load on the loaded interface. Each path gives the lowest and the highest force."""
    requirement: str
    vertical_N: str
    fore_aft_N: str


class Screening(Strict):
    model: str
    mass_limit: str
    stress_case: str
    checks: tuple[ScreeningLimit, ...]
    method_note: str
    scoring: MarginScoring | None = None      # without it, the weights and points of the model apply
    sheet_ends: SheetEnds | None = None       # a run then also screens the thinnest and thickest sheet
    fatigue_cycle: FatigueCycle | None = None # reported for information, never judged


class CarriedMass(Strict):
    """A lumped mass held by one loaded interface, placed by its offset or by its absolute height."""
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    interface: str
    mass_kg: str
    share: float = Field(default=1.0, gt=0.0, le=1.0)
    offset_mm: str | None = None
    height_mm: str | None = None
    attach_note: str = "Carried mass is attached at its centre of mass to the loaded interface"
    lump_note: str = "Lumped carried mass"

    @model_validator(mode="after")
    def one_position(self):
        if (self.offset_mm is None) == (self.height_mm is None):
            raise ValueError("give either offset_mm or height_mm")
        return self

    @property
    def set_name(self) -> str:
        return f"NSET_{self.id.upper()}_CG"


class DeckText(Strict):
    """Comments and optional output written in every deck of the project."""
    thickness_note: str = "CAD thickness; minimum manufacturing tolerance still requires evidence"
    coupling_note: str = "Rigid-body couplings (clamped region, REF NODE + ROT NODE)"
    material_note: str = "Material"
    print_reactions: bool = False


class Washer(Strict):
    """A plain round washer under a bolt head. The tool for that bolt starts on top of it."""
    width_mm: float = Field(gt=0.0)
    thickness_mm: float = Field(gt=0.0)

    @property
    def text(self) -> str:
        return f"{self.width_mm:g} x {self.thickness_mm:g} mm washer"


class ConceptAssumption(Strict):
    """Something that is taken as true for one concept only. It is shown with the concept and on the Sources page."""
    concept: str
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    module: Literal["M4", "M5", "M6", "M7", "M8", "M12"]
    name: str
    value: str
    chosen_by: str
    reason: str
    open_risks: str
    clamp_radius_mm: dict[str, float] = {}      # by interface: replaces the project's clamp radius for this concept
    washer: dict[str, Washer] = {}              # by interface: only M12 reads it, and no simulation does

    @property
    def item_id(self) -> str:
        return f"assumption.{self.id}.{self.concept}"

    @property
    def text(self) -> str:
        return f"ASSUMPTION, {self.chosen_by}, not from the RFQ: {self.name}: {self.value}. {self.reason} Open: {self.open_risks}"


class SavedReference(Strict):
    """Inputs as they were when the results in baseline/ were saved. Only a check of the software uses them."""
    reference_concept: str = ""
    clamp_radius_mm: dict[str, float] = {}
    load_cases: dict[str, dict] = {}
    tests: dict[str, dict] = {}
    leave_out_rules: tuple[str, ...] = ()
    leave_out_modes: tuple[str, ...] = ()
    modes: dict[str, dict] = {}
    leave_out_concepts: tuple[str, ...] = ()


class LocatingText(Strict):
    label: str
    draft_note: str = ""


class WorkbenchText(Strict):
    """Words the workbench shows for this part. Nothing here is a limit or a result."""
    mass_label: str = "CAD mass / limit"
    cases_title: str = "CAE cases"
    load_path_label: str = "sizing load"
    locating: LocatingText | None = None
    case_notes: dict[str, str] = {}        # DVP ID to the criterion text shown in its place
    joint_labels: dict[str, str] = {}
    assembly_confirmation: str = "I reviewed the geometry, material, joints, fixture and measurement reference."
    assistant_facts: tuple[str, ...] = ()  # paths of requirements the assistant is given


class WordedRequirement(Strict):
    """One requirement as its source document states it."""
    section: int
    text: str
    source_tags: tuple[str, ...]
    methods: tuple[str, ...]
    priority: str

    @property
    def assumption_ids(self) -> list[str]:
        return sorted(set(re.findall(r"\bA\d+\b", self.text)))


class WordedAssumption(Strict):
    topic: str
    value: str
    basis: str


class RequirementWording(Strict):
    """Text copied from the requirements document. The numbers a run uses stay in the requirements file."""
    document_id: str
    revision: str
    document: str
    document_sha256: str
    note: str = ""
    requirements: dict[str, WordedRequirement]
    assumptions: dict[str, WordedAssumption]


class ProjectFile(Strict):
    id: str
    name: str
    family: str
    family_version: str
    requirements: str
    requirement_wording: str | None = None   # the source document's own text, shown and never used as an input
    cae_sop: str
    concept_group: str
    test_only: bool = False                  # an invented part that only tests the software; the workbench does not offer it
    data_policy: Literal["local_only", "cloud_allowed"] = "local_only"   # where part data may be sent
    material: Material
    parameters: dict[str, ProjectParameter] = Field(default_factory=dict)
    load_path: LoadPath
    dfm: Dfm
    cad_review: CadReview = CadReview()
    production: Production | None = None
    k_factor: str | None = None   # path in the requirements file, for the flat pattern of a described sheet
    interfaces: tuple[Interface, ...]
    carried_mass: CarriedMass | None = None
    deck: DeckText = DeckText()
    screening: Screening
    workbench: WorkbenchText = WorkbenchText()
    reference_concept: str
    concept_assumptions: tuple[ConceptAssumption, ...] = ()
    saved_reference: SavedReference = SavedReference()
    concepts: tuple[dict, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def reference_is_a_concept(self):
        ids = [item.get("concept_id") for item in self.concepts]
        if len(set(ids)) != len(ids):
            raise ValueError("two concepts have the same concept_id")
        if unknown := [item.concept for item in self.dfm.deviations if item.concept not in ids]:
            raise ValueError(f"a deviation names the concept '{unknown[0]}', which is not in the concept list")
        if unknown := [item.concept for item in self.concept_assumptions if item.concept not in ids]:
            raise ValueError(f"an assumption names the concept '{unknown[0]}', which is not in the concept list")
        if repeated := [item.item_id for i, item in enumerate(self.concept_assumptions)
                        if item.item_id in [other.item_id for other in self.concept_assumptions[:i]]]:
            raise ValueError(f"two assumptions have the ID '{repeated[0]}'")
        clamped = {item.id for item in self.interfaces if item.clamp_radius_mm}
        for item in self.concept_assumptions:
            if unknown := sorted(name for name, radius in item.clamp_radius_mm.items() if name not in clamped or radius <= 0.0):
                raise ValueError(f"{item.item_id}: '{unknown[0]}' is not a clamped interface with a radius above 0")
        for item in self.concept_assumptions:
            radii = {name: radius for other in self.concept_assumptions if other.concept == item.concept
                     for name, radius in other.clamp_radius_mm.items()}
            for name, washer in item.washer.items():
                if name not in clamped:
                    raise ValueError(f"{item.item_id}: '{name}' is not a clamped interface")
                if washer.width_mm < 2.0 * radii.get(name, 0.0):
                    raise ValueError(f"{item.item_id}: the washer at '{name}' is narrower than its assumed clamp")
        if self.reference_concept not in ids:
            raise ValueError(f"reference_concept '{self.reference_concept}' is not in the concept list")
        return self

    @model_validator(mode="after")
    def interfaces_are_consistent(self):
        ids = [item.id for item in self.interfaces]
        if repeated := sorted({item for item in ids if ids.count(item) > 1}):
            raise ValueError(f"two interfaces have the ID '{repeated[0]}'")
        for role in ("fixed", "loaded"):
            if not any(item.role == role for item in self.interfaces):
                raise ValueError(f"no {role} interface is declared")
        for item in self.interfaces:
            if (item.role == "contact") != (item.bears_along is not None):
                raise ValueError(f"interface '{item.id}': bears_along belongs to contact interfaces, and each needs one")
            if item.cases and item.role != "contact":
                raise ValueError(f"interface '{item.id}': only a contact interface is switched per case")
        if self.carried_mass and self.carried_mass.interface not in [
                item.id for item in self.interfaces if item.role == "loaded"]:
            raise ValueError(f"carried_mass is held by '{self.carried_mass.interface}', which is not a loaded interface")
        return self


class Project:
    """A validated project with its family pack and approved inputs."""

    def __init__(self, path: Path, families: Path = FAMILIES):
        self.path, self.folder = path, path.parent
        self.spec: ProjectFile = parse(ProjectFile, read_yaml(path), path)
        self.id = self.spec.id
        self.family: Family = load_family(self.spec.family, families)
        if self.family.spec.version != self.spec.family_version:
            raise ConfigError(f"{path}: written for {self.family.id} {self.spec.family_version}, "
                              f"but the installed pack is {self.family.spec.version}.")
        unknown = [name for name, item in self.spec.parameters.items()
                   if not item.choices and name not in self.family.spec.parameters]
        if unknown:
            raise ConfigError(f"{path}: parameters.{unknown[0]}: family {self.family.id} has no such parameter.")
        for item in self.spec.interfaces:
            joint = self.family.interface_rules.joints.get(item.joint)
            if joint is None:
                raise ConfigError(f"{path}: interface '{item.id}': family {self.family.id} has no joint '{item.joint}'.")
            if joint.clamp != (item.clamp_radius_mm is not None and item.clamp_face is not None):
                raise ConfigError(f"{path}: interface '{item.id}': joint '{item.joint}' "
                                  f"{'needs' if joint.clamp else 'does not use'} clamp_face and clamp_radius_mm.")
        for name, use in self.spec.dfm.rules.items():
            if name not in self.family.rules:
                raise ConfigError(f"{path}: family {self.family.id} has no forming rule '{name}'.")
            if not use.limit and not self.family.rules[name].default:
                raise ConfigError(f"{path}: forming rule '{name}' needs a limit from this project.")
        for file in (self.requirements_path, self.sop_path):
            if not file.is_file():
                raise ConfigError(f"{path}: file not found: {file}")
        self.approved, self.approved_bytes, self.approved_source, self.approved_tests = None, b"", None, ()
        self.saved_inputs = False
        self.published_steel = False
        self.wording = self._read_wording()
        self.failure_modes, self.load_cases, self.verification = (
            read_content(name, self.folder, self.family.folder) for name in FILES)

    def _read_wording(self) -> RequirementWording | None:
        """Read the document's wording, and refuse it if it disagrees with the requirements file."""
        if not self.spec.requirement_wording:
            return None
        path = ROOT / self.spec.requirement_wording
        if not path.is_file():
            raise ConfigError(f"{self.path}: file not found: {path}")
        wording = parse(RequirementWording, json.loads(path.read_text(encoding="utf-8")), path)
        for key in ("document_id", "revision"):
            if getattr(wording, key) != self.requirements[key]:
                raise ConfigError(f"{path}: {key} differs from {self.spec.requirements}.")
        for req_id, item in self.requirements["requirements"].items():
            worded = wording.requirements.get(req_id)
            if worded is None:
                raise ConfigError(f"{path}: {req_id} has no wording.")
            for key in ("section", "source_tags", "methods", "priority", "assumption_ids"):
                mine, theirs = getattr(worded, key), item[key]
                if (sorted(mine) != sorted(theirs)) if isinstance(theirs, list) else (mine != theirs):
                    raise ConfigError(f"{path}: {req_id} {key} differs from {self.spec.requirements}.")
        return wording

    @property
    def requirements_path(self) -> Path:
        return ROOT / self.spec.requirements

    @property
    def sop_path(self) -> Path:
        return ROOT / self.spec.cae_sop

    @cached_property
    def requirements(self) -> dict:
        return json.loads(self.requirements_path.read_text(encoding="utf-8"))

    @cached_property
    def sop(self) -> dict:
        return yaml.safe_load(self.sop_path.read_text(encoding="utf-8"))

    def lookup(self, path: str):
        """Read one value from the requirements file by its dotted path."""
        value = self.requirements
        for key in path.split("."):
            if isinstance(value, list):
                value = {item.get("id"): item for item in value if isinstance(item, dict)}
            if not isinstance(value, dict) or key not in value:
                raise ConfigError(f"{self.spec.requirements} has no value at '{path}'.")
            value = value[key]
        return value

    @property
    def material(self) -> dict:
        return self.lookup(self.spec.material.source)

    @property
    def screening_model(self) -> dict:
        return self.lookup(self.spec.screening.model)

    def load_case(self, case_id: str) -> dict:
        for case in self.requirements["load_cases"]:
            if case["id"] == case_id:
                return case
        raise ConfigError(f"{self.spec.requirements} has no load case '{case_id}'.")

    @property
    def mass_limit_g(self) -> float:
        return float(self.lookup(self.spec.screening.mass_limit))

    def rule_source(self, name: str):
        """The project's own limit for a forming rule, or None to use the pack's."""
        path = self.spec.dfm.rules[name].limit
        return self.lookup(path) if path else None

    def envelope(self, params) -> tuple[str, list[float]]:
        """Name and size of the space this concept must fit in."""
        spec, place, path = self.spec.dfm.envelope, self.spec.dfm.envelope.place, self.spec.dfm.envelope.limit
        for key, choices in spec.limit_by.items():
            place = getattr(params, key)
            path = choices.get(place, path)
        return place or "envelope", self.lookup(path)

    def fill(self, text: str, **extra) -> str:
        """Fill the fields of a text from the requirements file, or from a named object such as concept."""
        def value_of(path: str):
            first, _, rest = path.partition(".")
            if first not in extra:
                return self.lookup(path)
            if rest not in extra[first]:
                raise ConfigError(f"{self.path}: '{path}' is not a declared field.")
            return extra[first][rest]
        return fill(text, value_of)

    def requirement_ids(self, source) -> list[str]:
        """Requirement IDs given directly, or by paths to lists of them."""
        result = []
        for item in [source] if isinstance(source, str) else source:
            result += self.lookup(item) if "." in item else [item]
        return result

    def case_force(self, case) -> tuple[float, float, float]:
        return force_vector(case.force, self, case.load_case_id)

    def load_path_force(self) -> tuple[float, float, float]:
        """The load drawn in the load path: the angled pull if this case has one, or the stated vector."""
        setup = self.spec.load_path
        for case in self.load_cases.cases:
            if case.load_case_id == setup.case and isinstance(case.force, ForceRule) and case.force.pull:
                return pull_vector(case.force.pull, self)
        return tuple(float(value) for value in self.load_case(setup.case)[setup.force])

    def interfaces(self, *roles: str) -> list[Interface]:
        return [item for item in self.spec.interfaces if not roles or item.role in roles]

    @property
    def coupled(self) -> list[Interface]:
        """Interfaces that get a rigid coupling, fixed ones first. This order numbers the reference nodes."""
        return self.interfaces("fixed") + self.interfaces("loaded")

    def mass_position(self, interface_centre) -> tuple[float, float, float]:
        """Centre of the carried mass, from its interface centre in this concept's geometry."""
        mass = self.spec.carried_mass
        x, y, z = interface_centre
        if mass.height_mm:
            return x, y, float(self.lookup(mass.height_mm))
        dx, dy, dz = self.lookup(mass.offset_mm)
        return x + dx, y + dy, z + dz

    def carried_mass_tonne(self) -> float:
        mass = self.spec.carried_mass
        return float(self.lookup(mass.mass_kg)) * mass.share / 1000.0

    def case_moment_Nm(self, case: dict) -> tuple[float, float, float]:
        """Moment about the loaded interface: the stated one, plus force times offset for a load at the carried mass."""
        moment = [float(value) for value in case.get("moment_vector_Nm", (0.0, 0.0, 0.0))]
        place = case.get("applied_at", "interface")
        if place == "interface":
            return tuple(moment)
        mass = self.spec.carried_mass
        if place != "carried_mass" or mass is None or mass.offset_mm is None:
            raise ConfigError(f"Load case '{case['id']}': applied_at '{place}' needs a carried mass with offset_mm.")
        x, y, z = self.lookup(mass.offset_mm)
        fx, fy, fz = case["force_vector_N"]
        arm = (y * fz - z * fy, z * fx - x * fz, x * fy - y * fx)
        return tuple(value + extra / 1000.0 for value, extra in zip(moment, arm))

    def concept(self, values: dict) -> ConceptParameters:
        """Check one concept against the pack and this project's tighter limits."""
        missing = [key for key in IDENTITY if not values.get(key)]
        if missing:
            raise ConfigError(f"Concept is missing {', '.join(missing)}.")
        labels = {name: item for name, item in self.spec.parameters.items() if item.choices}
        text = {}
        for name, item in labels.items():
            text[name] = values.get(name, item.default)
            if text[name] not in item.choices:
                raise ConfigError(f"{name} = {text[name]!r} is not one of {', '.join(item.choices)}.")
        numbers = {key: value for key, value in values.items() if key not in IDENTITY and key not in labels}
        checked = self.family.check(values["template_name"], numbers,
                                    {name: item for name, item in self.spec.parameters.items() if not item.choices})
        return ConceptParameters(**{key: values[key] for key in IDENTITY}, **text, **checked)

    def concepts(self) -> list[ConceptParameters]:
        return [self.concept(item) for item in self.spec.concepts]

    def reference_concept(self) -> ConceptParameters:
        return next(item for item in self.concepts() if item.concept_id == self.spec.reference_concept)

    def deviation(self, concept_id: str, rule: str) -> Deviation | None:
        """The stated deviation of this concept from one rule. A copy in another sheet thickness keeps it."""
        return next((item for item in self.spec.dfm.deviations
                     if item.rule == rule and concept_id.split("_at_")[0] == item.concept), None)

    def assumptions_of(self, concept_id: str) -> list[ConceptAssumption]:
        """What is assumed for this concept. A copy in another thickness, or an M10 shape of it, starts with its name."""
        names = {item["concept_id"] for item in self.spec.concepts}
        base = concept_id if concept_id in names else max(
            (name for name in names if concept_id.startswith(name + "_")), key=len, default=None)
        return [item for item in self.spec.concept_assumptions if item.concept == base]

    def washer_at(self, concept_id: str, hole: str) -> Washer | None:
        """The washer that is assumed for this concept at the bolt through ``hole``."""
        names = {item.id for item in self.spec.interfaces if item.region_tag == hole}
        return next((washer for item in self.assumptions_of(concept_id) for name, washer in item.washer.items()
                     if name in names), None)

    def for_concept(self, concept_id: str) -> Project:
        """This project with the clamp radii that are assumed for one concept. Call it on the project as loaded."""
        radii = {name: radius for item in self.assumptions_of(concept_id) for name, radius in item.clamp_radius_mm.items()}
        if not radii:
            return self
        other = copy(self)
        other.spec = self.spec.model_copy(update={"interfaces": tuple(
            item.model_copy(update={"clamp_radius_mm": radii[item.id]}) if item.id in radii else item
            for item in self.spec.interfaces)})
        return other

    def without_locator_gate(self) -> Project:
        """This project with missing locating features as a warning. Only for rebuilding results saved before the gate."""
        other = copy(self)
        review = self.spec.cad_review.model_copy(update={"locators_required": False})
        other.spec = self.spec.model_copy(update={"cad_review": review})
        return other

    def with_saved_inputs(self) -> Project:
        """This project with the inputs of the saved references. Only for checking the software against them."""
        other, old = copy(self), self.spec.saved_reference
        other.saved_inputs = True
        dfm = self.spec.dfm
        other.spec = self.spec.model_copy(update={
            "reference_concept": old.reference_concept or self.spec.reference_concept,
            "concept_assumptions": (),
            "production": None,    # these checks came after the references were saved, and so did the margin scoring
            "screening": self.spec.screening.model_copy(update={"scoring": None, "sheet_ends": None, "fatigue_cycle": None}),
            "interfaces": tuple(item.model_copy(update={"clamp_radius_mm": old.clamp_radius_mm[item.id]})
                                if item.id in old.clamp_radius_mm else item for item in self.spec.interfaces),
            "dfm": dfm.model_copy(update={"rules": {k: v for k, v in dfm.rules.items() if k not in old.leave_out_rules}}),
            "concepts": tuple(item for item in self.spec.concepts if item["concept_id"] not in old.leave_out_concepts)})
        other.load_cases = parse(LoadCaseFile, {
            "must_be_planned": self.load_cases.must_be_planned,
            "cases": [{**case.model_dump(), **old.load_cases.get(case.load_case_id, {})} for case in self.load_cases.cases],
        }, self.path)
        other.verification = parse(VerificationFile, {**self.verification.model_dump(), "tests": [
            {**test.model_dump(), **old.tests.get(test.dvp_id, {})} for test in self.verification.tests]}, self.path)
        other.failure_modes = parse(FailureModeFile, {"modes": [
            {**item.model_dump(), **old.modes.get(item.item_id, {})} for item in self.failure_modes.modes
            if item.item_id not in old.leave_out_modes]}, self.path)
        return other

    def with_published_steel(self) -> Project:
        """This project with its published tensile test in the decks that can yield. Their results are indicative only."""
        if self.spec.material.published_curve is None:
            raise ConfigError(f"{self.spec.id} has no published steel curve.")
        other = copy(self)
        other.published_steel = True
        return other

    def with_approved(self, path: Path, *, sha256: str | None = None) -> Project:
        """This project with the drafted lines an engineer approved, after its own rows.

        Every line is checked against today's sources. A saved run passes the hash it recorded instead, so that it
        reopens with exactly the lines it used.
        """
        from modules.agents import approved

        if self.approved:
            raise ConfigError("Approved lines are already loaded.")
        content = Path(path).read_bytes()
        if sha256 and hashlib.sha256(content).hexdigest() != sha256:
            raise ConfigError(f"{path} changed since this run was made.")
        file = approved.read_approved(content, self)
        if not sha256:
            approved.confirm(file, approved.book_of_part(file.part, self))
        other = copy(self)
        other.approved, other.approved_bytes, other.approved_source = file, content, Path(path)
        other.failure_modes = self.failure_modes.model_copy(
            update={"modes": (*self.failure_modes.modes, *approved.failure_modes(file))})
        other.approved_tests = approved.planned_tests(file)
        return other

    @cached_property
    def aliases(self) -> dict[str, tuple[str, ...]]:
        """Words for each dimension, in match order."""
        return {name: words + (self.spec.parameters[name].aliases if name in self.spec.parameters else ())
                for name, words in self.family.spec.aliases.items()}

    def input_files(self) -> list[Path]:
        """Every data file that decides a run's inputs."""
        own = sorted(path for path in self.folder.iterdir() if path.suffix in {".yaml", ".json"})
        wording = [ROOT / self.spec.requirement_wording] if self.spec.requirement_wording else []
        return [self.requirements_path, self.sop_path, *own, *(path for path in wording if path.resolve() not in
                                                               {item.resolve() for item in own}),
                *(path for path in self.family.files() if path.suffix == ".yaml")]


def run_project(run: Path) -> Project:
    """Load the project that made a run. Runs saved before projects existed belong to the default one."""
    try:
        saved = json.loads((run / "run_manifest.json").read_text(encoding="utf-8")).get("project")
    except (OSError, ValueError):
        saved = None
    if not saved:
        return load_project()
    project = load_project(ROOT / saved["file"] if saved.get("file") else saved["id"])
    if saved.get("saved_inputs"):
        project = project.with_saved_inputs()
    if saved.get("published_steel"):
        project = project.with_published_steel()
    if lines := saved.get("approved_lines"):
        return project.with_approved(run / lines["file"], sha256=lines["sha256"])
    return project


def available_projects(root: Path = PROJECTS) -> tuple[list[Project], dict[str, str]]:
    """The projects that load, and the reason for each folder that does not."""
    projects, problems = [], {}
    for path in sorted(root.glob("*/project.yaml")):
        try:
            project = load_project(path)
            if project.id != path.parent.name:
                raise ConfigError(f"{path}: id is '{project.id}', but the folder is '{path.parent.name}'. Make them the same.")
            projects.append(project)
        except (ValueError, OSError) as exc:
            problems[path.parent.name] = str(exc)
    return projects, problems


def offered_projects() -> tuple[list[Project], dict[str, str]]:
    """The projects the workbench offers: all that load, without the ones that only test the software."""
    projects, problems = available_projects()
    return [project for project in projects if not project.spec.test_only], problems


def source_files() -> list[Path]:
    """Every code file that can change a run."""
    folders = ("core", "families", "modules", "schemas", "workbench")
    return [ROOT / "orchestrator.py", ROOT / "app.py", ROOT / "pyproject.toml",
            *sorted(path for folder in folders for path in (ROOT / folder).rglob("*.py"))]


@lru_cache(maxsize=None)
def _load(path: Path, families: Path) -> Project:
    return Project(path, families)


def load_project(path: Path | str | None = None, *, families: Path = FAMILIES) -> Project:
    """Load a project by file, folder or ID. With no path, load the default project."""
    if path is None:
        default = read_yaml(PROJECTS / "default.yaml")
        if set(default) != {"project"}:
            raise ConfigError(f"{PROJECTS / 'default.yaml'} must hold only 'project'.")
        path = str(default["project"])
    if isinstance(path, str) and not path.endswith(".yaml") and (PROJECTS / path).is_dir():
        path = PROJECTS / path
    path = Path(path)
    if path.is_dir():
        path = path / "project.yaml"
    if not path.is_file():
        raise ConfigError(f"Project file not found: {path}")
    return _load(path.resolve(), families)
