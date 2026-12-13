"""Load the validated policy parameters shared by domain behavior and policy text."""

from pathlib import Path

import yaml

from app.schema.policy_parameters import PolicyParameters

POLICY_PARAMETERS_PATH = Path(__file__).resolve().parents[2] / "config/policy_parameters.yaml"


def load_policy_parameters(path: Path) -> PolicyParameters:
    """Read and validate the YAML policy parameters."""
    raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    return PolicyParameters.model_validate(raw)
