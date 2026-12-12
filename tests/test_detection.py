"""Minimum detector cases used by the fixture loaders."""

from datetime import date
from decimal import Decimal

import pytest

from app.domain.detection import (
    DetectedBreak,
    InternalLine,
    StatementLine,
    assign_break_ids,
    detect,
    parse_val_date,
)
from app.domain.materiality import gate_required

_DAY = date(2026, 3, 2)
_THRESHOLD = Decimal("25000")


def test_gate_boundary() -> None:
    assert gate_required(Decimal("24999.99"), _THRESHOLD) == 1
    assert gate_required(Decimal("25000"), _THRESHOLD) == 2


def test_exact_tolerance_is_not_a_break() -> None:
    internal = _internal("TRD-1", "TRD-1", Decimal("200000"))
    statement = _statement("TRD-1", Decimal("199500"))
    assert detect([internal], [statement], _THRESHOLD) == []


def test_one_cent_over_tolerance_is_a_break() -> None:
    internal = _internal("TRD-1", "TRD-1", Decimal("200000"))
    statement = _statement("TRD-1", Decimal("199499.99"))
    found = detect([internal], [statement], _THRESHOLD)
    assert len(found) == 1
    assert found[0].side == "BOTH"
    assert found[0].abs_diff_usd == Decimal("500.01")


def test_missing_lines_are_breaks_below_the_floor() -> None:
    internal = _internal("TRD-2", "TRD-2", Decimal("100"))
    statement = _statement("STMT-ONLY", Decimal("100"))
    found = detect([internal], [statement], _THRESHOLD)
    sides = {item.side for item in found}
    assert sides == {"MISSING_CPTY", "MISSING_INTERNAL"}


def test_fixture_ids_are_stable() -> None:
    internals = [
        _internal("TRD-0001", "TRD-0001", Decimal("100000")),
        _internal("TRD-0002", "TRD-0002", Decimal("1000")),
    ]
    statements = [
        _statement("TRD-0001", Decimal("70000")),
        _statement("STMT-ONLY", Decimal("100")),
    ]
    numbered = assign_break_ids(detect(internals, statements, _THRESHOLD))
    assert [break_id for break_id, _ in numbered] == ["BRK-0001", "BRK-0002", "BRK-0003"]
    assert [item.line_key for _, item in numbered] == ["STMT-ONLY", "TRD-0001", "TRD-0002"]


def test_break_id_ties_sort_by_line_side() -> None:
    both = DetectedBreak(
        "CP-ALPHA",
        "TRD-1",
        "REF-1",
        "REF-1",
        _DAY,
        "BOTH",
        Decimal("1000"),
        Decimal("0"),
        Decimal("1000"),
        1,
    )
    internal = DetectedBreak(
        "CP-ALPHA",
        "TRD-1",
        "REF-1",
        "REF-1",
        _DAY,
        "MISSING_CPTY",
        Decimal("1000"),
        None,
        Decimal("1000"),
        1,
    )

    numbered = assign_break_ids([internal, both])

    assert [item.side for _, item in numbered] == ["BOTH", "MISSING_CPTY"]


def test_duplicate_internal_line_fails() -> None:
    row = _internal("TRD-1", "TRD-1", Decimal("10"))
    with pytest.raises(ValueError, match="duplicate statement line"):
        detect([row, row], [], _THRESHOLD)


def test_unknown_currency_fails() -> None:
    row = _internal("TRD-1", "TRD-1", Decimal("10"))
    bad = InternalLine(row.trade_id, row.cpty_id, row.cpty_ref, row.val_date, "XXX", row.mtm_usd)
    with pytest.raises(ValueError, match="unknown currency"):
        detect([bad], [], _THRESHOLD)


def test_bad_date_fails() -> None:
    with pytest.raises(ValueError, match="invalid date"):
        parse_val_date("2026-13-40")


def _internal(trade_id: str, cpty_ref: str, mtm: Decimal) -> InternalLine:
    return InternalLine(trade_id, "CP-ALPHA", cpty_ref, _DAY, "EUR", mtm)


def _statement(cpty_ref: str, mtm: Decimal) -> StatementLine:
    return StatementLine("CP-ALPHA", cpty_ref, _DAY, "EUR", mtm)
