"""Settings load from the external env file, not a project-local .env."""

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic_settings import SettingsConfigDict

from app.core.config import ENV_FILE, Settings


def _load_isolated(env_file: Path) -> Settings:
    class Isolated(Settings):
        model_config = SettingsConfigDict(
            env_file=env_file,
            env_file_encoding="utf-8",
            extra="ignore",
        )

    return Isolated()


def test_settings_ignore_project_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("JWT_SECRET=from-project-env\n", encoding="utf-8")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    settings = _load_isolated(tmp_path / "missing.env")
    assert settings.jwt_secret == ""


def test_settings_build_without_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = _load_isolated(tmp_path / "missing.env")
    assert isinstance(settings.senior_gate_usd, Decimal)
    assert settings.senior_gate_usd == Decimal("25000")
    assert settings.database_url == ""
    assert settings.migrator_database_url == ""
    assert settings.loader_database_url == ""


def test_settings_use_the_required_external_env_file() -> None:
    assert Path.home() / ".config" / "env_vars" / "mark_match" / ".env" == ENV_FILE
