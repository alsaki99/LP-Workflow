"""Files attached to jobs: incoming prints and outgoing markups, by revision.

Revision ID: 0008_markups
Revises: 0007_intake
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_markups"
down_revision = "0007_intake"
branch_labels = None
depends_on = None

TABLES = ("job_files", "job_file_removals")


def upgrade() -> None:
    op.create_table(
        "job_files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_key", sa.Text(), nullable=False),
        sa.Column("objectid", sa.BigInteger(), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=True),
        sa.Column("delivery_id", sa.Integer(), nullable=True),
        sa.Column("revision", sa.Text(), nullable=True),
        sa.Column("review_round", sa.Integer(), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("original_name", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(length=64), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_id", sa.String(length=64), nullable=False),
        sa.Column("uploaded_by", sa.String(length=255), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False),
        sa.Column("sent_label", sa.String(length=16), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_id"),
    )
    with op.batch_alter_table("job_files", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_job_files_job_key"), ["job_key"], unique=False)
    op.create_table(
        "job_file_removals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.Integer(), nullable=False),
        sa.Column("job_key", sa.Text(), nullable=False),
        sa.Column("removed_by", sa.String(length=255), nullable=False),
        sa.Column("removed_at", sa.DateTime(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("job_file_removals", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_job_file_removals_file_id"), ["file_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_job_file_removals_job_key"), ["job_key"], unique=False)
    for sql in _append_only_sql(op.get_bind().dialect.name):
        op.execute(sql)


def downgrade() -> None:
    op.drop_table("job_file_removals")
    op.drop_table("job_files")


def _append_only_sql(dialect: str) -> list[str]:
    """Same triggers as revision 0007 (the function lpw_append_only exists)."""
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
