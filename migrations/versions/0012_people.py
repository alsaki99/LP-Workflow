"""People directory versions and the list of data backups.

down_revision is 0010_management here; the orchestrator re-points it at 0011_lightplan_layout
when both branches are merged.

Revision ID: 0012_people
Revises: 0010_management
"""

import sqlalchemy as sa
from alembic import op

revision = "0012_people"
down_revision = "0010_management"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "people",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("roles", sa.Text(), nullable=False),
        sa.Column("vendor", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("changed_by", sa.String(255), nullable=False),
        sa.Column("changed_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_people_email", "people", ["email"])
    op.create_table(
        "data_backups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(40), nullable=False, unique=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("counts", sa.Text(), nullable=False),
        sa.Column("schema_revision", sa.String(64), nullable=True),
    )
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        for operation in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER people_no_{operation.lower()} BEFORE {operation} ON people "
                "BEGIN SELECT RAISE(ABORT, 'people is append-only'); END"
            )
    elif dialect == "postgresql":
        op.execute(
            "CREATE TRIGGER people_append_only BEFORE UPDATE OR DELETE ON people "
            "FOR EACH ROW EXECUTE FUNCTION lpw_append_only()"
        )
        op.execute(
            "CREATE TRIGGER people_no_truncate BEFORE TRUNCATE ON people "
            "FOR EACH STATEMENT EXECUTE FUNCTION lpw_append_only()"
        )


def downgrade() -> None:
    op.drop_table("data_backups")
    op.drop_table("people")
