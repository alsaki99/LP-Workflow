"""The Light Plan layout: the OSP Engineer column.

customer_ntp and as_builts_received stay (nullable) so old snapshots keep their values; the current
Light Plan export no longer carries them."""

import sqlalchemy as sa
from alembic import op

revision = "0011_lightplan_layout"
down_revision = "0010_management"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("snapshot_records", sa.Column("osp_engineer", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("snapshot_records") as batch:
        batch.drop_column("osp_engineer")
