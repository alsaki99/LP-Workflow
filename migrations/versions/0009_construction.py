"""Construction and post-issuance rework: the construction record (append-only events).

Revision ID: 0009_construction
Revises: 0007_intake

Task 06 adds 0008_markups in parallel; the merge re-points this revision's down_revision to it.
Existing issued and completed jobs get no construction record: they keep their Light Plan reading.
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_construction"
down_revision = "0007_intake"
branch_labels = None
depends_on = None

TABLES = ("construction_events",)


def upgrade() -> None:
    op.create_table(
        "construction_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_key", sa.Text(), nullable=False),
        sa.Column("objectid", sa.BigInteger(), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("market", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column("reason_category", sa.String(length=32), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("revision", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("owner", sa.String(length=255), nullable=True),
        sa.Column("reference", sa.Text(), nullable=True),
        sa.Column("routing", sa.String(length=16), nullable=True),
        sa.Column("effective_at", sa.DateTime(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("actor", sa.String(length=255), nullable=False),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("based_on_import_id", sa.Integer(), nullable=True),
        sa.Column("via", sa.String(length=16), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id"),
    )
    with op.batch_alter_table("construction_events", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_construction_events_job_key"), ["job_key"], unique=False
        )
    for sql in _append_only_sql(op.get_bind().dialect.name):
        op.execute(sql)


def downgrade() -> None:
    with op.batch_alter_table("construction_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_construction_events_job_key"))
    op.drop_table("construction_events")


def _append_only_sql(dialect: str) -> list[str]:
    """Same triggers as revisions 0002, 0003, 0006 and 0007 (the function lpw_append_only exists)."""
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
