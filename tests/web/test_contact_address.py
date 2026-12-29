"""Contact postal address, encrypted at rest."""

from __future__ import annotations

import base64
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from postbox.api import create_app
from postbox.config import ConfigurationError
from postbox.crypto import AddressDecryptError, decrypt_address, encrypt_address, parse_key
from postbox.models import Correspondent

from .conftest import _current_user_id, _login, _seed_mail, build_settings

KEY = base64.urlsafe_b64encode(bytes(range(32))).decode()
ADDRESS = "ул. Пушкина, д. 10\n220030 Минск\nБеларусь"


def test_cipher_round_trip_is_bound_to_its_contact() -> None:
    key = parse_key(KEY)
    token = encrypt_address(key, 7, ADDRESS)
    assert token.startswith("v1:") and "Минск" not in token
    assert decrypt_address(key, 7, token) == ADDRESS
    with pytest.raises(AddressDecryptError):
        decrypt_address(key, 8, token)
    with pytest.raises(AddressDecryptError):
        decrypt_address(parse_key(base64.urlsafe_b64encode(bytes(32)).decode()), 7, token)


def test_bad_key_is_a_configuration_error(tmp_path) -> None:
    for bad in ("not base64!", base64.urlsafe_b64encode(b"short").decode()):
        with pytest.raises(ConfigurationError):
            build_settings(tmp_path, address_key=bad)


async def _contact(client, app, telegram_id):
    await _login(client, telegram_id=telegram_id)
    owner = _current_user_id(client)
    await _seed_mail(app, owner, [{"correspondent": "Мать", "direction": "outgoing", "sent_at": date.today()}])
    async with app.state.database.session_factory() as session:
        return (await Correspondent.for_owner(session, owner))[0].id


async def test_address_is_stored_encrypted_and_shown_to_owner(tmp_path) -> None:
    app = create_app(build_settings(tmp_path, address_key=KEY))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", follow_redirects=False) as client:
            contact = await _contact(client, app, 701)
            empty_page = await client.get(f"/correspondent/{contact}")
            csrf = client.cookies.get("postbox_csrf")
            saved = await client.post(
                f"/correspondent/{contact}/address",
                data={"csrf_token": csrf, "address": ADDRESS.replace("\n", "\r\n") + "  "},
            )
            page = await client.get(f"/correspondent/{contact}")
            async with app.state.database.session_factory() as session:
                stored = await session.scalar(
                    select(Correspondent.address_encrypted).where(Correspondent.id == contact)
                )
            too_long = await client.post(
                f"/correspondent/{contact}/address", data={"csrf_token": csrf, "address": "x" * 501}
            )
            after_too_long = await client.get(f"/correspondent/{contact}")
            bad_csrf = await client.post(f"/correspondent/{contact}/address", data={"csrf_token": "x", "address": ""})

            await _login(client, telegram_id=702)
            foreign = await client.post(
                f"/correspondent/{contact}/address",
                data={"csrf_token": client.cookies.get("postbox_csrf"), "address": "чужой"},
            )

            await _login(client, telegram_id=701)
            cleared = await client.post(
                f"/correspondent/{contact}/address",
                data={"csrf_token": client.cookies.get("postbox_csrf"), "address": "   "},
            )
            async with app.state.database.session_factory() as session:
                after_clear = await session.scalar(
                    select(Correspondent.address_encrypted).where(Correspondent.id == contact)
                )

    assert "Почтовый адрес" in empty_page.text and "добавить" in empty_page.text
    assert saved.status_code == 303
    assert stored.startswith("v1:") and "Минск" not in stored
    assert decrypt_address(parse_key(KEY), contact, stored) == ADDRESS
    assert "Адрес сохранён." in page.text
    assert "220030 Минск" in page.text and "показать" in page.text
    assert too_long.status_code == 303
    assert "Адрес слишком длинный" in after_too_long.text and "220030 Минск" in after_too_long.text
    assert bad_csrf.headers["location"] == "/login?error=csrf"
    assert foreign.status_code == 404
    assert cleared.status_code == 303 and after_clear is None


async def test_without_key_address_is_hidden_and_refused(tmp_path) -> None:
    app = create_app(build_settings(tmp_path))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", follow_redirects=False) as client:
            contact = await _contact(client, app, 703)
            page = await client.get(f"/correspondent/{contact}")
            post = await client.post(
                f"/correspondent/{contact}/address",
                data={"csrf_token": client.cookies.get("postbox_csrf"), "address": ADDRESS},
            )

    assert "Почтовый адрес" not in page.text
    assert post.status_code == 404


async def test_undecryptable_address_shows_a_warning_not_an_error_page(tmp_path) -> None:
    app = create_app(build_settings(tmp_path, address_key=KEY))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", follow_redirects=False) as client:
            contact = await _contact(client, app, 704)
            other_key = parse_key(base64.urlsafe_b64encode(bytes(32)).decode())
            async with app.state.database.session_factory() as session:
                corr = await session.get(Correspondent, contact)
                corr.address_encrypted = encrypt_address(other_key, contact, ADDRESS)
                await session.commit()
            page = await client.get(f"/correspondent/{contact}")

    assert page.status_code == 200
    assert "Адрес не удалось расшифровать" in page.text
