from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from babel.numbers import get_currency_precision
from psycopg.types.json import Jsonb

from app.config import settings
from app.domain import AlertRules, now
from app.watches import current_offers


def next_delivery(timestamp, rules, zone):
    start, end = rules.quiet_start, rules.quiet_end
    if start is None or end is None or start == end:
        return timestamp
    local = timestamp.astimezone(zone)
    clock = local.time()
    overnight = start > end
    inside = (clock >= start or clock < end) if overnight else start <= clock < end
    if not inside:
        return timestamp
    day = local.date() + timedelta(days=int(overnight and clock >= start))
    return datetime.combine(day, end, zone).replace(fold=1).astimezone(UTC)


def alert_reasons(rules, state, price, comparable, timestamp, local_date):
    reasons = []
    previous = state["last_price"]
    baseline = state["last_notified"]
    armed = state["armed"]
    if rules.target:
        if price > rules.target * (1 + rules.hysteresis_percent / 100):
            armed = True
        if price <= rules.target and previous is None and not rules.initial_target:
            armed = False
        if price <= rules.target and armed:
            reasons.append("Target reached")
    if (
        baseline is not None
        and price != baseline
        and (price < baseline or (rules.increases and comparable))
    ):
        difference = abs(price - baseline)
        if rules.absolute_change is not None and difference >= rules.absolute_change:
            reasons.append("Absolute fare change")
        if rules.percent_change is not None and difference * 100 >= rules.percent_change * baseline:
            reasons.append("Percentage fare change")
    if rules.historical_low and state["historic_low"] is not None and price < state["historic_low"]:
        reasons.append("New historical low")
    if rules.digest and state["last_digest_date"] != local_date:
        reasons.append("Daily digest")
    if state["last_alert_at"] and timestamp - state["last_alert_at"] < timedelta(
        hours=rules.cooldown_hours
    ):
        reasons = [reason for reason in reasons if reason == "Daily digest"]
    return reasons, armed


def evaluate_run(conn, run_id):
    run = conn.execute("SELECT * FROM search_runs WHERE id=%s", (run_id,)).fetchone()
    if not run or not run["fetched_at"]:
        return
    watches = conn.execute(
        """
        SELECT w.*, u.email, u.timezone FROM flight_watches w
        JOIN users u ON u.id=w.owner_id JOIN watch_targets wt ON wt.watch_id=w.id
        WHERE wt.target_id=%s AND NOT w.paused AND w.updated_at <= %s
        ORDER BY w.id FOR UPDATE OF w
    """,
        (run["target_id"], run["started_at"]),
    ).fetchall()
    for watch in watches:
        evaluate_watch(conn, run, watch)


def evaluate_watch(conn, run, watch):
    watch_id = watch["id"]
    revision = watch["revision"]
    conn.execute(
        """
        INSERT INTO watch_state (watch_id,revision) VALUES (%s,%s)
        ON CONFLICT (watch_id) DO UPDATE SET revision=EXCLUDED.revision, last_price=NULL,
        last_target=NULL, last_provider=NULL, last_notified=NULL, historic_low=NULL,
        last_alert_at=NULL, armed=true, evaluated_run=0, last_digest_date=NULL,
        pending_drop_price=NULL, pending_drop_run=NULL
        WHERE watch_state.revision <> EXCLUDED.revision
    """,
        (watch_id, revision),
    )
    state = conn.execute(
        "SELECT * FROM watch_state WHERE watch_id=%s FOR UPDATE", (watch_id,)
    ).fetchone()
    if run["id"] <= state["evaluated_run"]:
        return
    offers, states, complete = current_offers(conn, watch)
    conn.execute("UPDATE watch_state SET evaluated_run=%s WHERE watch_id=%s", (run["id"], watch_id))
    if not any(
        s["latest_id"] == run["id"] and not s["stale"] and not s["indicative"] for s in states
    ):
        return
    offer = next(
        (
            item
            for item in offers
            if not item["stale"]
            and not item["indicative"]
            and item["attributes"].get("itinerary_complete", True)
            and item["attributes"]["fees_complete"]
        ),
        None,
    )
    if offer is None:
        return
    price = offer["price"]
    previous = state["last_price"]
    prior_fresh = complete and any(
        s["target_id"] == state["last_target"] and s["provider"] == state["last_provider"]
        for s in states
    )
    if previous is not None and price > previous and not prior_fresh:
        return
    if (
        previous
        and price * 100 < previous * 70
        and (
            state["pending_drop_run"] is None
            or state["pending_drop_run"] == offer["run_id"]
            or price * 100 > state["pending_drop_price"] * 105
        )
    ):
        conn.execute(
            """
            UPDATE watch_state SET pending_drop_price=%s, pending_drop_run=%s WHERE watch_id=%s
        """,
            (price, offer["run_id"], watch_id),
        )
        return
    timestamp = now()
    zone = ZoneInfo(watch["timezone"])
    local_date = timestamp.astimezone(zone).date()
    rules = AlertRules.model_validate(watch["rules"])
    reasons, armed = alert_reasons(rules, state, price, prior_fresh, timestamp, local_date)
    baseline = state["last_notified"] or price
    if reasons:
        comparison = previous
        if "Absolute fare change" in reasons or "Percentage fare change" in reasons:
            comparison = state["last_notified"]
        conn.execute(
            """
            INSERT INTO alert_events (watch_id, revision, event_key, observation_id, previous, current, currency, reasons)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
        """,
            (
                watch_id,
                revision,
                f"{watch_id}:{revision}:{run['id']}",
                offer["id"],
                comparison,
                price,
                offer["currency"],
                reasons,
            ),
        )
        event = conn.execute(
            "SELECT id FROM alert_events WHERE event_key=%s",
            (f"{watch_id}:{revision}:{run['id']}",),
        ).fetchone()
        recipient = settings.demo_recipient if run["synthetic"] else watch["email"]
        payload = {
            "request": watch["request"]["request"],
            "seller": offer["seller"],
            "segments": offer["segments"],
            "checked_at": offer["fetched_at"].isoformat(),
            "synthetic": run["synthetic"],
            "booking_url": offer["booking_url"],
            "partial": not complete,
        }
        conn.execute(
            """
            INSERT INTO notification_outbox (alert_id,delivery_key,recipient,payload,next_retry,status)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
        """,
            (
                event["id"],
                f"fareradar-{event['id']}",
                recipient,
                Jsonb(payload),
                next_delivery(timestamp, rules, zone),
                "queued" if recipient else "suppressed",
            ),
        )
        baseline = price
        if "Target reached" in reasons:
            armed = False
    conn.execute(
        """
        UPDATE watch_state SET last_price=%s, last_target=%s, last_provider=%s,
        last_notified=%s, historic_low=least(historic_low,%s), armed=%s,
        last_alert_at=coalesce(%s,last_alert_at), last_digest_date=coalesce(%s,last_digest_date),
        pending_drop_price=NULL, pending_drop_run=NULL WHERE watch_id=%s
    """,
        (
            price,
            offer["target_id"],
            offer["provider"],
            baseline,
            price,
            armed,
            timestamp if reasons else None,
            local_date if "Daily digest" in reasons else None,
            watch_id,
        ),
    )


def format_price(price, currency):
    digits = get_currency_precision(currency)
    scale = 10**digits
    whole, fraction = divmod(price, scale)
    return f"{currency} {whole:,}" + (f".{fraction:0{digits}d}" if digits else "")
