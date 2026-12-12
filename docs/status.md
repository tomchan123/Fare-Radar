# Implementation status

## Current state

FareRadar supports the built-in mock and an offline Google Flights via SerpApi fixture. Watch pages show a sortable flight table and a daily airline price chart backed by retained fare observations. The SerpApi live adapter is implemented and still needs verification with a live key.

## Latest changes

Matching Offers has a filter drawer with airline names and logos, transfer choices, and an inclusive outbound departure date range in the airport’s local time. Active filters can be removed above the table. The table shows ten itineraries per page and sorts the filtered results before paging. A bundled airline directory resolves older offers that only recorded a carrier code. See [ADR 0008](adr/0008-filter-and-page-matching-flights.md).

The standard `make live-update` can install this frontend update without a data migration. The live deployment was not exercised.

## Milestones

| Milestone | Status |
| --- | --- |
| Foundation | FastAPI, React, PostgreSQL, three Alembic migrations, owner bootstrap, login/CSRF, private Compose network, pinned image and dependency versions, and GitHub Actions workflow. |
| Vertical slice | Home watch widget, searchable airport catalogue, exact and flexible targets, shared scheduling, mock collection, immutable observations, filtering, history, alerts, leased outbox, Mailpit, and optional Resend delivery. |
| Live provider proof | SerpApi implemented. Authorised live verification, including monitoring and storage permissions and approved retention enforcement, remains pending. See the provider matrix. |
| Reliability | Retry-After, transient backoff and circuit state, heartbeat recovery, quota and storage gates, stale coverage, provider controls, and encrypted backup/restore scripts. |
| Host optimisation | Short ARM development benchmark and resource limits verified. The target Intel laptop, its macOS compatibility, memory pressure, battery/sleep behaviour and sustained load still need on-device validation. |
| Analytics | Opt-in real-fare empirical forecast computes comparable booking-window pairs, quantiles, probability of a lower fare, and chronological evaluation against persistence. Demo intentionally reports insufficient data. Live cohort validation and scheduled materialisation are pending. |

## Local verification

- The Python unit and PostgreSQL integration suites exercise canonicalisation, flexible capacity, strict unknown baggage handling, AUD 960 → 829, duplicate evaluation, concurrent ticks and missed intervals, stale timeouts, explicit denial, Retry-After, stalled collectors before and after commit, a terminated PostgreSQL connection during persistence, outbox retry, lease recovery after a lost SMTP acknowledgement and stable Message-ID, CSRF and ownership, revisions, simulated storage limits, and sparse/chronological forecasting.
- The filter drawer update passed 58 backend tests with disposable PostgreSQL, nine Vitest tests, the TypeScript and Vite build, and four Chrome Playwright scenarios. Coverage included desktop and mobile drawer layout, keyboard dismissal and focus, airline name and logo rendering with a fixture, date bounds, filter removal, and paging.
- An age-encrypted custom PostgreSQL dump restored into a scratch database at Alembic revision `0002_offer_provenance`. The snapshot held three watches, eight observations and ten jobs. It had zero deliverable notifications after reconciliation. A Compose restart preserved three watches and eight observations and returned to readiness. A second restore expired one queued fixture and left zero deliverable messages. The backup tests used temporary local storage.
- Frontend npm audit and the locked production Python dependency audit reported zero known vulnerabilities. GitHub Actions and the image scan need to run on a GitHub runner.

## Capacity results

This short synthetic benchmark used an Apple silicon Mac and an OrbStack VM with 8 vCPUs and about 8 GiB of memory.

| Check | Result |
| --- | --- |
| Synthetic workload | 20 exact targets, two synthetic fixture providers, 40 searches, 80 observations |
| API p95 for offer reads | 8.62 ms |
| Collection queue start p95 | 854 ms |
| Combined native Python peak RSS | 107.14 MiB |
| PostgreSQL database growth | 638,976 bytes |
| Separate Compose steady snapshot | API 53.99 / 320 MiB, worker 54.11 / 512 MiB, scheduler 47 / 128 MiB, PostgreSQL 50.82 / 640 MiB |

## Remaining acceptance work

Validate an approved live source and its price comparability, licensing, outbound quotas and restricted egress. Run a sustained benchmark, reboot and sleep/wake validation on the Intel deployment host. Verify off-device backups and live relay delivery there. Long-lived queue and retention behaviour still need sustained-load verification. Browser acquisition, live retention rules, production bounce tracking and scheduled forecast materialisation are deferred.
