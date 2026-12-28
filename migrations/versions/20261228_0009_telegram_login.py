"""Store Telegram OIDC subjects alongside legacy Telegram IDs."""

import sqlalchemy as sa
from alembic import op

revision = "20261228_0009"
down_revision = "20261228_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("telegram_sub", sa.String(255)))
        batch.create_unique_constraint("uq_users_telegram_sub", ["telegram_sub"])


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM users WHERE telegram_sub IS NOT NULL")):
        raise RuntimeError("Downgrade would remove Telegram identities")
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("uq_users_telegram_sub", type_="unique")
        batch.drop_column("telegram_sub")
