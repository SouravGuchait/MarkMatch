"""The migrated SQL matches the Step 03A contracts."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / "alembic" / "sql"
REVISIONS = (
    "0001_dataset.sql",
    "0002_parties.sql",
    "0003_breaks.sql",
    "0004_users.sql",
    "0005_policy.sql",
    "0006_workflow.sql",
    "0007_audit.sql",
)


def test_seven_revisions_exist() -> None:
    for name in REVISIONS:
        assert (SQL / name).is_file()


def test_rejections_is_not_a_table() -> None:
    schema = "\n".join((SQL / name).read_text(encoding="utf-8") for name in REVISIONS)
    assert "CREATE TABLE rejections" not in schema


def test_escalated_manual_is_not_active() -> None:
    sql = (SQL / "0006_workflow.sql").read_text(encoding="utf-8")
    start = sql.index("active_break_id")
    generated = sql[start : sql.index("STORED", start)]
    assert "UNIQUE KEY uq_active_break" in sql
    assert "FINALIZING" in generated
    assert "ESCALATED_MANUAL" not in generated


def test_views_hide_origin_and_mask_account_refs() -> None:
    script = (ROOT / "db" / "post_migrate" / "001_post_migrate.sql").read_text(encoding="utf-8")
    assert "DEFINER = 'view_definer'@'%'" in script
    assert "account_ref_masked" in script
    fx_rates = _view(script, "v_fx_rates")
    assert "origin" not in fx_rates
    assert "anchor_snapshot_id" not in fx_rates
    for column in ("source", "ccy", "rate_date", "rate"):
        assert column in fx_rates


def _view(script: str, name: str) -> str:
    marker = f"VIEW {name} AS"
    start = script.index(marker)
    end = script.index(";", start)
    return script[start:end]
