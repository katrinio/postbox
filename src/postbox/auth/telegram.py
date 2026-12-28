"""Telegram OpenID Connect authorization code flow with PKCE."""

import base64
import hashlib
from urllib.parse import urlencode

import jwt
from httpx import AsyncClient, BasicAuth

from postbox.config import WebSettings


class TelegramIdentityError(ValueError):
    pass


def authorization_url(settings: WebSettings, state: str, nonce: str, verifier: str) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    params = {
        "client_id": settings.telegram_client_id,
        "redirect_uri": settings.telegram_redirect_uri,
        "response_type": "code",
        "scope": "openid profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge.decode(),
        "code_challenge_method": "S256",
    }
    return "https://oauth.telegram.org/auth?" + urlencode(params)


async def telegram_identity(settings: WebSettings, code: str, verifier: str, nonce: str) -> dict:
    async with AsyncClient(timeout=10) as client:
        token = await client.post(
            "https://oauth.telegram.org/token",
            auth=BasicAuth(settings.telegram_client_id, settings.telegram_client_secret),
            data={
                "client_id": settings.telegram_client_id,
                "redirect_uri": settings.telegram_redirect_uri,
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
            },
        )
        token.raise_for_status()
        id_token = token.json()["id_token"]
        if not isinstance(id_token, str) or not id_token:
            raise TelegramIdentityError("Invalid Telegram ID token")
        keys_response = await client.get("https://oauth.telegram.org/.well-known/jwks.json")
        keys_response.raise_for_status()
        header = jwt.get_unverified_header(id_token)
        key_data = next(
            (key for key in keys_response.json()["keys"] if key.get("kid") == header.get("kid")),
            None,
        )
        if key_data is None:
            raise TelegramIdentityError("Telegram signing key not found")
        signing_key = jwt.PyJWK.from_dict(key_data, algorithm="RS256").key
        claims = jwt.decode(
            id_token,
            signing_key,
            algorithms=["RS256"],
            options={"require": ["exp", "iat", "sub"]},
            audience=settings.telegram_client_id,
            issuer="https://oauth.telegram.org",
        )
        if claims.get("nonce") != nonce:
            raise TelegramIdentityError("Telegram nonce mismatch" if "nonce" in claims else "Telegram nonce missing")
        if not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
            raise TelegramIdentityError("Invalid Telegram identity")
        telegram_id = claims.get("id")
        if (
            isinstance(telegram_id, str)
            and len(telegram_id) <= 19
            and telegram_id.isascii()
            and telegram_id.isdecimal()
        ):
            telegram_id = int(telegram_id)
        if type(telegram_id) is not int or not 0 < telegram_id < 2**63:
            raise TelegramIdentityError(f"Invalid Telegram user ID type: {type(telegram_id).__name__}")
        claims["id"] = telegram_id
        return claims
