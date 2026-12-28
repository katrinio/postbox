"""Prefilling a new letter's route from earlier letters."""

from __future__ import annotations

import json
from datetime import date, timedelta

import httpx

from postbox.api import create_app
from postbox.models import MailItem

from .conftest import _current_user_id, _login, _seed_mail, build_settings

DAY = date.today() - timedelta(days=30)


def _letter(name, direction, days, origin=(None, None), destination=(None, None)):
    item = {"correspondent": name, "direction": direction}
    item["sent_at" if direction == "outgoing" else "received_at"] = DAY + timedelta(days=days)
    item["origin_city"], item["origin_country_code"] = origin
    item["destination_city"], item["destination_country_code"] = destination
    return item


async def test_recent_places_picks_own_side_and_each_correspondent(tmp_path) -> None:
    settings = build_settings(tmp_path)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", follow_redirects=False) as client:
            await _login(client, telegram_id=401)
            owner = _current_user_id(client)
            await _seed_mail(
                app,
                owner,
                [
                    _letter("Мать", "outgoing", 1, ("Belgrade", "RS"), ("Minsk", "BY")),
                    _letter("Аня", "outgoing", 2, ("Tbilisi", "GE"), ("Yerevan", "AM")),
                    # Newest letter: received, so my side is its destination; no origin known.
                    _letter("Мать", "incoming", 3, destination=("Belgrade", "RS")),
                    _letter("Без адреса", "outgoing", 4),
                ],
            )
            await _login(client, telegram_id=402)
            other = _current_user_id(client)
            await _seed_mail(app, other, [_letter("Чужой", "outgoing", 9, ("Paris", "FR"), ("Rome", "IT"))])

            async with app.state.database.session_factory() as session:
                mine, theirs = await MailItem.recent_places(session, owner)

    assert mine == {"city": "Belgrade", "country": "RS"}
    # Мать's newest letter has no origin, so her side comes from the older one.
    assert theirs == {"Мать": {"city": "Minsk", "country": "BY"}, "Аня": {"city": "Yerevan", "country": "AM"}}


async def test_new_form_carries_prefill_and_error_rerender_does_not(tmp_path) -> None:
    settings = build_settings(tmp_path)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", follow_redirects=False) as client:
            await _login(client, telegram_id=403)
            empty = await client.get("/mail/new")
            await _seed_mail(
                app, _current_user_id(client), [_letter("Мать", "outgoing", 1, ("Belgrade", "RS"), ("Minsk", "BY"))]
            )
            fresh = await client.get("/mail/new")
            rerender = await client.post(
                "/mail",
                data={"csrf_token": client.cookies.get("postbox_csrf"), "direction": "outgoing", "mail_date": ""},
            )

    assert 'const prefill = {"mine": null, "theirs": {}};' in empty.text
    assert json.dumps({"city": "Belgrade", "country": "RS"}, sort_keys=True) in fresh.text
    assert rerender.status_code == 422
    assert "const prefill = null;" in rerender.text
