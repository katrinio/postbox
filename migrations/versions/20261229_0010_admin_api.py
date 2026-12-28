"""Registration mode stored for the cockpit admin API, and disabled users."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_0010"
down_revision = "20261228_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("registration_mode", sa.String(16), nullable=False),
    )
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("disabled_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("disabled_at")
    op.drop_table("app_settings")
