"""Admin API for cockpit: registration mode, invitations and users.

Cockpit calls it over the Docker network with POSTBOX_ADMIN_TOKEN; nginx keeps /admin-api/ closed to the internet."""

from __future__ import annotations

import hmac
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import Column, Integer, String, Table, delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from postbox.auth.invitations import LIFETIME, issue
from postbox.config import WebSettings
from postbox.database.base import Base
from postbox.models import User

Mode = Literal["open", "invite", "closed"]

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


def _settings(request: Request) -> WebSettings:
    settings: WebSettings = request.app.state.web_settings
    return settings


async def _session(request: Request) -> Any:
    async with request.app.state.database.session_factory() as session:
        yield session


def _authorize(request: Request, authorization: Annotated[str, Header()] = "") -> None:
    token = _settings(request).admin_token
    if not token:
        raise HTTPException(404)
    if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401)


router = APIRouter(prefix="/admin-api", dependencies=[Depends(_authorize)])
Session = Annotated[AsyncSession, Depends(_session)]


class ModeBody(BaseModel):
    registration: Mode


def _when(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _user(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "name": user.display_name,
        "username": user.username,
        "telegram_id": user.telegram_id,
        "email": user.email,
        "created_at": _when(user.created_at),
        "approved_at": _when(user.approved_at),
        "disabled_at": _when(user.disabled_at),
    }


@router.get("/settings")
async def read_settings(request: Request, session: Session) -> dict[str, str]:
    return {"registration": await registration_mode(session, _settings(request))}


@router.put("/settings")
async def write_settings(body: ModeBody, session: Session) -> dict[str, str]:
    await session.execute(delete(app_settings))
    await session.execute(insert(app_settings).values(id=1, registration_mode=body.registration))
    await session.commit()
    return {"registration": body.registration}


@router.post("/invitations")
async def new_invitation(request: Request, session: Session) -> dict[str, str]:
    code = await issue(session)
    scheme = "https" if _settings(request).cookie_secure else "http"
    return {
        "url": f"{scheme}://{request.headers['host']}/invite/{code}",
        "expires_at": (datetime.now(UTC) + LIFETIME).isoformat(timespec="seconds"),
    }


@router.get("/users")
async def list_users(session: Session) -> list[dict[str, Any]]:
    users = await session.scalars(select(User).order_by(User.created_at, User.id))
    return [_user(user) for user in users]


async def _change(session: AsyncSession, user_id: int, field: str, value: datetime | None) -> dict[str, Any]:
    user = await User.get(session, user_id)
    if user is None:
        raise HTTPException(404)
    if value is None or getattr(user, field) is None:
        setattr(user, field, value)
        await user.save(session)
        await session.commit()
    return _user(user)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@router.post("/users/{user_id}/approve")
async def approve(user_id: int, session: Session) -> dict[str, Any]:
    return await _change(session, user_id, "approved_at", _now())


@router.post("/users/{user_id}/disable")
async def disable(user_id: int, session: Session) -> dict[str, Any]:
    return await _change(session, user_id, "disabled_at", _now())


@router.post("/users/{user_id}/enable")
async def enable(user_id: int, session: Session) -> dict[str, Any]:
    return await _change(session, user_id, "disabled_at", None)
