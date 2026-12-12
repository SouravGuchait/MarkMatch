"""Serialize and write generated CSV and JSON artifacts."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path


def serialise_csv(
    rows: Sequence[Mapping[str, object]],
    fieldnames: Sequence[str],
    sort_by: tuple[str, ...] = (),
) -> bytes:
    """Serialize rows as stable UTF-8 CSV bytes."""
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    ordered_rows = sorted(rows, key=lambda row: tuple(str(row[key]) for key in sort_by))
    writer.writerows(ordered_rows)
    return output.getvalue().encode("utf-8")


def serialise_json(value: object) -> bytes:
    """Serialize a JSON-compatible value with stable formatting."""
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def write_bytes(path: Path, content: bytes) -> None:
    """Write bytes after creating the destination directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def create_run_directory(output_root: Path, generated_at: datetime | None = None) -> Path:
    """Create a unique UTC timestamped run directory beneath the output root."""
    timestamp = datetime.now(UTC) if generated_at is None else generated_at
    if timestamp.tzinfo is None:
        raise ValueError("generated_at must include a timezone")
    timestamp = timestamp.astimezone(UTC)
    run_dir = output_root / timestamp.strftime("%Y%m%dT%H%M%S.%fZ")
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_dir


def write_atomic_pair(first: Path, first_data: bytes, second: Path, second_data: bytes) -> None:
    """Stage both files and restore previous bytes if either rename fails."""
    if first.resolve() == second.resolve():
        raise ValueError("CSV and manifest paths must be different")
    first.parent.mkdir(parents=True, exist_ok=True)
    second.parent.mkdir(parents=True, exist_ok=True)
    first_tmp = first.with_name(first.name + ".tmp")
    second_tmp = second.with_name(second.name + ".tmp")
    previous_first = first.read_bytes() if first.exists() else None
    previous_second = second.read_bytes() if second.exists() else None
    try:
        first_tmp.write_bytes(first_data)
        second_tmp.write_bytes(second_data)
        os.replace(first_tmp, first)
        os.replace(second_tmp, second)
    except OSError:
        _restore_file(first, previous_first)
        _restore_file(second, previous_second)
        raise
    finally:
        first_tmp.unlink(missing_ok=True)
        second_tmp.unlink(missing_ok=True)


def write_generated_files(
    out_dir: Path,
    fieldnames_by_file: Mapping[str, Sequence[str]],
    rows_by_file: Mapping[str, Sequence[Mapping[str, object]]],
    truth: object,
) -> dict[str, dict[str, object]]:
    """Write generator CSVs and truth JSON, returning their CSV metadata."""
    out_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, dict[str, object]] = {}
    for filename, rows in rows_by_file.items():
        content = serialise_csv(rows, fieldnames_by_file[filename])
        write_bytes(out_dir / filename, content)
        files[filename] = {"rows": len(rows), "sha256": hashlib.sha256(content).hexdigest()}
    write_bytes(out_dir / "breaks_truth.json", serialise_json(truth))
    return files


def _restore_file(path: Path, previous: bytes | None) -> None:
    if previous is None:
        path.unlink(missing_ok=True)
    else:
        path.write_bytes(previous)
