from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal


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
    side: Literal["BOTH", "MISSING_CPTY", "MISSING_INTERNAL"]
    internal_mtm_usd: Decimal | None
    cpty_mtm_usd: Decimal | None
    abs_diff_usd: Decimal
    gate: int
    candidate_flags: tuple[str, ...] = ()
