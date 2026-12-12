"""Schemas for market data inputs and snapshots."""

from pydantic import BaseModel


class SnapshotManifest(BaseModel):
    """Fetcher manifest fields used to verify a frozen Massive snapshot."""

    snapshot_id: str
