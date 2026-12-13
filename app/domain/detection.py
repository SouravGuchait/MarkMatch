"""Deterministic break detection. No framework or provider imports."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from app.domain.materiality import gate_required
from app.schema.detection_models import DetectedBreak, InternalLine, StatementLine
from app.schema.policy_parameters import PolicyParameters

_KNOWN_CCY = frozenset({"EUR", "GBP", "JPY", "CHF", "USD"})


def parse_val_date(value: str) -> date:
    """Parse an ISO date. A bad value raises ValueError."""
    try:
        return date.fromisoformat(value)
    except ValueError as err:
        raise ValueError(f"invalid date {value}") from err


def detect(
    internals: Sequence[InternalLine],
    statements: Sequence[StatementLine],
    parameters: PolicyParameters,
) -> list[DetectedBreak]:
    """Return one break per differing or unmatched line."""
    _validate_internals(internals)
    _validate_statements(statements)
    by_statement = {(row.cpty_id, row.cpty_ref, row.val_date): row for row in statements}
    paired = _paired_and_missing_cpty(internals, by_statement, parameters)
    missing_internal = _missing_internal(internals, statements, parameters)
    return paired + missing_internal


def assign_break_ids(breaks: list[DetectedBreak]) -> list[tuple[str, DetectedBreak]]:
    """Number breaks BRK-0001 upward by date, counterparty, and line key."""
    ordered = sorted(
        breaks,
        key=lambda item: (
            item.val_date,
            item.cpty_id,
            item.trade_id if item.trade_id else item.cpty_ref,
            item.side,
        ),
    )
    return [(f"BRK-{index:04d}", item) for index, item in enumerate(ordered, start=1)]


def _validate_internals(rows: Sequence[InternalLine]) -> None:
    seen: set[tuple[str, str, date]] = set()
    for row in rows:
        _require_ccy(row.ccy)
        key = (row.cpty_id, row.trade_id, row.val_date)
        if key in seen:
            raise ValueError(f"duplicate internal line {key}")
        seen.add(key)


def _validate_statements(rows: Sequence[StatementLine]) -> None:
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
    internals: Sequence[InternalLine],
    statements: dict[tuple[str, str, date], StatementLine],
    parameters: PolicyParameters,
) -> list[DetectedBreak]:
    found: list[DetectedBreak] = []
    for row in internals:
        key = (row.cpty_id, row.cpty_ref, row.val_date)
        statement = statements.get(key)
        if statement is None:
            found.append(_missing_cpty(row, parameters))
            continue
        diff = abs(row.mtm_usd - statement.mtm_usd)
        if diff > _tolerance(row.mtm_usd, parameters):
            found.append(_both(row, statement, diff, parameters))
    return found


def _missing_internal(
    internals: Sequence[InternalLine],
    statements: Sequence[StatementLine],
    parameters: PolicyParameters,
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
                gate=gate_required(diff, parameters.gate2_threshold_usd),
                candidate_flags=("MISSING_INTERNAL_LINE",),
            )
        )
    return found


def _missing_cpty(row: InternalLine, parameters: PolicyParameters) -> DetectedBreak:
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
        gate=gate_required(diff, parameters.gate2_threshold_usd),
        candidate_flags=("MISSING_CPTY_LINE",),
    )


def _both(
    row: InternalLine,
    statement: StatementLine,
    diff: Decimal,
    parameters: PolicyParameters,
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
        gate=gate_required(diff, parameters.gate2_threshold_usd),
    )


def _tolerance(internal: Decimal, parameters: PolicyParameters) -> Decimal:
    percent = abs(internal) * parameters.tolerance_pct / Decimal("100")
    return max(parameters.tolerance_abs_usd, percent)
