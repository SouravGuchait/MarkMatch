"""audit chain tables.
Triggers, views, and grants live in db/post_migrate/001_post_migrate.sql.
"""

from pathlib import Path

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the audit chain tables."""
    _execute_sql_file("0007_audit.sql")


def downgrade() -> None:
    """Drop this revision's tables. Use a scratch database."""
    op.drop_table("audit_log")
    op.drop_table("audit_chain_heads")


def _execute_sql_file(name: str) -> None:
    sql_path = Path(__file__).resolve().parents[1] / "sql" / name
    script = sql_path.read_text(encoding="utf-8")
    for statement in script.split(";"):
        stripped = statement.strip()
        if stripped:
            op.execute(stripped)
