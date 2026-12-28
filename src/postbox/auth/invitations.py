"""Issue an invitation with python -m postbox.auth.invitations."""

import asyncio
import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import Column, DateTime, String, Table, delete, insert
from sqlalchemy.ext.asyncio import AsyncSession

from postbox.config import WebSettings
from postbox.database import Database
from postbox.database.base import Base

invitations = Table(
    "invitations",
    Base.metadata,
    Column("digest", String(64), primary_key=True),
    Column("expires_at", DateTime, nullable=False),
)


LIFETIME = timedelta(days=1)


def _digest(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


async def issue(session: AsyncSession) -> str:
    now = datetime.now(UTC).replace(tzinfo=None)
    code = secrets.token_urlsafe(24)
    await session.execute(delete(invitations).where(invitations.c.expires_at <= now))
    await session.execute(insert(invitations).values(digest=_digest(code), expires_at=now + LIFETIME))
    await session.commit()
    return code


async def redeem(session: AsyncSession, code: str) -> bool:
    if not code:
        return False
    result = await session.execute(
        delete(invitations)
        .where(invitations.c.digest == _digest(code), invitations.c.expires_at > datetime.now(UTC).replace(tzinfo=None))
        .returning(invitations.c.digest)
    )
    return result.scalar_one_or_none() is not None


async def main() -> None:
    database = Database(WebSettings.from_env().database_url)
    try:
        async with database.session_factory() as session:
            print(await issue(session))
    finally:
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
