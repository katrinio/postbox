"""Encrypted postal address of a contact."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_0012"
down_revision = "20261229_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("correspondents") as batch:
        batch.add_column(sa.Column("address_encrypted", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("correspondents") as batch:
        batch.drop_column("address_encrypted")
