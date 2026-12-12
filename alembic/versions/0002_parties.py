"""counterparties, trades, valuations, statements, and fixings."""

from pathlib import Path

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the counterparties, trades, valuations, statements, and fixings."""
    _execute_sql_file("0002_parties.sql")


def downgrade() -> None:
    """Drop this revision's tables. Use a scratch database."""
    op.drop_table("fx_rates")
    op.drop_table("statements_cpty")
    op.drop_table("valuations_internal")
    op.drop_table("trades")
    op.drop_table("counterparties")


def _execute_sql_file(name: str) -> None:
    sql_path = Path(__file__).resolve().parents[1] / "sql" / name
    script = sql_path.read_text(encoding="utf-8")
    for statement in script.split(";"):
        stripped = statement.strip()
        if stripped:
            op.execute(stripped)
