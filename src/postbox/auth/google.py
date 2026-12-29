"""Google OAuth authorization code flow with PKCE."""

import base64
import hashlib
import logging
from urllib.parse import urlencode

from httpx import AsyncClient

from postbox.config import WebSettings

logger = logging.getLogger(__name__)


def authorization_url(settings: WebSettings, state: str, verifier: str) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid profile email",
        "state": state,
        "code_challenge": challenge.decode(),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)


async def google_identity(settings: WebSettings, code: str, verifier: str) -> tuple[str, str, str | None]:
    """The subject, the first name and the verified email, if Google gave one."""
    async with AsyncClient(timeout=10) as client:
        token = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
            },
        )
        if token.is_error:
            try:
                error = token.json().get("error", "unknown")
            except ValueError, AttributeError:
                error = "unknown"
            logger.warning("Google token exchange rejected: status=%d error=%s", token.status_code, error)
            token.raise_for_status()
        access_token = token.json()["access_token"]
        if not isinstance(access_token, str) or not access_token:
            raise ValueError("Invalid Google access token")
        response = await client.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        response.raise_for_status()
        profile = response.json()
        sub = profile["sub"]
        if not isinstance(sub, str) or not sub.strip() or len(sub) > 255:
            raise ValueError("Invalid Google subject")
        name = profile.get("given_name") or profile.get("name")
        email = profile.get("email")
        if profile.get("email_verified") is not True or not isinstance(email, str) or len(email) > 255:
            email = None
        return sub, (name.strip()[:64] if isinstance(name, str) else "") or "Google", email
