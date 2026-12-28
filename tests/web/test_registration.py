import asyncio
from dataclasses import replace

from sqlalchemy import select

from postbox.auth.invitations import issue
from postbox.models import User
from postbox.views import SESSION_COOKIE

from .conftest import app_client, build_settings, get_csrf, login, telegram_login


async def invite(client):
    async with client._transport.app.state.database.session_factory() as session:
        code = await issue(session)
    await client.get("/login")
    response = await client.post("/login/invite", data={"code": code, "csrf_token": get_csrf(client)})
    assert response.headers["location"] == "/login"
    return code


async def test_invitation_is_single_use_and_existing_login_survives_closure(tmp_path):
    settings = build_settings(tmp_path, registration_mode="invite")
    async with app_client(settings) as client:
        assert (await telegram_login(client, 1)).headers["location"] == "/login?error=invite"
        code = await invite(client)
        assert (await telegram_login(client, 1)).headers["location"] == "/"
        client.cookies.clear()
        await client.get("/login")
        await client.post("/login/invite", data={"code": code, "csrf_token": get_csrf(client)})
        assert (await telegram_login(client, 2)).headers["location"] == "/login?error=invite"
        assert SESSION_COOKIE not in client.cookies
        async with client._transport.app.state.database.session_factory() as session:
            assert await session.scalar(select(User).where(User.telegram_id == 2)) is None
    async with app_client(replace(settings, registration_mode="closed")) as client:
        assert (await telegram_login(client, 1)).headers["location"] == "/"
        assert (await telegram_login(client, 2)).headers["location"] == "/login?error=closed"


async def test_concurrent_redemption_and_pending_over_the_limit(tmp_path):
    settings = build_settings(tmp_path, registration_mode="invite", registration_limit=1)
    async with app_client(settings) as client:
        code = await invite(client)
        results = await asyncio.gather(
            *(telegram_login(client, i, headers={"Cookie": f"postbox_invite={code}"}) for i in (1, 2))
        )
        assert sorted(r.headers["location"] for r in results) == ["/", "/login?error=invite"]
        code = await invite(client)
        assert (await telegram_login(client, 3)).headers["location"] == "/login?error=limit"
        async with client._transport.app.state.database.session_factory() as session:
            pending = await session.scalar(select(User).where(User.telegram_id == 3))
            assert pending is not None and pending.approved_at is None
    async with app_client(replace(settings, registration_limit=2)) as client:
        # The code was spent on the pending account: a pending user needs a new one in invite mode.
        response = await telegram_login(client, 3, headers={"Cookie": f"postbox_invite={code}"})
        assert response.headers["location"] == "/login?error=invite"


async def test_daily_limit_keeps_existing_logins(tmp_path):
    async with app_client(build_settings(tmp_path, daily_registration_limit=1)) as client:
        await login(client)
        assert (await telegram_login(client, 2)).headers["location"] == "/login?error=limit"
        assert (await telegram_login(client, 1)).headers["location"] == "/"
