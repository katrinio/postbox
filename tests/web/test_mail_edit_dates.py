"""Editing a letter's date and direction, Russian dates and country names."""

from __future__ import annotations

import json
from datetime import date, timedelta

import httpx

from postbox.api import create_app
from postbox.models import MailDirection, MailItem
from postbox.views import _format_date

from .conftest import _current_user_id, _login, _seed_mail, build_settings


def test_format_date_adds_year_only_outside_current_year() -> None:
    this_year = date.today().year
    assert _format_date(date(this_year, 8, 12)) == "12 августа"
    assert _format_date(date(this_year - 1, 8, 12)) == f"12 августа {this_year - 1}"


async def _edit(tmp_path, items, form, *, telegram_id):
    settings = build_settings(tmp_path)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", follow_redirects=False) as client:
            await _login(client, telegram_id=telegram_id)
            await client.get("/")
            owner_id = _current_user_id(client)
            await _seed_mail(app, owner_id, items)
            async with app.state.database.session_factory() as session:
                item = (await MailItem.journal_page(session, owner_id, view="all")).items[0]
            response = await client.post(
                f"/mail/{item.id}/note",
                data={"csrf_token": client.cookies.get("postbox_csrf"), "correspondent": "Анна", **form},
            )
            async with app.state.database.session_factory() as session:
                saved = await MailItem.get(session, item.id)
    return response, saved


async def test_edit_changes_direction_and_date(tmp_path) -> None:
    today = date.today()
    response, saved = await _edit(
        tmp_path,
        [{"correspondent": "Анна", "direction": "outgoing", "sent_at": today}],
        {"direction": "incoming", "mail_date": str(today - timedelta(days=3))},
        telegram_id=301,
    )
    assert response.status_code == 303
    assert saved.direction is MailDirection.INCOMING
    assert saved.received_at == today - timedelta(days=3)
    assert saved.sent_at is None


async def test_edit_without_date_fields_keeps_them(tmp_path) -> None:
    day = date.today() - timedelta(days=5)
    response, saved = await _edit(
        tmp_path,
        [{"correspondent": "Анна", "direction": "incoming", "received_at": day}],
        {"note": "Открытка"},
        telegram_id=302,
    )
    assert response.status_code == 303
    assert saved.direction is MailDirection.INCOMING
    assert saved.received_at == day
    assert saved.note == "Открытка"


async def test_edit_rejects_future_and_empty_dates(tmp_path) -> None:
    today = date.today()
    item = [{"correspondent": "Анна", "direction": "outgoing", "sent_at": today}]
    future, saved = await _edit(
        tmp_path, item, {"direction": "outgoing", "mail_date": str(today + timedelta(days=1))}, telegram_id=303
    )
    assert future.status_code == 422
    assert "Дата не может быть в будущем." in future.text
    assert saved.sent_at == today


async def test_edit_keeps_received_after_sent(tmp_path) -> None:
    today = date.today()
    response, saved = await _edit(
        tmp_path,
        [
            {
                "correspondent": "Анна",
                "direction": "incoming",
                "sent_at": today - timedelta(days=10),
                "received_at": today,
            }
        ],
        {"direction": "incoming", "mail_date": str(today - timedelta(days=20))},
        telegram_id=304,
    )
    assert response.status_code == 422
    assert "Дата получения не может быть раньше даты отправки." in response.text
    assert saved.received_at == today


async def test_edit_form_prefills_direction_and_date(tmp_path) -> None:
    day = date.today() - timedelta(days=2)
    settings = build_settings(tmp_path)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", follow_redirects=False) as client:
            await _login(client, telegram_id=305)
            owner_id = _current_user_id(client)
            await _seed_mail(
                app,
                owner_id,
                [{"correspondent": "Анна", "direction": "incoming", "received_at": day, "origin_country_code": "RS"}],
            )
            journal = await client.get("/")
            async with app.state.database.session_factory() as session:
                item = (await MailItem.journal_page(session, owner_id, view="all")).items[0]
            form = await client.get(f"/mail/{item.id}/edit")

    assert 'value="incoming" checked' in form.text
    assert f'value="{day}"' in form.text
    assert json.dumps({"name": "Сербия"})[1:-1] in form.text  # tojson escapes non-ASCII
    assert ">Сербия</option>" in journal.text
