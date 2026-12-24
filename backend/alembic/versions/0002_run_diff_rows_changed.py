"""Record how many rows really changed in each rewritten partition."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("run_diffs", sa.Column("rows_changed", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("run_diffs", "rows_changed")
