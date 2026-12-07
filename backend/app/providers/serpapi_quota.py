"""Account and local quota checks for the zero-cost SerpApi integration."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import TypedDict

from app.db import transaction
from app.domain import now, today

NAME = "google_flights_serpapi"
TOTAL_LIMIT = 250
SCHEDULED_LIMIT = 200
HOURLY_LIMIT = 10


class QuotaError(Exception):
    def __init__(
        self, status: str, *, until: datetime | None = None, retry_after: int | None = None
    ):
        super().__init__(status)
        self.status = status
        self.until = until
        self.retry_after = retry_after


@dataclass(frozen=True)
class Account:
    renewal: date
    remaining: int
    limit: int
    hour_remaining: int

    @property
    def next_cycle(self):
        return datetime.combine(self.renewal, time.min, tzinfo=UTC)

    @classmethod
    def parse(cls, payload: dict) -> "Account":
        if "error" in payload:
            raise QuotaError("QUOTA_UNKNOWN")
        try:
            renewal = date.fromisoformat(payload["plan_renewal_date"])
            limit = payload["searches_per_month"]
            remaining = payload["plan_searches_left"]
            hourly_limit = payload["account_rate_limit_per_hour"]
            used_this_hour = payload["this_hour_searches"]
            if any(
                type(value) is not int or value < 0
                for value in (
                    limit,
                    remaining,
                    hourly_limit,
                    used_this_hour,
                )
            ):
                raise ValueError
            if (
                payload["account_status"].casefold() != "active"
                or type(payload["plan_monthly_price"]) not in (int, float)
                or payload["plan_monthly_price"] != 0
                or not 0 < limit <= TOTAL_LIMIT
                or not 0 < hourly_limit <= 50
            ):
                raise QuotaError("UNSUPPORTED_ACCOUNT")
            if (
                now().date() >= renewal
                or renewal > now().date() + timedelta(days=32)
                or remaining > limit
            ):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError):
            raise QuotaError("QUOTA_UNKNOWN") from None
        return cls(renewal, remaining, limit, max(0, hourly_limit - used_this_hour))


class Usage(TypedDict):
    total: int
    scheduled: int
    hourly: int
    unsettled: int
    hourly_unsettled: int
    oldest_hourly: datetime | None


def usage(conn, renewal: date, timestamp: datetime) -> Usage:
    return conn.execute(
        """
        WITH boundaries AS (SELECT %s::date AS renewal, %s::timestamptz AS hourly_start)
        SELECT count(*) FILTER (WHERE renewal_day=renewal)::int AS total,
               count(*) FILTER (WHERE renewal_day=renewal AND NOT manual)::int AS scheduled,
               count(*) FILTER (WHERE reserved_at>hourly_start)::int AS hourly,
               count(*) FILTER (WHERE renewal_day=renewal AND NOT settled)::int AS unsettled,
               count(*) FILTER (WHERE reserved_at>hourly_start AND NOT settled)::int AS hourly_unsettled,
               min(reserved_at) FILTER (WHERE reserved_at>hourly_start) AS oldest_hourly
        FROM serpapi_reservations CROSS JOIN boundaries
        WHERE renewal_day=renewal OR reserved_at>hourly_start
        """,
        (renewal, timestamp - timedelta(hours=1)),
    ).fetchone()


def reserve(account: Account, *, manual: bool) -> int:
    timestamp = now()
    if timestamp >= account.next_cycle:
        raise QuotaError("QUOTA_UNKNOWN")
    reservation = None
    blocked = None
    with transaction() as conn:
        # Serialise budget checks and writes, including across worker processes.
        conn.execute("SELECT pg_advisory_xact_lock(40103)")
        spent = usage(conn, account.renewal, timestamp)
        available = max(
            0,
            min(
                account.limit - spent["total"],
                account.remaining - spent["unsettled"],
            ),
        )
        conn.execute(
            """
            INSERT INTO serpapi_account_state (renewal_day, remaining) VALUES (%s,%s)
            ON CONFLICT (singleton) DO UPDATE SET renewal_day=EXCLUDED.renewal_day,
                remaining=EXCLUDED.remaining,verified_at=clock_timestamp()
        """,
            (account.renewal, available),
        )
        scheduled_limit = max(0, account.limit - (TOTAL_LIMIT - SCHEDULED_LIMIT))
        if not available:
            blocked = QuotaError("QUOTA_EXHAUSTED", until=account.next_cycle)
        elif not manual and (
            spent["scheduled"] >= scheduled_limit or available <= TOTAL_LIMIT - SCHEDULED_LIMIT
        ):
            blocked = QuotaError("SCHEDULED_BUDGET_EXHAUSTED", until=account.next_cycle)
        elif spent["hourly"] >= HOURLY_LIMIT:
            assert spent["oldest_hourly"] is not None
            blocked = QuotaError("RATE_LIMITED", until=spent["oldest_hourly"] + timedelta(hours=1))
        elif account.hour_remaining <= spent["hourly_unsettled"]:
            blocked = QuotaError("RATE_LIMITED", retry_after=3600)
        else:
            reservation = conn.execute(
                """
                INSERT INTO serpapi_reservations (renewal_day,manual) VALUES (%s,%s) RETURNING id
            """,
                (account.renewal, manual),
            ).fetchone()["id"]
            conn.execute("UPDATE serpapi_account_state SET remaining=remaining-1")
            count_outbound(conn)
    if blocked:
        raise blocked
    assert reservation is not None
    return reservation


def count_outbound(conn):
    conn.execute(
        """
        INSERT INTO daily_usage (day,provider,searches,outbound_requests) VALUES (%s,%s,0,1)
        ON CONFLICT (day,provider)
            DO UPDATE SET outbound_requests=daily_usage.outbound_requests+1
    """,
        (today(), NAME),
    )


def before_account(*, manual: bool):
    with transaction() as conn:
        snapshot = budget_status(conn)
        if snapshot:
            renewal = datetime.combine(snapshot["renewal_day"], time.min, tzinfo=UTC)
            if not snapshot["remaining"]:
                raise QuotaError("QUOTA_EXHAUSTED", until=renewal)
            if not manual and (
                snapshot["remaining"] <= TOTAL_LIMIT - SCHEDULED_LIMIT
                or snapshot["scheduled_attempts"] >= SCHEDULED_LIMIT
            ):
                raise QuotaError("SCHEDULED_BUDGET_EXHAUSTED", until=renewal)
            if snapshot["hourly_attempts"] >= HOURLY_LIMIT:
                raise QuotaError("RATE_LIMITED", retry_after=60)
        count_outbound(conn)


def settle(reservation: int):
    with transaction() as conn:
        conn.execute("UPDATE serpapi_reservations SET settled=true WHERE id=%s", (reservation,))


def budget_status(conn) -> dict | None:
    state = conn.execute("SELECT * FROM serpapi_account_state").fetchone()
    if not state or state["renewal_day"] <= now().date():
        return None
    spent = usage(conn, state["renewal_day"], now())
    return {
        "remaining": state["remaining"],
        "renewal_day": state["renewal_day"],
        "verified_at": state["verified_at"],
        "scheduled_attempts": spent["scheduled"],
        "hourly_attempts": spent["hourly"],
    }
