"""Deterministic break detection. No framework or provider imports."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.domain.materiality import gate_required

_KNOWN_CCY = frozenset({"EUR", "GBP", "JPY", "CHF", "USD"})
_FLOOR = Decimal("500")
_RATE = Decimal("0.0025")
_CENT = Decimal("0.0001")


@dataclass(frozen=True)
class InternalLine:
    """One internal valuation joined to its trade."""

    trade_id: str
    cpty_id: str
    cpty_ref: str
    val_date: date
    ccy: str
    mtm_usd: Decimal


@dataclass(frozen=True)
class StatementLine:
    """One counterparty statement line."""

    cpty_id: str
    cpty_ref: str
    val_date: date
    ccy: str
    mtm_usd: Decimal


@dataclass(frozen=True)
class DetectedBreak:
    """A detected line. break_id is assigned after sorting."""

    cpty_id: str
    trade_id: str
    cpty_ref: str
    line_key: str
    val_date: date
    side: str
    internal_mtm_usd: Decimal | None
    cpty_mtm_usd: Decimal | None
    abs_diff_usd: Decimal
    gate: int


def parse_val_date(value: str) -> date:
    """Parse an ISO date. A bad value raises ValueError."""
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"invalid date {value}") from exc


def detect(
    internals: list[InternalLine],
    statements: list[StatementLine],
    threshold: Decimal,
) -> list[DetectedBreak]:
    """Return one break per differing or unmatched line."""
    _validate_internals(internals)
    _validate_statements(statements)
    by_statement = {(row.cpty_id, row.cpty_ref, row.val_date): row for row in statements}
    paired = _paired_and_missing_cpty(internals, by_statement, threshold)
    missing_internal = _missing_internal(internals, statements, threshold)
    return paired + missing_internal


def assign_break_ids(breaks: list[DetectedBreak]) -> list[tuple[str, DetectedBreak]]:
    """Number breaks BRK-0001 upward by date, counterparty, and line key."""
    ordered = sorted(breaks, key=lambda item: (item.val_date, item.cpty_id, item.line_key))
    return [(f"BRK-{index:04d}", item) for index, item in enumerate(ordered, start=1)]


def _validate_internals(rows: list[InternalLine]) -> None:
    seen: set[tuple[str, str, date]] = set()
    for row in rows:
        _require_ccy(row.ccy)
        key = (row.cpty_id, row.cpty_ref, row.val_date)
        if key in seen:
            raise ValueError(f"duplicate internal line {key}")
        seen.add(key)


def _validate_statements(rows: list[StatementLine]) -> None:
    seen: set[tuple[str, str, date]] = set()
    for row in rows:
        _require_ccy(row.ccy)
        key = (row.cpty_id, row.cpty_ref, row.val_date)
        if key in seen:
            raise ValueError(f"duplicate statement line {key}")
        seen.add(key)


def _require_ccy(ccy: str) -> None:
    if ccy not in _KNOWN_CCY:
        raise ValueError(f"unknown currency {ccy}")


def _paired_and_missing_cpty(
    internals: list[InternalLine],
    statements: dict[tuple[str, str, date], StatementLine],
    threshold: Decimal,
) -> list[DetectedBreak]:
    found: list[DetectedBreak] = []
    for row in internals:
        key = (row.cpty_id, row.cpty_ref, row.val_date)
        statement = statements.get(key)
        if statement is None:
            found.append(_missing_cpty(row, threshold))
            continue
        diff = abs(row.mtm_usd - statement.mtm_usd)
        if diff > _tolerance(row.mtm_usd):
            found.append(_both(row, statement, diff, threshold))
    return found


def _missing_internal(
    internals: list[InternalLine],
    statements: list[StatementLine],
    threshold: Decimal,
) -> list[DetectedBreak]:
    internal_keys = {(row.cpty_id, row.cpty_ref, row.val_date) for row in internals}
    found: list[DetectedBreak] = []
    for row in statements:
        key = (row.cpty_id, row.cpty_ref, row.val_date)
        if key in internal_keys:
            continue
        diff = abs(row.mtm_usd)
        found.append(
            DetectedBreak(
                cpty_id=row.cpty_id,
                trade_id="",
                cpty_ref=row.cpty_ref,
                line_key=row.cpty_ref,
                val_date=row.val_date,
                side="MISSING_INTERNAL",
                internal_mtm_usd=None,
                cpty_mtm_usd=row.mtm_usd,
                abs_diff_usd=diff,
                gate=gate_required(diff, threshold),
            )
        )
    return found


def _missing_cpty(row: InternalLine, threshold: Decimal) -> DetectedBreak:
    diff = abs(row.mtm_usd)
    return DetectedBreak(
        cpty_id=row.cpty_id,
        trade_id=row.trade_id,
        cpty_ref=row.cpty_ref,
        line_key=row.trade_id,
        val_date=row.val_date,
        side="MISSING_CPTY",
        internal_mtm_usd=row.mtm_usd,
        cpty_mtm_usd=None,
        abs_diff_usd=diff,
        gate=gate_required(diff, threshold),
    )


def _both(
    row: InternalLine,
    statement: StatementLine,
    diff: Decimal,
    threshold: Decimal,
) -> DetectedBreak:
    return DetectedBreak(
        cpty_id=row.cpty_id,
        trade_id=row.trade_id,
        cpty_ref=row.cpty_ref,
        line_key=row.trade_id,
        val_date=row.val_date,
        side="BOTH",
        internal_mtm_usd=row.mtm_usd,
        cpty_mtm_usd=statement.mtm_usd,
        abs_diff_usd=diff,
        gate=gate_required(diff, threshold),
    )


def _tolerance(internal: Decimal) -> Decimal:
    percent = (abs(internal) * _RATE).quantize(_CENT)
    if percent > _FLOOR:
        return percent
    return _FLOOR
