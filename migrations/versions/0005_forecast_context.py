"""Keep vendor forecasts tied to their assignment and review round."""

import sqlalchemy as sa
from alembic import op

revision = "0005_forecast_context"
down_revision = "0004_saved_views"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vendor_forecasts", sa.Column("decision_id", sa.Integer(), nullable=True))
    op.add_column("vendor_forecasts", sa.Column("vendor_assignment_id", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("vendor_forecasts", "vendor_assignment_id")
    op.drop_column("vendor_forecasts", "decision_id")
