"""Compare matching quotes using the retained fare observations."""

import re
from datetime import UTC, datetime, timedelta
from math import log
from statistics import stdev
from zoneinfo import ZoneInfo

from app.config import settings
from app.domain import Filters, now
from app.watches import matches_offer


def flight_key(offer):
    segments = offer["segments"]
    partial = not offer["attributes"].get("itinerary_complete", True)
    legs = []
    for leg in segments:
        parts = []
        for segment in leg:
            carrier = (segment.get("marketing") or "").upper()
            number = re.sub(r"[\s-]+", "", segment.get("flight_number") or "").upper()
            designator = re.fullmatch(r"([0-9]{1,5})([A-Z]?)", number.removeprefix(carrier))
            if not carrier or not designator:
                # A schedule alone cannot establish that two quotes are the same flight.
                return (offer["id"],)
            parts.append(
                (
                    carrier,
                    int(designator[1]),
                    designator[2],
                    segment["origin"],
                    segment["destination"],
                    datetime.fromisoformat(segment["departure"]).astimezone(UTC),
                    datetime.fromisoformat(segment["arrival"]).astimezone(UTC),
                )
            )
        legs.append(tuple(parts))
    return (partial, offer["requested_return"] if partial else None, tuple(legs))


def price_volatility(daily):
    days = sorted(daily)
    returns = [
        log(daily[day] / daily[previous])
        for previous, day in zip(days, days[1:])
        if day - previous == timedelta(days=1)
    ]
    return stdev(returns) if len(returns) >= 2 else None


def record_low(prices, day, price):
    prices[day] = min(prices.get(day, price), price)


def summarize_flights(offers, observations, zone, last_day):
    days = [last_day - timedelta(days=offset) for offset in range(6, -1, -1)]
    groups = {}
    for offer in sorted(
        offers, key=lambda row: (row["stale"], row["indicative"], row["price"], row["id"])
    ):
        flight = groups.setdefault(
            flight_key(offer), {"offer_ids": [], "lowest_price": None, "daily": {}}
        )
        flight["offer_ids"].append(offer["id"])

    airlines = {}
    for offer in observations:
        if offer["indicative"]:
            continue
        day = offer["fetched_at"].astimezone(zone).date()
        price = offer["price"]
        flight = groups.get(flight_key(offer))
        if flight is not None:
            low = flight["lowest_price"]
            flight["lowest_price"] = price if low is None else min(low, price)
            if days[0] <= day <= days[-1]:
                record_low(flight["daily"], day, price)

        if not offer["segments"] or not offer["segments"][0]:
            continue
        first = offer["segments"][0][0]
        code = first.get("marketing")
        if code:
            partial = not offer["attributes"].get("itinerary_complete", True)
            series = airlines.setdefault((code, partial), {"name": None, "daily": {}})
            series["name"] = series["name"] or first.get("airline_name")
            if code == "ZZ" and offer["provider"] == "mock":
                series["name"] = "Demo Air"
            record_low(series["daily"], day, price)

    flights = []
    for flight in groups.values():
        daily = flight.pop("daily")
        flights.append(
            flight
            | {"week": [daily.get(day) for day in days], "volatility": price_volatility(daily)}
        )
    return {
        "flights": flights,
        "week_dates": days,
        "airlines": [
            {
                "code": code,
                "partial": partial,
                "name": series["name"],
                "days": sorted(series["daily"].items()),
            }
            for (code, partial), series in sorted(airlines.items())
        ],
    }


def flight_prices(conn, watch, offers, timezone):
    zone = ZoneInfo(timezone)
    filters = Filters.model_validate(watch["filters"])
    # Stream retained observations so the request does not load every quote into memory.
    with conn.cursor(name="watch_flight_prices") as rows:
        rows.execute(
            """
            SELECT o.*, i.segments, r.fetched_at, r.provider, r.indicative,
                t.request->>'return_date' AS requested_return
            FROM watch_targets wt JOIN search_targets t ON t.id=wt.target_id
            JOIN search_runs r ON r.target_id=wt.target_id
            JOIN fare_observations o ON o.run_id=r.id
            JOIN itineraries i ON i.id=o.itinerary_id
            WHERE wt.watch_id=%s AND r.synthetic=%s AND NOT r.indicative
              AND r.fetched_at IS NOT NULL AND o.currency=%s
            """,
            (watch["id"], settings.mode == "demo", watch["request"]["request"]["currency"]),
        )
        matching = (row for row in rows if matches_offer(row, filters))
        return summarize_flights(offers, matching, zone, now().astimezone(zone).date())
