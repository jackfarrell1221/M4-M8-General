"""Load a project file: one part, its concepts and where its approved inputs are."""

from __future__ import annotations

import json
from functools import cached_property, lru_cache
from pathlib import Path

import yaml
from pydantic import Field, model_validator

from core.family import (
    FAMILIES, IDENTITY, ROOT, ConfigError, Control, Family, Limits, Strict, load_family, parse, read_yaml,
)
from schemas.pipeline import ConceptParameters

PROJECTS = ROOT / "projects"


class ProjectParameter(Limits):
    """Narrow a pack parameter, or declare a text label when choices are given."""
    label: str | None = None
    aliases: tuple[str, ...] = ()
    choices: tuple[str, ...] = ()
    default: str | None = None
    control: Control | None = None


class Material(Strict):
    source: str       # path to the material block in the requirements file
    deck_name: str    # material name written in the solver decks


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
    draft_locators: str | None = None
    open_items: tuple[str, ...] = ()


class Screening(Strict):
    model: str


class ProjectFile(Strict):
    id: str
    name: str
    family: str
    family_version: str
    requirements: str
    cae_sop: str
    concept_group: str
    material: Material
    parameters: dict[str, ProjectParameter] = Field(default_factory=dict)
    load_path: LoadPath
    cad_review: CadReview = CadReview()
    screening: Screening
    reference_concept: str
    concepts: tuple[dict, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def reference_is_a_concept(self):
        ids = [item.get("concept_id") for item in self.concepts]
        if len(set(ids)) != len(ids):
            raise ValueError("two concepts have the same concept_id")
        if self.reference_concept not in ids:
            raise ValueError(f"reference_concept '{self.reference_concept}' is not in the concept list")
        return self


class Project:
    """A validated project with its family pack and approved inputs."""

    def __init__(self, path: Path, families: Path = FAMILIES):
        self.path = path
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
        for file in (self.requirements_path, self.sop_path):
            if not file.is_file():
                raise ConfigError(f"{path}: file not found: {file}")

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

    @cached_property
    def aliases(self) -> dict[str, tuple[str, ...]]:
        """Words for each dimension, in match order."""
        return {name: words + (self.spec.parameters[name].aliases if name in self.spec.parameters else ())
                for name, words in self.family.spec.aliases.items()}

    def input_files(self) -> list[Path]:
        """Every data file that decides a run's inputs."""
        own = sorted(path for path in self.path.parent.iterdir() if path.suffix in {".yaml", ".json"})
        return [self.requirements_path, self.sop_path, *own,
                *(path for path in self.family.files() if path.suffix == ".yaml")]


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
