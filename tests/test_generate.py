"""Offline acceptance tests for synthetic dataset generation."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.policy_parameters import POLICY_PARAMETERS_PATH, load_policy_parameters
from data.generate import (
    ALL_DATES,
    BREAK_DATES,
    CAUSE_TARGETS,
    FIXTURE,
    ROOT,
    detect_generated_breaks,
    generate,
    load_anchors,
)
from data.parser.csvWriter import create_run_directory
from scripts.load_data import load_manifest, verify_manifest_files

OUTPUT_FILES = (
    "counterparties.csv",
    "trades.csv",
    "valuations_internal.csv",
    "statements_cpty.csv",
    "fx_rates.csv",
    "breaks_truth.json",
    "dataset_manifest.json",
)


def test_timestamped_run_directory_uses_utc_microsecond_stamp(tmp_path: Path) -> None:
    local_time = datetime(
        2026, 12, 12, 12, 0, 0, 123456, tzinfo=timezone(timedelta(hours=5, minutes=30))
    )

    run_dir = create_run_directory(tmp_path, local_time)

    assert run_dir.name == "20261212T063000.123456Z"


def test_timestamped_run_directory_refuses_a_name_collision(tmp_path: Path) -> None:
    generated_at = datetime(2026, 12, 12, tzinfo=UTC)
    create_run_directory(tmp_path, generated_at)

    with pytest.raises(FileExistsError):
        create_run_directory(tmp_path, generated_at)


def test_default_dataset_is_reproducible_and_loader_compatible(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    manifest = generate(20260101, "synthetic_fixture", FIXTURE, first)
    generate(20260101, "synthetic_fixture", FIXTURE, second)

    assert {name: (first / name).read_bytes() for name in OUTPUT_FILES} == {
        name: (second / name).read_bytes() for name in OUTPUT_FILES
    }
    verify_manifest_files(first, load_manifest(first))
    assert manifest["market_snapshot_id"] == _sha256(FIXTURE)


@pytest.mark.parametrize("mode", ("synthetic_fixture", "massive_fx"))
def test_both_market_modes_match_planted_breaks(mode: str, tmp_path: Path) -> None:
    output = tmp_path / mode
    manifest_path = tmp_path / "snapshot_manifest.json"
    if mode == "massive_fx":
        manifest_path.write_text(json.dumps({"snapshot_id": _sha256(FIXTURE)}), encoding="utf-8")
    generate(
        20260101,
        mode,
        FIXTURE,
        output,
        manifest_path if mode == "massive_fx" else None,
    )

    truth = json.loads((output / "breaks_truth.json").read_text(encoding="utf-8"))
    target_counts = Counter(row["truth_cause"] for row in truth["breaks"])
    trades = _read_rows(output / "trades.csv")
    valuations = _read_rows(output / "valuations_internal.csv")
    statements = _read_rows(output / "statements_cpty.csv")
    parameters = load_policy_parameters(POLICY_PARAMETERS_PATH)
    detected = detect_generated_breaks(trades, valuations, statements, parameters)

    assert dict(target_counts) == CAUSE_TARGETS
    assert [row["break_id"] for row in truth["breaks"]] == [item[0] for item in detected]
    assert all(row["truth_cause"] != "NEGATIVE_CONTROL" for row in truth["breaks"])
    for cause, count in CAUSE_TARGETS.items():
        assert target_counts[cause] == count
    for cause in set(CAUSE_TARGETS) - {"ROUNDING"}:
        assert any(
            row["truth_cause"] == cause and row["expected_gate"] == 2 for row in truth["breaks"]
        )
    assert all(
        row["expected_behavior"] == ("escalate" if row["truth_cause"] == "MULTI" else "classify")
        for row in truth["breaks"]
    )
    gate_two_count = sum(row["expected_gate"] == 2 for row in truth["breaks"])
    assert 15 <= gate_two_count <= 21
    large_notional_count = sum(
        Decimal(row["notional_local"]) >= Decimal("30000000") for row in trades
    )
    assert large_notional_count == 18


def test_market_snapshot_changes_dataset_identity(tmp_path: Path) -> None:
    changed_fixture = tmp_path / "changed.csv"
    contents = FIXTURE.read_bytes()
    changed_fixture.write_bytes(contents.replace(b"1.0800000000", b"1.0810000000", 4))
    first = generate(20260101, "synthetic_fixture", FIXTURE, tmp_path / "first")
    second = generate(20260101, "synthetic_fixture", changed_fixture, tmp_path / "second")

    assert first["market_snapshot_id"] != second["market_snapshot_id"]
    assert first["dataset_id"] != second["dataset_id"]


def test_massive_output_cannot_be_written_inside_repository(tmp_path: Path) -> None:
    inside_repo = ROOT / "data/out"
    with pytest.raises(ValueError, match="outside the repository"):
        generate(20260101, "massive_fx", FIXTURE, inside_repo)
    assert not (inside_repo / ".env").exists()
    assert not (tmp_path / ".env").exists()


def test_massive_snapshot_csv_must_match_its_manifest(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({"snapshot_id": "0" * 64}), encoding="utf-8")

    with pytest.raises(ValueError, match="does not match its manifest"):
        generate(
            20260101,
            "massive_fx",
            FIXTURE,
            tmp_path / "generated",
            manifest_path,
        )


def test_massive_snapshot_manifest_must_have_valid_shape(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({"wrong_field": "value"}), encoding="utf-8")

    with pytest.raises(ValueError, match="invalid shape"):
        generate(
            20260101,
            "massive_fx",
            FIXTURE,
            tmp_path / "generated",
            manifest_path,
        )


def test_fixture_has_complete_positive_six_date_anchors() -> None:
    anchors = load_anchors(FIXTURE)
    assert len(anchors) == 24
    assert {day for _, day in anchors} == set(ALL_DATES)
    assert set(BREAK_DATES).issubset({day for _, day in anchors})
    assert all(anchor.rate_to_usd > 0 for anchor in anchors.values())


def test_generated_rates_are_complete_positive_and_bounded(tmp_path: Path) -> None:
    output = tmp_path / "generated"
    generate(20260101, "synthetic_fixture", FIXTURE, output)
    grouped: dict[tuple[str, str], list[tuple[str, Decimal]]] = {}
    for row in _read_rows(output / "fx_rates.csv"):
        rate = Decimal(row["rate_to_usd"])
        assert rate > 0
        grouped.setdefault((row["source"], row["ccy"]), []).append((row["rate_date"], rate))

    assert len(grouped) == 10
    for observations in grouped.values():
        ordered = sorted(observations)
        assert len(ordered) == len(ALL_DATES)
        for prior, current in zip(ordered, ordered[1:], strict=False):
            assert abs(current[1] / prior[1] - 1) < Decimal("0.03")


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
