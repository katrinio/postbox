from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, String, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from postbox.database.base import ActiveRecord

if TYPE_CHECKING:
    from postbox.models.correspondent import Correspondent
    from postbox.models.mail_item import MailItem


class User(ActiveRecord):
    """A user who owns one private Postbox journal."""

    __tablename__ = "users"

    telegram_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, index=True)
    telegram_sub: Mapped[str | None] = mapped_column(String(255), unique=True)
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True)
    username: Mapped[str | None] = mapped_column(String(32))
    first_name: Mapped[str] = mapped_column(String(64), nullable=False)
    last_name: Mapped[str | None] = mapped_column(String(64))
    language_code: Mapped[str | None] = mapped_column(String(16))
    approved_at: Mapped[datetime | None] = mapped_column(nullable=True)

    correspondents: Mapped[list[Correspondent]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    mail_items: Mapped[list[MailItem]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
        overlaps="correspondent,mail_items",
    )

    @property
    def display_name(self) -> str:
        first_name = self.first_name.strip() if self.first_name else ""
        last_name = self.last_name.strip() if self.last_name else ""
        username = self.username.strip() if self.username else ""

        if first_name and last_name:
            return f"{first_name} {last_name}"
        if first_name:
            return first_name
        if username:
            return f"@{username}"
        return "Telegram User"

    @classmethod
    async def find_by_telegram_id(cls, session: AsyncSession, telegram_id: int) -> User | None:
        statement = select(cls).where(cls.telegram_id == telegram_id)
        return await session.scalar(statement)

    @classmethod
    async def count_approved(cls, session: AsyncSession) -> int:
        statement = select(func.count(cls.id)).where(cls.approved_at.isnot(None))
        return int(await session.scalar(statement) or 0)

    @classmethod
    async def register(
        cls,
        session: AsyncSession,
        *,
        telegram_id: int,
        username: str | None,
        first_name: str,
        last_name: str | None,
        language_code: str | None,
        auto_approve: bool = False,
    ) -> User:
        user = await cls.find_by_telegram_id(session, telegram_id)
        if user is None:
            return await cls.create(
                session,
                telegram_id=telegram_id,
                username=username,
                first_name=first_name,
                last_name=last_name,
                language_code=language_code,
                approved_at=datetime.now() if auto_approve else None,
            )

        user.username = username
        user.first_name = first_name
        user.last_name = last_name
        user.language_code = language_code
        if auto_approve and user.approved_at is None:
            user.approved_at = datetime.now()
        return await user.save(session)

    def is_approved(self) -> bool:
        return self.approved_at is not None

    async def approve_within_limit(self, session: AsyncSession, *, limit: int, daily_limit: int | None = None) -> bool:
        if self.is_approved():
            return True
        # SQLite serializes writers when the new user is flushed. PostgreSQL needs
        # a transaction lock before counting approvals across concurrent sessions.
        if session.get_bind().dialect.name == "postgresql":
            await session.execute(text("SELECT pg_advisory_xact_lock(81792025)"))
        if await self.count_approved(session) >= limit:
            return False
        now = datetime.now(UTC).replace(tzinfo=None)
        if daily_limit is not None:
            today = now.replace(hour=0, minute=0, second=0, microsecond=0)
            count = await session.scalar(select(func.count(User.id)).where(User.approved_at >= today))
            if count is not None and count >= daily_limit:
                return False
        self.approved_at = now
        await self.save(session)
        return True
