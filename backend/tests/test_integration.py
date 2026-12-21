import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.api import app, passwords
from app.db import transaction
from app.domain import MockProvider, SearchResult, today
from app.pipeline import dispatch, dispatch_queue, evaluate, queue

pytestmark = pytest.mark.skipif(
    os.getenv("FARERADAR_TEST_DB") != "1",
    reason="Requires a migrated disposable PostgreSQL database",
)


@pytest.fixture
def client():
    with transaction() as conn:
        database = conn.execute("SELECT current_database() AS name").fetchone()["name"]
        assert database.endswith("_test"), "Use a disposable database named *_test"
        conn.execute("""
            TRUNCATE users,login_limits,search_targets,itineraries,daily_usage,procrastinate_jobs,
                serpapi_reservations,serpapi_account_state
            RESTART IDENTITY CASCADE
        """)
        conn.execute("UPDATE providers SET paused=false, fetch_interval_hours=NULL")
        conn.execute("""
            UPDATE provider_state SET failures=0,circuit_until=NULL,probe_job=NULL,last_error=NULL,last_success=NULL
        """)
        conn.execute(
            "INSERT INTO users (email,password_hash,timezone) VALUES (%s,%s,%s)",
            ("owner@example.test", passwords.hash("temporary test password"), "Australia/Adelaide"),
        )
    with TestClient(app) as client:
        assert client.get("/api/v1/watches").status_code == 401
        login = client.post(
            "/api/v1/session",
            json={"email": "owner@example.test", "password": "temporary test password"},
        )
        assert login.status_code == 200, login.text
        client.headers["X-CSRF-Token"] = login.json()["csrf"]
        yield client


def watch_payload():
    return {
        "request": {
            "origin": "ADL",
            "destination": "SIN",
            "departure": str(today() + timedelta(days=45)),
            "currency": "AUD",
        },
        "rules": {"target": 85000, "percent_change": 10},
    }


def create(client, payload=None):
    result = client.post("/api/v1/watches", json=payload or watch_payload())
    assert result.status_code == 201, result.text
    return result.json()


def drain(queues=("collection", "evaluation")):
    async def worker():
        async with queue.open_async():
            await queue.run_worker_async(
                queues=list(queues), wait=False, install_signal_handlers=False
            )

    asyncio.run(worker())


def ready_again():
    with transaction() as conn:
        conn.execute(
            "UPDATE target_provider_state SET last_attempt=now()-interval '16 minutes', due_at=now()"
        )


def test_end_to_end(client):
    watch = create(client)
    peer = create(client)
    invalid = watch_payload()
    invalid["request"]["departure"] = "2020-01-01"
    assert client.post("/api/v1/watches", json=invalid).status_code == 422
    with transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM search_targets").fetchone()["n"] == 1
        assert conn.execute("SELECT count(*) AS n FROM procrastinate_jobs").fetchone()["n"] == 1
    drain()
    path = "/api/v1/watches/" + str(watch["id"])
    assert client.get(path + "/offers").json()["offers"][0]["price"] == 96000
    assert client.post(path + "/refresh").status_code == 409
    ready_again()
    refresh = client.post(path + "/refresh")
    assert refresh.status_code == 202, refresh.text
    job_id = refresh.json()["job_id"]
    drain()
    assert client.get("/api/v1/jobs/" + str(job_id)).json()["status"] == "succeeded"
    assert [point["price"] for point in client.get(path + "/history").json()] == [96000, 82900]
    matching = client.get(path + "/offers?flight_table=true")
    assert matching.status_code == 200, matching.text
    result = matching.json()
    [flight] = result["flight_table"]["flights"]
    assert flight["offer_ids"] == [offer["id"] for offer in result["offers"]]
    assert flight["lowest_price"] == 82900
    assert flight["week"][-1] == 82900
    assert result["flight_table"]["airlines"][0]["days"][-1][1] == 82900
    assert client.get(path + "/forecast").json()["status"] == "insufficient_data"
    notifications = client.get("/api/v1/notifications").json()
    event = next(item for item in notifications if item["watch_id"] == watch["id"])
    assert event["current"] == 82900 and event["previous"] == 96000
    assert event["reasons"] == ["Target reached", "Percentage fare change"]
    with transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM fare_observations").fetchone()["n"] == 4
        latest = conn.execute("SELECT max(id) AS id FROM search_runs").fetchone()["id"]
        dispatch_queue.configure_task(evaluate.name, queue="evaluation", connection=conn).defer(
            run_id=latest
        )
    drain()
    assert len(client.get("/api/v1/notifications").json()) == 2
    assert client.get(f"/api/v1/watches/{peer['id']}/offers").json()["complete"]


def test_scheduler_concurrency_and_coalescing(client):
    create(client)
    drain()
    ready_again()
    with transaction() as conn:
        conn.execute("UPDATE target_provider_state SET due_at=now()-interval '5 days'")

    def tick():
        with transaction() as conn:
            return dispatch(conn)

    with ThreadPoolExecutor(4) as executor:
        jobs = list(executor.map(lambda _: tick(), range(8)))
    assert sum(map(len, jobs)) == 1
    drain()
    with transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM search_runs").fetchone()["n"] == 2


def test_provider_fetch_interval_is_independent_and_reschedules_existing_targets(client):
    from app.providers.serpapi_quota import NAME

    create(client)
    drain()
    path = "/api/v1/admin/providers/"

    def save(provider, hours, **kwargs):
        return client.put(
            path + provider + "/fetch-interval", json={"fetch_interval_hours": hours}, **kwargs
        )

    def schedule():
        with transaction() as conn:
            return conn.execute(
                "SELECT due_at, interval_hours, active_job FROM target_provider_state WHERE provider='mock'"
            ).fetchone()

    previous = schedule()
    assert previous["interval_hours"] == 12
    assert save("mock", True).status_code == 422
    assert save("mock", 169).status_code == 422
    assert save("mock", 2, headers={"X-CSRF-Token": "invalid"}).status_code == 403
    assert save("missing", 4).status_code == 404
    assert save(NAME, 23).status_code == 422
    assert save(NAME, 72).status_code == 200
    assert schedule() == previous

    assert save("mock", 2).json()["fetch_interval_hours"] == 2
    revised = schedule()
    assert revised["due_at"] == previous["due_at"] - timedelta(hours=10)
    assert revised["interval_hours"] == 2 and revised["active_job"] == previous["active_job"]
    with transaction() as conn:
        conn.execute("UPDATE target_provider_state SET due_at=now() WHERE provider='mock'")
        assert len(dispatch(conn)) == 1
    assert schedule()["interval_hours"] == 2
    assert save("mock", None).json()["fetch_interval_hours"] is None
    assert schedule()["interval_hours"] == 12
    by_name = {row["name"]: row for row in client.get(path.rstrip("/")).json()["providers"]}
    assert by_name[NAME]["fetch_interval_hours"] == 72
    assert by_name[NAME]["minimum_return_fetch_interval_hours"] == 24
    assert by_name["mock"]["fetch_interval_hours"] is None


def test_serpapi_return_target_fetches_on_saved_24_hour_schedule(client, monkeypatch):
    from dataclasses import replace

    from app import pipeline
    from app.providers.serpapi import SerpApiProvider
    from app.providers.serpapi_quota import NAME

    monkeypatch.setattr(pipeline, "settings", replace(pipeline.settings, serpapi_fixture=True))
    monkeypatch.delitem(pipeline.PROVIDERS, "mock")
    monkeypatch.setitem(pipeline.PROVIDERS, NAME, SerpApiProvider(fixture=True))
    payload = watch_payload()
    payload["request"]["return_date"] = str(today() + timedelta(days=52))
    create(client, payload)
    drain()

    def schedule():
        with transaction() as conn:
            return conn.execute(
                "SELECT due_at, interval_hours FROM target_provider_state WHERE provider=%s",
                (NAME,),
            ).fetchone()

    automatic = schedule()
    assert automatic["interval_hours"] == 48
    path = f"/api/v1/admin/providers/{NAME}/fetch-interval"
    assert client.put(path, json={"fetch_interval_hours": 24}).status_code == 200
    due = automatic["due_at"] - timedelta(hours=24)
    assert schedule() == {"due_at": due, "interval_hours": 24}

    monkeypatch.setattr(pipeline, "now", lambda: due - timedelta(seconds=1))
    with transaction() as conn:
        assert not dispatch(conn)
    monkeypatch.setattr(pipeline, "now", lambda: due)
    with transaction() as conn:
        assert len(dispatch(conn)) == 1
    upcoming = schedule()
    assert upcoming["interval_hours"] == 24
    assert timedelta(hours=24) <= upcoming["due_at"] - due <= timedelta(hours=24, minutes=3)


def test_shorter_fetch_interval_preserves_existing_quota_deferral(client):
    create(client)
    drain()
    with transaction() as conn:
        conn.execute("UPDATE search_runs SET status='SCHEDULED_BUDGET_EXHAUSTED'")
        previous = conn.execute(
            "UPDATE target_provider_state SET due_at=now()+interval '2 days' RETURNING due_at"
        ).fetchone()["due_at"]
    response = client.put(
        "/api/v1/admin/providers/mock/fetch-interval", json={"fetch_interval_hours": 2}
    )
    assert response.status_code == 200
    with transaction() as conn:
        row = conn.execute("SELECT due_at, interval_hours FROM target_provider_state").fetchone()
    assert row == {"due_at": previous, "interval_hours": 2}


def test_timeout_keeps_stale_price_and_explicit_denial_pauses(client, monkeypatch):
    watch = create(client)
    path = f"/api/v1/watches/{watch['id']}"
    drain()
    ready_again()

    async def timeout(self, request, sequence):
        return SearchResult(status="TIMEOUT")

    monkeypatch.setattr(MockProvider, "search", timeout)
    job = client.post(path + "/refresh").json()["job_id"]
    drain()
    result = client.get(path + "/offers").json()
    assert result["offers"][0]["price"] == 96000 and result["offers"][0]["stale"]
    assert result["coverage"][0]["status"] == "TIMEOUT"
    assert client.get("/api/v1/notifications").json() == []
    with transaction() as conn:
        conn.execute("UPDATE procrastinate_jobs SET scheduled_at=now() WHERE id=%s", (job,))

    async def denied(self, request, sequence):
        return SearchResult(status="ACCESS_DENIED")

    monkeypatch.setattr(MockProvider, "search", denied)
    drain()
    providers = client.get("/api/v1/admin/providers").json()["providers"]
    assert next(provider for provider in providers if provider["name"] == "mock")["paused"]
    ready_again()
    assert client.post(path + "/refresh").status_code == 409


def test_owner_csrf_and_revision(client):
    watch = create(client)
    path = f"/api/v1/watches/{watch['id']}"
    with transaction() as conn:
        conn.execute(
            "INSERT INTO users (email,password_hash,timezone) VALUES (%s,%s,%s)",
            ("other@example.test", passwords.hash("temporary other password"), "UTC"),
        )
    with TestClient(app) as other:
        assert (
            other.post(
                "/api/v1/session",
                json={"email": "other@example.test", "password": "temporary other password"},
            ).status_code
            == 200
        )
        assert other.get(path).status_code == 404
    assert client.post(path + "/refresh", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert client.delete(path, headers={"origin": "https://example.com"}).status_code == 403
    assert client.patch(path, json={"revision": 9, "watch": watch_payload()}).status_code == 409
    edit = client.patch(path, json={"revision": 1, "watch": watch_payload() | {"paused": True}})
    assert edit.status_code == 200
    drain()
    with transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM search_runs").fetchone()["n"] == 0


@pytest.mark.parametrize("committed", [False, True])
def test_stalled_collector_recovers_without_duplicate_prices(client, committed):
    from types import SimpleNamespace

    from app.cli import recover_stalled_jobs
    from app.domain import SearchRequest, now
    from app.pipeline import begin_collection, persist_result

    create(client)

    async def interrupt_and_recover():
        async with queue.open_async():
            manager = queue.job_manager
            worker = await manager.register_worker()
            job = await manager.fetch_job(queues=["collection"], worker_id=worker)
            context = SimpleNamespace(job=job)
            with transaction() as conn:
                run, payload, sequence = begin_collection(conn, context, 1, "mock")
            if committed:
                result = await MockProvider().search(
                    SearchRequest.model_validate(payload), sequence
                )
                with transaction() as conn:
                    persist_result(conn, context, 1, "mock", run, result, now(), "AUD")
            with transaction() as conn:
                conn.execute(
                    """
                    UPDATE procrastinate_workers SET last_heartbeat=now()-interval '5 minutes'
                    WHERE id=%s
                """,
                    (worker,),
                )
            await recover_stalled_jobs()

    asyncio.run(interrupt_and_recover())
    drain()
    with transaction() as conn:
        statuses = [
            row["status"] for row in conn.execute("SELECT status FROM search_runs ORDER BY id")
        ]
        assert statuses == (
            ["SUCCESS_WITH_OFFERS"] if committed else ["CANCELLED", "SUCCESS_WITH_OFFERS"]
        )
        assert conn.execute("SELECT count(*) AS n FROM fare_observations").fetchone()["n"] == 2
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM procrastinate_jobs WHERE queue_name='evaluation'"
            ).fetchone()["n"]
            == 1
        )


def test_rate_limit_reserves_a_single_attempt_and_honours_retry_after(client, monkeypatch):
    watch = create(client)

    async def limited(self, request, sequence):
        return SearchResult(status="RATE_LIMITED", retry_after=1200)

    monkeypatch.setattr(MockProvider, "search", limited)
    drain()
    with transaction() as conn:
        assert conn.execute("SELECT sum(searches) AS n FROM daily_usage").fetchone()["n"] == 1
        row = conn.execute("""
            SELECT j.status, j.scheduled_at, ps.circuit_until
            FROM procrastinate_jobs j JOIN provider_state ps ON ps.provider=j.args->>'provider'
        """).fetchone()
        assert row["status"] == "todo"
        assert row["scheduled_at"] >= row["circuit_until"]
        assert conn.execute("SELECT count(*) AS n FROM fare_observations").fetchone()["n"] == 0
    assert client.post(f"/api/v1/watches/{watch['id']}/refresh").status_code == 409


def test_outbox_survives_failed_smtp_and_uses_same_message_id(client, monkeypatch):
    import smtplib
    from dataclasses import replace

    from app import alerts, notifications

    monkeypatch.setattr(
        alerts, "settings", replace(alerts.settings, demo_recipient="demo@example.test")
    )
    monkeypatch.setattr(
        notifications,
        "settings",
        replace(notifications.settings, smtp_host="relay.test", smtp_tls=False),
    )
    payload = watch_payload()
    payload["rules"]["target"] = 100000
    create(client, payload)
    drain()
    messages = []

    class Relay:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def send_message(self, message):
            messages.append(message)
            if len(messages) == 1:
                raise smtplib.SMTPServerDisconnected("temporary test outage")

    monkeypatch.setattr(notifications.smtplib, "SMTP", Relay)
    assert notifications.send_once()
    assert client.get("/api/v1/notifications").json()[0]["status"] == "retry"
    with transaction() as conn:
        conn.execute("UPDATE notification_outbox SET next_retry=now()")
    assert notifications.send_once()
    assert client.get("/api/v1/notifications").json()[0]["status"] == "accepted"
    assert messages[0]["Message-ID"] == messages[1]["Message-ID"]
    assert "Synthetic demo prices" in messages[1].get_content()


def test_storage_limit_pauses_ingestion_and_surfaces_warning(client, monkeypatch):
    from dataclasses import replace

    from app import pipeline

    monkeypatch.setattr(pipeline, "settings", replace(pipeline.settings, data_budget=1))
    watch = create(client)
    with transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM procrastinate_jobs").fetchone()["n"] == 0
    assert client.get("/api/v1/admin/providers").json()["disk"]["paused"]
    assert client.post(f"/api/v1/watches/{watch['id']}/refresh").status_code == 409
    assert client.get(f"/api/v1/watches/{watch['id']}").is_success


def test_indicative_results_remain_visible_without_alerting(client, monkeypatch):
    search = MockProvider.search

    async def indicative(self, request, sequence):
        result = await search(self, request, sequence)
        return result.model_copy(update={"indicative": True})

    monkeypatch.setattr(MockProvider, "search", indicative)
    payload = watch_payload()
    payload["rules"]["target"] = 100000
    watch = create(client, payload)
    drain()
    result = client.get(f"/api/v1/watches/{watch['id']}/offers").json()
    assert result["offers"][0]["indicative"] is True and not result["complete"]
    assert client.get("/api/v1/notifications").json() == []


def test_database_disconnect_rolls_back_observations_and_retries_persistence(client, monkeypatch):
    from app.pipeline import dispatch_queue

    create(client)
    original = dispatch_queue.configure_task
    interrupted = False

    def disconnect_once(task, **kwargs):
        nonlocal interrupted
        if task == evaluate.name and not interrupted:
            interrupted = True
            broken_connection = kwargs["connection"]
            process = broken_connection.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
            with transaction() as separate:
                result = separate.execute(
                    "SELECT pg_terminate_backend(%s,5000) AS ok", (process,)
                ).fetchone()
                assert result["ok"]
        return original(task, **kwargs)

    monkeypatch.setattr(dispatch_queue, "configure_task", disconnect_once)
    drain()
    assert interrupted
    with transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM fare_observations").fetchone()["n"] == 2
        assert conn.execute("SELECT count(*) AS n FROM search_runs").fetchone()["n"] == 1
        assert (
            conn.execute("""
            SELECT count(*) AS n FROM procrastinate_jobs WHERE queue_name='evaluation' AND status='succeeded'
        """).fetchone()["n"]
            == 1
        )


def test_lost_smtp_ack_retries_with_stable_message_id(client, monkeypatch):
    from contextlib import contextmanager
    from dataclasses import replace

    from app import alerts, notifications

    monkeypatch.setattr(
        alerts, "settings", replace(alerts.settings, demo_recipient="demo@example.test")
    )
    monkeypatch.setattr(
        notifications,
        "settings",
        replace(notifications.settings, smtp_host="relay.test", smtp_tls=False),
    )
    payload = watch_payload()
    payload["rules"]["target"] = 100000
    create(client, payload)
    drain()
    message_ids = []

    class Relay:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def send_message(self, message):
            message_ids.append(message["Message-ID"])

    calls = 0

    @contextmanager
    def lost_ack():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated worker loss after SMTP accepted the message")
        with transaction() as conn:
            yield conn

    monkeypatch.setattr(notifications.smtplib, "SMTP", Relay)
    monkeypatch.setattr(notifications, "transaction", lost_ack)
    with pytest.raises(OSError):
        notifications.send_once()
    assert not notifications.send_once()
    assert client.get("/api/v1/notifications").json()[0]["status"] == "sending"
    with transaction() as conn:
        conn.execute("UPDATE notification_outbox SET lease_until=now()-interval '1 second'")
    assert notifications.send_once()
    assert client.get("/api/v1/notifications").json()[0]["status"] == "accepted"
    assert len(message_ids) == 2 and len(set(message_ids)) == 1


def test_serpapi_fixture_flows_through_targets_queue_and_history(client, monkeypatch, caplog):
    from dataclasses import replace

    from app import pipeline, watches
    from app.providers.serpapi import SerpApiProvider
    from app.providers.serpapi_quota import NAME

    monkeypatch.setattr(pipeline, "settings", replace(pipeline.settings, serpapi_fixture=True))
    monkeypatch.setattr(watches, "settings", replace(watches.settings, serpapi_fixture=True))
    monkeypatch.delitem(pipeline.PROVIDERS, "mock")
    monkeypatch.setitem(pipeline.PROVIDERS, NAME, SerpApiProvider(fixture=True))

    saved_quote = None
    original = SerpApiProvider.search

    async def same_quote(self, request, sequence, manual=False):
        nonlocal saved_quote
        if saved_quote is None:
            saved_quote = await original(self, request, sequence, manual=manual)
        return saved_quote

    monkeypatch.setattr(SerpApiProvider, "search", same_quote)
    payload = watch_payload()
    payload["filters"] = {"include_airlines": ["QF", "SQ"], "maximum_stops": 0}
    payload["rules"] = {"digest": True, "target": 100000}
    watch = create(client, payload)
    caplog.set_level("INFO", logger="app.alerts")
    caplog.set_level("INFO", logger="app.pipeline")
    with transaction() as conn:
        assert conn.execute("SELECT request FROM search_targets").fetchone()["request"][
            "provider_filters"
        ] == {
            "maximum_stops": 0,
            "include_airlines": ["QF", "SQ"],
            "exclude_airlines": [],
        }
    drain()
    path = f"/api/v1/watches/{watch['id']}"
    result = client.get(path + "/offers").json()
    assert len(result["offers"]) == 2 and result["offers"][0]["provider"] == NAME
    assert not result["offers"][0]["seller"]
    assert result["offers"][0]["upstream_fetched_at"]
    ready_again()
    assert client.post(path + "/refresh").status_code == 202
    drain()
    result = client.get(path + "/offers").json()
    assert result["coverage"][0]["status"] == "CACHED_RESULT"
    assert result["offers"][0]["stale"] is False
    assert [point["price"] for point in client.get(path + "/history").json()] == [96000, None]
    [update] = client.get("/api/v1/notifications").json()
    assert update["reasons"] == ["Daily price update"] and update["current"] == 96000
    assert "reason=no_verified_fare" in caplog.text
    assert "notification_outbox_created" in caplog.text
    assert "notification_evaluation_skipped" in caplog.text
    assert "search_status=CACHED_RESULT" in caplog.text
    with transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM fare_observations").fetchone()["n"] == 2
        assert conn.execute("SELECT payload FROM notification_outbox").fetchone()["payload"][
            "fees_unverified"
        ]


def test_serpapi_atomic_reservation_and_manual_allowance(client):
    from app.providers.serpapi_quota import Account, QuotaError, budget_status, reserve

    renewal = today() + timedelta(days=15)
    with transaction() as conn:
        conn.execute("TRUNCATE serpapi_reservations,serpapi_account_state RESTART IDENTITY")
        conn.execute(
            """
            INSERT INTO serpapi_reservations (renewal_day,reserved_at,manual,settled)
            SELECT %s, now()-interval '2 hours',false,true FROM generate_series(1,199)
        """,
            (renewal,),
        )
    account = Account(renewal, 51, 250, 50)

    def scheduled(_):
        try:
            return reserve(account, manual=False)
        except QuotaError as exc:
            return exc.status

    with ThreadPoolExecutor(4) as pool:
        outcomes = list(pool.map(scheduled, range(8)))
    assert sum(isinstance(result, int) for result in outcomes) == 1
    assert outcomes.count("SCHEDULED_BUDGET_EXHAUSTED") == 7
    assert reserve(account, manual=True) > 0
    with transaction() as conn:
        assert budget_status(conn)["remaining"] == 49
        assert budget_status(conn)["scheduled_attempts"] == 200
        assert (
            conn.execute("SELECT sum(outbound_requests) AS n FROM daily_usage").fetchone()["n"] == 2
        )
    with pytest.raises(QuotaError, match="QUOTA_EXHAUSTED"):
        reserve(Account(renewal, 1, 250, 50), manual=True)


def test_serpapi_higher_provider_allowance_keeps_local_hourly_limit(client):
    from app.providers.serpapi_quota import Account, QuotaError, before_account, reserve

    account = Account(today() + timedelta(days=15), remaining=250, limit=250, hour_remaining=250)
    for _ in range(10):
        reserve(account, manual=True)
    with pytest.raises(QuotaError, match="RATE_LIMITED"):
        reserve(account, manual=True)
    with pytest.raises(QuotaError, match="RATE_LIMITED"):
        before_account(manual=True)
    with transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM serpapi_reservations").fetchone()["n"] == 10


def test_exhausted_serpapi_snapshot_blocks_even_account_lookup(client):
    from app.providers.serpapi_quota import QuotaError, before_account

    with transaction() as conn:
        conn.execute(
            "INSERT INTO serpapi_account_state (renewal_day, remaining) VALUES (%s, 0)",
            (today() + timedelta(days=10),),
        )
    with pytest.raises(QuotaError, match="QUOTA_EXHAUSTED"):
        before_account(manual=True)
    with transaction() as conn:
        assert (
            conn.execute("SELECT sum(outbound_requests) AS n FROM daily_usage").fetchone()["n"]
            is None
        )


def test_airport_search_requires_session_and_returns_valid_watch_codes(client):
    with TestClient(app) as guest:
        assert guest.get("/api/v1/airports", params={"q": "Adelaide"}).status_code == 401

    response = client.get("/api/v1/airports", params={"q": "Adelaide"})
    assert response.status_code == 200
    airport = response.json()[0]
    assert airport["code"] == "ADL"
    assert airport["city"] == "Adelaide"
    assert client.get("/api/v1/airports", params={"q": "x" * 65}).status_code == 422
    window = client.get("/api/v1/session").json()
    assert window["first_travel_date"] == today().isoformat()
    payload = watch_payload()
    payload["request"]["origin"] = airport["code"]
    payload["request"]["departure"] = window["last_travel_date"]
    watch = create(client, payload)
    assert watch["request"]["request"]["departure"] == window["last_travel_date"]


def test_resend_outbox_retries_same_message_after_rate_limit(client, monkeypatch, caplog):
    from dataclasses import replace

    import httpx

    from app import alerts, notifications, resend

    monkeypatch.setattr(
        alerts, "settings", replace(alerts.settings, demo_recipient="demo@example.test")
    )
    monkeypatch.setattr(
        notifications,
        "settings",
        replace(
            notifications.settings,
            mode="real",
            email_provider="resend",
            resend_from="alerts@example.test",
        ),
    )
    monkeypatch.setattr(notifications, "api_key", lambda: "fixture-key")
    caplog.set_level("INFO", logger="app.notifications")
    payload = watch_payload()
    payload["rules"]["target"] = 100000
    create(client, payload)
    drain()
    with transaction() as conn:
        conn.execute("""
            UPDATE notification_outbox
            SET payload = jsonb_set(payload, '{synthetic}', 'false'), recipient='owner@example.test'
        """)

    requests = []

    def respond(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "1200"})
        return httpx.Response(200, json={"id": "fixture-message"})

    original = httpx.Client
    monkeypatch.setattr(
        resend.httpx,
        "Client",
        lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs),
    )

    assert notifications.send_once()
    row = client.get("/api/v1/notifications").json()[0]
    assert row["status"] == "retry" and row["error"] == "Resend rate limited (429)"
    assert not notifications.send_once()
    with transaction() as conn:
        assert conn.execute("""
            SELECT next_retry >= now() + interval '19 minutes' AS honoured FROM notification_outbox
        """).fetchone()["honoured"]
        conn.execute("UPDATE notification_outbox SET next_retry=now()")
    assert notifications.send_once()
    assert client.get("/api/v1/notifications").json()[0]["status"] == "accepted"
    assert [req.headers["Idempotency-Key"] for req in requests] == [
        requests[0].headers["Idempotency-Key"]
    ] * 2
    assert requests[0].content == requests[1].content
    assert "transport=resend status=retry attempt=1" in caplog.text
    assert "response_status=429" in caplog.text
    assert "transport=resend status=accepted attempt=2" in caplog.text
    for private in ("fixture-key", "owner@example.test", "alerts@example.test"):
        assert private not in caplog.text


def test_resend_never_sends_synthetic_outbox_rows(client, monkeypatch):
    from dataclasses import replace

    from app import alerts, notifications

    monkeypatch.setattr(
        alerts, "settings", replace(alerts.settings, demo_recipient="demo@example.test")
    )
    monkeypatch.setattr(
        notifications,
        "settings",
        replace(
            notifications.settings,
            mode="real",
            email_provider="resend",
            resend_from="alerts@example.test",
        ),
    )
    monkeypatch.setattr(notifications, "api_key", lambda: "fixture-key")
    monkeypatch.setattr(
        notifications, "send_resend", lambda *_: pytest.fail("Demo row reached Resend")
    )
    payload = watch_payload()
    payload["rules"]["target"] = 100000
    create(client, payload)
    drain()
    assert notifications.send_once()
    assert client.get("/api/v1/notifications").json()[0]["status"] == "suppressed"


def test_daily_price_email_only_once_per_local_day_with_unchanged_fare(client, monkeypatch):
    from dataclasses import replace

    from app import alerts, pipeline, watches

    monkeypatch.setattr(
        alerts, "settings", replace(alerts.settings, demo_recipient="demo@example.test")
    )
    search = MockProvider.search

    async def unchanged(self, request, sequence):
        return await search(self, request, 1)

    monkeypatch.setattr(MockProvider, "search", unchanged)
    payload = watch_payload()
    payload["rules"] = {"digest": True}
    watch = create(client, payload)
    path = f"/api/v1/watches/{watch['id']}"
    drain()

    def collect():
        ready_again()
        assert client.post(path + "/refresh").status_code == 202
        drain()

    collect()
    [first] = client.get("/api/v1/notifications").json()
    assert first["reasons"] == ["Daily price update"] and first["status"] == "queued"
    tomorrow = alerts.now() + timedelta(days=1, hours=1)
    for module in (alerts, pipeline, watches):
        monkeypatch.setattr(module, "now", lambda: tomorrow)
    collect()
    rows = client.get("/api/v1/notifications").json()
    assert [row["current"] for row in rows] == [96000, 96000]
    assert all(row["reasons"] == ["Daily price update"] for row in rows)


def test_web_resend_settings_keep_key_private_and_apply_to_worker(client, monkeypatch, tmp_path):
    from dataclasses import replace
    from stat import S_IMODE

    from app import alerts, api, notifications
    from app.resend import ResendDeliveryError

    file = tmp_path / "resend.json"
    url = "/api/v1/notifications/resend"
    assert client.get(url).json()["source"] == "demo"
    assert client.put(url, json={"sender": "fares@example.test"}).status_code == 409
    assert TestClient(app).get(url).status_code == 401
    monkeypatch.setattr(
        api, "settings", replace(api.settings, mode="real", resend_settings_file=str(file))
    )
    monkeypatch.setattr(
        notifications,
        "settings",
        replace(notifications.settings, mode="real", resend_settings_file=str(file)),
    )
    monkeypatch.setattr(
        alerts, "settings", replace(alerts.settings, demo_recipient="demo@example.test")
    )

    with transaction() as conn:
        conn.execute(
            "INSERT INTO users (email,password_hash,timezone) VALUES (%s,%s,%s)",
            ("other@example.test", passwords.hash("temporary test password"), "Australia/Adelaide"),
        )
    with TestClient(app) as other:
        login = other.post(
            "/api/v1/session",
            json={
                "email": "other@example.test",
                "password": "temporary test password",
            },
        )
        other.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert other.get(url).status_code == 403
        assert other.put(url, json={"sender": "other@example.test"}).status_code == 403

    body = {"sender": "fares@example.test", "api_key": "re_" + "abc" * 6}
    assert client.put(url, json=body, headers={"X-CSRF-Token": "invalid"}).status_code == 403
    invalid = client.put(url, json=body | {"api_key": "invalid credential"})
    assert invalid.status_code == 422 and "invalid credential" not in invalid.text
    response = client.put(url, json=body)
    assert response.json() == {"editable": True, "source": "web", "sender": "fares@example.test"}
    assert body["api_key"] not in response.text and body["api_key"] not in client.get(url).text
    assert S_IMODE(file.stat().st_mode) == 0o600

    payload = watch_payload()
    payload["rules"] = {"digest": True}
    create(client, payload)
    drain()
    with transaction() as conn:
        conn.execute("""
            UPDATE notification_outbox
            SET payload=jsonb_set(payload, '{synthetic}', 'false'), recipient='owner@example.test'
        """)
    sent = []

    def deliver(message, key, idempotency):
        sent.append((str(message["From"]), key, idempotency, str(message["Subject"])))
        if len(sent) == 1:
            raise ResendDeliveryError("Temporary error", retryable=True)

    monkeypatch.setattr(notifications, "send_resend", deliver)
    assert notifications.send_once()
    assert client.put(url, json={"sender": "updated@example.test"}).status_code == 200
    with transaction() as conn:
        conn.execute("UPDATE notification_outbox SET next_retry=now()")
    assert notifications.send_once()
    assert sent[0] == sent[1]
    sender, key, _, subject = sent[1]
    assert sender == body["sender"] and key == body["api_key"] and "Daily fare update" in subject
    assert client.delete(url).json()["source"] == "disabled"
    assert body["api_key"] not in file.read_text()
    assert not notifications.send_once()
