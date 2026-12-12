"""users and password reset tokens."""

from pathlib import Path

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the users and password reset tokens."""
    _execute_sql_file("0004_users.sql")


def downgrade() -> None:
    """Drop this revision's tables. Use a scratch database."""
    op.drop_table("password_reset_tokens")
    op.drop_table("users")


def _execute_sql_file(name: str) -> None:
    sql_path = Path(__file__).resolve().parents[1] / "sql" / name
    script = sql_path.read_text(encoding="utf-8")
    for statement in script.split(";"):
        stripped = statement.strip()
        if stripped:
            op.execute(stripped)
