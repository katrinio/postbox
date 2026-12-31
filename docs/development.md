# Development

## Setup

- Python 3.14
- Poetry 2
- SQLite for local use (PostgreSQL 17+ for PostgreSQL integration tests)

```bash
poetry install
```

Copy the example settings and fill in the local `.env` file:

```bash
cp .env.example .env
```

For local SQLite, set `POSTBOX_DATABASE_URL=sqlite+aiosqlite:///./postbox.db` in `.env` rather than the container's `/data` path. Generate a local session secret for `POSTBOX_JWT_SECRET_KEY` (for example, `openssl rand -hex 32`). Set `POSTBOX_COOKIE_SECURE=false` only for local HTTP. Do not reuse production credentials.

Postbox loads `.env` from the current working directory. Existing process
environment variables take priority over values from the file.

Google and Telegram login are configured independently. Google uses the
`POSTBOX_GOOGLE_*` values. Telegram uses a Login Widget client created in
BotFather and the `POSTBOX_TELEGRAM_*` values; allow the local callback URL in
BotFather and set it to `http://127.0.0.1:8000/auth/telegram/callback` locally.
Match both OAuth callback URLs to the host and port you actually use (the default local API port is 8000). The Hub Bot only links to the Postbox login page.

Create the schema before the first run and after pulling new migrations:

```bash
poetry run alembic upgrade head
```

## Run

```bash
poetry run postbox-api
```

## Checks

```bash
poetry run ruff check .
poetry run mypy src
poetry run pytest
```

Database integration tests run when `POSTBOX_TEST_DATABASE_URL` is set. CI runs
them against an isolated PostgreSQL service.

## Web application

The server-rendered web interface is built into the Python package (FastAPI + Jinja2).
Start the application:

```bash
poetry run postbox-api
```

Open <http://localhost:8000/login>.
