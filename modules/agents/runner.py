"""Run one agent role over the requirements in small groups, check every line, and keep a record of each step."""

from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from core.content import FeatureKind
from core.family import Strict, parse, read_yaml
from core.project import Project
from modules.agents.checks import Finding, Label, check_coverage, check_duplicates, check_line, label
from modules.agents.draft import DfmeaLine, NoFailureMode
from modules.agents.model_client import ModelReply, ModelUnavailable, ask_json
from modules.agents.sources import SourceBook

ROLES = Path(__file__).resolve().parent / "roles"
MAX_RETRIES = 2
STATEMENTS = ("function", "failure_mode", "failure_effect", "failure_cause", "prevention", "detection")


class Role(Strict):
    id: str
    version: int
    batch_size: int = Field(ge=1, le=8)
    max_tokens: int
    temperature: float = Field(ge=0.0, le=1.0)
    instructions: str
    retry: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256((self.instructions + self.retry).encode("utf-8")).hexdigest()


def load_role(name: str) -> Role:
    path = ROLES / f"{name}.yaml"
    return parse(Role, read_yaml(path), path)


class DraftedLine(Strict):
    """A line with what the checks said. ``attempts`` counts the replies it took."""
    line: DfmeaLine
    label: Label
    findings: tuple[Finding, ...]
    attempts: int


class DraftFile(Strict):
    """One draft. ``INCOMPLETE`` means the model stopped before every requirement was asked about."""
    schema_name: Literal["vaiper.ai_draft"] = "vaiper.ai_draft"
    schema_version: Literal["1.0.0"] = "1.0.0"
    role: str
    role_version: int
    prompt_sha256: str
    project: str
    model: str
    model_sha256: str
    created_at: str
    status: Literal["COMPLETE", "INCOMPLETE"]
    problem: str = ""
    asked: tuple[str, ...]
    absent: tuple[str, ...] = ()
    lines: tuple[DraftedLine, ...]
    no_failure_mode: tuple[NoFailureMode, ...]
    findings: tuple[Finding, ...]            # about the draft as a whole
    source_sha256: dict[str, str]
    replies: int
    unusable_batches: int                    # groups with no readable reply after every retry


Ask = Callable[..., ModelReply]


def _statement() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["text", "source", "quote"],
            "properties": {"text": {"type": "string"}, "source": {"type": "string"}, "quote": {"type": "string"}}}


def reply_schema(asked: list[str], sources: list[str], libraries: list[str], tests: list[str], features: list[str]) -> dict:
    """The JSON the model must return. It can name only the IDs it was shown."""
    statement = _statement()
    statement["properties"]["source"] = {"enum": [*sources, "none"]}
    line = {"requirement_ids": {"type": "array", "items": {"enum": asked}, "minItems": 1},
            "library_id": {"enum": [*libraries, None]}, "feature": {"enum": [*features, None]},
            **{name: statement for name in STATEMENTS},
            "cause_kind": {"enum": ["design", "process"]}, "test_id": {"enum": [*tests, None]}}
    reason = {"requirement_id": {"enum": asked}, "kind": {"enum": ["document", "management", "other"]},
              "reason": {"type": "string"}}
    return {"type": "object", "additionalProperties": False, "required": ["lines", "no_failure_mode"], "properties": {
        "lines": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": list(line), "properties": line}},
        "no_failure_mode": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": list(reason), "properties": reason}}}}


def groups(asked: Iterable[str], size: int) -> list[list[str]]:
    """Keep requirements of one kind together, because one failure often breaks several of them."""
    by_kind: dict[str, list[str]] = defaultdict(list)
    for req_id in asked:
        by_kind[req_id.rsplit("-", 1)[0]].append(req_id)
    return [ids[i:i + size] for ids in by_kind.values() for i in range(0, len(ids), size)]


def _shown(book: SourceBook, asked: list[str]) -> dict[str, tuple[str, str]]:
    """What one group may cite: its requirements, the assumptions they name, the library, the part and its tests."""
    shown = [("requirement", req_id) for req_id in asked]
    for req_id in asked:
        text = book.get("requirement", req_id).text
        shown += [("requirement", item.id) for item in book.of_kind("requirement")
                  if item.id not in asked and item.id in text.replace("(", " ").replace(")", " ").replace(",", " ").replace(".", " ").split()]
    shown += [(item.kind, item.id) for item in [*book.of_kind("library"), *book.of_kind("part"), *book.of_kind("public_record")]]
    shown += [("test", item.id) for item in book.of_kind("test") if set(item.requirement_ids) & set(asked)]
    result = {}
    for kind, source_id in dict.fromkeys(shown):
        if source_id in result:
            raise ValueError(f"Two sources are called {source_id}.")
        result[source_id] = (kind, source_id)
    return result


def _read_line(raw: dict, line_id: str, shown: dict[str, tuple[str, str]]) -> DfmeaLine:
    data = dict(raw, line_id=line_id)
    for name in STATEMENTS:
        item = raw[name]
        kind, source_id = shown.get(item["source"], ("none", "") if item["source"] == "none" else ("requirement", item["source"]))
        data[name] = {"text": item["text"], "source_kind": kind, "source_id": source_id, "quote": item["quote"]}
    return DfmeaLine.model_validate(data)


def _hashes(book: SourceBook) -> dict[str, str]:
    return {f"{item.kind}:{item.id}": item.sha256 for item in book.sources.values()}


def run_agent(role: Role, book: SourceBook, out_dir: Path, project: Project, asked: Iterable[str], *,
              ask: Ask = ask_json, seed: int = 1, progress: Callable[[str], None] = lambda text: None) -> DraftFile:
    """Draft lines for ``asked``. A refused line goes back at most twice, then stays in the draft as "Needs fixing"."""
    asked = [req_id for req_id in dict.fromkeys(asked) if req_id not in book.absent]
    if unknown := [req_id for req_id in asked if req_id not in book.requirement_ids]:
        raise ValueError(f"There is no requirement {unknown[0]}.")
    out_dir.mkdir(parents=True, exist_ok=True)
    steps = out_dir / "ai_steps.jsonl"
    draft_path = out_dir / f"{role.id}_draft.json"
    if steps.exists() or draft_path.exists():
        raise ValueError(f"{out_dir} already holds a draft. Use a new folder.")
    kept: list[DraftedLine] = []
    reasons: list[NoFailureMode] = []
    state = {"model": os.getenv("VAIPER_LLM_MODEL", "unknown"), "replies": 0, "unusable": 0}
    status, problem = "COMPLETE", ""

    def ask_group(group: list[str]) -> None:
        open_ids, refused, notes, readable = list(group), {}, [], False
        for attempt in range(1, MAX_RETRIES + 2):
            shown = _shown(book, open_ids)
            sources = [{"id": key, "kind": kind, "text": book.get(kind, source_id).text} for key, (kind, source_id) in shown.items()]
            user = {"asked": open_ids, "sources": sources, **({"problems": notes} if notes else {})}
            system = role.instructions + ("\n" + role.retry if notes else "")
            messages = [{"role": "system", "content": system},
                        {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]
            schema = reply_schema(open_ids, list(shown), [k for k, v in shown.items() if v[0] == "library"],
                                  [k for k, v in shown.items() if v[0] == "test"],
                                  sorted(book.features & set(FeatureKind.__args__)))
            reply = ask(messages, schema, project, max_tokens=role.max_tokens, seed=seed, temperature=role.temperature)
            state["model"], state["replies"] = reply.model, state["replies"] + 1
            notes, results = [], []
            if reply.data is None:
                notes.append(reply.problem)
            else:
                notes, results = take(reply.data, open_ids, shown, attempt, refused)
            readable |= bool(reply.data is not None)
            with steps.open("a", encoding="utf-8", newline="\n") as file:
                file.write(json.dumps({
                    "at": datetime.now(timezone.utc).isoformat(), "role": role.id, "role_version": role.version,
                    "prompt_sha256": role.sha256, "model": reply.model, "model_sha256": os.getenv("VAIPER_LLM_MODEL_SHA256", "unknown"),
                    "seed": seed, "temperature": role.temperature, "asked": open_ids, "attempt": attempt,
                    "source_sha256": {f"{k}:{i}": book.get(k, i).sha256 for k, i in shown.values()},
                    "reply": reply.text, "problem": reply.problem, "checks": results, "sent_back": notes,
                    "seconds": round(reply.seconds, 2), "usage": reply.usage}, ensure_ascii=False) + "\n")
            done = {req_id for item in kept for req_id in item.line.requirement_ids} | {item.requirement_id for item in reasons}
            open_ids = [req_id for req_id in open_ids if req_id not in done]
            if not open_ids:
                break
            if not notes:
                notes = [f"{req_id}: it is in neither list." for req_id in open_ids]
        # What is still refused stays visible, once for each requirement that has nothing better.
        for item in {id(refused[req_id]): refused[req_id] for req_id in open_ids if req_id in refused}.values():
            kept.append(item)
        state["unusable"] += not readable

    def take(data: dict, open_ids: list[str], shown: dict, attempt: int, refused: dict) -> tuple[list[str], list[dict]]:
        """Keep what passes. Return the problems to send back, and the check results for the record."""
        notes, results, taken = [], [], set()
        for raw in data.get("lines") if isinstance(data.get("lines"), list) else []:
            try:
                line = _read_line(raw, "AI-DFMEA-00", shown)
            except (ValidationError, KeyError, TypeError, AttributeError) as error:
                where = ".".join(str(part) for part in error.errors()[0]["loc"]) if isinstance(error, ValidationError) else str(error)
                notes.append(f"A line could not be read ({where}).")
                continue
            findings = check_line(line, book)
            if outside := sorted(set(line.requirement_ids) - set(open_ids)):
                findings.append(Finding("link", "requirement_ids", f"{', '.join(outside)} was not asked about."))
            if set(line.requirement_ids) <= taken:
                findings.append(Finding("duplicate", "requirement_ids", "Another line in this reply already answers it."))
            result = DraftedLine(line=line, label=label(findings), findings=tuple(findings), attempts=attempt)
            results.append({"requirement_ids": line.requirement_ids, "label": result.label, "findings": findings})
            if result.label == "Needs fixing":
                notes += [f"{', '.join(line.requirement_ids)} {item.where}: {item.message}" for item in findings if item.level == "error"]
                refused.update({req_id: result for req_id in line.requirement_ids if req_id in open_ids})
            else:
                kept.append(result)
                taken.update(line.requirement_ids)
        for raw in data.get("no_failure_mode") if isinstance(data.get("no_failure_mode"), list) else []:
            try:
                reason = NoFailureMode.model_validate(raw)
            except ValidationError as error:
                notes.append(f"A reason could not be read ({error.errors()[0]['msg']}).")
                continue
            if reason.requirement_id in taken or reason.requirement_id not in open_ids:
                notes.append(f"{reason.requirement_id}: put it in one list only.")
                continue
            if found := check_coverage([], [reason], book, []):
                notes += [f"{item.where}: {item.message}" for item in found]
                continue
            reasons.append(reason)
            taken.add(reason.requirement_id)
        return notes, results

    batches = groups(asked, role.batch_size)
    for number, group in enumerate(batches, start=1):
        try:
            ask_group(group)
        except ModelUnavailable as error:
            status, problem = "INCOMPLETE", f"Stopped at group {number} of {len(batches)}. {error}"
            break
        progress(f"Group {number} of {len(batches)}: {len(kept)} lines, {len(reasons)} reasons")
    kept = [item.model_copy(update={"line": item.line.model_copy(update={"line_id": f"AI-DFMEA-{i:02d}"})})
            for i, item in enumerate(kept, start=1)]
    lines = [item.line for item in kept]
    draft = DraftFile(
        role=role.id, role_version=role.version, prompt_sha256=role.sha256, project=project.spec.id, model=state["model"],
        model_sha256=os.getenv("VAIPER_LLM_MODEL_SHA256", "unknown"), created_at=datetime.now(timezone.utc).isoformat(),
        status=status, problem=problem, asked=tuple(asked), absent=book.absent, lines=tuple(kept), no_failure_mode=tuple(reasons),
        findings=(*check_coverage(lines, reasons, book, asked), *check_duplicates(lines)),
        source_sha256=_hashes(book), replies=state["replies"], unusable_batches=state["unusable"])
    draft_path.write_text(draft.model_dump_json(indent=1) + "\n", encoding="utf-8", newline="\n")
    return draft
