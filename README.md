# FareRadar

FareRadar is a self-hosted dashboard for following flight prices. Create a watch for a route and travel dates, compare fare history, and review alerts and provider status. Live quotes come from Google Flights via SerpApi. The demo uses synthetic fares and needs no API key.

## Try the demo

Install Docker with Compose v2 and run these commands from the repository. On Apple silicon, use `FARE_PLATFORM=linux/arm64 make demo` for the first command.

```sh
make demo
make bootstrap EMAIL=owner@example.test
make seed
```

Follow the password prompt, then sign in at [localhost:8080](http://localhost:8080). The home page lets you search for airports by city, name, or IATA code and pick one-way or return dates. **Advanced options** adds fare filters and alerts. The seed command is optional and creates three sample watches. Demo emails appear in [Mailpit](http://localhost:8025).

## Track live fares

Use a Mac or Linux host with Docker Compose v2 and Python 3.10+. Run the setup wizard and enter a SerpApi Free account key when prompted.

```sh
make live
```

The live portal defaults to [localhost:8081](http://localhost:8081) and uses a separate database from the demo. To send live alert emails through Resend, follow the [Resend setup](docs/runbook.md#resend-email-delivery). After updating your checkout, run `make live-update` to rebuild with your existing database and settings. Run `make live` again to change the port or rotate the key.

SerpApi searches are subject to account quotas. Quotes with unverified fees appear in history and are excluded from verified fare-change alerts. To try the SerpApi response format offline, run `SERPAPI_FIXTURE=1 make demo`. [Live setup and troubleshooting](docs/runbook.md#serpapi-live-setup)

## Develop and test

The backend uses FastAPI and PostgreSQL, including its job queue and notification outbox. The frontend uses React, TypeScript, and Vite.

Use Python 3.13 with uv, Node 22.23.1, and PostgreSQL 17. Integration tests reset tables in a disposable database whose name ends in `_test`.

```sh
uv sync --locked
uv run ruff check backend infrastructure
uv run ruff format --check backend infrastructure
uv run pytest

cd frontend
npm ci
npm run test
npm run build
```

For PostgreSQL integration tests, point `DATABASE_URL` at your disposable database, run `uv run alembic -c backend/alembic.ini upgrade head`, then run `FARERADAR_TEST_DB=1 uv run pytest`.

## Documentation

- [Runbook and backups](docs/runbook.md)
- [Provider status and limitations](docs/provider-matrix.md)
- [Architecture decisions](docs/adr/)
- [Current implementation status](docs/status.md)

The portal binds to localhost by default. Keep keys, local configuration, and database backups out of Git. The setup commands store secrets under `.secrets/`.
