from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TypedDict

from app.schema.policy_parameters import PolicyParameters


class TruthEntry(TypedDict):
    """One labelled detected break."""

    break_id: str
    trade_id: str
    cpty_id: str
    cpty_ref: str
    line_key: str
    line_side: str
    val_date: str
    truth_cause: str
    cause: str
    subtype: str
    truth_evidence: list[str]
    truth_clauses: list[str]
    expected_gate: int
    expected_behavior: str
    split: str


class TruthFile(TypedDict):
    """JSON document consumed by the evaluation harness."""

    targets: dict[str, int]
    breaks: list[TruthEntry]


@dataclass(frozen=True)
class Anchor:
    """One synthetic or frozen market close used by the fixing generator."""

    ccy: str
    rate_date: date
    rate_to_usd: Decimal


@dataclass
class PlantContext:
    """Mutable synthetic dataset state used by the planting recipes."""

    trades: list[dict[str, str]]
    statements: list[dict[str, str]]
    rates: list[dict[str, str]]
    internal: dict[tuple[str, str], Decimal]
    parameters: PolicyParameters
    causes: dict[tuple[str, str, str], str] = field(default_factory=dict)
    occupied: set[tuple[str, str, str]] = field(default_factory=set)
