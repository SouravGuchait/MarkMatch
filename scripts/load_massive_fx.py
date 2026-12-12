"""Load a verified Massive FX snapshot into the private market tables."""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

import pymysql
from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from data.market.fetch_massive_fx import DEFAULT_CSV, DEFAULT_MANIFEST
from scripts.load_data import connect_mysql


class SnapshotManifest(BaseModel):
    """Validated metadata written by the Massive fetcher."""

    provider: str
    asset_class: Literal["forex"]
    start_date: date
    end_date: date
    retrieved_at: datetime
    row_count: int
    symbols: list[str]
    content_sha256: str
    snapshot_id: str
    terms_checked_at: datetime | None
    permission_status: Literal["not_applicable", "unconfirmed", "granted", "denied"]


def read_snapshot(
    csv_path: Path, manifest_path: Path
) -> tuple[SnapshotManifest, list[tuple[object, ...]]]:
    """Validate input files and return metadata plus DB-ready rows."""
    content = csv_path.read_bytes()
    try:
        manifest = SnapshotManifest.model_validate_json(manifest_path.read_bytes())
    except (OSError, ValidationError, ValueError) as exc:
        raise ValueError("Invalid Massive snapshot manifest") from exc
    digest = hashlib.sha256(content).hexdigest()
    if digest != manifest.content_sha256 or digest != manifest.snapshot_id:
        raise ValueError("Massive snapshot checksum does not match its manifest")
    rows = _read_csv_rows(csv_path, manifest)
    if len(rows) != manifest.row_count:
        raise ValueError("Massive CSV row count does not match its manifest")
    return manifest, rows


def _read_csv_rows(csv_path: Path, manifest: SnapshotManifest) -> list[tuple[object, ...]]:
    required = [
        "provider",
        "asset_class",
        "ticker",
        "observation_ts",
        "rate_date",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "vwap",
        "transactions",
    ]
    rows: list[tuple[object, ...]] = []
    try:
        with csv_path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != required + ["adjusted"]:
                raise ValueError("Unexpected Massive CSV columns")
            for row in reader:
                rows.append(_parse_snapshot_row(row, required, manifest))
    except (OSError, csv.Error, KeyError, TypeError, ValueError, InvalidOperation) as exc:
        raise ValueError(f"Invalid Massive CSV: {exc}") from exc
    return rows


def _parse_snapshot_row(
    row: dict[str, str | None], required: list[str], manifest: SnapshotManifest
) -> tuple[object, ...]:
    values = {key: row.get(key) for key in required}
    if any(value is None for value in values.values()):
        raise ValueError("Incomplete Massive CSV row")
    complete = {key: value for key, value in values.items() if value is not None}
    ticker = complete["ticker"]
    if ticker not in manifest.symbols:
        raise ValueError("CSV ticker is absent from manifest")
    observed = datetime.fromisoformat(complete["observation_ts"])
    if observed.tzinfo is None:
        raise ValueError("Observation timestamp must include a timezone")
    observed = observed.astimezone(UTC).replace(tzinfo=None)
    rate_date = date.fromisoformat(complete["rate_date"])
    if not manifest.start_date <= rate_date <= manifest.end_date:
        raise ValueError("Rate date is outside the manifest window")
    numbers = [
        Decimal(complete[key]) if complete[key] else None
        for key in ("open", "high", "low", "close", "volume", "vwap")
    ]
    if numbers[3] is None or numbers[3] <= 0:
        raise ValueError("Close price must be positive")
    transactions = int(complete["transactions"]) if complete["transactions"] else None
    return (
        manifest.snapshot_id,
        "massive",
        ticker,
        observed,
        rate_date,
        *numbers[:4],
        numbers[4],
        numbers[5],
        transactions,
    )


def load(csv_path: Path, manifest_path: Path, url: str) -> int:
    """Insert a snapshot transactionally; matching existing snapshots are no-ops."""
    manifest, rows = read_snapshot(csv_path, manifest_path)
    connection = connect_mysql(url, autocommit=False)
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT content_sha256 FROM market_data_snapshots WHERE snapshot_id=%s",
            (manifest.snapshot_id,),
        )
        existing = cursor.fetchone()
        if existing is not None:
            if str(existing[0]) != manifest.content_sha256:
                raise ValueError("Existing snapshot metadata conflicts with input")
            cursor.execute(
                "SELECT COUNT(*) FROM market_prices WHERE snapshot_id=%s", (manifest.snapshot_id,)
            )
            count_row = cursor.fetchone()
            if count_row is None or int(count_row[0]) != len(rows):
                raise ValueError("Existing snapshot row count conflicts with input")
            connection.commit()
            print(f"Snapshot already loaded: {manifest.snapshot_id}")
            return 0
        cursor.execute(
            "INSERT INTO market_data_snapshots (snapshot_id, provider, asset_class, start_date, end_date, retrieved_at, content_sha256, terms_checked_at, permission_status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                manifest.snapshot_id,
                manifest.provider,
                manifest.asset_class,
                manifest.start_date,
                manifest.end_date,
                manifest.retrieved_at.astimezone(UTC).replace(tzinfo=None),
                manifest.content_sha256,
                manifest.terms_checked_at,
                manifest.permission_status,
            ),
        )
        if rows:
            cursor.executemany(
                "INSERT INTO market_prices (snapshot_id, provider, ticker, observation_ts, rate_date, open_px, high_px, low_px, close_px, volume, vwap, transactions) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                rows,
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    print(f"Loaded {len(rows)} market prices for snapshot {manifest.snapshot_id}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    args = parser.parse_args()
    url = Settings().loader_database_url
    if not url:
        print("LOADER_DATABASE_URL is required", file=sys.stderr)
        return 2
    try:
        return load(args.csv, args.manifest, url)
    except (OSError, ValueError, pymysql.MySQLError) as exc:
        print(f"Massive FX load failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
