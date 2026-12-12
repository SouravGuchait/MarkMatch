"""Load a generated dataset or the committed CSV fixture as loader_rw."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import pymysql
from pymysql.err import IntegrityError

from app.core.config import Settings

OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "out"
RUNS_DIR = OUT_DIR / "runs"
_DELETE_ORDER = (
    "breaks",
    "fx_rates",
    "statements_cpty",
    "valuations_internal",
    "trades",
    "counterparties",
    "market_prices",
    "market_data_snapshots",
    "dataset_meta",
)
_REFERENCED = 1451


class CursorProtocol(Protocol):
    def execute(self, query: str) -> int: ...


class ChecksumMismatch(Exception):
    """A fixture file does not match the manifest."""


class ReferencedBreaks(Exception):
    """Existing investigations still point at breaks, so the dataset cannot change."""


@dataclass(frozen=True)
class ManifestFile:
    """One CSV named by the manifest."""

    name: str
    rows: int
    sha256: str


@dataclass(frozen=True)
class Manifest:
    """Identity of one loaded dataset."""

    dataset_id: str
    generator_seed: int
    market_data_mode: str
    market_snapshot_id: str
    content_sha256: str
    manifest_sha256: str
    start_date: str
    end_date: str
    files: tuple[ManifestFile, ...]


def dataset_id_for(seed: int, mode: str, snapshot_id: str, file_hashes: list[str]) -> str:
    """Build DS- plus 16 hex chars from the seed, mode, snapshot, and file hashes."""
    joined = "|".join(sorted(file_hashes))
    payload = f"{seed}|{mode}|{snapshot_id}|{joined}"
    return "DS-" + hashlib.sha256(payload.encode()).hexdigest()[:16]


def file_sha256(path: Path) -> str:
    """Hash the file bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def count_csv_rows(path: Path) -> int:
    """Count data rows, excluding the header."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        return sum(1 for _ in reader)


def load_manifest(out_dir: Path) -> Manifest:
    """Read dataset_manifest.json."""
    raw = json.loads((out_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
    files = tuple(
        ManifestFile(name=name, rows=int(item["rows"]), sha256=str(item["sha256"]))
        for name, item in raw["files"].items()
    )
    return Manifest(
        dataset_id=str(raw["dataset_id"]),
        generator_seed=int(raw["generator_seed"]),
        market_data_mode=str(raw["market_data_mode"]),
        market_snapshot_id=str(raw["market_snapshot_id"]),
        content_sha256=str(raw["content_sha256"]),
        manifest_sha256=file_sha256(out_dir / "dataset_manifest.json"),
        start_date=str(raw["start_date"]),
        end_date=str(raw["end_date"]),
        files=files,
    )


def verify_manifest_files(out_dir: Path, manifest: Manifest) -> None:
    """Raise when a file hash, row count, or dataset id does not match."""
    hashes: list[str] = []
    for item in manifest.files:
        path = out_dir / item.name
        digest = file_sha256(path)
        rows = count_csv_rows(path)
        hashes.append(digest)
        if digest != item.sha256 or rows != item.rows:
            raise ChecksumMismatch(item.name)
    expected = dataset_id_for(
        manifest.generator_seed,
        manifest.market_data_mode,
        manifest.market_snapshot_id,
        hashes,
    )
    if expected != manifest.dataset_id:
        raise ChecksumMismatch("dataset_id")


def reload_decision(existing_id: str, new_id: str) -> str:
    """Return skip, load, or replace."""
    if existing_id == "":
        return "load"
    if existing_id == new_id:
        return "skip"
    return "replace"


def delete_loaded(cursor: CursorProtocol) -> None:
    """Delete fixture tables. A break referenced by an investigation raises."""
    for table in _DELETE_ORDER:
        try:
            cursor.execute(f"DELETE FROM {table}")
        except IntegrityError as exc:
            if exc.args[0] == _REFERENCED:
                raise ReferencedBreaks("reset the database before loading another dataset") from exc
            raise


def run(url: str, out_dir: Path = OUT_DIR) -> int:
    """Load a dataset directory; return 0 if it loads or is already present."""
    manifest = load_manifest(out_dir)
    verify_manifest_files(out_dir, manifest)
    connection = connect_mysql(url, autocommit=False)
    try:
        _load(connection, out_dir, manifest)
    except Exception:
        connection.rollback()
        raise
    else:
        connection.commit()
    finally:
        connection.close()
    return 0


def resolve_output_dir(out_dir: Path | None = None) -> Path:
    """Use an explicit dataset directory, newest completed run, or legacy fixture."""
    if out_dir is not None:
        return out_dir
    if RUNS_DIR.is_dir():
        runs = [
            path
            for path in RUNS_DIR.iterdir()
            if path.is_dir() and (path / "dataset_manifest.json").is_file()
        ]
        if runs:
            return max(runs, key=lambda path: path.name)
    return OUT_DIR


def _load(connection: pymysql.Connection, out_dir: Path, manifest: Manifest) -> None:
    cursor = connection.cursor()
    existing = _existing_dataset_id(cursor)
    decision = reload_decision(existing, manifest.dataset_id)
    if decision == "skip":
        return
    if decision == "replace":
        delete_loaded(cursor)
    _insert_snapshot(cursor, manifest)
    _insert_dataset(cursor, manifest)
    _insert_csv(cursor, out_dir / "counterparties.csv", _INSERT_COUNTERPARTIES)
    _insert_csv(cursor, out_dir / "trades.csv", _INSERT_TRADES)
    _insert_csv(cursor, out_dir / "valuations_internal.csv", _INSERT_VALUATIONS)
    _insert_csv(cursor, out_dir / "statements_cpty.csv", _INSERT_STATEMENTS)
    _insert_csv(cursor, out_dir / "fx_rates.csv", _INSERT_FX)
    _assert_counts(cursor, manifest)
    _assert_no_orphans(cursor)
    _assert_no_float_columns(cursor)


def _existing_dataset_id(cursor: pymysql.cursors.Cursor) -> str:
    cursor.execute("SELECT dataset_id FROM dataset_meta LIMIT 1")
    row = cursor.fetchone()
    if row is None:
        return ""
    return str(row[0])


def _insert_snapshot(cursor: pymysql.cursors.Cursor, manifest: Manifest) -> None:
    cursor.execute(
        """
        INSERT INTO market_data_snapshots (
            snapshot_id, provider, asset_class, start_date, end_date,
            retrieved_at, content_sha256, terms_checked_at, permission_status
        ) VALUES (%s, 'synthetic_fixture', 'forex', %s, %s, NULL, %s, NULL, 'not_applicable')
        """,
        (
            manifest.market_snapshot_id,
            manifest.start_date,
            manifest.end_date,
            manifest.market_snapshot_id,
        ),
    )


def _insert_dataset(cursor: pymysql.cursors.Cursor, manifest: Manifest) -> None:
    cursor.execute(
        """
        INSERT INTO dataset_meta (
            dataset_id, generator_seed, market_data_mode, market_snapshot_id,
            manifest_sha256, loaded_at
        ) VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP(6))
        """,
        (
            manifest.dataset_id,
            manifest.generator_seed,
            manifest.market_data_mode,
            manifest.market_snapshot_id,
            manifest.manifest_sha256,
        ),
    )


def _insert_csv(cursor: pymysql.cursors.Cursor, path: Path, sql: str) -> None:
    rows = list(_csv_rows(path))
    if rows:
        cursor.executemany(sql, rows)


def _csv_rows(path: Path) -> list[tuple[object, ...]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            return []
        names = list(reader.fieldnames)
        return [tuple(_cell(name, row[name]) for name in names) for row in reader]


def _cell(name: str, value: str) -> object:
    if name in _DECIMAL_COLUMNS:
        return Decimal(value)
    return value


def _assert_counts(cursor: pymysql.cursors.Cursor, manifest: Manifest) -> None:
    for item in manifest.files:
        table = item.name.removesuffix(".csv")
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        row = cursor.fetchone()
        count = 0 if row is None else int(row[0])
        if count != item.rows:
            raise ChecksumMismatch(table)


def _assert_no_orphans(cursor: pymysql.cursors.Cursor) -> None:
    for sql in _ORPHAN_QUERIES:
        cursor.execute(sql)
        row = cursor.fetchone()
        count = 0 if row is None else int(row[0])
        if count != 0:
            raise ChecksumMismatch("orphan")


def _assert_no_float_columns(cursor: pymysql.cursors.Cursor) -> None:
    cursor.execute("""
        SELECT COUNT(*) FROM information_schema.columns
        WHERE table_schema = DATABASE() AND data_type IN ('float', 'double')
        """)
    row = cursor.fetchone()
    count = 0 if row is None else int(row[0])
    if count != 0:
        raise ChecksumMismatch("float")


@dataclass(frozen=True)
class MysqlEndpoint:
    """The fields PyMySQL needs from a SQLAlchemy URL."""

    host: str
    port: int
    user: str
    password: str
    database: str


def mysql_endpoint(url: str) -> MysqlEndpoint:
    """Parse a mysql URL into typed connection fields."""
    from sqlalchemy.engine.url import make_url

    parsed = make_url(url)
    database = parsed.database
    if not database:
        raise ChecksumMismatch("database")
    return MysqlEndpoint(
        host=parsed.host or "mysql",
        port=parsed.port or 3306,
        user=parsed.username or "",
        password=parsed.password or "",
        database=database,
    )


def connect_mysql(url: str, *, autocommit: bool) -> pymysql.Connection:
    """Open a connection without spreading an untyped mapping into PyMySQL."""
    endpoint = mysql_endpoint(url)
    return pymysql.connect(
        host=endpoint.host,
        port=endpoint.port,
        user=endpoint.user,
        password=endpoint.password,
        database=endpoint.database,
        autocommit=autocommit,
    )


_DECIMAL_COLUMNS = frozenset(
    {
        "notional_local",
        "mtm_local",
        "fx_rate_used",
        "mtm_usd",
        "notional_reported",
        "rate_to_usd",
    }
)

_INSERT_COUNTERPARTIES = """
INSERT INTO counterparties (cpty_id, name, statement_fx_source, valuation_method)
VALUES (%s, %s, %s, %s)
"""
_INSERT_TRADES = """
INSERT INTO trades (
    trade_id, cpty_id, instrument, ccy, notional_local, maturity_date,
    direction, booking_ref, cpty_ref
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
"""
_INSERT_VALUATIONS = """
INSERT INTO valuations_internal (
    trade_id, val_date, mtm_local, fx_rate_used, fx_source, mtm_usd, method
) VALUES (%s, %s, %s, %s, %s, %s, %s)
"""
_INSERT_STATEMENTS = """
INSERT INTO statements_cpty (
    cpty_id, cpty_ref, val_date, asof_date, instrument, ccy, maturity_date,
    direction, notional_reported, mtm_local, fx_rate_used, fx_source, mtm_usd,
    method, account_ref
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""
_INSERT_FX = """
INSERT INTO fx_rates (
    source, ccy, rate_date, rate_to_usd, rate_kind, anchor_snapshot_id, origin
) VALUES (%s, %s, %s, %s, %s, %s, %s)
"""
_ORPHAN_QUERIES = (
    """
    SELECT COUNT(*) FROM trades t
    LEFT JOIN counterparties c ON c.cpty_id = t.cpty_id
    WHERE c.cpty_id IS NULL
    """,
    """
    SELECT COUNT(*) FROM valuations_internal v
    LEFT JOIN trades t ON t.trade_id = v.trade_id
    WHERE t.trade_id IS NULL
    """,
    """
    SELECT COUNT(*) FROM fx_rates f
    LEFT JOIN market_data_snapshots s ON s.snapshot_id = f.anchor_snapshot_id
    WHERE s.snapshot_id IS NULL
    """,
)


def main() -> int:
    """Load using LOADER_DATABASE_URL from the external settings file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="specific timestamped dataset run directory")
    args = parser.parse_args()
    url = Settings().loader_database_url
    if not url:
        print("LOADER_DATABASE_URL is required", file=sys.stderr)
        return 2
    try:
        run(url, resolve_output_dir(args.out))
    except (ChecksumMismatch, ReferencedBreaks) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
