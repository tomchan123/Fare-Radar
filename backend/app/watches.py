from psycopg.types.json import Jsonb

from app.domain import Filters, Offer, ProviderFilters, Watch, matches, now, today
from app.config import settings


def save_watch(conn, owner, watch: Watch, existing=None):
    targets, unchecked = watch.targets()
    conn.execute("SELECT pg_advisory_xact_lock(40101)")
    request = watch.model_dump(mode="json", exclude={"filters", "rules", "paused"})
    request["request"].pop("provider_filters", None)
    values = (
        Jsonb(request),
        Jsonb(watch.filters.model_dump(mode="json")),
        Jsonb(watch.rules.model_dump(mode="json")),
        watch.paused,
        unchecked,
    )
    if existing:
        row = conn.execute(
            """
            UPDATE flight_watches SET request=%s, filters=%s, rules=%s, paused=%s,
            unsearched=%s, revision=revision+1, updated_at=clock_timestamp() WHERE id=%s AND owner_id=%s AND revision=%s
            RETURNING id
        """,
            (*values, existing["id"], owner, existing["revision"]),
        ).fetchone()
        if not row:
            raise LookupError("Watch changed. Reload before saving.")
        watch_id = row["id"]
        conn.execute("DELETE FROM watch_targets WHERE watch_id=%s", (watch_id,))
    else:
        watch_id = conn.execute(
            """
            INSERT INTO flight_watches (request, filters, rules, paused, unsearched, owner_id)
            VALUES (%s,%s,%s,%s,%s,%s) RETURNING id
        """,
            (*values, owner),
        ).fetchone()["id"]
    for target in targets:
        filters = watch.filters
        target = target.model_copy(update={"provider_filters": None})
        if (settings.serpapi_enabled or settings.serpapi_fixture) and (
            filters.include_airlines
            or filters.exclude_airlines
            or filters.maximum_stops is not None
        ):
            target = target.model_copy(
                update={
                    "provider_filters": ProviderFilters(
                        include_airlines=tuple(sorted(filters.include_airlines)),
                        exclude_airlines=tuple(sorted(filters.exclude_airlines)),
                        maximum_stops=filters.maximum_stops,
                    )
                }
            )
        target_id = conn.execute(
            """
            INSERT INTO search_targets (canonical_key, request, departure) VALUES (%s,%s,%s)
            ON CONFLICT (canonical_key) DO UPDATE SET canonical_key=EXCLUDED.canonical_key
            RETURNING id
        """,
            (
                target.canonical_key,
                Jsonb(
                    target.model_dump(
                        mode="json",
                        exclude={"provider_filters"} if target.provider_filters is None else None,
                    )
                ),
                target.departure,
            ),
        ).fetchone()["id"]
        conn.execute("INSERT INTO watch_targets VALUES (%s,%s)", (watch_id, target_id))
        conn.execute(
            """
            INSERT INTO target_provider_state (target_id, provider)
            SELECT %s, name FROM providers WHERE enabled AND demo=%s ON CONFLICT DO NOTHING
        """,
            (target_id, settings.mode == "demo"),
        )
    count = conn.execute(
        """
        SELECT count(DISTINCT wt.target_id) AS n FROM watch_targets wt
        JOIN flight_watches w ON w.id=wt.watch_id JOIN search_targets t ON t.id=wt.target_id
        WHERE NOT w.paused AND t.departure >= %s
    """,
        (today(),),
    ).fetchone()["n"]
    if count > settings.max_targets:
        raise ValueError(f"At most {settings.max_targets} active exact-date targets are allowed")
    return watch_id


def owned_watch(conn, owner, watch_id, lock=False):
    return conn.execute(
        "SELECT * FROM flight_watches WHERE id=%s AND owner_id=%s"
        + (" FOR UPDATE" if lock else ""),
        (watch_id, owner),
    ).fetchone()


def matching_offers(conn, run_ids, filters, currency):
    if not run_ids:
        return []
    rows = conn.execute(
        """
        SELECT o.*, i.segments, r.fetched_at, r.provider, r.target_id, r.indicative, r.cache_status, r.upstream_fetched_at,
            t.request->>'return_date' AS requested_return
        FROM fare_observations o JOIN itineraries i ON i.id=o.itinerary_id
        JOIN search_runs r ON r.id=o.run_id JOIN search_targets t ON t.id=r.target_id
        WHERE o.run_id=ANY(%s) AND o.currency=%s
        ORDER BY o.price, o.id
    """,
        (run_ids, currency),
    ).fetchall()
    return [row for row in rows if matches_offer(row, filters)]


def matches_offer(row, filters):
    return matches(
        Offer(
            **row["attributes"],
            seller=row["seller"],
            segments=row["segments"],
            price=row["price"],
            currency=row["currency"],
            booking_url=row["booking_url"],
        ),
        filters,
    )


def current_offers(conn, watch):
    states = conn.execute(
        """
        SELECT s.*, p.paused AS provider_paused, p.enabled, ps.circuit_until,
        latest.id AS latest_id, latest.status, latest.fetched_at, latest.cache_status,
        latest.warning, success.id AS success_id, success.fetched_at AS success_at,
        success.complete, success.indicative, success.upstream_fetched_at, success.price_insights
        FROM target_provider_state s JOIN watch_targets wt ON wt.target_id=s.target_id
        JOIN search_targets t ON t.id=s.target_id JOIN providers p ON p.name=s.provider
        JOIN provider_state ps ON ps.provider=s.provider
        LEFT JOIN LATERAL (
            SELECT id, status, fetched_at, cache_status, warning FROM search_runs r
            WHERE r.target_id=s.target_id AND r.provider=s.provider AND fetched_at IS NOT NULL
            ORDER BY fetched_at DESC, id DESC LIMIT 1
        ) latest ON true
        LEFT JOIN LATERAL (
            SELECT id, fetched_at, complete, indicative, upstream_fetched_at, price_insights FROM search_runs r
            WHERE r.target_id=s.target_id AND r.provider=s.provider
            AND status IN ('SUCCESS_WITH_OFFERS','SUCCESS_NO_OFFERS','PARTIAL_RESULT')
            ORDER BY fetched_at DESC, id DESC LIMIT 1
        ) success ON true
        WHERE wt.watch_id=%s AND t.departure >= %s AND p.demo=%s AND p.enabled
        ORDER BY s.target_id, s.provider
    """,
        (watch["id"], today(), settings.mode == "demo"),
    ).fetchall()
    timestamp = now()
    for state in states:
        success = state["upstream_fetched_at"] or state["success_at"]
        hours = min(48, max(6, 2 * (state["interval_hours"] or 12)))
        state["stale"] = (
            not state["enabled"]
            or state["provider_paused"]
            or success is None
            or (state["success_id"] != state["latest_id"] and state["status"] != "CACHED_RESULT")
            or (timestamp - success).total_seconds() > hours * 3600
        )
    state_by_run = {s["success_id"]: s for s in states if s["success_id"]}
    filters = Filters.model_validate(watch["filters"])
    offers = matching_offers(
        conn, list(state_by_run), filters, watch["request"]["request"]["currency"]
    )
    for offer in offers:
        offer["stale"] = state_by_run[offer["run_id"]]["stale"]
    complete = (
        bool(states)
        and not watch["unsearched"]
        and all(
            not state["stale"] and state["complete"] and not state["indicative"] for state in states
        )
    )
    return offers, states, complete


def history(conn, watch, limit=120):
    rows = conn.execute(
        """
        SELECT r.id, r.fetched_at, r.status, r.complete, r.provider, r.indicative, r.cache_status, r.upstream_fetched_at
        FROM search_runs r JOIN watch_targets wt ON wt.target_id=r.target_id
        WHERE wt.watch_id=%s AND r.synthetic=%s AND r.fetched_at IS NOT NULL
        ORDER BY r.fetched_at DESC, r.id DESC LIMIT %s
    """,
        (watch["id"], settings.mode == "demo", limit),
    ).fetchall()
    offers = matching_offers(
        conn,
        [r["id"] for r in rows],
        Filters.model_validate(watch["filters"]),
        watch["request"]["request"]["currency"],
    )
    low = {}
    for offer in offers:
        low.setdefault(offer["run_id"], offer["price"])
    return [{**row, "price": low.get(row["id"])} for row in reversed(rows)]
