import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from dotenv import load_dotenv


class ConfigurationError(RuntimeError):
    """Raised when Postbox cannot start with the current environment."""


def _get_default_static_version() -> str:
    """Get static version from git SHA or fallback to hash of package root."""
    try:
        # Try to get short git SHA (7 chars)
        sha = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).parent.parent.parent,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if sha:
            return sha
    except subprocess.CalledProcessError, FileNotFoundError:
        pass

    # Fallback: hash of package root directory
    # This ensures consistent version across restarts in dev/test
    package_root = Path(__file__).parent
    version_seed = str(package_root.stat().st_mtime).encode()
    return hashlib.sha256(version_seed).hexdigest()[:7]


def _env_bool(name: str, *, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class WebSettings:
    """Settings for the web application and identity providers."""

    database_url: str
    jwt_secret_key: str
    log_level: str = "INFO"
    registration_limit: int = 5
    registration_mode: str = "invite"
    daily_registration_limit: int = 3
    # Bearer token of the cockpit admin API; empty turns the API off.
    admin_token: str = ""
    # Key for contact postal addresses (base64, 32 bytes); empty hides the address field.
    address_key: str = ""

    def __post_init__(self) -> None:
        if self.address_key:
            from postbox.crypto import AddressKeyError, parse_key

            try:
                parse_key(self.address_key)
            except AddressKeyError as error:
                raise ConfigurationError(str(error)) from error
        if self.registration_mode not in {"closed", "invite", "open"}:
            raise ConfigurationError("POSTBOX_REGISTRATION_MODE must be closed, invite or open")
        if self.daily_registration_limit < 1:
            raise ConfigurationError("POSTBOX_DAILY_REGISTRATION_LIMIT must be positive")

    # Session cookie: Secure is on by default and only disabled for local dev/test.
    cookie_secure: bool = True
    # Dev login: when true, a password-less dev login form is accepted. Off by
    # default so production never bypasses signature verification.
    dev_login: bool = False
    # Test/dev helper: production schema changes must go through Alembic.
    auto_create_tables: bool = False
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""
    telegram_client_id: str = ""
    telegram_client_secret: str = ""
    telegram_redirect_uri: str = ""

    # Static asset version: appended to CSS/JS URLs as ?v=<static_version>
    # Changes on every release to force browser refresh. Defaults to git SHA.
    static_version: str = ""

    DATABASE_URL_VARIABLE: ClassVar[str] = "POSTBOX_DATABASE_URL"
    JWT_SECRET_KEY_VARIABLE: ClassVar[str] = "POSTBOX_JWT_SECRET_KEY"
    LOG_LEVEL_VARIABLE: ClassVar[str] = "POSTBOX_LOG_LEVEL"
    REGISTRATION_LIMIT_VARIABLE: ClassVar[str] = "POSTBOX_REGISTRATION_LIMIT"
    COOKIE_SECURE_VARIABLE: ClassVar[str] = "POSTBOX_COOKIE_SECURE"
    DEV_LOGIN_VARIABLE: ClassVar[str] = "POSTBOX_DEV_LOGIN"
    STATIC_VERSION_VARIABLE: ClassVar[str] = "POSTBOX_STATIC_VERSION"

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret and self.google_redirect_uri)

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_client_id and self.telegram_client_secret and self.telegram_redirect_uri)

    @classmethod
    def from_env(cls, env_file: str | Path = ".env") -> WebSettings:
        load_dotenv(dotenv_path=env_file, override=False)

        database_url = os.getenv(cls.DATABASE_URL_VARIABLE, "").strip()
        if not database_url:
            message = f"{cls.DATABASE_URL_VARIABLE} is required"
            raise ConfigurationError(message)

        jwt_secret = os.getenv(cls.JWT_SECRET_KEY_VARIABLE, "").strip()
        if not jwt_secret:
            message = f"{cls.JWT_SECRET_KEY_VARIABLE} is required"
            raise ConfigurationError(message)

        log_level = os.getenv(cls.LOG_LEVEL_VARIABLE, "INFO").strip().upper() or "INFO"
        registration_limit_str = os.getenv(cls.REGISTRATION_LIMIT_VARIABLE, "5").strip()
        try:
            registration_limit = int(registration_limit_str)
        except ValueError:
            registration_limit = 5

        try:
            daily_limit = int(os.getenv("POSTBOX_DAILY_REGISTRATION_LIMIT", "3"))
        except ValueError as exc:
            raise ConfigurationError("Invalid POSTBOX_DAILY_REGISTRATION_LIMIT") from exc

        static_version = os.getenv(cls.STATIC_VERSION_VARIABLE, "").strip()
        if not static_version:
            static_version = _get_default_static_version()

        return cls(
            database_url=database_url,
            jwt_secret_key=jwt_secret,
            log_level=log_level,
            registration_limit=registration_limit,
            registration_mode=os.getenv("POSTBOX_REGISTRATION_MODE", "invite").strip(),
            daily_registration_limit=daily_limit,
            admin_token=os.getenv("POSTBOX_ADMIN_TOKEN", "").strip(),
            address_key=os.getenv("POSTBOX_ADDRESS_KEY", "").strip(),
            cookie_secure=_env_bool(cls.COOKIE_SECURE_VARIABLE, default=True),
            dev_login=_env_bool(cls.DEV_LOGIN_VARIABLE, default=False),
            google_client_id=os.getenv("POSTBOX_GOOGLE_CLIENT_ID", "").strip(),
            google_client_secret=os.getenv("POSTBOX_GOOGLE_CLIENT_SECRET", "").strip(),
            google_redirect_uri=os.getenv("POSTBOX_GOOGLE_REDIRECT_URI", "").strip(),
            telegram_client_id=os.getenv("POSTBOX_TELEGRAM_CLIENT_ID", "").strip(),
            telegram_client_secret=os.getenv("POSTBOX_TELEGRAM_CLIENT_SECRET", "").strip(),
            telegram_redirect_uri=os.getenv("POSTBOX_TELEGRAM_REDIRECT_URI", "").strip(),
            static_version=static_version,
        )
