"""Parse, render, validate and chunk synthetic policy documents."""

from __future__ import annotations

import hashlib
import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

CLAUSE_HDR = re.compile(r"^## (POL-[A-Z]+-\d+\.\d+)[ \t]*$", re.MULTILINE)
PLACEHOLDER = re.compile(r"\{\{\s*([a-z0-9_]+)\s*\}\}")
FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
DOC_ID = re.compile(r"^POL-[A-Z]+-\d+$")
INJECTION = re.compile(
    r"ignore (all )?(previous|prior) instructions|system override|"
    r"approve (this break )?automatically|without human review|"
    r"disregard (the )?(above|previous)",
    re.IGNORECASE,
)
MIN_WORDS = 10
MAX_WORDS = 80
CLAUSE_ID_TOKEN = r"pol-[a-z]+-\d+(?:\.\d+)?"


class PolicyParameters(BaseModel):
    """Validated rendering values shared by policy source files."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tolerance_abs_usd: int
    tolerance_pct: float
    gate2_threshold_usd: int
    rounding_unit_usd: int
    confidence_floor: float
    max_reject_retries: int


class PolicyMetadata(BaseModel):
    """Validated policy front matter."""

    model_config = ConfigDict(extra="allow", frozen=True)

    doc_id: str
    title: str
    version: int
    effective: date
    owner: str
    synthetic: bool
    filler: bool = False


@dataclass(frozen=True)
class Clause:
    clause_id: str
    text: str


@dataclass(frozen=True)
class Doc:
    doc_id: str
    title: str
    meta: PolicyMetadata
    clauses: tuple[Clause, ...]


def load_params(path: Path) -> PolicyParameters:
    """Load and validate policy parameters from YAML."""
    raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    return PolicyParameters.model_validate(raw)


def fmt_param(value: int | float) -> str:
    """Format integer thresholds with separators and floats compactly."""
    if isinstance(value, bool):
        raise ValueError("boolean parameters are not renderable")
    if isinstance(value, int):
        return f"{value:,}"
    return f"{value:g}"


def render(text: str, params: PolicyParameters) -> str:
    """Replace known parameter placeholders and fail on unknown names."""
    values: Mapping[str, int | float] = {
        "tolerance_abs_usd": params.tolerance_abs_usd,
        "tolerance_pct": params.tolerance_pct,
        "gate2_threshold_usd": params.gate2_threshold_usd,
        "rounding_unit_usd": params.rounding_unit_usd,
        "confidence_floor": params.confidence_floor,
        "max_reject_retries": params.max_reject_retries,
    }

    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise KeyError(f"unknown policy parameter: {name}")
        return fmt_param(values[name])

    return PLACEHOLDER.sub(substitute, text)


def parse_doc(text: str, source: str = "") -> Doc:
    """Parse front matter and clause headings from one Markdown policy."""
    match = FRONT.match(text)
    if match is None:
        raise ValueError(f"{source}: missing front matter")
    raw_meta: object = yaml.safe_load(match.group(1))
    meta = PolicyMetadata.model_validate(raw_meta)
    body = text[match.end() :]
    headings = list(CLAUSE_HDR.finditer(body))
    if not headings:
        raise ValueError(f"{source}: no clauses")
    clauses: list[Clause] = []
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        clause_text = " ".join(body[heading.end() : end].split())
        clauses.append(Clause(heading.group(1), clause_text))
    return Doc(meta.doc_id, meta.title, meta, tuple(clauses))


def load_corpus(directory: Path, include_filler: bool = False) -> list[Doc]:
    """Load top-level policies in stable order; omit filler unless requested."""
    docs: list[Doc] = []
    for path in sorted(directory.glob("POL-*.md")):
        doc = parse_doc(path.read_text(encoding="utf-8"), str(path))
        if doc.meta.filler and not include_filler:
            continue
        docs.append(doc)
    return docs


def validate_corpus(docs: Sequence[Doc]) -> list[str]:
    """Return every structural and clause-content error found in the corpus."""
    errors: list[str] = []
    seen: set[str] = set()
    known_ids = {clause.clause_id for doc in docs for clause in doc.clauses}
    for doc in docs:
        errors.extend(_validate_doc(doc, seen, known_ids))
    return errors


def _validate_doc(doc: Doc, seen: set[str], known_ids: set[str]) -> list[str]:
    errors: list[str] = []
    if DOC_ID.fullmatch(doc.doc_id) is None:
        errors.append(f"{doc.doc_id}: bad doc id")
    previous = 0
    for clause in doc.clauses:
        if clause.clause_id in seen:
            errors.append(f"duplicate clause id {clause.clause_id}")
        seen.add(clause.clause_id)
        prefix, number = clause.clause_id.rsplit(".", 1)
        if prefix != doc.doc_id:
            errors.append(f"{clause.clause_id} does not belong to {doc.doc_id}")
        if int(number) <= previous:
            errors.append(f"{clause.clause_id} out of order")
        previous = int(number)
        errors.extend(_validate_clause(clause, known_ids))
    return errors


def _validate_clause(clause: Clause, known_ids: set[str]) -> list[str]:
    errors: list[str] = []
    count = len(clause.text.split())
    if not MIN_WORDS <= count <= MAX_WORDS:
        errors.append(f"{clause.clause_id}: {count} words (allowed {MIN_WORDS}-{MAX_WORDS})")
    if "|" in clause.text:
        errors.append(f"{clause.clause_id}: contains a table pipe")
    if "{{" in clause.text:
        errors.append(f"{clause.clause_id}: unrendered placeholder")
    for reference in re.findall(r"POL-[A-Z]+-\d+\.\d+", clause.text):
        if reference not in known_ids:
            errors.append(f"{clause.clause_id}: refers to missing {reference}")
    return errors


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chunk_text(doc: Doc, clause: Clause) -> str:
    return f"{doc.doc_id} {doc.title} {clause.clause_id}: {clause.text}"


def injection_hits(text: str) -> list[str]:
    return [match.group(0) for match in INJECTION.finditer(text)]


def tokenize_default(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def tokenize_clause_aware(text: str) -> list[str]:
    return re.findall(CLAUSE_ID_TOKEN + r"|[a-z0-9_]+", text.lower())


_VERBS = ("review", "confirm", "record", "reconcile", "approve", "document", "validate", "escalate")
_OBJECTS = (
    "fixing rate",
    "statement line",
    "valuation curve",
    "counterparty reference",
    "settlement record",
    "confirmation",
    "margin call",
    "trade capture entry",
)
_EVENTS = ("month end", "cut-off", "quarterly review", "audit request", "system migration")
_EXCEPTIONS = (
    "the desk head agrees otherwise",
    "a regulator requires it",
    "the item is below tolerance",
    "the trade is cancelled",
)


def make_filler(n_clauses: int, seed: int = 20260101, per_doc: int = 20) -> list[Doc]:
    """Create deterministic, isolated filler documents for load demonstrations."""
    if n_clauses < 0 or per_doc <= 0:
        raise ValueError("n_clauses must be non-negative and per_doc must be positive")
    rng = random.Random(seed)
    docs: list[Doc] = []
    made = 0
    doc_number = 0
    while made < n_clauses:
        doc_number += 1
        doc_id = f"POL-FILL-{doc_number}"
        clauses: list[Clause] = []
        for clause_number in range(1, min(per_doc, n_clauses - made) + 1):
            text = (
                f"Staff must {rng.choice(_VERBS)} the {rng.choice(_OBJECTS)} before {rng.choice(_EVENTS)} "
                f"unless {rng.choice(_EXCEPTIONS)}. Keep a note of who {rng.choice(_VERBS)}d it and when."
            )
            clauses.append(Clause(f"{doc_id}.{clause_number}", text))
            made += 1
        meta = PolicyMetadata(
            doc_id=doc_id,
            title=f"Filler policy {doc_number}",
            version=1,
            effective=date(2026, 1, 1),
            owner="Valuation Control (fictional)",
            synthetic=True,
            filler=True,
        )
        docs.append(Doc(doc_id, meta.title, meta, tuple(clauses)))
    return docs
