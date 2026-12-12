"""investigations and workflow records."""

from pathlib import Path

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the investigations and workflow records."""
    _execute_sql_file("0006_workflow.sql")


def downgrade() -> None:
    """Drop this revision's tables. Use a scratch database."""
    op.drop_table("dispute_drafts")
    op.drop_table("approvals")
    op.drop_table("findings")
    op.drop_table("retrieved_clauses")
    op.drop_table("evidence")
    op.drop_table("investigations")


def _execute_sql_file(name: str) -> None:
    sql_path = Path(__file__).resolve().parents[1] / "sql" / name
    script = sql_path.read_text(encoding="utf-8")
    for statement in script.split(";"):
        stripped = statement.strip()
        if stripped:
            op.execute(stripped)
