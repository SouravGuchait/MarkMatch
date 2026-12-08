#!/usr/bin/env python3
"""Download daily FX reference bars from Massive (formerly Polygon.io).

Market observations only. This script does not generate trades, valuations,
counterparties or reconciliation breaks.

LICENSING: use only where your Massive plan and written permissions allow it.
Massive's individual licence is personal, non-commercial use and restricts
sharing, redistribution and AI use. Keep the output files local (gitignored).

Behaviour guarantees
- The API key is read from MASSIVE_API_KEY and never written to any output,
  log line or exception message.
- Either every requested ticker has a bar for every expected business date and
  a snapshot is written, or nothing is written and the previous snapshot is
  left untouched.
- Authentication, entitlement and malformed-request errors are never retried.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import random
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests

DEFAULT_BASE_URL = "https://api.massive.com"
MAX_API_ATTEMPTS = 3
TIMEOUT_SECONDS = 30
MAX_RETRY_AFTER_SECONDS = 60
MAX_BACKOFF_SECONDS = 20
MAX_PAGES = 100
ALLOWED_STATUS = {"OK", "DELAYED"}
TICKER_RE = re.compile(r"^C:[A-Z]{6}$")
# Verify each ticker (and whether USDJPY/USDCHF must be used and inverted)
# against Massive's Forex tickers reference and your plan before relying on it.
DEFAULT_SYMBOLS = ["C:EURUSD", "C:GBPUSD", "C:JPYUSD", "C:CHFUSD"]
DEFAULT_CSV = Path("data/market/raw/massive_fx_daily.csv")
DEFAULT_MANIFEST = Path("data/market/snapshots/massive_fx_manifest.json")
CSV_COLUMNS = [
    "provider", "asset_class", "ticker", "observation_ts", "rate_date",
    "open", "high", "low", "close", "volume", "vwap", "transactions", "adjusted",
]


class MassiveRequestError(RuntimeError):
    """Raised for any download or validation failure. Never contains the key."""


# --------------------------------------------------------------------------- #
# Arguments and small helpers
# --------------------------------------------------------------------------- #

def get_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Download daily Massive FX bars.")
    p.add_argument("--from", dest="start_date", required=True, help="YYYY-MM-DD")
    p.add_argument("--to", dest="end_date", required=True, help="YYYY-MM-DD")
    p.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    p.add_argument("--out", type=Path, default=DEFAULT_CSV)
    p.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    p.add_argument("--max-attempts", type=int, default=MAX_API_ATTEMPTS)
    p.add_argument("--min-interval-seconds", type=float, default=0.0,
                   help="Pause between symbols (use if your plan has a call limit).")
    p.add_argument("--weekend-policy", choices=("fail", "drop"), default="fail",
                   help="What to do if the API returns weekend-dated bars. Inspect "
                        "real output once before choosing 'drop'.")
    p.add_argument("--plan-label", default="unspecified",
                   help="Free-text label of your Massive plan, stored in the manifest.")
    p.add_argument("--skip-gitignore-check", action="store_true")
    return p.parse_args(argv)


def parse_dates(start_date: str, end_date: str) -> tuple[date, date]:
    try:
        start = datetime.strptime(start_date, "%Y-%m-%d").date()
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("Dates must use YYYY-MM-DD format.") from exc
    if start > end:
        raise ValueError("--from must be earlier than or equal to --to.")
    return start, end


def expected_business_dates(start: date, end: date) -> list[date]:
    days = (end - start).days + 1
    return [start + timedelta(d) for d in range(days)
            if (start + timedelta(d)).weekday() < 5]


def same_origin(url: str, base_url: str) -> bool:
    u, b = urlparse(url), urlparse(base_url)
    return u.scheme == "https" and (u.scheme, u.netloc) == (b.scheme, b.netloc)


def backoff_seconds(attempt: int) -> float:
    return min(2 ** (attempt - 1), MAX_BACKOFF_SECONDS) + random.random()


def retry_wait(response: Any, attempt: int, context: str) -> float:
    retry_after = response.headers.get("Retry-After")
    if retry_after is not None:
        try:
            wait = float(retry_after)
        except ValueError:
            wait = None  # HTTP-date form: fall back to backoff
        if wait is not None:
            if wait > MAX_RETRY_AFTER_SECONDS:
                raise MassiveRequestError(
                    f"{context}: server asked to wait {wait:.0f}s "
                    f"(limit {MAX_RETRY_AFTER_SECONDS}s). Retry later."
                )
            return max(wait, 0.0)
    return backoff_seconds(attempt)


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #

def request_json(
    session: Any,
    url: str,
    params: dict[str, Any] | None,
    api_key: str,
    max_attempts: int,
    sleep: Callable[[float], None],
    context: str,
) -> dict[str, Any]:
    for attempt in range(1, max_attempts + 1):
        try:
            response = session.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=TIMEOUT_SECONDS,
            )
        except (requests.Timeout, requests.ConnectionError) as exc:
            if attempt == max_attempts:
                raise MassiveRequestError(
                    f"{context}: network failure after {max_attempts} attempts "
                    f"({type(exc).__name__})."
                ) from None
            sleep(backoff_seconds(attempt))
            continue
        except requests.RequestException as exc:
            raise MassiveRequestError(
                f"{context}: HTTP request failed ({type(exc).__name__})."
            ) from None

        code = response.status_code
        if code == 429 or 500 <= code <= 599:
            if attempt == max_attempts:
                raise MassiveRequestError(
                    f"{context}: temporary failure after {max_attempts} attempts "
                    f"(HTTP {code})."
                )
            sleep(retry_wait(response, attempt, context))
            continue

        if code >= 400:
            raise MassiveRequestError(
                f"{context}: Massive rejected the request (HTTP {code}). "
                "Check API key, ticker, date range and plan entitlement."
            )

        try:
            data = response.json()
        except ValueError:
            raise MassiveRequestError(f"{context}: response was not valid JSON.") from None
        if not isinstance(data, dict):
            raise MassiveRequestError(f"{context}: unexpected response shape.")
        return data

    raise MassiveRequestError(f"{context}: request ended without a response.")


def fetch_one_symbol(
    session: Any,
    symbol: str,
    start_date: str,
    end_date: str,
    api_key: str,
    max_attempts: int,
    sleep: Callable[[float], None] = time.sleep,
    base_url: str = DEFAULT_BASE_URL,
) -> list[dict[str, Any]]:
    context = f"{symbol} {start_date}..{end_date}"
    url = f"{base_url}/v2/aggs/ticker/{symbol}/range/1/day/{start_date}/{end_date}"
    params: dict[str, Any] | None = {"adjusted": "true", "sort": "asc", "limit": 50000}
    rows: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    pages = 0

    while url:
        pages += 1
        if pages > MAX_PAGES:
            raise MassiveRequestError(f"{context}: pagination exceeded {MAX_PAGES} pages.")
        data = request_json(session, url, params, api_key, max_attempts, sleep, context)

        status = data.get("status")
        if status not in ALLOWED_STATUS:
            raise MassiveRequestError(f"{context}: unexpected response status {status!r}.")

        for item in data.get("results") or []:
            try:
                ts_ms = int(item["t"])
            except (KeyError, TypeError, ValueError):
                raise MassiveRequestError(f"{context}: malformed bar (no timestamp).") from None
            observed = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
            rows.append({
                "provider": "massive",
                "asset_class": "forex",
                "ticker": symbol,
                "observation_ts": observed.isoformat(),
                "rate_date": observed.date().isoformat(),  # UTC date of window start
                "open": item.get("o"),
                "high": item.get("h"),
                "low": item.get("l"),
                "close": item.get("c"),
                "volume": item.get("v"),
                "vwap": item.get("vw"),
                "transactions": item.get("n"),
                "adjusted": True,
            })

        next_url = data.get("next_url") or ""
        if next_url:
            # Never send the bearer token to a host other than the configured one.
            if not same_origin(next_url, base_url):
                raise MassiveRequestError(
                    f"{context}: refusing to follow next_url to a different host."
                )
            if next_url in seen_urls:
                raise MassiveRequestError(f"{context}: pagination loop detected.")
            seen_urls.add(next_url)
        url = next_url
        params = None  # cursor is already inside next_url

    return rows


# --------------------------------------------------------------------------- #
# Validation, serialisation, safe writing
# --------------------------------------------------------------------------- #

def validate_snapshot(
    rows_by_symbol: dict[str, list[dict[str, Any]]],
    start: date,
    end: date,
    weekend_policy: str,
) -> dict[str, list[dict[str, Any]]]:
    """Return cleaned rows per symbol or raise. Enforces completeness."""
    expected = set(expected_business_dates(start, end))
    cleaned: dict[str, list[dict[str, Any]]] = {}

    for symbol, rows in rows_by_symbol.items():
        unique = {(r["ticker"], r["observation_ts"]): r for r in rows}
        kept: list[dict[str, Any]] = []
        weekend_count = 0
        for r in unique.values():
            d = date.fromisoformat(r["rate_date"])
            if not (start <= d <= end):
                continue  # outside requested window: ignore
            if d.weekday() >= 5:
                weekend_count += 1
                continue
            kept.append(r)
        if weekend_count:
            if weekend_policy == "fail":
                raise MassiveRequestError(
                    f"{symbol}: {weekend_count} weekend-dated bar(s) returned. Inspect the "
                    "data, then rerun with --weekend-policy drop if appropriate. "
                    "No snapshot written."
                )
            print(f"  warning: dropped {weekend_count} weekend bar(s) for {symbol}",
                  file=sys.stderr)

        per_date: dict[str, int] = {}
        for r in kept:
            per_date[r["rate_date"]] = per_date.get(r["rate_date"], 0) + 1
        dupes = sorted(d for d, n in per_date.items() if n > 1)
        if dupes:
            raise MassiveRequestError(
                f"{symbol}: several bars map to the same date {dupes}. No snapshot written."
            )
        missing = sorted(d.isoformat() for d in expected - {date.fromisoformat(x) for x in per_date})
        if missing:
            raise MassiveRequestError(
                f"{symbol}: missing bars for {missing}. No snapshot written."
            )
        cleaned[symbol] = sorted(kept, key=lambda r: r["observation_ts"])
    return cleaned


def serialise_csv(rows: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for r in sorted(rows, key=lambda r: (r["ticker"], r["observation_ts"])):
        writer.writerow(r)
    return buf.getvalue().encode("utf-8")


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def is_gitignored(path: Path) -> bool | None:
    """True/False if inside a git repo; None if git is unavailable or not a repo."""
    try:
        result = subprocess.run(
            ["git", "check-ignore", "-q", str(path)], capture_output=True, check=False
        )
    except (FileNotFoundError, OSError):
        return None
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    return None


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #

def run(
    argv: list[str] | None = None,
    *,
    session: Any | None = None,
    sleep: Callable[[float], None] = time.sleep,
    env: dict[str, str] | None = None,
) -> int:
    args = get_args(argv)
    environ = os.environ if env is None else env

    api_key = environ.get("MASSIVE_API_KEY")
    if not api_key:
        print("Missing MASSIVE_API_KEY environment variable.", file=sys.stderr)
        return 2
    base_url = environ.get("MASSIVE_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    if urlparse(base_url).scheme != "https":
        print("MASSIVE_BASE_URL must use https.", file=sys.stderr)
        return 2
    if not 1 <= args.max_attempts <= 5:
        print("--max-attempts must be between 1 and 5.", file=sys.stderr)
        return 2

    try:
        start, end = parse_dates(args.start_date, args.end_date)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        print("Provide at least one FX ticker.", file=sys.stderr)
        return 2
    bad = [s for s in symbols if not TICKER_RE.match(s)]
    if bad:
        print(f"Invalid ticker format (expected like C:EURUSD): {bad}", file=sys.stderr)
        return 2

    if not args.skip_gitignore_check:
        for target in (args.out, args.manifest):
            if is_gitignored(target) is False:
                print(f"Refusing to write {target}: it is not gitignored. "
                      "Add it to .gitignore or pass --skip-gitignore-check.",
                      file=sys.stderr)
                return 2

    own_session = session is None
    session = session or requests.Session()
    try:
        rows_by_symbol: dict[str, list[dict[str, Any]]] = {}
        for i, symbol in enumerate(symbols):
            if i and args.min_interval_seconds > 0:
                sleep(args.min_interval_seconds)
            print(f"Fetching {symbol}...")
            rows = fetch_one_symbol(
                session, symbol, args.start_date, args.end_date,
                api_key, args.max_attempts, sleep, base_url,
            )
            print(f"  received {len(rows)} bars")
            rows_by_symbol[symbol] = rows

        cleaned = validate_snapshot(rows_by_symbol, start, end, args.weekend_policy)
        all_rows = [r for rows in cleaned.values() for r in rows]
        csv_bytes = serialise_csv(all_rows)
        snapshot_id = hashlib.sha256(csv_bytes).hexdigest()
        manifest = {
            "provider": "Massive (formerly Polygon.io)",
            "asset_class": "forex",
            "start_date": args.start_date,
            "end_date": args.end_date,
            "symbols": symbols,
            "timespan": "1 day",
            "adjusted": True,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "row_count": len(all_rows),
            "bars_per_symbol": {s: len(r) for s, r in cleaned.items()},
            "expected_business_dates": len(expected_business_dates(start, end)),
            "weekend_policy": args.weekend_policy,
            "plan_label": args.plan_label,
            "rate_date_rule": "UTC calendar date of the bar's window start (t)",
            "content_sha256": snapshot_id,
            "snapshot_id": snapshot_id,
            "output_file": str(args.out),
            "terms_checked_at": None,
            "permission_status": "unconfirmed",
            "license_review_required_before_sharing": True,
        }
        manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")

        # Both payloads are built; only now touch the filesystem.
        write_atomic(args.out, csv_bytes)
        write_atomic(args.manifest, manifest_bytes)

        print(f"\nSaved {len(all_rows)} bars to {args.out}")
        print(f"Snapshot ID: {snapshot_id}")
        print(f"Manifest: {args.manifest}")
        print("Keep these files local unless your data licence permits sharing.")
        return 0

    except (MassiveRequestError, ValueError) as exc:
        print(f"Market data download failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if own_session:
            session.close()


def main() -> int:
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
