"""Static database contracts that run without a local MySQL service."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = ROOT / "alembic/sql"
POST_MIGRATE = ROOT / "db/post_migrate/001_post_migrate.sql"


def test_data_migrations_create_the_synthetic_dataset_tables() -> None:
    dataset = (SQL_DIR / "0001_dataset.sql").read_text(encoding="utf-8")
    parties = (SQL_DIR / "0002_parties.sql").read_text(encoding="utf-8")
    breaks = (SQL_DIR / "0003_breaks.sql").read_text(encoding="utf-8")

    for table in ("dataset_meta", "market_data_snapshots", "market_prices"):
        assert f"CREATE TABLE {table}" in dataset
    for table in (
        "counterparties",
        "trades",
        "valuations_internal",
        "statements_cpty",
        "fx_rates",
    ):
        assert f"CREATE TABLE {table}" in parties
    assert "CREATE TABLE breaks" in breaks
    assert "DECIMAL(18,10)" in parties


def test_monetary_and_rate_columns_are_decimal() -> None:
    schema = "\n".join(path.read_text(encoding="utf-8") for path in SQL_DIR.glob("*.sql"))
    assert "FLOAT" not in schema.upper()
    assert "DOUBLE" not in schema.upper()
    assert re.search(r"mtm_usd\s+DECIMAL", schema)
    assert "rate_to_usd         DECIMAL(18,10)" in schema


def test_mcp_and_app_grants_exclude_market_inputs_and_provenance() -> None:
    sql = POST_MIGRATE.read_text(encoding="utf-8")
    app_grants = sql.split("-- ---------- views for the MCP server", maxsplit=1)[0]
    mcp_grants = sql.rsplit("REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'mcp_ro'@'%';", maxsplit=1)[1]

    for table in ("valuations_internal", "statements_cpty", "fx_rates", "market_prices"):
        assert f"ON markmatch.{table} TO 'app_rw'" not in app_grants
    assert "GRANT SELECT ON markmatch.v_fx_rates" in mcp_grants
    assert "GRANT INSERT" not in mcp_grants
    assert "GRANT UPDATE" not in mcp_grants
    assert "GRANT DELETE" not in mcp_grants
    assert "origin" not in _view(sql, "v_fx_rates")
    assert "market_prices" not in mcp_grants


def test_local_stack_uses_external_secret_file_and_private_mysql() -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    compose_helper = (ROOT / "scripts/compose.sh").read_text(encoding="utf-8")
    mysql_service = compose.split("  mysql:", maxsplit=1)[1].split("  redis:", maxsplit=1)[0]

    assert "image: mysql:8.4" in mysql_service
    assert '"127.0.0.1:3308:3306"' in mysql_service
    assert "$HOME/.config/env_vars/mark_match/.env" in compose_helper
    assert 'docker compose --env-file "$env_file"' in compose_helper
    assert not (ROOT / ".env").exists()


def _view(script: str, name: str) -> str:
    marker = f"VIEW {name} AS"
    start = script.index(marker)
    end = script.index(";", start)
    return script[start:end]
