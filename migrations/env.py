import os
import sys

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

from postbox.admin import app_settings  # noqa: F401
from postbox.auth.invitations import invitations  # noqa: F401
from postbox.database.base import Base
from postbox.logging import configure_logging
from postbox.models import Correspondent, MailItem, User  # noqa: F401

load_dotenv(override=False)
database_url = os.getenv("POSTBOX_DATABASE_URL", "").strip()
if not database_url:
    msg = "POSTBOX_DATABASE_URL is required to run migrations"
    raise RuntimeError(msg)
# A deployment shows this output in a public CI log. stderr: stdout is the result of commands such as current.
configure_logging(stream=sys.stderr)


def _sync_database_url(url: str) -> str:
    parsed = make_url(url)
    if parsed.drivername == "sqlite+aiosqlite":
        return parsed.set(drivername="sqlite").render_as_string(hide_password=False)
    return url


target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=_sync_database_url(database_url),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_sync_database_url(database_url), poolclass=pool.NullPool, hide_parameters=True)

    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()

    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
