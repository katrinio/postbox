<div align="center">

<img src="src/postbox/static/icons/icon-192.png" width="96" alt="Postbox app icon" />

# Postbox

A quiet journal for paper letters and postcards.

Keep track of what you sent, what arrived, and what is still somewhere in between.

[Open Postbox](https://postbox.finpipe.net/) ·
[Self-host](docs/deployment.md) ·
[Report an issue](https://github.com/katrinio/postbox/issues)

[![Python](https://img.shields.io/badge/Python-3.14-536A78)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-536A78)](LICENSE)
![PWA](https://img.shields.io/badge/PWA-8F3040)

<img src="docs/images/postbox-flow.svg" width="720" alt="A paper letter journey recorded in Postbox" />

</div>

---

## Why Postbox?

Paper mail has a life of its own. A postcard can cross a continent in a few days,
or disappear somewhere between two perfectly functional postal systems.

I wanted a small place to remember who I had written to, what I was waiting for,
and how long a letter actually took to arrive.

Postbox is a journal, not a postal tracking service. Delivery information is
recorded by you. No tracking number required.

## Features

### Journal

Record outgoing and incoming letters and postcards, along with their dates and
destinations. Keep a history of delivered mail and the things that never arrived.

<img src="docs/images/readme-journal.webp" width="768" alt="Postbox journal showing incoming and outgoing mail with routes and dates" />

### Correspondents

Keep your correspondence organized by person, and browse the letters and postcards
you have exchanged over time.

<img src="docs/images/readme-correspondent.webp" width="768" alt="Emi Mori’s contact note and five entries in the London–Kyoto correspondence history" />

### Map

See international correspondence routes on a world map when origin and
destination countries are recorded.

<img src="docs/images/readme-map.webp" width="768" alt="World map of incoming and outgoing mail routes with counts by country pair" />

### Delivery history

Record sending and delivery dates to see how long each journey took.

Some letters take their time. At least now you know how much.

### Made for mobile

Postbox is a mobile-first progressive web app (PWA). Open it in a browser or
install it on your home screen.

<img src="docs/images/readme-mobile.webp" width="390" alt="Mobile journal with direction and country filters above the latest mail" />

## Getting started

### Hosted version

**[Open Postbox](https://postbox.finpipe.net/)**

Sign in with Google or Telegram to create your own journal.
Registration is currently open, with limited capacity.

### Run locally

Requirements: Python 3.14 and Poetry 2.

Clone the repository and install dependencies:

```bash
git clone https://github.com/katrinio/postbox.git
cd postbox
poetry install
cp .env.example .env
```

Configure the database, session secret, and local authentication as described in
the [development guide](docs/development.md). Then initialize the database and
start the web application:

```bash
poetry run alembic upgrade head
poetry run postbox-api
```

Open [http://localhost:8000/login](http://localhost:8000/login) with the default
local port.

### Self-host

Postbox supports multi-user deployments with separate user journals.

The [deployment guide](docs/deployment.md) covers Docker Compose, reverse proxy,
configuration, and database migrations.

## Built with

`Python` `FastAPI` `Jinja2` `SQLAlchemy` `Alembic` `SQLite` `Docker`

## Documentation

| Document | Description |
| --- | --- |
| [Development](docs/development.md) | Local setup and quality checks |
| [Deployment](docs/deployment.md) | Self-hosting and production setup |
| [Python packaging](docs/python-packaging.md) | Wheel-based build workflow |
| [Visual direction](docs/design.md) | Design principles and color palette |
| [Contributing](docs/contributing.md) | Development workflow and conventions |
| [Ideas](docs/ideas.md) | Ideas and open design questions |

## Development

Postbox is an independent, open-source project built and maintained by
[Katrin](https://github.com/katrinio), and part of The Hub ecosystem.

Feedback, bug reports, and contributions are welcome.

## License

[MIT License](LICENSE) · Copyright © 2026 Katrin Torsunova.
