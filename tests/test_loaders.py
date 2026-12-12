"""Loader checks that do not open the developer env file."""

import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pymysql.err import IntegrityError

from app.domain.detection import InternalLine
from data.generate import detect_generated_breaks
from scripts import load_data
from scripts.load_breaks import filter_comparison_dates
from scripts.load_data import (
    ChecksumMismatch,
    ReferencedBreaks,
    delete_loaded,
    load_manifest,
    reload_decision,
    verify_manifest_files,
)
from scripts.verify_planted import compare_keys, read_truth


def test_committed_fixture_matches_its_manifest() -> None:
    out_dir = Path("data/out")
    verify_manifest_files(out_dir, load_manifest(out_dir))


def test_loader_uses_latest_completed_timestamped_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs_dir = tmp_path / "runs"
    earlier = runs_dir / "20261212T120000.000001Z"
    latest = runs_dir / "20261212T120000.000002Z"
    incomplete = runs_dir / "20261212T120000.000003Z"
    earlier.mkdir(parents=True)
    latest.mkdir()
    incomplete.mkdir()
    (earlier / "dataset_manifest.json").touch()
    (latest / "dataset_manifest.json").touch()
    monkeypatch.setattr(load_data, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(load_data, "OUT_DIR", tmp_path / "legacy")

    assert load_data.resolve_output_dir() == latest


def test_loader_uses_legacy_fixture_when_no_run_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(load_data, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(load_data, "OUT_DIR", tmp_path / "legacy")

    assert load_data.resolve_output_dir() == tmp_path / "legacy"


def test_loader_prefers_explicit_dataset_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(load_data, "RUNS_DIR", tmp_path / "runs")
    selected = tmp_path / "selected-run"

    assert load_data.resolve_output_dir(selected) == selected


def test_checksum_mismatch_refuses(tmp_path: Path) -> None:
    out_dir = Path("data/out")
    manifest_path = out_dir / "dataset_manifest.json"
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name in raw["files"]:
        (tmp_path / name).write_text((out_dir / name).read_text(encoding="utf-8"), encoding="utf-8")
    raw["files"]["trades.csv"]["sha256"] = "0" * 64
    (tmp_path / "dataset_manifest.json").write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ChecksumMismatch):
        verify_manifest_files(tmp_path, load_manifest(tmp_path))


def test_same_dataset_is_a_noop() -> None:
    assert reload_decision("DS-1", "DS-1") == "skip"
    assert reload_decision("", "DS-1") == "load"
    assert reload_decision("DS-1", "DS-2") == "replace"


def test_referenced_breaks_refuse_reload() -> None:
    with pytest.raises(ReferencedBreaks):
        delete_loaded(_BreakCursor())


def test_truth_keys_match_the_detector() -> None:
    planted, counts, targets = read_truth(Path("data/out/breaks_truth.json"))
    trades = _read_rows(Path("data/out/trades.csv"))
    valuations = _read_rows(Path("data/out/valuations_internal.csv"))
    statements = _read_rows(Path("data/out/statements_cpty.csv"))
    numbered = detect_generated_breaks(trades, valuations, statements)
    detected = {
        (break_id, item.cpty_id, item.line_key, item.val_date.isoformat())
        for break_id, item in numbered
    }
    assert compare_keys(detected, planted, counts, targets) == []


def test_break_loader_skips_lookback_valuations() -> None:
    lookback = InternalLine(
        "TRD-00001", "CP-ALPHA", "REF-1", date(2026, 2, 27), "EUR", Decimal("1000")
    )
    reporting_date = InternalLine(
        "TRD-00001", "CP-ALPHA", "REF-1", date(2026, 3, 2), "EUR", Decimal("1100")
    )

    internals = filter_comparison_dates([lookback, reporting_date], {date(2026, 3, 2)})

    assert internals == [reporting_date]


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


class _BreakCursor:
    """Raises the foreign-key error MySQL uses when an investigation still points at a break."""

    def execute(self, query: str, args: tuple[object, ...] = ()) -> int:
        if query.startswith("DELETE FROM breaks"):
            raise IntegrityError(1451, "Cannot delete or update a parent row")
        return 0
