"""Priority One history (priority_events). Append-only.

Revision ID: 0006_priority
Revises: 0005_forecast_context
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_priority"
down_revision = "0005_forecast_context"
branch_labels = None
depends_on = None

TABLES = ("priority_events",)


def upgrade() -> None:
    op.create_table(
        "priority_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_key", sa.Text(), nullable=False),
        sa.Column("objectid", sa.BigInteger(), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("priority_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_priority_events_job_key"), ["job_key"], unique=False)
    for sql in _append_only_sql(op.get_bind().dialect.name):
        op.execute(sql)


def downgrade() -> None:
    with op.batch_alter_table("priority_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_priority_events_job_key"))
    op.drop_table("priority_events")


def _append_only_sql(dialect: str) -> list[str]:
    """Same triggers as revisions 0002 and 0003 (the function lpw_append_only already exists)."""
    if dialect == "sqlite":
        return [
            f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op_.lower()} BEFORE {op_} ON {t} "
            f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END"
            for t in TABLES
            for op_ in ("UPDATE", "DELETE")
        ]
    if dialect == "postgresql":
        out = []
        for t in TABLES:
            out.append(
                f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                "FOR EACH ROW EXECUTE FUNCTION lpw_append_only()"
            )
            out.append(
                f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} "
                "FOR EACH STATEMENT EXECUTE FUNCTION lpw_append_only()"
            )
        return out
    return []
