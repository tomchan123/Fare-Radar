# FareRadar

FareRadar is a local flight fare monitor with a React dashboard, FastAPI, and a PostgreSQL-backed job queue and email outbox. The current release runs in demo mode with deterministic synthetic fares. Live flight monitoring requires an approved provider integration.

## Run the demo

Install Docker with Compose v2 and set its VM initially to 2 vCPU and 4 GiB RAM on the target Intel Mac. Check the installed macOS version against [Docker’s Mac requirements](https://docs.docker.com/desktop/setup/install/mac-install) and allow at least 20 GiB of free disk space. On an Apple silicon development machine, add `FARE_PLATFORM=linux/arm64` to the first command.

```sh
make demo
make bootstrap EMAIL=owner@example.test
make seed
```

Enter a password of at least 14 characters when prompted. Open [FareRadar](http://localhost:8080) using the configured origin and sign in. The home page lets you search for airports by city, name or IATA code, choose dates, and create a watch. Advanced options carries the trip into the full form for fare filters and alerts. Mailpit is available at [localhost:8025](http://localhost:8025). The app binds to loopback and PostgreSQL stays on an internal Docker network. Demo emails go to the test inbox. Use `make up` to start the stack without Mailpit.

Make creates local database credentials in `.secrets/` with restricted permissions. Docker Compose uses a named data volume. `make down` stops the app and preserves that volume. Use `docker compose -f compose.yml -f compose.dev.yml --profile dev-mail down` to stop the Mailpit profile as well.

The seed adds three watches. The first completed mock search for an exact target quotes 960 major units for one adult. Its second completed search quotes 829. Manual refresh is subject to the same 15-minute cooldown and search budget as other work. Set a target above the first quote to see an alert on the initial collection.

## Google Flights via SerpApi

Run `SERPAPI_FIXTURE=1 make demo` to exercise the SerpApi provider with synthetic HTTP responses in the demo database. The fixture runs without internet access or a key and replaces the built-in mock on this profile. It shows representative carriers including SQ, CX, QF, JQ and MH. A live account is needed to establish actual coverage. [Provider setup and gates](docs/runbook.md#serpapi-live-setup)

## Run with real fares

Run `make live` from the repository on a Mac or Linux host with Python 3.10+ and Docker Compose v2. The wizard asks for your SerpApi Free API key and creates an owner account if needed. The live portal defaults to [localhost:8081](http://localhost:8081).

After updating your local checkout, run `make live-update` to rebuild and restart using the saved settings. Use `make live` to change the port or rotate the key. Both commands keep the live database and existing owner. [Live setup and manual commands](docs/runbook.md#serpapi-live-setup)

## Develop and verify

Use Python 3.13 with uv, Node 22.23.1, and PostgreSQL 17. Backend verification uses a disposable PostgreSQL database whose name ends with `_test`. The integration suite resets tables between tests.

```sh
uv sync --locked
uv run ruff check backend infrastructure
uv run ruff format --check backend infrastructure
DATABASE_URL=postgresql://postgres:local-test-password@localhost/fareradar_test \
  uv run alembic -c backend/alembic.ini upgrade head
DATABASE_URL=postgresql://postgres:local-test-password@localhost/fareradar_test \
  FARERADAR_TEST_DB=1 uv run pytest
cd frontend
npm ci
npm run test
npm run build
```

The Compose API serves the built frontend. For native development, set `DATABASE_URL`, run migrations, then start `PYTHONPATH=backend uv run uvicorn app.api:app --port 8080` plus `python -m app.cli scheduler` and `python -m app.cli worker` in separate processes with the same environment. To run Vite separately, set `APP_BASE_URL=http://localhost:5173` on the API process and use `npm run dev`. The REST schema is at `/openapi.json` and health endpoints are at `/health` and `/ready`.

See the [runbook](docs/runbook.md), [implementation status](docs/status.md), and [provider matrix](docs/provider-matrix.md).
