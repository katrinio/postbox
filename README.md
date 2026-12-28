# postbox

Postbox tracks paper letters and postcards from sending to delivery.

It is a self-hosted, multi-user PWA for recording outgoing and incoming mail, delivery dates, and journey duration. Users can sign in with Telegram or Google.

---

<div align="center">
  <img
    src="docs/images/postbox-flow.svg"
    width="720"
    alt="A paper letter journey recorded in Postbox"
  />
</div>

---

## Features

- Record outgoing and incoming letters and postcards
- Track sent and delivered dates
- Calculate how long each journey took
- Keep records for mail that never arrived
- Isolate data between users
- Install the mobile-first web app as a PWA
- Sign in with Telegram or Google

## Run locally

```bash
poetry run postbox-api
```

Then open http://localhost:8000/login


## Documentation

- [Deployment](docs/deployment.md) — production setup with Docker and nginx
- [Development](docs/development.md) — local setup and checks
- [Python packaging](docs/python-packaging.md) — wheel-based build flow
- [Visual direction](docs/design.md)
- [Contributing](docs/contributing.md)
- [Ideas](docs/ideas.md) — ideas not yet decided (in Russian)
