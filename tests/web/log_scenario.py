"""Runs Postbox as production does, signs in with made-up codes and saves the answers. Started by test_logs.py.

Only the network to Google and Telegram is replaced: Hub Kit exchanges the codes and checks the signatures itself.
"""

import http.client
import json
import os
import signal
import sqlite3
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from postbox.api import run

PORT, DATABASE, ANSWERS = int(os.environ["POSTBOX_API_PORT"]), sys.argv[1], Path(sys.argv[2])
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
sent = {"nonce": ""}
answers: dict[str, list] = {}


async def provider(_transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
    form = {name: value for name, [value] in parse_qs((await request.aread()).decode()).items()}
    if form.get("code") == "SYNTHETIC-refused":
        return httpx.Response(400, json={"error": "invalid_grant"}, request=request)
    match request.url.host, request.url.path:
        case "oauth2.googleapis.com", _:
            body = {"access_token": "SYNTHETIC-access-token"}
        case "openidconnect.googleapis.com", _:
            body = {"sub": "SYNTHETIC-sub", "name": "SYNTHETIC-name", "email": "SYNTHETIC@x.test", "email_verified": 1}
        case "oauth.telegram.org", "/token":
            now = int(time.time())
            claims = {"iss": "https://oauth.telegram.org", "aud": "telegram-client", "iat": now, "exp": now + 60}
            claims |= {"sub": "SYNTHETIC-sub", "id": 7770001777, "name": "SYNTHETIC-name", "nonce": sent["nonce"]}
            body = {"id_token": jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "k"})}
        case _:
            public = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
            body = {"keys": [public | {"kid": "k"}]}
    return httpx.Response(200, json=body, request=request)


def ask(name: str, method: str, path: str, cookies: dict[str, str], headers: dict[str, str] | None = None) -> str:
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    all_headers = {"Cookie": "; ".join(f"{key}={value}" for key, value in cookies.items()), **(headers or {})}
    connection.request(method, path, headers=all_headers)
    response = connection.getresponse()
    body = response.read().decode()
    for cookie in response.headers.get_all("Set-Cookie") or []:
        key, _, value = cookie.split(";")[0].partition("=")
        cookies[key] = value
    location = response.headers.get("Location", "")
    answers[name] = [response.status, location.split("?")[0] if "://" in location else location]
    return location or body


def sign_in(name: str, provider_name: str, code: str, cookies: dict[str, str]) -> None:
    query = parse_qs(urlsplit(ask(f"{name} start", "GET", f"/auth/{provider_name}", cookies)).query)
    sent["nonce"] = query.get("nonce", [""])[0]
    callback = urlencode({"code": code, "state": query["state"][0]})
    ask(name, "GET", f"/auth/{provider_name}/callback?{callback}", cookies)


def scenario() -> None:
    while True:
        try:
            ask("ready", "GET", "/api/ready", {})
            break
        except OSError:
            time.sleep(0.05)
    admin = {"Authorization": "Bearer SYNTHETIC-admin-token"}
    for name in ("google", "telegram"):
        sign_in(f"{name} without invitation", name, "SYNTHETIC-code", {})
        cookies: dict[str, str] = {}
        link = urlsplit(json.loads(ask("issue", "POST", "/admin-api/invitations", {}, admin))["url"]).path
        ANSWERS.with_suffix(".codes").open("a").write(link.removeprefix("/invite/") + "\n")
        ask(f"{name} invitation", "GET", link, cookies)
        sign_in(f"{name} refused", name, "SYNTHETIC-refused", dict(cookies))
        sign_in(f"{name} accepted", name, "SYNTHETIC-code", cookies)
        ask(f"{name} journal", "GET", "/", cookies)
    ask("wrong invitation", "GET", "/invite/SYNTHETIC-invitation?x=SYNTHETIC", {})
    ask("wrong state", "GET", "/auth/google/callback?code=SYNTHETIC&state=SYNTHETIC", {"postbox_google": "SYNTHETIC"})
    ask("referer", "GET", "/static/css/app.css", {}, {"Referer": "https://postbox.test/invite/SYNTHETIC"})
    ask("not found", "GET", "/SYNTHETIC/path?token=SYNTHETIC", {})
    # An error of the database, with the ID from the address as a value of its query.
    with sqlite3.connect(DATABASE) as database:
        database.execute("ALTER TABLE correspondents RENAME TO hidden")
    ask("application error", "GET", "/correspondent/7770002777", cookies)


def main() -> None:
    try:
        scenario()
    finally:
        ANSWERS.write_text(json.dumps(answers))
        os.kill(os.getpid(), signal.SIGTERM)


httpx.AsyncHTTPTransport.handle_async_request = provider  # type: ignore[method-assign]
threading.Thread(target=main).start()
run()
