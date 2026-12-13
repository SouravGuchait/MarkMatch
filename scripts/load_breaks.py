"""Detect breaks from loaded rows and insert them as loader_rw."""

from __future__ import annotations

import json
import sys
from datetime import date
from decimal import Decimal

import pymysql
from pymysql.err import IntegrityError

from app.core.config import Settings
from app.core.policy_parameters import POLICY_PARAMETERS_PATH, load_policy_parameters
from app.domain.detection import (
    DetectedBreak,
    InternalLine,
    StatementLine,
    assign_break_ids,
    detect,
    parse_val_date,
)
from scripts.load_data import ReferencedBreaks, connect_mysql

_REFERENCED = 1451


def run(url: str) -> int:
    """Replace breaks for the loaded dataset. Return 0, or 3 when investigations still reference them."""
    connection = connect_mysql(url, autocommit=False)
    try:
        _replace_breaks(connection)
    except ReferencedBreaks as exc:
        connection.rollback()
        print(str(exc), file=sys.stderr)
        return 3
    except Exception:
        connection.rollback()
        raise
    else:
        connection.commit()
    finally:
        connection.close()
    return 0


def _replace_breaks(connection: pymysql.Connection) -> None:
    cursor = connection.cursor()
    dataset_id = _dataset_id(cursor)
    statements = _statements(cursor)
    comparison_dates = {item.val_date for item in statements}
    internals = _internals(cursor, comparison_dates)
    parameters = load_policy_parameters(POLICY_PARAMETERS_PATH)
    numbered = assign_break_ids(detect(internals, statements, parameters))
    _delete_breaks(cursor, dataset_id)
    for break_id, item in numbered:
        _insert_break(cursor, break_id, item, dataset_id)


def _dataset_id(cursor: pymysql.cursors.Cursor) -> str:
    cursor.execute("SELECT dataset_id FROM dataset_meta LIMIT 1")
    row = cursor.fetchone()
    if row is None:
        raise ValueError("dataset_meta is empty")
    return str(row[0])


def _internals(
    cursor: pymysql.cursors.Cursor,
    comparison_dates: set[date],
) -> list[InternalLine]:
    cursor.execute("""
        SELECT v.trade_id, t.cpty_id, t.cpty_ref, v.val_date, t.ccy, v.mtm_usd
        FROM valuations_internal v
        JOIN trades t ON t.trade_id = v.trade_id
        """)
    rows = [
        InternalLine(
            trade_id=str(trade_id),
            cpty_id=str(cpty_id),
            cpty_ref=str(cpty_ref),
            val_date=_as_date(val_date),
            ccy=str(ccy),
            mtm_usd=Decimal(str(mtm_usd)),
        )
        for trade_id, cpty_id, cpty_ref, val_date, ccy, mtm_usd in cursor.fetchall()
    ]
    return filter_comparison_dates(rows, comparison_dates)


def filter_comparison_dates(
    internals: list[InternalLine],
    comparison_dates: set[date],
) -> list[InternalLine]:
    """Exclude internal valuations outside counterparty reporting dates."""
    return [item for item in internals if item.val_date in comparison_dates]


def _statements(cursor: pymysql.cursors.Cursor) -> list[StatementLine]:
    cursor.execute("SELECT cpty_id, cpty_ref, val_date, ccy, mtm_usd FROM statements_cpty")
    return [
        StatementLine(
            cpty_id=str(cpty_id),
            cpty_ref=str(cpty_ref),
            val_date=_as_date(val_date),
            ccy=str(ccy),
            mtm_usd=Decimal(str(mtm_usd)),
        )
        for cpty_id, cpty_ref, val_date, ccy, mtm_usd in cursor.fetchall()
    ]


def _delete_breaks(cursor: pymysql.cursors.Cursor, dataset_id: str) -> None:
    try:
        cursor.execute("DELETE FROM breaks WHERE dataset_id = %s", (dataset_id,))
    except IntegrityError as exc:
        if exc.args[0] == _REFERENCED:
            raise ReferencedBreaks("reset the database before reloading breaks") from exc
        raise


def _insert_break(
    cursor: pymysql.cursors.Cursor,
    break_id: str,
    item: DetectedBreak,
    dataset_id: str,
) -> None:
    cursor.execute(
        """
        INSERT INTO breaks (
            break_id, cpty_id, trade_id, cpty_ref, line_key, val_date, side,
            internal_mtm_usd, cpty_mtm_usd, abs_diff_usd, pct_diff, candidate_flags,
            gate_required, dataset_id, detected_at
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, UTC_TIMESTAMP(6)
        )
        """,
        (
            break_id,
            item.cpty_id,
            _or_none(item.trade_id),
            _or_none(item.cpty_ref),
            item.line_key,
            item.val_date,
            item.side,
            item.internal_mtm_usd,
            item.cpty_mtm_usd,
            item.abs_diff_usd,
            _pct(item),
            json.dumps(item.candidate_flags),
            item.gate,
            dataset_id,
        ),
    )


def _pct(item: DetectedBreak) -> Decimal | None:
    if item.internal_mtm_usd is None or item.internal_mtm_usd == 0:
        return None
    return (item.abs_diff_usd / abs(item.internal_mtm_usd)).quantize(Decimal("0.000001"))


def _or_none(value: str) -> str | None:
    if value == "":
        return None
    return value


def _as_date(value: object) -> date:
    if isinstance(value, date):
        return value
    return parse_val_date(str(value))


def main() -> int:
    """Load breaks using LOADER_DATABASE_URL from the external settings file."""
    url = Settings().loader_database_url
    if not url:
        print("LOADER_DATABASE_URL is required", file=sys.stderr)
        return 2
    return run(url)


if __name__ == "__main__":
    raise SystemExit(main())
