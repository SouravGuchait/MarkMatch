"""Compare loaded breaks with the truth file. The truth file is never inserted."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pymysql

from app.core.config import Settings
from scripts.load_data import OUT_DIR, connect_mysql

TRUTH_PATH = OUT_DIR / "breaks_truth.json"


def compare_keys(
    detected: set[tuple[str, str, str, str]],
    planted: set[tuple[str, str, str, str]],
    cause_counts: dict[str, int],
    targets: dict[str, int],
) -> list[str]:
    """Return a list of mismatches. An empty list means the sets agree."""
    errors: list[str] = []
    if detected != planted:
        errors.append("detected break keys do not match the truth file")
    if cause_counts != targets:
        errors.append("truth-file cause counts do not match the targets")
    return errors


def read_truth(path: Path) -> tuple[set[tuple[str, str, str, str]], dict[str, int], dict[str, int]]:
    """Read planted keys, cause counts, and targets from disk."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    keys: set[tuple[str, str, str, str]] = set()
    counts: dict[str, int] = {}
    for item in raw["breaks"]:
        keys.add(
            (
                str(item["break_id"]),
                str(item["cpty_id"]),
                str(item["line_key"]),
                str(item["val_date"]),
            )
        )
        cause = str(item["cause"])
        counts[cause] = counts.get(cause, 0) + 1
    targets = {str(name): int(count) for name, count in raw["targets"].items()}
    return keys, counts, targets


def read_detected(cursor: pymysql.cursors.Cursor) -> set[tuple[str, str, str, str]]:
    """Read break keys from MySQL."""
    cursor.execute("SELECT break_id, cpty_id, line_key, val_date FROM breaks")
    found: set[tuple[str, str, str, str]] = set()
    for break_id, cpty_id, line_key, val_date in cursor.fetchall():
        found.add((str(break_id), str(cpty_id), str(line_key), str(val_date)))
    return found


def run(url: str, truth_path: Path = TRUTH_PATH) -> int:
    """Exit 0 when the loaded breaks match the truth file."""
    planted, counts, targets = read_truth(truth_path)
    connection = connect_mysql(url, autocommit=True)
    try:
        detected = read_detected(connection.cursor())
    finally:
        connection.close()
    errors = compare_keys(detected, planted, counts, targets)
    for message in errors:
        print(message, file=sys.stderr)
    if errors:
        return 1
    return 0


def main() -> int:
    """Verify using LOADER_DATABASE_URL from the external settings file."""
    url = Settings().loader_database_url
    if not url:
        print("LOADER_DATABASE_URL is required", file=sys.stderr)
        return 2
    return run(url)


if __name__ == "__main__":
    raise SystemExit(main())
