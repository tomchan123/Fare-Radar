import asyncio
import logging
import random
from datetime import timedelta

import procrastinate
from procrastinate.exceptions import ConnectorException
from procrastinate.retry import RetryDecision, RetryStrategy
from psycopg import OperationalError
from psycopg.types.json import Jsonb

from app.config import settings
from app.db import transaction
from app.domain import (
    FlightProvider,
    MockProvider,
    SearchRequest,
    SearchResult,
    booking_link,
    fingerprint,
    now,
    today,
)

from app.providers.serpapi import SerpApiProvider
from app.providers.serpapi_quota import NAME as SERPAPI, budget_status

log = logging.getLogger(__name__)
queue = procrastinate.App(
    connector=procrastinate.PsycopgConnector(conninfo=settings.database_url, min_size=0, max_size=8)
)
dispatch_queue = procrastinate.App(connector=procrastinate.SyncPsycopgConnector())
PROVIDERS: dict[str, FlightProvider] = {"mock": MockProvider()} if settings.mode == "demo" else {}
if settings.serpapi_fixture or settings.serpapi_enabled:
    if settings.serpapi_fixture:
        PROVIDERS.pop("mock", None)
    PROVIDERS[SERPAPI] = SerpApiProvider(
        fixture=settings.serpapi_fixture,
    )
SUCCESS = {"SUCCESS_WITH_OFFERS", "SUCCESS_NO_OFFERS", "PARTIAL_RESULT"}
TERMINAL = {
    "ACCESS_DENIED",
    "INVALID_REQUEST",
    "UNSUPPORTED_FILTERS",
    "NOT_CONFIGURED",
    "UNSUPPORTED_ACCOUNT",
    "QUOTA_UNKNOWN",
    "QUOTA_EXHAUSTED",
    "SCHEDULED_BUDGET_EXHAUSTED",
}
TRANSIENT = {"TIMEOUT", "RATE_LIMITED", "PARSER_ERROR", "PROVIDER_ERROR"}
RETRY_DELAYS = (60, 300, 900, 3600, 21600)


class RetryAt(Exception):
    def __init__(self, timestamp):
        self.timestamp = timestamp


class CollectionRetry(RetryStrategy):
    def get_retry_decision(self, *, exception, job):
        if isinstance(exception, RetryAt):
            return RetryDecision(retry_at=exception.timestamp)
        if (
            isinstance(exception, (OperationalError, OSError, ConnectorException))
            and job.attempts < 3
        ):
            return RetryDecision(retry_in={"seconds": RETRY_DELAYS[job.attempts]})
        return None


def guarantee_mode(conn):
    conn.execute(
        "INSERT INTO installation (mode) VALUES (%s) ON CONFLICT DO NOTHING", (settings.mode,)
    )
    if conn.execute("SELECT mode FROM installation").fetchone()["mode"] != settings.mode:
        raise RuntimeError("Use a separate database for real monitoring")
    mock_enabled = "mock" in PROVIDERS
    if (
        conn.execute(
            """
        UPDATE providers SET enabled=%s WHERE name='mock' AND enabled IS DISTINCT FROM %s
        RETURNING name
    """,
            (mock_enabled, mock_enabled),
        ).fetchone()
        and mock_enabled
    ):
        conn.execute("""
            INSERT INTO target_provider_state (target_id,provider)
            SELECT DISTINCT target_id,'mock' FROM watch_targets ON CONFLICT DO NOTHING
        """)
    enabled = SERPAPI in PROVIDERS
    changed = conn.execute(
        """
        UPDATE providers SET enabled=%s, demo=%s WHERE name=%s
        AND (enabled,demo) IS DISTINCT FROM (%s,%s) RETURNING name
    """,
        (enabled, settings.serpapi_fixture, SERPAPI, enabled, settings.serpapi_fixture),
    ).fetchone()
    if changed and enabled:
        conn.execute(
            """
            INSERT INTO target_provider_state (target_id,provider)
            SELECT DISTINCT target_id,%s FROM watch_targets ON CONFLICT DO NOTHING
        """,
            (SERPAPI,),
        )


def interval(departure):
    days = (departure - today()).days
    return 48 if days > 180 else 24 if days >= 90 else 12 if days >= 30 else 6 if days >= 7 else 3


def provider_minimum_interval(provider):
    return 24 if provider == SERPAPI else 1


def provider_interval(provider, departure, has_return, fixed_hours):
    minimum = provider_minimum_interval(provider)
    if fixed_hours is not None:
        return max(fixed_hours, minimum)
    if provider == SERPAPI and has_return:
        return 48
    return max(interval(departure), minimum)


def set_fetch_interval(conn, provider, hours):
    conn.execute("SELECT pg_advisory_xact_lock(40101)")
    row = conn.execute(
        """
        UPDATE providers SET fetch_interval_hours=%s WHERE name=%s
        RETURNING name, fetch_interval_hours
        """,
        (hours, provider),
    ).fetchone()
    if row is None:
        return None
    states = conn.execute(
        """
        SELECT s.target_id, s.interval_hours, t.departure, t.request->>'return_date' AS return_date,
            (SELECT r.status FROM search_runs r
             WHERE r.target_id=s.target_id AND r.provider=s.provider AND r.fetched_at IS NOT NULL
             ORDER BY r.fetched_at DESC, r.id DESC LIMIT 1) AS last_status
        FROM target_provider_state s JOIN search_targets t ON t.id=s.target_id
        WHERE s.provider=%s AND s.interval_hours IS NOT NULL AND t.departure >= %s
        ORDER BY s.target_id FOR UPDATE OF s
        """,
        (provider, today()),
    ).fetchall()
    timestamp = now()
    for state in states:
        effective = provider_interval(
            provider, state["departure"], bool(state["return_date"]), hours
        )
        difference = effective - state["interval_hours"]
        if difference:
            # A shorter cadence must not move a provider's quota deferral forward.
            shift = (
                0
                if difference < 0 and state["last_status"] == "SCHEDULED_BUDGET_EXHAUSTED"
                else difference
            )
            conn.execute(
                """
                UPDATE target_provider_state
                SET interval_hours=%s, due_at=greatest(%s, due_at + %s)
                WHERE target_id=%s AND provider=%s
                """,
                (effective, timestamp, timedelta(hours=shift), state["target_id"], provider),
            )
    return row


def disk_usage(conn):
    size = conn.execute("SELECT pg_database_size(current_database()) AS size").fetchone()["size"]
    return {
        "bytes": size,
        "capacity": settings.data_budget,
        "warning": size >= settings.data_budget * 0.7,
        "paused": size >= settings.data_budget * 0.9,
    }


def available_budget(conn, provider=None):
    row = conn.execute(
        """
        SELECT coalesce(sum(searches),0) AS global_used,
            coalesce(sum(searches) FILTER (WHERE provider=%s),0) AS provider_used
        FROM daily_usage WHERE day=%s
    """,
        (provider, today()),
    ).fetchone()
    return row["global_used"], row["provider_used"]


def dispatch(conn, watch_id=None, execution=None, *, manual=False):
    conn.execute("SELECT pg_advisory_xact_lock(40101)")
    guarantee_mode(conn)
    if disk_usage(conn)["paused"] or available_budget(conn)[0] >= settings.daily_budget:
        return []
    timestamp = now()
    target_filter, provider_filter = execution or (None, None)
    rows = conn.execute(
        """
        SELECT s.*, t.departure, t.request, p.daily_budget, p.fetch_interval_hours, ps.circuit_until,
        j.status AS job_status
        FROM target_provider_state s JOIN search_targets t ON t.id=s.target_id
        JOIN providers p ON p.name=s.provider JOIN provider_state ps ON p.name=ps.provider
        LEFT JOIN procrastinate_jobs j ON j.id=s.active_job
        WHERE p.enabled AND NOT p.paused AND p.demo=%s AND t.departure >= %s
        AND (%s::bigint IS NULL OR s.target_id=%s) AND (%s::text IS NULL OR s.provider=%s)
        AND (ps.circuit_until IS NULL OR ps.circuit_until <= %s)
        AND (j.status IS NULL OR j.status NOT IN ('todo','doing'))
        AND EXISTS (SELECT FROM watch_targets wt JOIN flight_watches w ON w.id=wt.watch_id
            WHERE wt.target_id=s.target_id AND NOT w.paused AND (%s::bigint IS NULL OR w.id=%s))
        AND ((%s::bigint IS NULL AND s.due_at <= %s)
             OR (%s::bigint IS NOT NULL AND (s.last_attempt IS NULL OR s.last_attempt <= %s)))
        ORDER BY s.due_at, t.departure, s.target_id LIMIT 50 FOR UPDATE OF s SKIP LOCKED
    """,
        (
            settings.mode == "demo",
            today(),
            target_filter,
            target_filter,
            provider_filter,
            provider_filter,
            timestamp,
            watch_id,
            watch_id,
            watch_id,
            timestamp,
            watch_id,
            timestamp - timedelta(minutes=15),
        ),
    ).fetchall()
    jobs = []
    quota = None
    if settings.serpapi_enabled and any(state["provider"] == SERPAPI for state in rows):
        quota = budget_status(conn)
    for state in rows:
        provider = state["provider"]
        if (
            provider not in PROVIDERS
            or available_budget(conn, provider)[1] >= state["daily_budget"]
        ):
            continue
        target = state["target_id"]
        hours = provider_interval(
            provider,
            state["departure"],
            bool(state["request"].get("return_date")),
            state["fetch_interval_hours"],
        )
        lock = f"collect:{target}:{provider}"
        args = {"target": target, "provider": provider}
        if provider == SERPAPI:
            if quota and (
                not quota["remaining"]
                or (not manual and (quota["remaining"] <= 50 or quota["scheduled_attempts"] >= 200))
            ):
                continue
            lock = f"collect:{SERPAPI}"
            args["manual"] = manual
        job = dispatch_queue.configure_task(
            collect.name,
            queue="collection",
            connection=conn,
            lock=lock,
            priority=10 if manual else 0,
        ).defer(**args)
        conn.execute(
            """
            UPDATE target_provider_state SET active_job=%s, due_at=%s, interval_hours=%s
            WHERE target_id=%s AND provider=%s
        """,
            (
                job,
                timestamp + timedelta(hours=hours, seconds=random.randint(0, 180)),
                hours,
                target,
                provider,
            ),
        )
        jobs.append(job)
    return jobs


def owns_job(conn, context):
    return (
        conn.execute(
            """
        SELECT id FROM procrastinate_jobs WHERE id=%s AND worker_id=%s AND status='doing' FOR UPDATE
    """,
            (context.job.id, context.job.worker_id),
        ).fetchone()
        is not None
    )


def begin_collection(conn, context, target, provider):
    conn.execute("SELECT pg_advisory_xact_lock(40101)")
    state = conn.execute(
        """
        SELECT s.*, t.request, t.departure, p.enabled, p.paused, p.daily_budget, p.demo,
            ps.circuit_until, ps.probe_job
        FROM target_provider_state s JOIN search_targets t ON t.id=s.target_id
        JOIN providers p ON p.name=s.provider JOIN provider_state ps ON p.name=s.provider
        WHERE s.target_id=%s AND s.provider=%s FOR UPDATE OF s, ps
    """,
        (target, provider),
    ).fetchone()
    if not state or state["active_job"] != context.job.id or not owns_job(conn, context):
        return None
    if conn.execute(
        """
        SELECT 1 FROM search_runs WHERE job_id=%s AND fetched_at IS NOT NULL
        AND status NOT IN ('TIMEOUT','RATE_LIMITED','PARSER_ERROR','PROVIDER_ERROR')
    """,
        (context.job.id,),
    ).fetchone():
        return None
    if (
        not state["enabled"]
        or state["paused"]
        or state["demo"] != (settings.mode == "demo")
        or state["departure"] < today()
        or provider not in PROVIDERS
        or not conn.execute(
            """
            SELECT 1 FROM watch_targets wt JOIN flight_watches w ON w.id=wt.watch_id
            WHERE wt.target_id=%s AND NOT w.paused LIMIT 1
        """,
            (target,),
        ).fetchone()
    ):
        return None
    timestamp = now()
    if state["circuit_until"] and state["circuit_until"] > timestamp:
        raise RetryAt(state["circuit_until"])
    budget, provider_budget = available_budget(conn, provider)
    if (
        budget >= settings.daily_budget
        or provider_budget >= state["daily_budget"]
        or disk_usage(conn)["paused"]
    ):
        # Let the next scheduler tick re-evaluate capacity without spending a retry.
        conn.execute(
            """
            UPDATE target_provider_state SET due_at=least(due_at, now()+interval '15 minutes')
            WHERE target_id=%s AND provider=%s
        """,
            (target, provider),
        )
        return None
    if state["circuit_until"]:
        probe = state["probe_job"]
        if (
            probe
            and probe != context.job.id
            and conn.execute(
                "SELECT 1 FROM procrastinate_jobs WHERE id=%s AND status IN ('todo','doing')",
                (probe,),
            ).fetchone()
        ):
            return None
        conn.execute(
            "UPDATE provider_state SET probe_job=%s WHERE provider=%s", (context.job.id, provider)
        )
    conn.execute(
        """
        INSERT INTO daily_usage (day, provider, searches) VALUES (%s,%s,1)
        ON CONFLICT (day, provider) DO UPDATE SET searches=daily_usage.searches+1
    """,
        (today(), provider),
    )
    conn.execute(
        """
        UPDATE search_runs SET status='CANCELLED', warning='Interrupted before commit'
        WHERE job_id=%s AND fetched_at IS NULL AND status='RUNNING'
    """,
        (context.job.id,),
    )
    conn.execute(
        """
        UPDATE target_provider_state SET last_attempt=clock_timestamp() WHERE target_id=%s AND provider=%s
    """,
        (target, provider),
    )
    sequence = conn.execute(
        """
        SELECT count(*)+1 AS sequence FROM search_runs WHERE target_id=%s AND provider=%s
        AND status IN ('SUCCESS_WITH_OFFERS','SUCCESS_NO_OFFERS','PARTIAL_RESULT')
    """,
        (target, provider),
    ).fetchone()["sequence"]
    run = conn.execute(
        """
        INSERT INTO search_runs (job_id, attempt, worker_id, target_id, provider, status, synthetic, parser_version)
        VALUES (%s,%s,%s,%s,%s,'RUNNING',%s,%s) RETURNING id
    """,
        (
            context.job.id,
            context.job.attempts,
            context.job.worker_id,
            target,
            provider,
            state["demo"],
            PROVIDERS[provider].parser_version,
        ),
    ).fetchone()
    return run["id"], state["request"], sequence


def persist_result(conn, context, target, provider, run_id, result, fetched, currency):
    if not owns_job(conn, context):
        return None
    if not conn.execute(
        """
        SELECT 1 FROM search_runs WHERE id=%s AND status='RUNNING' FOR UPDATE
    """,
        (run_id,),
    ).fetchone():
        return None
    status = result.status
    eligible = [offer for offer in result.offers if offer.currency == currency]
    if status not in SUCCESS | TRANSIENT | TERMINAL:
        status = "PARSER_ERROR"
    if status in SUCCESS and (
        len(eligible) != len(result.offers)
        or (status == "SUCCESS_WITH_OFFERS" and not eligible)
        or (status == "SUCCESS_NO_OFFERS" and (eligible or not result.complete))
    ):
        status = "PARSER_ERROR"
    truncated = len(eligible) > settings.max_offers
    complete = (
        result.complete and not truncated and status in SUCCESS and status != "PARTIAL_RESULT"
    )
    if status in SUCCESS and not complete:
        status = "PARTIAL_RESULT"
    cache_status = result.cache_status
    if (
        status in SUCCESS
        and result.upstream_id
        and conn.execute(
            """
        SELECT 1 FROM search_runs WHERE target_id=%s AND provider=%s AND upstream_id=%s
        AND status IN ('SUCCESS_WITH_OFFERS','SUCCESS_NO_OFFERS','PARTIAL_RESULT') LIMIT 1
    """,
            (target, provider, result.upstream_id),
        ).fetchone()
    ):
        status, cache_status, complete = "CACHED_RESULT", "cached", False
    conn.execute(
        """
        UPDATE search_runs SET fetched_at=%s, status=%s, complete=%s, truncated=%s,
            warning=%s, indicative=%s, upstream_id=%s, upstream_fetched_at=%s,
            cache_status=%s, price_insights=%s WHERE id=%s
    """,
        (
            fetched,
            status,
            complete,
            truncated,
            result.warning,
            result.indicative,
            result.upstream_id,
            result.upstream_fetched_at,
            cache_status,
            Jsonb(result.price_insights) if result.price_insights else None,
            run_id,
        ),
    )
    if result.defer_until and status == "SCHEDULED_BUDGET_EXHAUSTED":
        conn.execute(
            """
            UPDATE target_provider_state SET due_at=greatest(due_at,%s) WHERE target_id=%s AND provider=%s
        """,
            (result.defer_until, target, provider),
        )
    elif result.defer_until:
        conn.execute(
            """
            UPDATE provider_state SET circuit_until=greatest(circuit_until,%s)
            WHERE provider=%s
        """,
            (result.defer_until, provider),
        )
    if status not in SUCCESS:
        log.info(
            "notification_evaluation_skipped run_id=%s provider=%s search_status=%s",
            run_id,
            provider,
            status,
        )
    if status == "CACHED_RESULT":
        return None
    if status in SUCCESS:
        for offer in sorted(eligible, key=lambda item: item.price)[: settings.max_offers]:
            payload = offer.model_dump(mode="json")
            segments = payload.pop("segments")
            link = booking_link(payload.pop("booking_url"))
            price = payload.pop("price")
            currency = payload.pop("currency")
            seller = payload.pop("seller")
            itinerary_hash = fingerprint(segments)
            itinerary = conn.execute(
                """
                INSERT INTO itineraries (fingerprint,segments) VALUES (%s,%s)
                ON CONFLICT (fingerprint) DO UPDATE SET fingerprint=EXCLUDED.fingerprint RETURNING id
            """,
                (itinerary_hash, Jsonb(segments)),
            ).fetchone()["id"]
            identity = fingerprint([itinerary_hash, seller, price, currency, payload])
            conn.execute(
                """
                INSERT INTO fare_observations (run_id,itinerary_id,fingerprint,seller,price,currency,attributes,booking_url)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
            """,
                (run_id, itinerary, identity, seller, price, currency, Jsonb(payload), link),
            )
        conn.execute(
            """
            UPDATE target_provider_state SET last_success=greatest(last_success,%s)
            WHERE target_id=%s AND provider=%s
        """,
            (fetched, target, provider),
        )
        conn.execute(
            """
            UPDATE provider_state SET failures=0, circuit_until=%s, probe_job=NULL,
            last_success=greatest(last_success,%s), last_error=NULL WHERE provider=%s
        """,
            (result.defer_until, fetched, provider),
        )
        dispatch_queue.configure_task(
            evaluate.name,
            queue="evaluation",
            priority=20,
            connection=conn,
            lock=f"evaluate:{target}",
        ).defer(run_id=run_id)
        return None
    if status == "ACCESS_DENIED":
        conn.execute("UPDATE providers SET paused=true WHERE name=%s", (provider,))
    conn.execute("UPDATE provider_state SET last_error=%s WHERE provider=%s", (status, provider))
    if status not in TRANSIENT:
        return None
    state = conn.execute(
        """
        UPDATE provider_state SET failures=failures+1, probe_job=NULL WHERE provider=%s RETURNING failures
    """,
        (provider,),
    ).fetchone()
    delay = min(86400, max(1, result.retry_after or 60)) if status == "RATE_LIMITED" else 0
    if state["failures"] >= 5:
        delay = max(delay, 1800 * 2 ** min(4, state["failures"] - 5))
    if delay:
        conn.execute(
            """
            UPDATE provider_state SET circuit_until=greatest(circuit_until,%s) WHERE provider=%s
        """,
            (fetched + timedelta(seconds=delay), provider),
        )
    max_retries = 3 if provider == SERPAPI else len(RETRY_DELAYS)
    if context.job.attempts >= max_retries:
        return False
    retry_seconds = RETRY_DELAYS[context.job.attempts]
    retry_at = fetched + timedelta(
        seconds=max(delay, retry_seconds + random.randint(0, retry_seconds // 5))
    )
    return max(retry_at, result.defer_until) if result.defer_until else retry_at


@queue.task(queue="collection", pass_context=True, retry=CollectionRetry())
def collect(context, target: int, provider: str, manual: bool = False):
    with transaction() as conn:
        attempt = begin_collection(conn, context, target, provider)
    if attempt is None:
        return
    run_id, request, sequence = attempt
    try:
        search = SearchRequest.model_validate(request)
        adapter = PROVIDERS[provider]
        if isinstance(adapter, SerpApiProvider):
            pending = adapter.search(search, sequence, manual=manual)
        else:
            pending = adapter.search(search, sequence)
        result = asyncio.run(asyncio.wait_for(pending, timeout=60 if provider == SERPAPI else 30))
    except TimeoutError:
        result = SearchResult(status="TIMEOUT")
    except Exception:
        log.warning(
            "provider_error provider=%s job_id=%s run_id=%s", provider, context.job.id, run_id
        )
        result = SearchResult(status="PROVIDER_ERROR")
    fetched = now()
    for attempt_number in range(2):
        try:
            with transaction() as conn:
                retry_at = persist_result(
                    conn, context, target, provider, run_id, result, fetched, request["currency"]
                )
            break
        except (OSError, OperationalError, ConnectorException) as exc:
            if attempt_number or (
                isinstance(exc, ConnectorException)
                and not isinstance(exc.__cause__, OperationalError)
            ):
                raise
            log.warning(
                "retrying_persistence provider=%s job_id=%s run_id=%s",
                provider,
                context.job.id,
                run_id,
            )
    if retry_at is False:
        raise RuntimeError("Provider retry budget exhausted")
    if retry_at:
        raise RetryAt(retry_at)


@queue.task(queue="evaluation", pass_context=True, priority=20, retry=3)
def evaluate(context, run_id: int):
    from app.alerts import evaluate_run

    with transaction() as conn:
        if owns_job(conn, context):
            evaluate_run(conn, run_id)
