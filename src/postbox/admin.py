"""What cockpit's admin API does with the users here; hub-kit owns the paths, the token and the format.

Cockpit calls it over the Docker network with POSTBOX_ADMIN_TOKEN; nginx keeps /admin-api/ closed to the internet."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request
from hub_kit import admin
from sqlalchemy import Column, Integer, String, Table, delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from postbox.auth.invitations import LIFETIME, issue
from postbox.config import WebSettings
from postbox.database import Database
from postbox.database.base import Base
from postbox.models import User

app_settings = Table(
    "app_settings",
    Base.metadata,
    Column("id", Integer, primary_key=True),
    Column("registration_mode", String(16), nullable=False),
)


async def registration_mode(session: AsyncSession, settings: WebSettings) -> str:
    """The mode set from cockpit, or POSTBOX_REGISTRATION_MODE until cockpit sets one."""
    stored = await session.scalar(select(app_settings.c.registration_mode).where(app_settings.c.id == 1))
    return stored or settings.registration_mode


def _when(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _user(user: User) -> admin.User:
    return admin.User(
        id=user.id,
        name=user.display_name,
        username=user.username,
        telegram_id=user.telegram_id,
        email=user.email,
        created_at=_when(user.created_at),
        approved_at=_when(user.approved_at),
        disabled_at=_when(user.disabled_at),
    )


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def create_router(settings: WebSettings, database: Database) -> APIRouter:
    async def registration() -> str:
        async with database.session_factory() as session:
            return await registration_mode(session, settings)

    async def set_registration(mode: admin.Mode) -> None:
        async with database.session_factory() as session:
            await session.execute(delete(app_settings))
            await session.execute(insert(app_settings).values(id=1, registration_mode=mode))
            await session.commit()

    async def issue_invitation() -> tuple[str, str]:
        async with database.session_factory() as session:
            code = await issue(session)
        return code, (datetime.now(UTC) + LIFETIME).isoformat(timespec="seconds")

    async def users() -> list[admin.User]:
        async with database.session_factory() as session:
            return [_user(user) for user in await session.scalars(select(User).order_by(User.created_at, User.id))]

    async def change(user_id: str, field: str, value: datetime | None) -> admin.User | None:
        if not (user_id.isascii() and user_id.isdecimal() and len(user_id) < 10):
            return None
        async with database.session_factory() as session:
            user = await User.get(session, int(user_id))
            if user is None:
                return None
            if value is None or getattr(user, field) is None:
                setattr(user, field, value)
                await user.save(session)
                await session.commit()
            return _user(user)

    def public_url(request: Request) -> str:
        return f"{'https' if settings.cookie_secure else 'http'}://{request.headers['host']}"

    backend = admin.Backend(
        registration=registration,
        set_registration=set_registration,
        issue_invitation=issue_invitation,
        users=users,
        approve=lambda user_id: change(user_id, "approved_at", _now()),
        disable=lambda user_id: change(user_id, "disabled_at", _now()),
        enable=lambda user_id: change(user_id, "disabled_at", None),
    )
    return admin.create_router(settings.admin_token, backend, public_url)
