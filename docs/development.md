# Development

## Setup

- Python 3.14
- Poetry 2
- PostgreSQL 17+

```bash
poetry install
```

Copy the example settings and fill in the local `.env` file:

```bash
cp .env.example .env
```

Postbox loads `.env` from the current working directory. Existing process
environment variables take priority over values from the file.

Google and Telegram login are configured independently. Google uses the
`POSTBOX_GOOGLE_*` values. Telegram uses a Login Widget client created in
BotFather and the `POSTBOX_TELEGRAM_*` values; allow the local callback URL in
BotFather and set it to `http://127.0.0.1:8001/auth/telegram/callback` locally.
The Hub Bot only links to the Postbox login page.

Create the schema before the first run and after pulling new migrations:

```bash
poetry run alembic upgrade head
```

## Run

```bash
poetry run postbox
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
