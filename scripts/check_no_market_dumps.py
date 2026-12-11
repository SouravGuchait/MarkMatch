"""Refuse staged local market downloads and snapshot manifests."""

from __future__ import annotations

import sys
from pathlib import PurePosixPath

_BLOCKED_PARTS = (
    ("data", "market", "raw"),
    ("data", "market", "snapshots"),
)


def is_blocked(path: str) -> bool:
    """Return whether a repo-relative path is a local market dump."""
    parts = PurePosixPath(path.replace("\\", "/")).parts
    for blocked in _BLOCKED_PARTS:
        width = len(blocked)
        last = len(parts) - width + 1
        windows = (parts[index : index + width] for index in range(last))
        if blocked in windows:
            return True
    return False


def main(argv: list[str]) -> int:
    """Exit 1 when any argument points at raw market data or a snapshot."""
    blocked = [path for path in argv[1:] if is_blocked(path)]
    if not blocked:
        return 0
    print("refusing market dumps:", file=sys.stderr)
    for path in blocked:
        print(path, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
