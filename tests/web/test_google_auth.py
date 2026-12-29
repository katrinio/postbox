import asyncio
from dataclasses import replace
from functools import partial
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from hub_kit.auth import google as hub_google

from postbox import views
from postbox.auth import decode_jwt_token
from postbox.auth.invitations import issue
from postbox.views import SESSION_COOKIE

from .conftest import JWT_SECRET, app_client, build_settings, get_csrf, login


@pytest.fixture
def google(tmp_path, monkeypatch):
    settings = build_settings(
        tmp_path,
        google_client_id="client",
        google_client_secret="secret",
        google_redirect_uri="http://test/auth/google/callback",
    )

    def reply(request):
        if request.url.host == "oauth2.googleapis.com":
            assert parse_qs(request.content.decode())["code_verifier"]
            return httpx.Response(200, json={"access_token": "access"})
        assert request.url.host == "openidconnect.googleapis.com"
        assert request.headers["Authorization"] == "Bearer access"
        return httpx.Response(
            200, json={"sub": "google-user", "given_name": "Анна", "email": "anna@example.test", "email_verified": True}
        )

    identity = partial(hub_google.async_identity, transport=httpx.MockTransport(reply))
    monkeypatch.setattr(hub_google, "async_identity", identity)
    return settings


async def callback(client, start):
    query = parse_qs(urlsplit(start.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    return await client.get("/auth/google/callback", params={"state": query["state"][0], "code": "code"})


async def test_google_login(google):
    async with app_client(replace(google, admin_token="token")) as client:
        assert "Войти через Google" in (await client.get("/login")).text
        start = await client.get("/auth/google")
        invalid = await client.get("/auth/google/callback?state=wrong&code=code")
        assert invalid.headers["location"] == "/login?error=google"
        assert SESSION_COOKIE not in client.cookies
        assert (await callback(client, start)).headers["location"] == "/login?error=google"
        assert (await callback(client, await client.get("/auth/google"))).headers["location"] == "/"
        assert "Анна" in (await client.get("/")).text
        assert decode_jwt_token(client.cookies[SESSION_COOKIE], JWT_SECRET)["telegram_id"] is None
        [user] = (await client.get("/admin-api/users", headers={"Authorization": "Bearer token"})).json()
        assert user["email"] == "anna@example.test"


async def test_google_link_preserves_journal_and_rejects_conflict(google):
    async with app_client(google) as client:
        await login(client, telegram_id=12)
        assert "Привязать Google" in (await client.get("/")).text
        original = decode_jwt_token(client.cookies[SESSION_COOKIE], JWT_SECRET)
        start = await client.post("/auth/google/link", data={"csrf_token": get_csrf(client)})
        assert (await callback(client, start)).headers["location"] == "/"
        client.cookies.clear()
        await callback(client, await client.get("/auth/google"))
        assert decode_jwt_token(client.cookies[SESSION_COOKIE], JWT_SECRET)["user_id"] == original["user_id"]
        await login(client, telegram_id=34)
        await client.get("/")
        start = await client.post("/auth/google/link", data={"csrf_token": get_csrf(client)})
        assert (await callback(client, start)).headers["location"] == "/login?error=google_conflict"
        assert decode_jwt_token(client.cookies[SESSION_COOKIE], JWT_SECRET)["telegram_id"] == 34


async def test_google_respects_registration_limit(google):
    async with app_client(replace(google, registration_limit=1)) as client:
        await login(client)
        client.cookies.clear()
        response = await callback(client, await client.get("/auth/google"))
        assert response.headers["location"] == "/login?error=limit"
        assert SESSION_COOKIE not in client.cookies


async def test_google_rejects_overload_before_provider_request(google, monkeypatch):
    monkeypatch.setattr(views, "_google_slots", asyncio.Semaphore(0))
    async with app_client(google) as client:
        response = await callback(client, await client.get("/auth/google"))
        assert response.headers["location"] == "/login?error=google_busy"
        assert SESSION_COOKIE not in client.cookies


async def test_google_requires_invitation_for_new_journal(google):
    async with app_client(replace(google, registration_mode="invite")) as client:
        response = await callback(client, await client.get("/auth/google"))
        assert response.headers["location"] == "/login?error=invite"
        assert SESSION_COOKIE not in client.cookies
        async with client._transport.app.state.database.session_factory() as session:
            code = await issue(session)
        await client.get("/login")
        await client.post("/login/invite", data={"code": code, "csrf_token": get_csrf(client)})
        response = await callback(client, await client.get("/auth/google"))
        assert response.headers["location"] == "/"
        assert SESSION_COOKIE in client.cookies
