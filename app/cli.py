"""Command-line entry point."""

from __future__ import annotations

from app.core.logging import configure_logging


def main() -> None:
    """Configure process logging. Later steps add CLI commands here."""
    configure_logging()
