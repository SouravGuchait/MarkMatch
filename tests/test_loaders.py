"""Loader checks that do not open the developer env file."""

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pymysql.err import IntegrityError

from app.domain.detection import InternalLine, StatementLine, assign_break_ids, detect
from scripts.load_data import (
    ChecksumMismatch,
    ReferencedBreaks,
    delete_loaded,
    load_manifest,
    reload_decision,
    verify_manifest_files,
)
from scripts.verify_planted import compare_keys, read_truth

_DAY = date(2026, 3, 2)
_THRESHOLD = Decimal("25000")


def test_committed_fixture_matches_its_manifest() -> None:
    out_dir = Path("data/out")
    verify_manifest_files(out_dir, load_manifest(out_dir))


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
    internals = [
        InternalLine("TRD-0001", "CP-ALPHA", "TRD-0001", _DAY, "EUR", Decimal("100000")),
        InternalLine("TRD-0002", "CP-ALPHA", "TRD-0002", _DAY, "EUR", Decimal("1000")),
    ]
    statements = [
        StatementLine("CP-ALPHA", "TRD-0001", _DAY, "EUR", Decimal("70000")),
        StatementLine("CP-ALPHA", "STMT-ONLY", _DAY, "EUR", Decimal("100")),
    ]
    numbered = assign_break_ids(detect(internals, statements, _THRESHOLD))
    detected = {
        (break_id, item.cpty_id, item.line_key, item.val_date.isoformat())
        for break_id, item in numbered
    }
    assert compare_keys(detected, planted, counts, targets) == []


class _BreakCursor:
    """Raises the foreign-key error MySQL uses when an investigation still points at a break."""

    def execute(self, query: str, args: Sequence[object] = ()) -> int:
        if query.startswith("DELETE FROM breaks"):
            raise IntegrityError(1451, "Cannot delete or update a parent row")
        return 0
