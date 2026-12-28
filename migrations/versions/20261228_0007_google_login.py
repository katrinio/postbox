"""Allow Google accounts alongside Telegram identities."""

import sqlalchemy as sa
from alembic import op

revision = "20261228_0007"
down_revision = "20260802_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.alter_column("telegram_id", existing_type=sa.BigInteger(), nullable=True)
        batch.add_column(sa.Column("google_sub", sa.String(255)))
        batch.create_unique_constraint("uq_users_google_sub", ["google_sub"])


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM users WHERE google_sub IS NOT NULL")):
        raise RuntimeError("Downgrade would remove Google identities")
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("uq_users_google_sub", type_="unique")
        batch.drop_column("google_sub")
        batch.alter_column("telegram_id", existing_type=sa.BigInteger(), nullable=False)
