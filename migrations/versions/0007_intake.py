"""Record deliveries and outside events: effective times on decisions, deliveries, intake cases.

Revision ID: 0007_intake
Revises: 0006_priority
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_intake"
down_revision = "0006_priority"
branch_labels = None
depends_on = None

TABLES = ("deliveries", "intake_cases")


def upgrade() -> None:
    # Plain ADD COLUMN (not batch mode): SQLite would rebuild the table and drop its triggers.
    op.add_column("decisions", sa.Column("effective_at", sa.DateTime(), nullable=True))
    op.add_column("decisions", sa.Column("reference", sa.Text(), nullable=True))
    op.add_column("decisions", sa.Column("via", sa.String(length=16), nullable=True))
    op.add_column("decisions", sa.Column("request_id", sa.String(length=64), nullable=True))
    op.create_index("ix_decisions_request_id", "decisions", ["request_id"], unique=True)

    op.create_table(
        "deliveries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_key", sa.Text(), nullable=False),
        sa.Column("objectid", sa.BigInteger(), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("vendor", sa.Text(), nullable=True),
        sa.Column("reference", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("recorded_by", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=True),
        sa.Column("flags", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id"),
    )
    with op.batch_alter_table("deliveries", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_deliveries_job_key"), ["job_key"], unique=False)
    op.create_table(
        "intake_cases",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_text", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=False),
        sa.Column("vendor", sa.Text(), nullable=True),
        sa.Column("reference", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("recorded_by", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id"),
    )
    for sql in _append_only_sql(op.get_bind().dialect.name):
        op.execute(sql)


def downgrade() -> None:
    op.drop_table("intake_cases")
    with op.batch_alter_table("deliveries", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_deliveries_job_key"))
    op.drop_table("deliveries")
    op.drop_index("ix_decisions_request_id", table_name="decisions")
    for column in ("request_id", "via", "reference", "effective_at"):
        op.drop_column("decisions", column)


def _append_only_sql(dialect: str) -> list[str]:
    """Same triggers as revisions 0002, 0003 and 0006 (the function lpw_append_only exists)."""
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
