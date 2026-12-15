"""Append-only manager workflow events."""

import sqlalchemy as sa
from alembic import op

revision = "0010_management"
down_revision = "0009_construction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "management_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("category", sa.String(24), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("context", sa.Text(), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False, unique=True),
    )
    op.create_index(
        "ix_management_events_subject", "management_events", ["category", "subject", "id"]
    )
    if op.get_bind().dialect.name == "sqlite":
        for operation in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER management_events_no_{operation.lower()} BEFORE {operation} "
                "ON management_events BEGIN SELECT RAISE(ABORT, 'management_events is append-only'); END"
            )
    elif op.get_bind().dialect.name == "postgresql":
        op.execute(
            "CREATE TRIGGER management_events_append_only BEFORE UPDATE OR DELETE ON management_events "
            "FOR EACH ROW EXECUTE FUNCTION lpw_append_only()"
        )
        op.execute(
            "CREATE TRIGGER management_events_no_truncate BEFORE TRUNCATE ON management_events "
            "FOR EACH STATEMENT EXECUTE FUNCTION lpw_append_only()"
        )


def downgrade() -> None:
    op.drop_table("management_events")
