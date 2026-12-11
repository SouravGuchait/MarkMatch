"""Offline tests for fetch_massive_fx.py. No network, no API key, no real sleeping."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "data" / "market"))
import fetch_massive_fx as m  # noqa: E402

KEY = "SECRET-KEY-DO-NOT-LEAK-123"
BASE = "https://api.massive.com"
START, END = "2026-03-02", "2026-03-06"  # Mon..Fri
LOOKBACK_START = "2026-02-27"  # Fri before, to test a 6-date window


# ----------------------------- fakes and helpers ---------------------------- #


class FakeResponse:
    def __init__(self, status=200, data=None, headers=None, bad_json=False):
        self.status_code = status
        self._data = data
        self.headers = headers or {}
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._data


class FakeSession:
    """Returns scripted responses in order; an Exception instance is raised."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        pass


def ms(day: str) -> int:
    d = datetime.fromisoformat(day).replace(tzinfo=UTC)
    return int(d.timestamp() * 1000)


def bar(day: str, close=1.1):
    return {
        "t": ms(day),
        "o": close,
        "h": close,
        "l": close,
        "c": close,
        "v": 10,
        "vw": close,
        "n": 5,
    }


def business_days(start=START, end=END):
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    return [
        (s + timedelta(i)).isoformat()
        for i in range((e - s).days + 1)
        if (s + timedelta(i)).weekday() < 5
    ]


def ok_page(days, next_url=None, status="OK", close=1.1):
    page = {"status": status, "results": [bar(d, close) for d in days]}
    if next_url:
        page["next_url"] = next_url
    return FakeResponse(200, page)


def full_ok(symbols):
    return [ok_page(business_days()) for _ in symbols]


def argv(tmp_path, symbols="C:EURUSD", extra=None, start=START, end=END):
    a = [
        "--from",
        start,
        "--to",
        end,
        "--symbols",
        symbols,
        "--out",
        str(tmp_path / "raw" / "fx.csv"),
        "--manifest",
        str(tmp_path / "snap" / "manifest.json"),
        "--skip-gitignore-check",
    ]
    return a + (extra or [])


class Sleeps:
    def __init__(self):
        self.values = []

    def __call__(self, secs):
        self.values.append(secs)


def go(tmp_path, script, symbols="C:EURUSD", extra=None, start=START, end=END):
    session = FakeSession(script)
    sleeps = Sleeps()
    code = m.run(
        argv(tmp_path, symbols, extra, start, end),
        session=session,
        sleep=sleeps,
        env={"MASSIVE_API_KEY": KEY},
    )
    return code, session, sleeps


# --------------------------------- happy path -------------------------------- #


def test_happy_path_writes_csv_and_manifest(tmp_path, capsys):
    code, session, _ = go(tmp_path, full_ok(["C:EURUSD"]))
    assert code == 0
    csv_path = tmp_path / "raw" / "fx.csv"
    manifest = json.loads((tmp_path / "snap" / "manifest.json").read_text())
    assert csv_path.exists()
    assert manifest["row_count"] == 5
    assert manifest["snapshot_id"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    assert manifest["permission_status"] == "unconfirmed"
    assert session.calls[0]["headers"]["Authorization"] == f"Bearer {KEY}"


def test_rate_date_is_utc_date_of_window_start(tmp_path):
    go(tmp_path, full_ok(["C:EURUSD"]))
    first = (tmp_path / "raw" / "fx.csv").read_text().splitlines()[1]
    assert ",2026-03-02T00:00:00+00:00,2026-03-02," in first


def test_snapshot_is_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    go(a, full_ok(["C:EURUSD"]))
    go(b, full_ok(["C:EURUSD"]))
    assert (a / "raw" / "fx.csv").read_bytes() == (b / "raw" / "fx.csv").read_bytes()


# ----------------------------- retry / no-retry rules ------------------------ #


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_client_errors_are_not_retried(tmp_path, capsys, status):
    code, session, sleeps = go(tmp_path, [FakeResponse(status, {})])
    assert code == 1
    assert len(session.calls) == 1
    assert sleeps.values == []
    err = capsys.readouterr().err
    assert "C:EURUSD" in err and "2026-03-02..2026-03-06" in err  # ticker/date context
    assert not (tmp_path / "raw" / "fx.csv").exists()


def test_429_is_retried_and_retry_after_honoured(tmp_path):
    script = [FakeResponse(429, {}, {"Retry-After": "7"})] + full_ok(["C:EURUSD"])
    code, session, sleeps = go(tmp_path, script)
    assert code == 0
    assert len(session.calls) == 2
    assert sleeps.values == [7.0]


def test_5xx_is_retried_within_cap_then_fails(tmp_path, capsys):
    script = [FakeResponse(503, {}), FakeResponse(502, {}), FakeResponse(500, {})]
    code, session, _ = go(tmp_path, script)
    assert code == 1
    assert len(session.calls) == 3  # MAX_API_ATTEMPTS total
    assert "C:EURUSD" in capsys.readouterr().err


def test_retry_after_longer_than_limit_fails_fast(tmp_path, capsys):
    code, session, sleeps = go(tmp_path, [FakeResponse(429, {}, {"Retry-After": "600"})])
    assert code == 1
    assert len(session.calls) == 1 and sleeps.values == []
    assert "Retry later" in capsys.readouterr().err


@pytest.mark.parametrize("exc", [requests.Timeout("t"), requests.ConnectionError("c")])
def test_network_errors_are_retried(tmp_path, exc):
    code, session, sleeps = go(tmp_path, [exc] + full_ok(["C:EURUSD"]))
    assert code == 0
    assert len(session.calls) == 2 and len(sleeps.values) == 1


def test_invalid_json_gives_clear_error(tmp_path, capsys):
    code, _, _ = go(tmp_path, [FakeResponse(200, None, bad_json=True)])
    assert code == 1
    assert "not valid JSON" in capsys.readouterr().err


# ------------------------------- response checks ----------------------------- #


def test_error_status_without_results_fails(tmp_path, capsys):
    code, _, _ = go(tmp_path, [FakeResponse(200, {"status": "ERROR", "results": []})])
    assert code == 1
    assert "unexpected response status" in capsys.readouterr().err
    assert not (tmp_path / "raw" / "fx.csv").exists()


def test_pagination_followed_and_duplicates_removed(tmp_path):
    days = business_days()
    next_url = f"{BASE}/v2/aggs/cursor/abc"
    script = [
        ok_page(days[:3], next_url=next_url),
        ok_page(days[2:]),  # day[2] repeated on page 2
    ]
    code, session, _ = go(tmp_path, script)
    assert code == 0
    assert session.calls[1]["url"] == next_url
    assert session.calls[1]["params"] is None
    assert json.loads((tmp_path / "snap" / "manifest.json").read_text())["row_count"] == 5


def test_foreign_next_url_is_rejected_and_key_not_sent(tmp_path, capsys):
    script = [ok_page(business_days()[:2], next_url="https://evil.example.com/steal")]
    code, session, _ = go(tmp_path, script)
    assert code == 1
    assert len(session.calls) == 1  # never contacted the foreign host
    assert "different host" in capsys.readouterr().err


def test_http_next_url_is_rejected(tmp_path):
    script = [ok_page(business_days()[:2], next_url="http://api.massive.com/x")]
    code, session, _ = go(tmp_path, script)
    assert code == 1 and len(session.calls) == 1


# -------------------------- completeness and weekends ------------------------ #


def test_missing_date_fails_and_writes_nothing(tmp_path, capsys):
    days = business_days()
    code, _, _ = go(tmp_path, [ok_page(days[:2] + days[3:])])  # skip the 3rd day
    assert code == 1
    err = capsys.readouterr().err
    assert "missing bars" in err and days[2] in err
    assert not (tmp_path / "raw" / "fx.csv").exists()
    assert not (tmp_path / "snap" / "manifest.json").exists()


def test_failed_run_leaves_previous_snapshot_untouched(tmp_path):
    go(tmp_path, full_ok(["C:EURUSD"]))
    csv_path = tmp_path / "raw" / "fx.csv"
    before = csv_path.read_bytes()
    code, _, _ = go(tmp_path, [ok_page(business_days()[:2])])  # incomplete second run
    assert code == 1
    assert csv_path.read_bytes() == before


def test_one_incomplete_symbol_blocks_the_whole_snapshot(tmp_path):
    script = [ok_page(business_days()), ok_page(business_days()[:4])]
    code, _, _ = go(tmp_path, script, symbols="C:EURUSD,C:GBPUSD")
    assert code == 1
    assert not (tmp_path / "raw" / "fx.csv").exists()


def test_weekend_bar_fails_by_default(tmp_path, capsys):
    days = business_days() + ["2026-03-01"]  # a Sunday inside an extended window
    code, _, _ = go(tmp_path, [ok_page(days)], start="2026-03-01", end=END)
    assert code == 1
    assert "weekend" in capsys.readouterr().err


def test_weekend_bar_dropped_when_policy_is_drop(tmp_path):
    days = business_days("2026-03-01", END) + ["2026-03-01"]
    code, _, _ = go(
        tmp_path, [ok_page(days)], start="2026-03-01", end=END, extra=["--weekend-policy", "drop"]
    )
    assert code == 0
    assert json.loads((tmp_path / "snap" / "manifest.json").read_text())["row_count"] == 5


def test_two_bars_same_date_are_ambiguous(tmp_path, capsys):
    d = business_days()
    page = ok_page(d)
    page._data["results"].append({**bar(d[0]), "t": ms(d[0]) + 3_600_000})  # same UTC date
    code, _, _ = go(tmp_path, [page])
    assert code == 1
    assert "same date" in capsys.readouterr().err


def test_min_interval_between_symbols(tmp_path):
    code, _, sleeps = go(
        tmp_path,
        full_ok(["a", "b"]),
        symbols="C:EURUSD,C:GBPUSD",
        extra=["--min-interval-seconds", "12"],
    )
    assert code == 0
    assert sleeps.values == [12.0]


# --------------------------------- secrets ---------------------------------- #


def test_api_key_never_appears_in_outputs_or_messages(tmp_path, capsys):
    go(tmp_path, full_ok(["C:EURUSD"]))
    go(tmp_path / "second", [FakeResponse(403, {})])
    out = capsys.readouterr()
    assert KEY not in out.out and KEY not in out.err
    for path in (tmp_path).rglob("*"):
        if path.is_file():
            assert KEY not in path.read_text()


def test_missing_key_exits_2(tmp_path, capsys):
    code = m.run(argv(tmp_path), session=FakeSession([]), sleep=Sleeps(), env={})
    assert code == 2
    assert "MASSIVE_API_KEY" in capsys.readouterr().err


def test_cli_reads_key_from_settings_when_process_env_is_empty(tmp_path, monkeypatch):
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.setattr(m, "_settings_api_key", lambda: KEY)
    session = FakeSession(full_ok(["C:EURUSD"]))
    code = m.run(argv(tmp_path), session=session, sleep=Sleeps())
    assert code == 0
    assert session.calls[0]["headers"]["Authorization"] == f"Bearer {KEY}"


def test_process_env_is_used_without_reading_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("MASSIVE_API_KEY", KEY)

    def _unexpected() -> str:
        raise AssertionError("settings should not be read when the process env is set")

    monkeypatch.setattr(m, "_settings_api_key", _unexpected)
    session = FakeSession(full_ok(["C:EURUSD"]))
    code = m.run(argv(tmp_path), session=session, sleep=Sleeps())
    assert code == 0
    assert session.calls[0]["headers"]["Authorization"] == f"Bearer {KEY}"


# ------------------------------- input validation ---------------------------- #


@pytest.mark.parametrize("symbols", ["EURUSD", "C:eur", "C:EURUSD/../x", "C:EURUSD;rm"])
def test_bad_ticker_format_rejected_before_any_request(tmp_path, symbols):
    session = FakeSession([])
    code = m.run(
        argv(tmp_path, symbols), session=session, sleep=Sleeps(), env={"MASSIVE_API_KEY": KEY}
    )
    assert code == 2 and session.calls == []


def test_bad_date_order_and_format(tmp_path):
    for a, b in (("2026-03-06", "2026-03-02"), ("03/02/2026", "2026-03-06")):
        code = m.run(
            argv(tmp_path, start=a, end=b),
            session=FakeSession([]),
            sleep=Sleeps(),
            env={"MASSIVE_API_KEY": KEY},
        )
        assert code == 2


def test_non_https_base_url_rejected(tmp_path):
    code = m.run(
        argv(tmp_path),
        session=FakeSession([]),
        sleep=Sleeps(),
        env={"MASSIVE_API_KEY": KEY, "MASSIVE_BASE_URL": "http://api.massive.com"},
    )
    assert code == 2


def test_gitignore_guard_blocks_unignored_output(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(m, "is_gitignored", lambda p: False)
    args = argv(tmp_path)
    args.remove("--skip-gitignore-check")
    session = FakeSession([])
    code = m.run(args, session=session, sleep=Sleeps(), env={"MASSIVE_API_KEY": KEY})
    assert code == 2 and session.calls == []
    assert "not gitignored" in capsys.readouterr().err


def test_gitignore_guard_allows_ignored_output(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "is_gitignored", lambda p: True)
    args = argv(tmp_path)
    args.remove("--skip-gitignore-check")
    code = m.run(
        args,
        session=FakeSession(full_ok(["C:EURUSD"])),
        sleep=Sleeps(),
        env={"MASSIVE_API_KEY": KEY},
    )
    assert code == 0
