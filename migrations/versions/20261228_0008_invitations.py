"""Single-use invitations for new journals."""

import sqlalchemy as sa
from alembic import op

revision = "20261228_0008"
down_revision = "20261228_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "invitations",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("invitations")
