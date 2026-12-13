"""Validated policy parameters shared by the domain and policy tooling."""

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class PolicyParameters(BaseModel):
    """Thresholds and limits rendered into the synthetic policy corpus."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tolerance_abs_usd: Decimal = Field(gt=0)
    tolerance_pct: Decimal = Field(gt=0)
    gate2_threshold_usd: Decimal = Field(gt=0)
    rounding_unit_usd: Decimal = Field(gt=0)
    confidence_floor: Decimal = Field(ge=0, le=1)
    max_reject_retries: int = Field(ge=0)
