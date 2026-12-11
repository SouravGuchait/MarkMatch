#!/usr/bin/env python3
"""Download daily FX reference bars from Massive (formerly Polygon.io).

Market observations only. This script does not generate trades, valuations,
counterparties or reconciliation breaks.

LICENSING: use only where your Massive plan and written permissions allow it.
Massive's individual licence is personal, non-commercial use and restricts
sharing, redistribution and AI use. Keep the output files local (gitignored).

Behaviour guarantees
- The API key is read from MASSIVE_API_KEY in the process environment, or, when
  that is unset, from the external env file loaded by app.core.config.Settings.
  The key is never written to any output, log line or exception message.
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
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import requests

DEFAULT_BASE_URL = "https://api.massive.com"
MAX_API_ATTEMPTS = 3
MIN_ATTEMPTS = 1
MAX_ATTEMPTS_CAP = 5
TIMEOUT_SECONDS = 30
MAX_RETRY_AFTER_SECONDS = 60
MAX_BACKOFF_SECONDS = 20
MAX_PAGES = 100
WEEKDAY_SATURDAY = 5
HTTP_BAD_REQUEST = 400
HTTP_TOO_MANY = 429
HTTP_SERVER_ERROR = 500
HTTP_STATUS_MAX = 599
PAGE_LIMIT = 50000
ALLOWED_STATUS = {"OK", "DELAYED"}
TICKER_RE = re.compile(r"^C:[A-Z]{6}$")
# Verify each ticker (and whether USDJPY/USDCHF must be used and inverted)
# against Massive's Forex tickers reference and your plan before relying on it.
DEFAULT_SYMBOLS = ["C:EURUSD", "C:GBPUSD", "C:JPYUSD", "C:CHFUSD"]
DEFAULT_CSV = Path("data/market/raw/massive_fx_daily.csv")
DEFAULT_MANIFEST = Path("data/market/snapshots/massive_fx_manifest.json")
CSV_COLUMNS = [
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
    "adjusted",
]
BarScalar = str | int | float | bool | None
Bar = dict[str, BarScalar]
Params = dict[str, str | int]


class MassiveRequestError(RuntimeError):
    """Raised for any download or validation failure. Never contains the key."""


class _Stop(Exception):
    """CLI validation failed. The text is safe to print."""

    def __init__(self, code: int, text: str) -> None:
        super().__init__(text)
        self.code = code
        self.text = text


class HttpResponse:
    """Status, headers, and a JSON body. Adapts both requests and test fakes."""

    def __init__(self, status_code: int, headers: Mapping[str, str], payload: object) -> None:
        self.status_code = status_code
        self.headers = headers
        self._payload = payload

    def json(self) -> object:
        if isinstance(self._payload, BaseException):
            raise self._payload
        return self._payload


class HttpSession:
    """HTTP GET plus close. Tests pass their own object with this shape."""

    def get(
        self,
        url: str,
        params: Params | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


@dataclass(frozen=True)
class CliArgs:
    start_date: str
    end_date: str
    symbols: str
    out: Path
    manifest: Path
    max_attempts: int
    min_interval_seconds: float
    weekend_policy: str
    plan_label: str
    skip_gitignore_check: bool


@dataclass(frozen=True)
class Ready:
    args: CliArgs
    api_key: str
    base_url: str
    start: date
    end: date
    symbols: list[str]


@dataclass(frozen=True)
class Call:
    session: HttpSession
    api_key: str
    max_attempts: int
    sleep: Callable[[float], None]


@dataclass(frozen=True)
class Window:
    start: date
    end: date
    expected: set[date]
    weekend_policy: str


class _RequestsSession(HttpSession):
    def __init__(self) -> None:
        self._inner = requests.Session()

    def get(
        self,
        url: str,
        params: Params | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        response = self._inner.get(
            url,
            params=params,
            headers=dict(headers or {}),
            timeout=timeout,
        )
        return _wrap_response(response)

    def close(self) -> None:
        self._inner.close()


def _wrap_response(response: requests.Response) -> HttpResponse:
    header_pairs = {str(key): str(value) for key, value in response.headers.items()}
    try:
        payload: object = response.json()
    except ValueError as exc:
        payload = exc
    return HttpResponse(response.status_code, header_pairs, payload)


def get_args(argv: list[str] | None = None) -> CliArgs:
    parser = argparse.ArgumentParser(description="Download daily Massive FX bars.")
    parser.add_argument("--from", dest="start_date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--to", dest="end_date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--out", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--max-attempts", type=int, default=MAX_API_ATTEMPTS)
    parser.add_argument(
        "--min-interval-seconds",
        type=float,
        default=0.0,
        help="Pause between symbols (use if your plan has a call limit).",
    )
    parser.add_argument(
        "--weekend-policy",
        choices=("fail", "drop"),
        default="fail",
        help="What to do if the API returns weekend-dated bars. Inspect "
        "real output once before choosing 'drop'.",
    )
    parser.add_argument(
        "--plan-label",
        default="unspecified",
        help="Free-text label of your Massive plan, stored in the manifest.",
    )
    parser.add_argument("--skip-gitignore-check", action="store_true")
    namespace = parser.parse_args(argv)
    return CliArgs(
        start_date=_as_str(namespace.start_date),
        end_date=_as_str(namespace.end_date),
        symbols=_as_str(namespace.symbols),
        out=_as_path(namespace.out),
        manifest=_as_path(namespace.manifest),
        max_attempts=_as_int(namespace.max_attempts),
        min_interval_seconds=_as_float(namespace.min_interval_seconds),
        weekend_policy=_as_str(namespace.weekend_policy),
        plan_label=_as_str(namespace.plan_label),
        skip_gitignore_check=_as_bool(namespace.skip_gitignore_check),
    )


def _as_str(value: object) -> str:
    if isinstance(value, str):
        return value
    raise _Stop(2, "Invalid text argument.")


def _as_path(value: object) -> Path:
    if isinstance(value, Path):
        return value
    if isinstance(value, str):
        return Path(value)
    raise _Stop(2, "Invalid path argument.")


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _Stop(2, "Invalid integer argument.")
    return value


def _as_float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _Stop(2, "Invalid number argument.")
    return float(value)


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    raise _Stop(2, "Invalid flag argument.")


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
    return [
        start + timedelta(offset)
        for offset in range(days)
        if (start + timedelta(offset)).weekday() < WEEKDAY_SATURDAY
    ]


def same_origin(url: str, base_url: str) -> bool:
    parsed, base = urlparse(url), urlparse(base_url)
    return parsed.scheme == "https" and (parsed.scheme, parsed.netloc) == (base.scheme, base.netloc)


def backoff_seconds(attempt: int) -> float:
    return min(2 ** (attempt - 1), MAX_BACKOFF_SECONDS) + random.random()


def retry_wait(response: HttpResponse, attempt: int, context: str) -> float:
    retry_after = response.headers.get("Retry-After")
    if retry_after is None:
        return backoff_seconds(attempt)
    wait = _retry_after_seconds(retry_after)
    if wait is None:
        return backoff_seconds(attempt)
    if wait > MAX_RETRY_AFTER_SECONDS:
        raise MassiveRequestError(
            f"{context}: server asked to wait {wait:.0f}s "
            f"(limit {MAX_RETRY_AFTER_SECONDS}s). Retry later."
        )
    return max(wait, 0.0)


def _retry_after_seconds(retry_after: str) -> float | None:
    try:
        return float(retry_after)
    except ValueError:
        return None


def request_json(call: Call, url: str, params: Params | None, context: str) -> dict[str, object]:
    for attempt in range(MIN_ATTEMPTS, call.max_attempts + 1):
        response = _send(call, url, params, attempt, context)
        if response is None:
            continue
        if _should_retry(call, response, attempt, context):
            continue
        return _decode_json(response, context)
    raise MassiveRequestError(f"{context}: request ended without a response.")


def _send(
    call: Call,
    url: str,
    params: Params | None,
    attempt: int,
    context: str,
) -> HttpResponse | None:
    try:
        return call.session.get(
            url,
            params=params,
            headers={"Authorization": f"Bearer {call.api_key}"},
            timeout=TIMEOUT_SECONDS,
        )
    except (requests.Timeout, requests.ConnectionError) as exc:
        if attempt == call.max_attempts:
            raise MassiveRequestError(
                f"{context}: network failure after {call.max_attempts} attempts "
                f"({type(exc).__name__})."
            ) from None
        call.sleep(backoff_seconds(attempt))
        return None
    except requests.RequestException as exc:
        raise MassiveRequestError(
            f"{context}: HTTP request failed ({type(exc).__name__})."
        ) from None


def _should_retry(call: Call, response: HttpResponse, attempt: int, context: str) -> bool:
    code = response.status_code
    if _transient(code):
        if attempt == call.max_attempts:
            raise MassiveRequestError(
                f"{context}: temporary failure after {call.max_attempts} attempts (HTTP {code})."
            )
        call.sleep(retry_wait(response, attempt, context))
        return True
    if code >= HTTP_BAD_REQUEST:
        raise MassiveRequestError(
            f"{context}: Massive rejected the request (HTTP {code}). "
            "Check API key, ticker, date range and plan entitlement."
        )
    return False


def _transient(code: int) -> bool:
    if code == HTTP_TOO_MANY:
        return True
    return HTTP_SERVER_ERROR <= code <= HTTP_STATUS_MAX


def _decode_json(response: HttpResponse, context: str) -> dict[str, object]:
    try:
        data = response.json()
    except ValueError:
        raise MassiveRequestError(f"{context}: response was not valid JSON.") from None
    if not isinstance(data, dict):
        raise MassiveRequestError(f"{context}: unexpected response shape.")
    return {str(key): item for key, item in data.items()}


def fetch_one_symbol(
    call: Call, symbol: str, start_date: str, end_date: str, base_url: str
) -> list[Bar]:
    context = f"{symbol} {start_date}..{end_date}"
    url = f"{base_url}/v2/aggs/ticker/{symbol}/range/1/day/{start_date}/{end_date}"
    params: Params | None = {"adjusted": "true", "sort": "asc", "limit": PAGE_LIMIT}
    rows: list[Bar] = []
    seen_urls: set[str] = set()
    pages = 0
    while url:
        pages += 1
        _page_limit(pages, context)
        data = request_json(call, url, params, context)
        rows.extend(_bars_from_page(data, symbol, context))
        url = _next_page(data, base_url, seen_urls, context)
        params = None
    return rows


def _page_limit(pages: int, context: str) -> None:
    if pages > MAX_PAGES:
        raise MassiveRequestError(f"{context}: pagination exceeded {MAX_PAGES} pages.")


def _bars_from_page(data: dict[str, object], symbol: str, context: str) -> list[Bar]:
    status = data.get("status")
    if status not in ALLOWED_STATUS:
        raise MassiveRequestError(f"{context}: unexpected response status {status!r}.")
    raw = data.get("results") or []
    if not isinstance(raw, list):
        raise MassiveRequestError(f"{context}: malformed bar (no timestamp).")
    return [_one_bar(item, symbol, context) for item in raw]


def _one_bar(item: object, symbol: str, context: str) -> Bar:
    try:
        fields = _bar_fields(item)
        observed = datetime.fromtimestamp(_millis(fields["t"]) / 1000, tz=UTC)
    except (KeyError, TypeError, ValueError):
        raise MassiveRequestError(f"{context}: malformed bar (no timestamp).") from None
    return {
        "provider": "massive",
        "asset_class": "forex",
        "ticker": symbol,
        "observation_ts": observed.isoformat(),
        "rate_date": observed.date().isoformat(),
        "open": _scalar(fields.get("o")),
        "high": _scalar(fields.get("h")),
        "low": _scalar(fields.get("l")),
        "close": _scalar(fields.get("c")),
        "volume": _scalar(fields.get("v")),
        "vwap": _scalar(fields.get("vw")),
        "transactions": _scalar(fields.get("n")),
        "adjusted": True,
    }


def _bar_fields(item: object) -> dict[str, object]:
    if not isinstance(item, dict):
        raise TypeError
    return {str(key): value for key, value in item.items()}


def _millis(raw: object) -> int:
    if isinstance(raw, int | float | str) and not isinstance(raw, bool):
        return int(raw)
    raise TypeError


def _scalar(raw: object) -> BarScalar:
    if raw is None or isinstance(raw, str | int | float):
        return raw
    return str(raw)


def _next_page(data: dict[str, object], base_url: str, seen: set[str], context: str) -> str:
    raw = data.get("next_url") or ""
    if not isinstance(raw, str) or not raw:
        return ""
    if not same_origin(raw, base_url):
        raise MassiveRequestError(f"{context}: refusing to follow next_url to a different host.")
    if raw in seen:
        raise MassiveRequestError(f"{context}: pagination loop detected.")
    seen.add(raw)
    return raw


def validate_snapshot(
    rows_by_symbol: dict[str, list[Bar]],
    start: date,
    end: date,
    weekend_policy: str,
) -> dict[str, list[Bar]]:
    """Return cleaned rows per symbol or raise. Enforces completeness."""
    window = Window(start, end, set(expected_business_dates(start, end)), weekend_policy)
    return {symbol: _clean_symbol(symbol, rows, window) for symbol, rows in rows_by_symbol.items()}


def _clean_symbol(symbol: str, rows: list[Bar], window: Window) -> list[Bar]:
    unique = {_row_identity(row): row for row in rows}
    kept, weekend_count = _in_window(list(unique.values()), window.start, window.end)
    _apply_weekend_policy(symbol, weekend_count, window.weekend_policy)
    _reject_duplicates(symbol, kept)
    _reject_missing(symbol, kept, window.expected)
    return sorted(kept, key=_observation_key)


def _row_identity(row: Bar) -> tuple[str, str]:
    return str(row["ticker"]), str(row["observation_ts"])


def _in_window(rows: list[Bar], start: date, end: date) -> tuple[list[Bar], int]:
    kept: list[Bar] = []
    weekend_count = 0
    for row in rows:
        rate_date = date.fromisoformat(str(row["rate_date"]))
        if rate_date < start or rate_date > end:
            continue
        if rate_date.weekday() >= WEEKDAY_SATURDAY:
            weekend_count += 1
            continue
        kept.append(row)
    return kept, weekend_count


def _apply_weekend_policy(symbol: str, weekend_count: int, weekend_policy: str) -> None:
    if weekend_count == 0:
        return
    if weekend_policy == "fail":
        raise MassiveRequestError(
            f"{symbol}: {weekend_count} weekend-dated bar(s) returned. Inspect the "
            "data, then rerun with --weekend-policy drop if appropriate. "
            "No snapshot written."
        )
    print(f"  warning: dropped {weekend_count} weekend bar(s) for {symbol}", file=sys.stderr)


def _reject_duplicates(symbol: str, kept: list[Bar]) -> None:
    per_date: dict[str, int] = {}
    for row in kept:
        rate_date = str(row["rate_date"])
        per_date[rate_date] = per_date.get(rate_date, 0) + 1
    dupes = sorted(day for day, count in per_date.items() if count > 1)
    if dupes:
        raise MassiveRequestError(
            f"{symbol}: several bars map to the same date {dupes}. No snapshot written."
        )


def _reject_missing(symbol: str, kept: list[Bar], expected: set[date]) -> None:
    present = {date.fromisoformat(str(row["rate_date"])) for row in kept}
    missing = sorted(day.isoformat() for day in expected - present)
    if missing:
        raise MassiveRequestError(f"{symbol}: missing bars for {missing}. No snapshot written.")


def _observation_key(row: Bar) -> str:
    return str(row["observation_ts"])


def serialise_csv(rows: list[Bar]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for row in sorted(rows, key=_csv_key):
        writer.writerow(row)
    return buf.getvalue().encode("utf-8")


def _csv_key(row: Bar) -> tuple[str, str]:
    return str(row["ticker"]), str(row["observation_ts"])


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def is_gitignored(path: Path) -> bool | None:
    """True/False if inside a git repo; None if git is unavailable or not a repo."""
    try:
        result = subprocess.run(
            ["git", "check-ignore", "-q", str(path)],
            capture_output=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None
    return {0: True, 1: False}.get(result.returncode)


def run(
    argv: list[str] | None = None,
    *,
    session: HttpSession | None = None,
    sleep: Callable[[float], None] = time.sleep,
    env: Mapping[str, str] | None = None,
) -> int:
    try:
        ready = _ready(get_args(argv), _environ(env))
    except _Stop as stop:
        print(stop.text, file=sys.stderr)
        return stop.code
    return _fetch_and_write(ready, session, sleep)


def _environ(env: Mapping[str, str] | None) -> Mapping[str, str]:
    if env is not None:
        return env
    return _process_environ()


def _process_environ() -> Mapping[str, str]:
    if os.environ.get("MASSIVE_API_KEY", "").strip():
        return os.environ
    api_key = _settings_api_key()
    if not api_key:
        return os.environ
    merged = dict(os.environ)
    merged["MASSIVE_API_KEY"] = api_key
    return merged


def _settings_api_key() -> str:
    from pydantic import ValidationError

    from app.core.config import Settings

    try:
        api_key = Settings().massive_api_key.strip()
    except ValidationError:
        raise _Stop(2, "Could not read MASSIVE_API_KEY from the MarkMatch env file.") from None
    return api_key


def _ready(args: CliArgs, environ: Mapping[str, str]) -> Ready:
    api_key = _api_key(environ)
    base_url = _base_url(environ)
    _attempt_limit(args.max_attempts)
    start, end = _dates(args.start_date, args.end_date)
    symbols = _symbols(args.symbols)
    _gitignore_targets(args)
    return Ready(args, api_key, base_url, start, end, symbols)


def _api_key(environ: Mapping[str, str]) -> str:
    api_key = environ.get("MASSIVE_API_KEY", "").strip()
    if api_key:
        return api_key
    raise _Stop(2, "Missing MASSIVE_API_KEY environment variable.")


def _base_url(environ: Mapping[str, str]) -> str:
    configured = environ.get("MASSIVE_BASE_URL") or DEFAULT_BASE_URL
    base_url = configured.rstrip("/")
    if urlparse(base_url).scheme == "https":
        return base_url
    raise _Stop(2, "MASSIVE_BASE_URL must use https.")


def _attempt_limit(max_attempts: int) -> None:
    if MIN_ATTEMPTS <= max_attempts <= MAX_ATTEMPTS_CAP:
        return
    raise _Stop(2, "--max-attempts must be between 1 and 5.")


def _dates(start_date: str, end_date: str) -> tuple[date, date]:
    try:
        return parse_dates(start_date, end_date)
    except ValueError as exc:
        raise _Stop(2, str(exc)) from None


def _symbols(raw: str) -> list[str]:
    symbols = [piece.strip().upper() for piece in raw.split(",") if piece.strip()]
    if not symbols:
        raise _Stop(2, "Provide at least one FX ticker.")
    bad = [symbol for symbol in symbols if TICKER_RE.match(symbol) is None]
    if bad:
        raise _Stop(2, f"Invalid ticker format (expected like C:EURUSD): {bad}")
    return symbols


def _gitignore_targets(args: CliArgs) -> None:
    if args.skip_gitignore_check:
        return
    for target in (args.out, args.manifest):
        if is_gitignored(target) is False:
            raise _Stop(
                2,
                f"Refusing to write {target}: it is not gitignored. "
                "Add it to .gitignore or pass --skip-gitignore-check.",
            )


def _fetch_and_write(
    ready: Ready,
    session: HttpSession | None,
    sleep: Callable[[float], None],
) -> int:
    own_session = session is None
    active: HttpSession = _RequestsSession() if session is None else session
    try:
        rows_by_symbol = _collect(ready, active, sleep)
        return _write_outputs(ready, rows_by_symbol)
    except (MassiveRequestError, ValueError) as exc:
        print(f"Market data download failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if own_session:
            active.close()


def _collect(
    ready: Ready,
    session: HttpSession,
    sleep: Callable[[float], None],
) -> dict[str, list[Bar]]:
    rows_by_symbol: dict[str, list[Bar]] = {}
    for index, symbol in enumerate(ready.symbols):
        if index and ready.args.min_interval_seconds > 0:
            sleep(ready.args.min_interval_seconds)
        print(f"Fetching {symbol}...")
        call = Call(session, ready.api_key, ready.args.max_attempts, sleep)
        rows = fetch_one_symbol(
            call,
            symbol,
            ready.args.start_date,
            ready.args.end_date,
            ready.base_url,
        )
        print(f"  received {len(rows)} bars")
        rows_by_symbol[symbol] = rows
    return rows_by_symbol


def _write_outputs(ready: Ready, rows_by_symbol: dict[str, list[Bar]]) -> int:
    cleaned = validate_snapshot(rows_by_symbol, ready.start, ready.end, ready.args.weekend_policy)
    all_rows = [row for rows in cleaned.values() for row in rows]
    csv_bytes = serialise_csv(all_rows)
    snapshot_id = hashlib.sha256(csv_bytes).hexdigest()
    manifest_bytes = _manifest_bytes(ready, cleaned, all_rows, snapshot_id)
    write_atomic(ready.args.out, csv_bytes)
    write_atomic(ready.args.manifest, manifest_bytes)
    print(f"\nSaved {len(all_rows)} bars to {ready.args.out}")
    print(f"Snapshot ID: {snapshot_id}")
    print(f"Manifest: {ready.args.manifest}")
    print("Keep these files local unless your data licence permits sharing.")
    return 0


def _manifest_bytes(
    ready: Ready,
    cleaned: dict[str, list[Bar]],
    all_rows: list[Bar],
    snapshot_id: str,
) -> bytes:
    manifest: dict[str, object] = {
        "provider": "Massive (formerly Polygon.io)",
        "asset_class": "forex",
        "start_date": ready.args.start_date,
        "end_date": ready.args.end_date,
        "symbols": ready.symbols,
        "timespan": "1 day",
        "adjusted": True,
        "retrieved_at": datetime.now(UTC).isoformat(),
        "row_count": len(all_rows),
        "bars_per_symbol": {symbol: len(rows) for symbol, rows in cleaned.items()},
        "expected_business_dates": len(expected_business_dates(ready.start, ready.end)),
        "weekend_policy": ready.args.weekend_policy,
        "plan_label": ready.args.plan_label,
        "rate_date_rule": "UTC calendar date of the bar's window start (t)",
        "content_sha256": snapshot_id,
        "snapshot_id": snapshot_id,
        "output_file": str(ready.args.out),
        "terms_checked_at": None,
        "permission_status": "unconfirmed",
        "license_review_required_before_sharing": True,
    }
    return (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")


def main() -> int:
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
