"""Gate threshold. No framework or provider imports."""

from decimal import Decimal


def gate_required(abs_diff: Decimal, threshold: Decimal) -> int:
    """Return 2 at or above the threshold, otherwise 1."""
    if abs_diff >= threshold:
        return 2
    return 1
