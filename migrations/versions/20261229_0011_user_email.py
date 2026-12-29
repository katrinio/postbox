"""The verified Google email of a user, shown in cockpit."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_0011"
down_revision = "20261229_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("email", sa.String(255), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("email")
