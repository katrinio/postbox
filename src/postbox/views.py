"""Server-rendered HTML routes (Jinja2) and cookie-based authentication."""

from __future__ import annotations

import asyncio
import gettext
import hmac
import logging
import secrets
from collections.abc import AsyncIterator
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated
from urllib.parse import quote, unquote, urlencode

import httpx
import jwt
import pycountry
from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Request, status
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from hub_kit.auth import google, telegram
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import RedirectResponse, Response

from postbox import admin
from postbox.admin import registration_mode
from postbox.auth import create_jwt_token, decode_jwt_token
from postbox.auth.invitations import redeem
from postbox.config import WebSettings
from postbox.crypto import AddressDecryptError, decrypt_address, encrypt_address, parse_key
from postbox.models import (
    Correspondent,
    CorrespondentNoteError,
    MailDirection,
    MailGeographyError,
    MailItem,
    MailJournalFilter,
    MailNoteError,
    User,
)

logger = logging.getLogger(__name__)

PACKAGE_ROOT = Path(__file__).resolve().parent
TEMPLATES_DIR = PACKAGE_ROOT / "templates"
STATIC_DIR = PACKAGE_ROOT / "static"

SESSION_COOKIE = "postbox_session"
CSRF_COOKIE = "postbox_csrf"
FLASH_COOKIE = "postbox_flash"
SESSION_MAX_AGE = 365 * 24 * 60 * 60

LOGIN_ERRORS = {
    "google": "Не удалось войти через Google. Попробуйте ещё раз.",
    "google_busy": "Слишком много запросов на вход. Попробуйте через минуту.",
    "google_conflict": "Этот аккаунт Google уже связан с другим журналом.",
    "signature": "Не удалось проверить вход через Telegram. Попробуйте ещё раз.",
    "closed": "Регистрация закрыта. Если у вас уже есть журнал, войдите как обычно.",
    "invite": "Для нового журнала нужен действующий код приглашения.",
    "limit": "Заявка принята. Журнал откроется, когда её одобрят.",
    "disabled": "Доступ к журналу отключён.",
    "unconfigured": "Вход через Telegram ещё не настроен на этом сервере.",
    "csrf": "Сессия устарела. Обновите страницу и попробуйте снова.",
    "telegram": "Не удалось войти через Telegram. Попробуйте ещё раз.",
    "telegram_busy": "Слишком много запросов на вход. Попробуйте через минуту.",
    "telegram_conflict": "Этот Telegram-аккаунт уже связан с другим журналом.",
}

_DATE_MONTHS = [
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]


def _format_date(value: date) -> str:
    text = f"{value.day} {_DATE_MONTHS[value.month]}"
    return text if value.year == date.today().year else f"{text} {value.year}"


_COUNTRY_NAMES_RU = gettext.translation("iso3166-1", pycountry.LOCALES_DIR, languages=["ru"], fallback=True)


def _country_name(code: str) -> str:
    """Russian name of an ISO alpha-2 country; the code itself if unknown."""
    country = pycountry.countries.get(alpha_2=code)
    return _COUNTRY_NAMES_RU.gettext(country.name) if country else code


@lru_cache(maxsize=1)
def _get_countries_list() -> tuple[dict[str, str], ...]:
    """Return ISO 3166-1 alpha-2 countries with Russian names (English kept for search), sorted by name."""
    countries = (
        {"code": c.alpha_2, "name": _COUNTRY_NAMES_RU.gettext(c.name), "en": c.name} for c in pycountry.countries
    )
    return tuple(sorted(countries, key=lambda c: c["name"].casefold()))


def _format_status(item: MailItem) -> str:
    if item.direction is MailDirection.INCOMING:
        return "Получено"
    return "Отправлено"


def _format_location(city: str | None, country_code: str | None) -> str:
    parts = [part for part in (city, country_code and _country_name(country_code)) if part]
    return ", ".join(parts)


def _format_route(item: MailItem) -> str:
    origin = _format_location(item.origin_city, item.origin_country_code)
    destination = _format_location(item.destination_city, item.destination_country_code)
    if origin and destination:
        return f"{origin} → {destination}"
    return origin or destination


def _journal_url(
    *,
    path: str = "/",
    filter_value: str = "all",
    correspondent_id: int | None = None,
    page: int | None = None,
    country: str | None = None,
) -> str:
    params: dict[str, str | int] = {"filter": filter_value}
    if correspondent_id is not None:
        params["correspondent_id"] = correspondent_id
    if country:
        params["country"] = country
    if page is not None:
        params["page"] = page
    return f"{path}?{urlencode(params)}"


templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["format_date"] = _format_date
templates.env.globals["format_status"] = _format_status
templates.env.globals["format_route"] = _format_route
templates.env.globals["journal_url"] = _journal_url
templates.env.globals["country_name"] = _country_name
router = APIRouter()


class NotAuthenticated(Exception):
    """Raised when an HTML route has no valid session cookie."""


async def web_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.database.session_factory() as session:
        yield session


def _settings(request: Request) -> WebSettings:
    return request.app.state.web_settings


def _render(
    request: Request,
    name: str,
    context: dict | None = None,
    status_code: int = 200,
) -> Response:
    """Render a Jinja2 template with automatic static_version in context."""
    if context is None:
        context = {}
    context.setdefault("google_enabled", _settings(request).google_enabled)
    context.setdefault("telegram_enabled", _settings(request).telegram_enabled)
    context.setdefault("request", request)
    context.setdefault("static_version", _settings(request).static_version)
    response = templates.TemplateResponse(request, name=name, context=context, status_code=status_code)
    if context.get("flash"):
        # The page showed the one-shot message, so consume it.
        response.delete_cookie(FLASH_COOKIE, path="/")
    return response


async def current_user_id(request: Request) -> int:
    """Resolve the authenticated user id from the session cookie (HTML routes)."""
    settings = _settings(request)
    token = request.cookies.get(SESSION_COOKIE)
    payload = decode_jwt_token(token, settings.jwt_secret_key) if token else None
    if not payload or payload.get("user_id") is None:
        raise NotAuthenticated
    return int(payload["user_id"])


async def current_user(
    user_id: Annotated[int, Depends(current_user_id)],
    session: Annotated[AsyncSession, Depends(web_session)],
) -> User:
    """Load the authenticated user; a deleted or disabled account counts as logged out."""
    user = await User.get(session, user_id)
    if user is None or user.disabled_at is not None:
        raise NotAuthenticated
    return user


def _set_session_cookie(response: Response, token: str, settings: WebSettings) -> None:
    response.delete_cookie(INVITE_COOKIE)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def _csrf_token(request: Request) -> str:
    return request.cookies.get(CSRF_COOKIE) or secrets.token_urlsafe(32)


def _set_csrf_cookie(response: Response, token: str, settings: WebSettings) -> None:
    response.set_cookie(
        CSRF_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def _verify_csrf(request: Request, form_token: str) -> None:
    cookie_token = request.cookies.get(CSRF_COOKIE, "")
    if not cookie_token or not hmac.compare_digest(cookie_token, form_token):
        raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/login?error=csrf"})


def _empty_mail_form_values() -> dict[str, str]:
    return {
        "direction": "outgoing",
        "correspondent": "",
        "date": str(date.today()),
        "note": "",
        "origin_city": "",
        "origin_country": "",
        "destination_city": "",
        "destination_country": "",
    }


def _geography_form_values(
    *,
    origin_city: str,
    origin_country: str,
    destination_city: str,
    destination_country: str,
) -> dict[str, str]:
    return {
        "origin_city": origin_city.strip(),
        "origin_country": origin_country.strip(),
        "destination_city": destination_city.strip(),
        "destination_country": destination_country.strip(),
    }


def _geography_values_from_item(item: MailItem) -> dict[str, str]:
    return {
        "origin_city": item.origin_city or "",
        "origin_country": item.origin_country_code or "",
        "destination_city": item.destination_city or "",
        "destination_country": item.destination_country_code or "",
    }


def _parse_country_filter(request: Request, available_countries: list[str]) -> str | None:
    try:
        country = MailItem.normalize_country_code(request.query_params.get("country"))
    except MailGeographyError:
        return None
    if country not in set(available_countries):
        return None
    return country


def _validate_geography_form(
    *,
    origin_city: str,
    origin_country: str,
    destination_city: str,
    destination_country: str,
) -> tuple[dict[str, str], dict[str, str | None]]:
    errors: dict[str, str] = {}
    values: dict[str, str | None] = {
        "origin_country_code": None,
        "origin_city": None,
        "destination_country_code": None,
        "destination_city": None,
    }
    checks = [
        ("origin_country", "origin_country_code", origin_country, MailItem.normalize_country_code),
        ("destination_country", "destination_country_code", destination_country, MailItem.normalize_country_code),
        ("origin_city", "origin_city", origin_city, MailItem.normalize_city),
        ("destination_city", "destination_city", destination_city, MailItem.normalize_city),
    ]
    for error_key, value_key, raw_value, normalizer in checks:
        try:
            values[value_key] = normalizer(raw_value)
        except MailGeographyError as error:
            errors[error_key] = str(error)
    return errors, values


def _page_param(request: Request) -> int:
    try:
        return max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        return 1


def _validate_direction_and_date(direction: str, mail_date: str) -> tuple[dict[str, str], date | None]:
    errors: dict[str, str] = {}
    if direction not in ("outgoing", "incoming"):
        errors["direction"] = "Выберите направление."
    parsed_date: date | None = None
    if not mail_date.strip():
        errors["date"] = "Укажите дату."
    else:
        try:
            parsed_date = date.fromisoformat(mail_date.strip())
        except ValueError:
            errors["date"] = "Неверный формат даты."
        else:
            if parsed_date > date.today():
                errors["date"] = "Дата не может быть в будущем."
    return errors, parsed_date


# --- Flash messages (cookie-based, one-shot) ---


def _set_flash(response: Response, message: str, settings: WebSettings) -> None:
    response.set_cookie(
        FLASH_COOKIE, quote(message), max_age=30, httponly=True, samesite="lax", secure=settings.cookie_secure, path="/"
    )


def _flash(request: Request) -> str | None:
    raw = request.cookies.get(FLASH_COOKIE)
    return unquote(raw) if raw else None


# --- Auth routes ---


@router.get("/login")
async def login_page(request: Request, session: Annotated[AsyncSession, Depends(web_session)]) -> Response:
    settings = _settings(request)
    csrf = _csrf_token(request)
    code = request.query_params.get("error")
    response = _render(
        request,
        "login.html",
        {
            "dev_login": settings.dev_login,
            "invite_enabled": await registration_mode(session, settings) == "invite",
            "invite_ready": bool(request.cookies.get(INVITE_COOKIE)),
            "csrf_token": csrf,
            "error": LOGIN_ERRORS.get(code) if code else None,
        },
    )
    _set_csrf_cookie(response, csrf, settings)
    return response


INVITE_COOKIE = "postbox_invite"


async def _keep_invite(request: Request, session: AsyncSession, code: str) -> Response:
    settings = _settings(request)
    if await registration_mode(session, settings) != "invite":
        raise HTTPException(404)
    code = code.strip()
    if len(code) != 32 or not code.isascii() or not code.replace("-", "").replace("_", "").isalnum():
        return RedirectResponse("/login?error=invite", status_code=303)
    response = RedirectResponse("/login", status_code=303)
    response.set_cookie(INVITE_COOKIE, code, max_age=600, httponly=True, secure=settings.cookie_secure, samesite="lax")
    return response


@router.post("/login/invite")
async def submit_invite(
    request: Request,
    session: Annotated[AsyncSession, Depends(web_session)],
    csrf_token: Annotated[str, Form()],
    code: Annotated[str, Form()],
) -> Response:
    _verify_csrf(request, csrf_token)
    return await _keep_invite(request, session, code)


@router.get("/invite/{code}")
async def invite_link(request: Request, session: Annotated[AsyncSession, Depends(web_session)], code: str) -> Response:
    """An invitation link issued from cockpit: keeps the code for the next sign-in."""
    return await _keep_invite(request, session, code)


async def _registration_error(request: Request, session: AsyncSession, user: User | None) -> str | None:
    if user and user.disabled_at is not None:
        return "disabled"
    if user and user.is_approved():
        return None
    mode = await registration_mode(session, _settings(request))
    if mode == "closed":
        return "closed"
    if mode == "invite" and not await redeem(session, request.cookies.get(INVITE_COOKIE, "")):
        return "invite"
    return None


async def _approve(session: AsyncSession, user: User, settings: WebSettings) -> bool:
    mode = await registration_mode(session, settings)
    daily = settings.daily_registration_limit if mode == "open" else None
    if not await user.approve_within_limit(session, limit=settings.registration_limit, daily_limit=daily):
        # Over a limit the user stays pending, so cockpit can approve them.
        await session.commit()
        return False
    await session.commit()
    return True


GOOGLE_COOKIE = "postbox_google"
TELEGRAM_COOKIE = "postbox_telegram"
# Bound outbound calls per worker without queuing requests behind slow exchanges.
_google_slots = asyncio.Semaphore(4)
_telegram_slots = asyncio.Semaphore(4)


def _google_start(request: Request, owner_id: int = 0) -> Response:
    settings = _settings(request)
    if not settings.google_enabled:
        raise HTTPException(404)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    url = google.authorization_url(settings.google_client_id, settings.google_redirect_uri, state, verifier)
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(
        GOOGLE_COOKIE,
        f"{state}.{verifier}.{owner_id}",
        max_age=600,
        path="/auth/google/callback",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    return response


@router.get("/auth/google")
async def google_login(request: Request) -> Response:
    return _google_start(request)


@router.post("/auth/google/link")
async def google_link(request: Request, csrf_token: Annotated[str, Form()]) -> Response:
    _verify_csrf(request, csrf_token)
    return _google_start(request, await current_user_id(request))


@router.get("/auth/google/callback")
async def google_callback(
    request: Request,
    session: Annotated[AsyncSession, Depends(web_session)],
    state: str = "",
    code: str = "",
) -> Response:
    settings = _settings(request)
    if not settings.google_enabled:
        raise HTTPException(404)
    response = RedirectResponse("/login?error=google", status_code=303)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.delete_cookie(GOOGLE_COOKIE, path="/auth/google/callback")
    parts = request.cookies.get(GOOGLE_COOKIE, "").split(".")
    if len(parts) != 3 or not code or not state or not hmac.compare_digest(parts[0].encode(), state.encode()):
        return response
    _, verifier, owner = parts
    if owner != "0" and owner != str(await current_user_id(request)):
        return response
    if _google_slots.locked():
        response.headers["Location"] = "/login?error=google_busy"
        return response
    try:
        async with _google_slots:
            sub, name, email = await google.async_identity(
                settings.google_client_id, settings.google_client_secret, settings.google_redirect_uri, code, verifier
            )
        user = await session.scalar(select(User).where(User.google_sub == sub))
        if owner != "0":
            if user and str(user.id) != owner:
                response.headers["Location"] = "/login?error=google_conflict"
                return response
            user = await User.get(session, int(owner))
            if not user or not user.is_approved() or user.google_sub not in (None, sub):
                return response
            # A second tab must not replace a Google account linked during the OAuth round trip.
            linked = await session.execute(
                update(User)
                .where(User.id == user.id, User.google_sub.is_(None) | (User.google_sub == sub))
                .values(google_sub=sub)
                .returning(User.id)
            )
            if linked.scalar_one_or_none() is None:
                return response
        else:
            error = await _registration_error(request, session, user)
            if error:
                response.headers["Location"] = f"/login?error={error}"
                response.delete_cookie(INVITE_COOKIE)
                return response
            if user is None:
                user = await User.create(session, google_sub=sub, first_name=(name or "Google")[:64])
        if email and len(email) <= 255:
            user.email = email
        if not await _approve(session, user, settings):
            response.headers["Location"] = "/login?error=limit"
            return response
    except httpx.HTTPError, ValueError, KeyError, TypeError, SQLAlchemyError:
        await session.rollback()
        logger.warning("Google authentication failed")
        return response
    response.headers["Location"] = "/"
    _set_session_cookie(response, create_jwt_token(user.id, user.telegram_id, settings.jwt_secret_key), settings)
    return response


def _telegram_start(request: Request, owner_id: int = 0) -> Response:
    settings = _settings(request)
    if not settings.telegram_enabled:
        raise HTTPException(404)
    state, nonce, verifier = telegram.login_secrets()
    client_id, redirect_uri = settings.telegram_client_id, settings.telegram_redirect_uri
    url = telegram.authorization_url(client_id, redirect_uri, state, nonce, verifier)
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(
        TELEGRAM_COOKIE,
        f"{state}.{nonce}.{verifier}.{owner_id}",
        max_age=600,
        path="/auth/telegram/callback",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    return response


@router.get("/auth/telegram")
async def telegram_login(request: Request) -> Response:
    return _telegram_start(request)


@router.post("/auth/telegram/link")
async def telegram_link(request: Request, csrf_token: Annotated[str, Form()]) -> Response:
    _verify_csrf(request, csrf_token)
    return _telegram_start(request, await current_user_id(request))


@router.get("/auth/telegram/callback")
async def telegram_callback(
    request: Request,
    session: Annotated[AsyncSession, Depends(web_session)],
    state: str = "",
    code: str = "",
) -> Response:
    settings = _settings(request)
    if not settings.telegram_enabled:
        raise HTTPException(404)
    response = RedirectResponse("/login?error=telegram", status_code=303)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.delete_cookie(TELEGRAM_COOKIE, path="/auth/telegram/callback")
    parts = request.cookies.get(TELEGRAM_COOKIE, "").split(".")
    if len(parts) != 4 or not code or not state or not hmac.compare_digest(parts[0].encode(), state.encode()):
        return response
    _, nonce, verifier, owner = parts
    if owner != "0" and owner != str(await current_user_id(request)):
        return response
    if _telegram_slots.locked():
        response.headers["Location"] = "/login?error=telegram_busy"
        return response
    try:
        async with _telegram_slots:
            claims = await telegram.async_identity(
                settings.telegram_client_id,
                settings.telegram_client_secret,
                settings.telegram_redirect_uri,
                code,
                verifier,
                nonce,
            )
        sub = claims["sub"]
        telegram_id = claims["id"]
        user = await session.scalar(select(User).where(User.telegram_sub == sub))
        by_telegram_id = await User.find_by_telegram_id(session, telegram_id)
        if user and by_telegram_id and user.id != by_telegram_id.id:
            response.headers["Location"] = "/login?error=telegram_conflict"
            return response
        user = user or by_telegram_id
        name = claims.get("given_name") or claims.get("name") or "Telegram User"
        username = claims.get("preferred_username")
        last_name = claims.get("family_name")
        name = name.strip()[:64] if isinstance(name, str) else "Telegram User"
        username = username.strip()[:32] if isinstance(username, str) and username.strip() else None
        last_name = last_name.strip()[:64] if isinstance(last_name, str) and last_name.strip() else None
        if owner != "0":
            if user and str(user.id) != owner:
                response.headers["Location"] = "/login?error=telegram_conflict"
                return response
            user = await User.get(session, int(owner))
            if not user or not user.is_approved() or user.telegram_sub not in (None, sub):
                return response
            linked = await session.execute(
                update(User)
                .where(
                    User.id == user.id,
                    User.telegram_sub.is_(None) | (User.telegram_sub == sub),
                    User.telegram_id.is_(None) | (User.telegram_id == telegram_id),
                )
                .values(telegram_sub=sub, telegram_id=telegram_id)
                .returning(User.id)
            )
            if linked.scalar_one_or_none() is None:
                response.headers["Location"] = "/login?error=telegram_conflict"
                return response
            user.first_name = name
            user.last_name = last_name
            user.username = username
        else:
            error = await _registration_error(request, session, user)
            if error:
                response.headers["Location"] = f"/login?error={error}"
                response.delete_cookie(INVITE_COOKIE)
                return response
            if user is None:
                user = await User.create(
                    session,
                    telegram_id=telegram_id,
                    telegram_sub=sub,
                    first_name=name,
                    last_name=last_name,
                    username=username,
                )
            else:
                user.telegram_sub = sub
                user.first_name = name
                user.last_name = last_name
                user.username = username
                await user.save(session)
        if not await _approve(session, user, settings):
            response.headers["Location"] = "/login?error=limit"
            return response
    except (httpx.HTTPError, jwt.PyJWTError, ValueError, KeyError, TypeError, SQLAlchemyError) as exc:
        await session.rollback()
        reason = str(exc) if isinstance(exc, telegram.TelegramIdentityError) else type(exc).__name__
        logger.warning("Telegram authentication failed: %s", reason)
        return response
    response.headers["Location"] = "/"
    _set_session_cookie(response, create_jwt_token(user.id, user.telegram_id, settings.jwt_secret_key), settings)
    return response


@router.post("/login")
async def dev_login(
    request: Request,
    session: Annotated[AsyncSession, Depends(web_session)],
    telegram_id: Annotated[int, Form()],
    first_name: Annotated[str, Form()],
    csrf_token: Annotated[str, Form()],
    username: Annotated[str | None, Form()] = None,
) -> Response:
    """Development-only login form (enabled by POSTBOX_DEV_LOGIN)."""
    settings = _settings(request)
    if not settings.dev_login:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    _verify_csrf(request, csrf_token)
    existing = await User.find_by_telegram_id(session, telegram_id)
    error = await _registration_error(request, session, existing)
    if error:
        return RedirectResponse(f"/login?error={error}", status_code=303)
    return await _login_user(
        session,
        settings,
        telegram_id=telegram_id,
        first_name=first_name,
        username=username or None,
        last_name=None,
        language_code=None,
    )


async def _login_user(
    session: AsyncSession,
    settings: WebSettings,
    *,
    telegram_id: int,
    first_name: str,
    username: str | None,
    last_name: str | None,
    language_code: str | None,
) -> Response:
    user = await User.register(
        session,
        telegram_id=telegram_id,
        username=username,
        first_name=first_name,
        last_name=last_name,
        language_code=language_code,
    )
    if not await _approve(session, user, settings):
        return RedirectResponse("/login?error=limit", status_code=303)
    token = create_jwt_token(user.id, user.telegram_id, settings.jwt_secret_key)
    response = RedirectResponse("/", status_code=303)
    _set_session_cookie(response, token, settings)
    return response


@router.post("/logout")
async def logout(request: Request, csrf_token: Annotated[str, Form()]) -> Response:
    _verify_csrf(request, csrf_token)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# --- Journal ---

JOURNAL_FILTERS = [
    ("all", "Все"),
    ("outgoing", "Отправленные"),
    ("incoming", "Полученные"),
]

JOURNAL_PAGE_SIZE = 50


@router.get("/map")
@router.get("/")
async def home(
    request: Request,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
) -> Response:
    settings = _settings(request)

    filter_param = request.query_params.get("filter", "all")
    try:
        view = MailJournalFilter(filter_param)
    except ValueError:
        view = MailJournalFilter.ALL

    correspondents = await Correspondent.for_owner(session, user.id)
    available_correspondent_ids = {correspondent.id for correspondent in correspondents}

    correspondent_id_param = request.query_params.get("correspondent_id")
    correspondent_id: int | None = None
    if correspondent_id_param:
        try:
            correspondent_id = int(correspondent_id_param)
        except ValueError, TypeError:
            correspondent_id = None
    if correspondent_id not in available_correspondent_ids:
        correspondent_id = None

    countries = await MailItem.country_codes_for_owner(session, user.id)
    country = _parse_country_filter(request, countries)

    journal = await MailItem.journal_page(
        session,
        user.id,
        view=view,
        correspondent_id=correspondent_id,
        country_code=country,
        page=_page_param(request),
        page_size=None if request.url.path == "/map" else JOURNAL_PAGE_SIZE,
    )
    stats = await MailItem.journal_stats(session, user.id)
    csrf = _csrf_token(request)
    response = _render(
        request,
        "map.html" if request.url.path == "/map" else "journal.html",
        {
            "user": user,
            "journal": journal,
            "stats": stats,
            "filters": JOURNAL_FILTERS,
            "current_filter": view.value,
            "correspondents": correspondents,
            "correspondent_id": correspondent_id,
            "countries": countries,
            "country": country,
            "csrf_token": csrf,
            "flash": _flash(request),
        },
    )
    _set_csrf_cookie(response, csrf, settings)
    return response


# --- Create mail ---


@router.get("/mail/new")
async def new_mail_form(
    request: Request,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
) -> Response:
    settings = _settings(request)
    correspondents = await Correspondent.for_owner(session, user.id)
    mine, theirs = await MailItem.recent_places(session, user.id)
    csrf = _csrf_token(request)
    response = _render(
        request,
        "mail_form.html",
        {
            "user": user,
            "csrf_token": csrf,
            "correspondents": correspondents,
            "countries_list": list(_get_countries_list()),
            "errors": {},
            "values": _empty_mail_form_values(),
            "today": str(date.today()),
            # Only a fresh form is prefilled; a re-render after errors keeps what was typed.
            "prefill": {"mine": mine, "theirs": theirs},
        },
    )
    _set_csrf_cookie(response, csrf, settings)
    return response


@router.post("/mail")
async def create_mail(
    request: Request,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
    csrf_token: Annotated[str, Form()],
    direction: Annotated[str, Form()] = "",
    correspondent: Annotated[str, Form()] = "",
    mail_date: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
    origin_city: Annotated[str, Form()] = "",
    origin_country: Annotated[str, Form()] = "",
    destination_city: Annotated[str, Form()] = "",
    destination_country: Annotated[str, Form()] = "",
) -> Response:
    _verify_csrf(request, csrf_token)
    settings = _settings(request)

    errors: dict[str, str] = {}
    correspondent_name = correspondent.strip()
    if not correspondent_name:
        errors["correspondent"] = "Укажите имя адресата."
    if len(correspondent_name) > 160:
        errors["correspondent"] = "Имя слишком длинное (максимум 160 символов)."

    date_errors, parsed_date = _validate_direction_and_date(direction, mail_date)
    errors.update(date_errors)

    note_text = note.strip() or None
    if note_text:
        try:
            note_text = MailItem.normalize_note(note_text)
        except MailNoteError as e:
            errors["note"] = str(e)
    geography_errors, geography_values = _validate_geography_form(
        origin_city=origin_city,
        origin_country=origin_country,
        destination_city=destination_city,
        destination_country=destination_country,
    )
    errors.update(geography_errors)

    if errors:
        correspondents = await Correspondent.for_owner(session, user.id)
        csrf = _csrf_token(request)
        response = _render(
            request,
            "mail_form.html",
            {
                "user": user,
                "csrf_token": csrf,
                "correspondents": correspondents,
                "countries_list": list(_get_countries_list()),
                "errors": errors,
                "values": {
                    "direction": direction,
                    "correspondent": correspondent_name,
                    "date": mail_date.strip(),
                    "note": note.strip(),
                    **_geography_form_values(
                        origin_city=origin_city,
                        origin_country=origin_country,
                        destination_city=destination_city,
                        destination_country=destination_country,
                    ),
                },
                "today": str(date.today()),
            },
            status_code=422,
        )
        _set_csrf_cookie(response, csrf, settings)
        return response

    corr = await Correspondent.find_or_create(session, owner_id=user.id, name=correspondent_name)

    mail_direction = MailDirection(direction)
    sent_at = parsed_date if mail_direction is MailDirection.OUTGOING else None
    received_at = parsed_date if mail_direction is MailDirection.INCOMING else None

    await MailItem.create(
        session,
        owner_id=user.id,
        correspondent_id=corr.id,
        direction=mail_direction,
        sent_at=sent_at,
        received_at=received_at,
        note=note_text,
        **geography_values,
    )
    await session.commit()

    redirect = RedirectResponse("/", status_code=303)
    _set_flash(redirect, "Письмо добавлено.", _settings(request))
    return redirect


# --- Mail item detail / edit ---


async def _load_item(session: AsyncSession, user_id: int, mail_id: int) -> MailItem:
    item = await MailItem.find_for_owner(session, owner_id=user_id, mail_id=mail_id)
    if item is None:
        raise HTTPException(status_code=404)
    return item


@router.get("/mail/{mail_id}")
async def mail_detail(
    request: Request,
    mail_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
) -> Response:
    settings = _settings(request)
    item = await _load_item(session, user.id, mail_id)
    csrf = _csrf_token(request)
    response = _render(
        request,
        "mail_detail.html",
        {
            "user": user,
            "item": item,
            "csrf_token": csrf,
            "flash": _flash(request),
        },
    )
    _set_csrf_cookie(response, csrf, settings)
    return response


@router.get("/mail/{mail_id}/edit")
async def edit_note_form(
    request: Request,
    mail_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
) -> Response:
    settings = _settings(request)
    item = await _load_item(session, user.id, mail_id)
    csrf = _csrf_token(request)
    correspondents = await Correspondent.for_owner(session, user.id)
    response = _render(
        request,
        "mail_edit.html",
        {
            "user": user,
            "item": item,
            "csrf_token": csrf,
            "errors": {},
            "correspondent_value": item.correspondent.name if item.correspondent else "",
            "direction_value": item.direction.value,
            "date_value": str(item.journal_date),
            "note_value": item.note or "",
            "geography_values": _geography_values_from_item(item),
            "correspondents": correspondents,
            "countries_list": list(_get_countries_list()),
            "today": str(date.today()),
        },
    )
    _set_csrf_cookie(response, csrf, settings)
    return response


@router.post("/mail/{mail_id}/note")
async def update_note(
    request: Request,
    mail_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
    csrf_token: Annotated[str, Form()],
    correspondent: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
    origin_city: Annotated[str, Form()] = "",
    origin_country: Annotated[str, Form()] = "",
    destination_city: Annotated[str, Form()] = "",
    destination_country: Annotated[str, Form()] = "",
    # Absent fields keep the stored values, so a partial post never wipes them.
    direction: Annotated[str | None, Form()] = None,
    mail_date: Annotated[str | None, Form()] = None,
) -> Response:
    _verify_csrf(request, csrf_token)
    settings = _settings(request)
    item = await _load_item(session, user.id, mail_id)
    direction = item.direction.value if direction is None else direction
    mail_date = str(item.journal_date) if mail_date is None else mail_date

    errors: dict[str, str] = {}
    correspondent_name = correspondent.strip()
    if not correspondent_name:
        errors["correspondent"] = "Укажите имя адресата."
    elif len(correspondent_name) > 160:
        errors["correspondent"] = "Имя слишком длинное (максимум 160 символов)."
    date_errors, parsed_date = _validate_direction_and_date(direction, mail_date)
    errors.update(date_errors)
    if parsed_date is not None and not errors.get("direction"):
        new_direction = MailDirection(direction)
        if new_direction is item.direction:
            # Keep the other recorded date, but never break "received on or after sent".
            sent_at = parsed_date if new_direction is MailDirection.OUTGOING else item.sent_at
            received_at = parsed_date if new_direction is MailDirection.INCOMING else item.received_at
        else:
            sent_at = parsed_date if new_direction is MailDirection.OUTGOING else None
            received_at = parsed_date if new_direction is MailDirection.INCOMING else None
        if sent_at and received_at and received_at < sent_at:
            errors["date"] = "Дата получения не может быть раньше даты отправки."

    note_text = note.strip() or None
    if note_text:
        try:
            note_text = MailItem.normalize_note(note_text)
        except MailNoteError as e:
            errors["note"] = str(e)
    geography_errors, geography_values = _validate_geography_form(
        origin_city=origin_city,
        origin_country=origin_country,
        destination_city=destination_city,
        destination_country=destination_country,
    )
    errors.update(geography_errors)

    if errors:
        correspondents = await Correspondent.for_owner(session, user.id)
        csrf = _csrf_token(request)
        response = _render(
            request,
            "mail_edit.html",
            {
                "user": user,
                "item": item,
                "csrf_token": csrf,
                "errors": errors,
                "correspondent_value": correspondent_name,
                "direction_value": direction,
                "date_value": mail_date.strip(),
                "note_value": note.strip(),
                "geography_values": _geography_form_values(
                    origin_city=origin_city,
                    origin_country=origin_country,
                    destination_city=destination_city,
                    destination_country=destination_country,
                ),
                "correspondents": correspondents,
                "countries_list": list(_get_countries_list()),
                "today": str(date.today()),
            },
            status_code=422,
        )
        _set_csrf_cookie(response, csrf, settings)
        return response

    if item.correspondent is None or correspondent_name != item.correspondent.name:
        corr = await Correspondent.find_or_create(session, owner_id=user.id, name=correspondent_name)
        item.correspondent_id = corr.id

    item.direction = new_direction
    item.sent_at = sent_at
    item.received_at = received_at
    await item.set_note(session, note=note_text)
    await item.set_geography(session, **geography_values)
    await session.commit()

    redirect = RedirectResponse(f"/mail/{mail_id}", status_code=303)
    _set_flash(redirect, "Изменения сохранены.", _settings(request))
    return redirect


@router.post("/mail/{mail_id}/delete")
async def delete_mail(
    request: Request,
    mail_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
    csrf_token: Annotated[str, Form()],
) -> Response:
    _verify_csrf(request, csrf_token)
    item = await _load_item(session, user.id, mail_id)
    await item.delete(session)
    await session.commit()

    redirect = RedirectResponse("/", status_code=303)
    _set_flash(redirect, "Запись удалена.", _settings(request))
    return redirect


# --- Correspondent detail ---


@router.get("/correspondents")
async def correspondents_index(
    request: Request,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
) -> Response:
    settings = _settings(request)

    summaries = await Correspondent.summaries_for_owner(session, user.id)
    csrf = _csrf_token(request)
    response = _render(
        request,
        "correspondents.html",
        {
            "user": user,
            "summaries": summaries,
            "csrf_token": csrf,
            "flash": _flash(request),
        },
    )
    _set_csrf_cookie(response, csrf, settings)
    return response


async def _load_correspondent(session: AsyncSession, user_id: int, correspondent_id: int) -> Correspondent:
    corr = await Correspondent.find_for_owner(session, owner_id=user_id, correspondent_id=correspondent_id)
    if corr is None:
        raise HTTPException(status_code=404)
    return corr


MAX_ADDRESS_LENGTH = 500


def _address_key(request: Request) -> bytes | None:
    raw = _settings(request).address_key
    return parse_key(raw) if raw else None


def _address_context(request: Request, correspondent: Correspondent) -> dict[str, object]:
    key = _address_key(request)
    if key is None:
        return {"address_enabled": False, "address": "", "address_error": False}
    if not correspondent.address_encrypted:
        return {"address_enabled": True, "address": "", "address_error": False}
    try:
        address = decrypt_address(key, correspondent.id, correspondent.address_encrypted)
    except AddressDecryptError:
        logger.warning("Address of correspondent %s cannot be decrypted", correspondent.id)
        return {"address_enabled": True, "address": "", "address_error": True}
    return {"address_enabled": True, "address": address, "address_error": False}


@router.get("/correspondent/{correspondent_id}")
async def correspondent_detail(
    request: Request,
    correspondent_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
) -> Response:
    settings = _settings(request)

    correspondent = await _load_correspondent(session, user.id, correspondent_id)

    outgoing_count, incoming_count = await MailItem.correspondent_stats(session, user.id, correspondent_id)

    journal = await MailItem.journal_page(
        session,
        user.id,
        view=MailJournalFilter.ALL,
        correspondent_id=correspondent_id,
        page=_page_param(request),
        page_size=JOURNAL_PAGE_SIZE,
    )

    csrf = _csrf_token(request)
    response = _render(
        request,
        "correspondent_detail.html",
        {
            "user": user,
            "correspondent": correspondent,
            "outgoing_count": outgoing_count,
            "incoming_count": incoming_count,
            "journal": journal,
            "csrf_token": csrf,
            "flash": _flash(request),
            "note_error": None,
            "note_value": correspondent.note or "",
            "edit_note": False,
            **_address_context(request, correspondent),
        },
    )
    _set_csrf_cookie(response, csrf, settings)
    return response


@router.post("/correspondent/{correspondent_id}/note")
async def correspondent_save_note(
    request: Request,
    correspondent_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
    csrf_token: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
) -> Response:
    _verify_csrf(request, csrf_token)

    correspondent = await _load_correspondent(session, user.id, correspondent_id)

    try:
        note_text = Correspondent.normalize_note(note)
    except CorrespondentNoteError as error:
        settings = _settings(request)
        outgoing_count, incoming_count = await MailItem.correspondent_stats(session, user.id, correspondent_id)
        journal = await MailItem.journal_page(
            session,
            user.id,
            view=MailJournalFilter.ALL,
            correspondent_id=correspondent_id,
            page=_page_param(request),
            page_size=JOURNAL_PAGE_SIZE,
        )
        csrf = _csrf_token(request)
        response = _render(
            request,
            "correspondent_detail.html",
            {
                "user": user,
                "correspondent": correspondent,
                "outgoing_count": outgoing_count,
                "incoming_count": incoming_count,
                "journal": journal,
                "csrf_token": csrf,
                "flash": None,
                "note_error": str(error),
                "note_value": note.strip(),
                "edit_note": True,
                **_address_context(request, correspondent),
            },
            status_code=422,
        )
        _set_csrf_cookie(response, csrf, settings)
        return response

    correspondent.note = note_text
    await correspondent.save(session)
    await session.commit()

    redirect = RedirectResponse(f"/correspondent/{correspondent_id}", status_code=303)
    _set_flash(redirect, "Заметка обновлена.", _settings(request))
    return redirect


@router.post("/correspondent/{correspondent_id}/address")
async def correspondent_save_address(
    request: Request,
    correspondent_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
    csrf_token: Annotated[str, Form()] = "",
    address: Annotated[str, Form()] = "",
) -> Response:
    _verify_csrf(request, csrf_token)
    key = _address_key(request)
    if key is None:
        raise HTTPException(status_code=404)

    correspondent = await _load_correspondent(session, user.id, correspondent_id)
    # Browsers send CRLF in textareas; keep plain line breaks.
    text = address.replace("\r\n", "\n").strip()
    if len(text) > MAX_ADDRESS_LENGTH:
        message = f"Адрес слишком длинный (максимум {MAX_ADDRESS_LENGTH} символов)."
    else:
        correspondent.address_encrypted = encrypt_address(key, correspondent.id, text) if text else None
        await correspondent.save(session)
        await session.commit()
        message = "Адрес сохранён." if text else "Адрес удалён."

    redirect = RedirectResponse(f"/correspondent/{correspondent_id}", status_code=303)
    _set_flash(redirect, message, _settings(request))
    return redirect


@router.post("/correspondent/{correspondent_id}/rename")
async def correspondent_rename(
    request: Request,
    correspondent_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
    csrf_token: Annotated[str, Form()] = "",
    name: Annotated[str, Form()] = "",
) -> Response:
    _verify_csrf(request, csrf_token)

    correspondent = await _load_correspondent(session, user.id, correspondent_id)
    new_name = name.strip()
    others = await Correspondent.for_owner(session, user.id)
    # Letters point at the contact by id, so the new name shows everywhere at once.
    taken = next((c for c in others if c.id != correspondent.id and c.name.casefold() == new_name.casefold()), None)
    if not new_name:
        message = "Укажите имя контакта."
    elif len(new_name) > 160:
        message = "Имя слишком длинное (максимум 160 символов)."
    elif taken is not None:
        message = f"Контакт «{taken.name}» уже есть."
    else:
        correspondent.name = new_name
        await correspondent.save(session)
        await session.commit()
        message = "Контакт переименован."

    redirect = RedirectResponse(f"/correspondent/{correspondent_id}", status_code=303)
    _set_flash(redirect, message, _settings(request))
    return redirect


@router.post("/correspondent/{correspondent_id}/delete")
async def correspondent_delete(
    request: Request,
    correspondent_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(web_session)],
    csrf_token: Annotated[str, Form()] = "",
) -> Response:
    _verify_csrf(request, csrf_token)

    correspondent = await _load_correspondent(session, user.id, correspondent_id)
    await correspondent.delete(session)
    await session.commit()

    redirect = RedirectResponse("/correspondents", status_code=303)
    _set_flash(redirect, "Контакт удалён.", _settings(request))
    return redirect


# --- Plumbing ---


async def _redirect_to_login(request: Request, exc: Exception) -> Response:
    return RedirectResponse("/login", status_code=303)


def register_web(app: FastAPI) -> None:
    """Attach the server-rendered path: static files, HTML routes, auth handler."""
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.add_exception_handler(NotAuthenticated, _redirect_to_login)
    app.include_router(router)
    app.include_router(admin.router)
