"""dataset and market reference tables."""

from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the dataset and market reference tables."""
    _execute_sql_file("0001_dataset.sql")


def downgrade() -> None:
    """Drop this revision's tables. Use a scratch database."""
    op.drop_table("market_prices")
    op.drop_table("market_data_snapshots")
    op.drop_table("dataset_meta")


def _execute_sql_file(name: str) -> None:
    sql_path = Path(__file__).resolve().parents[1] / "sql" / name
    script = sql_path.read_text(encoding="utf-8")
    for statement in script.split(";"):
        stripped = statement.strip()
        if stripped:
            op.execute(stripped)
