"""Offline tests for the local-only Massive snapshot downloader."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest

from data.market import fetch_massive_fx as fetcher
from data.parser import csvWriter

BASE_URL = "https://api.massive.com"
API_KEY = "abcdefgh"


def _timestamp(year: int, month: int, day: int) -> int:
    return int(datetime(year, month, day, tzinfo=UTC).timestamp() * 1000)


BAR_DAY1 = _timestamp(2026, 3, 2)
BAR_DAY2 = _timestamp(2026, 3, 3)


class FakeSession(fetcher.HttpSession):
    def __init__(self, responses: list[fetcher.HttpResponse]) -> None:
        self.responses = responses
        self.requests: list[tuple[str, fetcher.Params | None, dict[str, str]]] = []

    def get(
        self,
        url: str,
        params: fetcher.Params | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> fetcher.HttpResponse:
        del timeout
        self.requests.append((url, params, dict(headers or {})))
        return self.responses.pop(0)

    def close(self) -> None:
        return None


@pytest.mark.parametrize("status", (401, 403))
def test_authentication_failures_are_not_retried(
    status: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    session = FakeSession([_response(status, {}, {})])
    csv_path, manifest_path = _outputs(tmp_path)

    result = _run(session, csv_path, manifest_path)

    assert result == 1
    assert len(session.requests) == 1
    assert API_KEY not in capsys.readouterr().err
    assert not csv_path.exists()
    assert not manifest_path.exists()


@pytest.mark.parametrize("status", (429, 503))
def test_transient_status_retries_within_attempt_cap(status: int, tmp_path: Path) -> None:
    headers = {"Retry-After": "0"} if status == 429 else {}
    success = _page([_bar(BAR_DAY1), _bar(BAR_DAY2)])
    session = FakeSession([_response(status, headers, {}), success])
    csv_path, manifest_path = _outputs(tmp_path)
    waits: list[float] = []

    result = _run(session, csv_path, manifest_path, waits.append)

    assert result == 0
    assert len(session.requests) == 2
    assert len(waits) == 1
    assert len(csv_path.read_text(encoding="utf-8").splitlines()) == 3
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["row_count"] == 2


def test_pagination_deduplicates_bars_and_keeps_bearer_header(tmp_path: Path) -> None:
    first = _page([_bar(BAR_DAY1)], next_url=f"{BASE_URL}/next?cursor=2")
    second = _page([_bar(BAR_DAY1), _bar(BAR_DAY2)])
    session = FakeSession([first, second])
    csv_path, manifest_path = _outputs(tmp_path)

    assert _run(session, csv_path, manifest_path) == 0
    assert [request[0] for request in session.requests] == [
        f"{BASE_URL}/v2/aggs/ticker/C:EURUSD/range/1/day/2026-03-02/2026-03-03",
        f"{BASE_URL}/next?cursor=2",
    ]
    assert all(request[2]["Authorization"] == f"Bearer {API_KEY}" for request in session.requests)
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["row_count"] == 2


def test_foreign_next_url_is_rejected_without_writing(tmp_path: Path) -> None:
    first = _page([_bar(BAR_DAY1)], next_url="https://attacker.invalid/steal")
    session = FakeSession([first])
    csv_path, manifest_path = _outputs(tmp_path)

    assert _run(session, csv_path, manifest_path) == 1
    assert len(session.requests) == 1
    assert not csv_path.exists()
    assert not manifest_path.exists()


def test_results_count_and_completeness_fail_without_snapshot(tmp_path: Path) -> None:
    session = FakeSession([_page([_bar(BAR_DAY1)], results_count=0)])
    csv_path, manifest_path = _outputs(tmp_path)

    assert _run(session, csv_path, manifest_path) == 1
    assert not csv_path.exists()
    assert not manifest_path.exists()


def test_missing_business_date_fails_without_snapshot(tmp_path: Path) -> None:
    session = FakeSession([_page([_bar(BAR_DAY1)])])
    csv_path, manifest_path = _outputs(tmp_path)

    assert _run(session, csv_path, manifest_path) == 1
    assert not csv_path.exists()
    assert not manifest_path.exists()


def test_http_success_with_error_status_is_not_treated_as_empty_data(tmp_path: Path) -> None:
    response = _response(200, {}, {"status": "ERROR", "resultsCount": 0, "results": []})
    session = FakeSession([response])
    csv_path, manifest_path = _outputs(tmp_path)

    assert _run(session, csv_path, manifest_path) == 1
    assert not csv_path.exists()
    assert not manifest_path.exists()


def test_key_never_appears_in_output_or_logs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    session = FakeSession([_page([_bar(BAR_DAY1), _bar(BAR_DAY2)])])
    csv_path, manifest_path = _outputs(tmp_path)

    assert _run(session, csv_path, manifest_path) == 0
    assert API_KEY not in csv_path.read_text(encoding="utf-8")
    assert API_KEY not in manifest_path.read_text(encoding="utf-8")
    assert API_KEY not in capsys.readouterr().out


def test_retry_after_over_cap_stops_immediately(tmp_path: Path) -> None:
    session = FakeSession([_response(429, {"Retry-After": "21"}, {})])
    csv_path, manifest_path = _outputs(tmp_path)

    assert _run(session, csv_path, manifest_path) == 1
    assert len(session.requests) == 1
    assert not csv_path.exists()
    assert not manifest_path.exists()


def test_two_file_write_restores_previous_snapshot_on_rename_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    csv_path, manifest_path = _outputs(tmp_path)
    csv_path.write_bytes(b"old csv")
    manifest_path.write_bytes(b"old manifest")
    replace = csvWriter.os.replace
    replacements = 0

    def fail_second_replace(source: Path, target: Path) -> None:
        nonlocal replacements
        replacements += 1
        if replacements == 2:
            raise OSError("failed second rename")
        replace(source, target)

    monkeypatch.setattr(csvWriter.os, "replace", fail_second_replace)
    with pytest.raises(OSError, match="second rename"):
        csvWriter.write_atomic_pair(csv_path, b"new csv", manifest_path, b"new manifest")

    assert csv_path.read_bytes() == b"old csv"
    assert manifest_path.read_bytes() == b"old manifest"
    assert not csv_path.with_name(csv_path.name + ".tmp").exists()
    assert not manifest_path.with_name(manifest_path.name + ".tmp").exists()


def test_attempts_are_limited_to_three(tmp_path: Path) -> None:
    session = FakeSession([])
    csv_path, manifest_path = _outputs(tmp_path)
    result = fetcher.run(
        [
            "--from",
            "2026-03-02",
            "--to",
            "2026-03-02",
            "--symbols",
            "C:EURUSD",
            "--max-attempts",
            "4",
            "--out",
            str(csv_path),
            "--manifest",
            str(manifest_path),
            "--skip-gitignore-check",
        ],
        session=session,
        env={"MASSIVE_API_KEY": API_KEY, "MASSIVE_BASE_URL": BASE_URL},
    )
    assert result == 2
    assert session.requests == []


def _run(
    session: FakeSession,
    csv_path: Path,
    manifest_path: Path,
    sleep: Callable[[float], None] = lambda _: None,
) -> int:
    return fetcher.run(
        [
            "--from",
            "2026-03-02",
            "--to",
            "2026-03-03",
            "--symbols",
            "C:EURUSD",
            "--out",
            str(csv_path),
            "--manifest",
            str(manifest_path),
            "--skip-gitignore-check",
        ],
        session=session,
        sleep=sleep,
        env={"MASSIVE_API_KEY": API_KEY, "MASSIVE_BASE_URL": BASE_URL},
    )


def _outputs(directory: Path) -> tuple[Path, Path]:
    return directory / "bars.csv", directory / "manifest.json"


def _response(status_code: int, headers: dict[str, str], payload: object) -> fetcher.HttpResponse:
    return fetcher.HttpResponse(status_code, headers, payload)


def _page(
    rows: list[dict[str, int | float]],
    next_url: str = "",
    results_count: int | None = None,
) -> fetcher.HttpResponse:
    count = len(rows) if results_count is None else results_count
    return _response(
        200,
        {},
        {"status": "OK", "resultsCount": count, "results": rows, "next_url": next_url},
    )


def _bar(timestamp: int) -> dict[str, int | float]:
    return {
        "t": timestamp,
        "o": 1.1,
        "h": 1.2,
        "l": 1.0,
        "c": 1.15,
        "v": 0,
        "vw": 1.1,
        "n": 1,
    }
