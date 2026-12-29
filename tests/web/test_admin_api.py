from .conftest import app_client, build_settings, telegram_login

TOKEN = "admin-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


async def test_api_is_off_without_a_token_and_refuses_a_wrong_one(tmp_path):
    async with app_client(build_settings(tmp_path)) as client:
        assert (await client.get("/admin-api/users", headers=AUTH)).status_code == 404
    async with app_client(build_settings(tmp_path, admin_token=TOKEN)) as client:
        for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}):
            assert (await client.get("/admin-api/users", headers=headers)).status_code == 401


async def test_mode_set_from_cockpit_overrides_the_environment(tmp_path):
    async with app_client(build_settings(tmp_path, admin_token=TOKEN, registration_mode="open")) as client:
        assert (await client.get("/admin-api/settings", headers=AUTH)).json() == {"registration": "open"}
        bad = await client.put("/admin-api/settings", json={"registration": "public"}, headers=AUTH)
        assert bad.status_code == 422
        await client.put("/admin-api/settings", json={"registration": "closed"}, headers=AUTH)
        assert (await telegram_login(client, 1)).headers["location"] == "/login?error=closed"


async def test_invitation_link_signs_a_new_user_in(tmp_path):
    settings = build_settings(tmp_path, admin_token=TOKEN, registration_mode="invite")
    async with app_client(settings) as client:
        issued = (await client.post("/admin-api/invitations", headers=AUTH)).json()
        assert issued["url"].startswith("http://test/invite/") and issued["expires_at"]
        path = issued["url"].removeprefix("http://test")
        assert (await client.get(path)).headers["location"] == "/login"
        assert (await telegram_login(client, 1)).headers["location"] == "/"


async def test_approve_pending_and_disable_a_signed_in_user(tmp_path):
    settings = build_settings(tmp_path, admin_token=TOKEN, registration_limit=0)
    async with app_client(settings) as client:
        assert (await telegram_login(client, 1)).headers["location"] == "/login?error=limit"
        [pending] = (await client.get("/admin-api/users", headers=AUTH)).json()
        assert (pending["approved_at"], pending["telegram_id"], pending["email"]) == (None, 1, None)
        approved = (await client.post(f"/admin-api/users/{pending['id']}/approve", headers=AUTH)).json()
        assert approved["approved_at"]
        assert (await telegram_login(client, 1)).headers["location"] == "/"
        assert (await client.get("/")).status_code == 200

        await client.post(f"/admin-api/users/{pending['id']}/disable", headers=AUTH)
        assert (await client.get("/")).headers["location"] == "/login"
        assert (await telegram_login(client, 1)).headers["location"] == "/login?error=disabled"
        enabled = (await client.post(f"/admin-api/users/{pending['id']}/enable", headers=AUTH)).json()
        assert enabled["disabled_at"] is None
        assert (await client.post("/admin-api/users/999/approve", headers=AUTH)).status_code == 404
