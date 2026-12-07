from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean, quantiles

from psycopg.types.json import Jsonb

from app.config import settings
from app.domain import Filters, now, today
from app.watches import current_offers, matching_offers


@dataclass(frozen=True)
class Sample:
    departure: date
    start: date
    end: date
    before: int
    after: int

    @property
    def ratio(self):
        return self.after / self.before


def pair_prices(daily, days_until_departure, horizon):
    samples = []
    for departure, start in sorted(daily):
        end = start + timedelta(days=horizon)
        if abs((departure - start).days - days_until_departure) > 7 or end >= departure:
            continue
        if after := daily.get((departure, end)):
            samples.append(Sample(departure, start, end, daily[(departure, start)], after))
    return samples


def enough(samples):
    return (
        len(samples) >= 30
        and len({sample.start for sample in samples}) >= 10
        and len({sample.departure for sample in samples}) >= 5
    )


def historical_backtest(samples):
    errors = []
    persistence = []
    covered = []
    for sample in samples:
        earlier = [
            entry
            for entry in samples
            if entry.end < sample.start and entry.departure != sample.departure
        ]
        if not enough(earlier):
            continue
        cuts = quantiles([entry.ratio for entry in earlier], n=10, method="inclusive")
        errors.append(abs(sample.after - cuts[4] * sample.before))
        persistence.append(abs(sample.after - sample.before))
        covered.append(cuts[0] * sample.before <= sample.after <= cuts[8] * sample.before)
    if not errors:
        return {"samples": 0}
    return {
        "samples": len(errors),
        "mae_minor_units": round(mean(errors)),
        "persistence_mae_minor_units": round(mean(persistence)),
        "interval_coverage": mean(covered),
    }


def forecast(conn, watch, horizon):
    def unavailable(reason):
        return {"status": "insufficient_data", "reason": reason, "horizon": horizon}

    if settings.mode != "real" or not settings.forecast_enabled:
        return unavailable("No validated comparable real-fare cohort")
    request = watch["request"]["request"]
    departure = date.fromisoformat(request["departure"])
    if departure <= today() + timedelta(days=horizon):
        return unavailable("Horizon must end before departure")
    if watch["request"]["flex_departure"] or watch["request"]["flex_return"]:
        return unavailable("Set exact travel dates to estimate a comparable fare")
    offers, coverage, complete = current_offers(conn, watch)
    current = next(
        (
            offer
            for offer in offers
            if not offer["stale"]
            and not offer["indicative"]
            and offer["attributes"]["fees_complete"]
        ),
        None,
    )
    if not complete or not current or len(coverage) != 1:
        return unavailable("A fresh fare from one consistent provider is required")
    stay = (
        (date.fromisoformat(request["return_date"]) - departure).days
        if request["return_date"]
        else None
    )
    band = (stay // 7) * 7 if stay is not None else None
    cutoff = now()
    rows = conn.execute(
        """
        WITH candidates AS (
            SELECT r.target_id,r.id,t.departure,r.fetched_at,
                (r.fetched_at AT TIME ZONE %s)::date AS day
        FROM search_runs r JOIN search_targets t ON t.id=r.target_id
        WHERE r.provider=%s AND NOT r.synthetic AND NOT r.indicative AND r.complete AND r.status='SUCCESS_WITH_OFFERS'
        AND r.fetched_at < %s AND r.fetched_at >= %s
        AND t.request - 'departure' - 'return_date' = %s
        AND CASE WHEN %s::integer IS NULL THEN t.request->>'return_date' IS NULL
            ELSE (t.request->>'return_date')::date-t.departure BETWEEN %s AND %s END
        )
        SELECT DISTINCT ON (target_id,day) id,departure,day FROM candidates
        ORDER BY target_id,day,fetched_at DESC,id DESC
        LIMIT 5000
    """,
        (
            watch["timezone"],
            current["provider"],
            cutoff,
            cutoff - timedelta(days=366),
            Jsonb(
                {
                    key: value
                    for key, value in request.items()
                    if key not in {"departure", "return_date"}
                }
            ),
            band,
            band,
            None if band is None else band + 6,
        ),
    ).fetchall()
    if len(rows) == 5000:
        return unavailable("The bounded cohort query reached its row cap")
    prices = {}
    for offer in matching_offers(
        conn,
        [row["id"] for row in rows],
        Filters.model_validate(watch["filters"]),
        request["currency"],
    ):
        if offer["attributes"]["fees_complete"]:
            prices.setdefault(offer["run_id"], offer["price"])
    daily = {}
    for row in rows:
        if row["id"] in prices and row["departure"] != departure and row["day"] < today():
            key = (row["departure"], row["day"])
            daily[key] = min(prices[row["id"]], daily.get(key, prices[row["id"]]))
    samples = pair_prices(daily, (departure - today()).days, horizon)
    if not enough(samples):
        return unavailable("Comparable historical cohort is too sparse")
    ratios = [sample.ratio for sample in samples]
    cuts = quantiles(ratios, n=10, method="inclusive")
    return {
        "status": "available",
        "algorithm": "empirical-ratio-v1",
        "horizon": horizon,
        "currency": request["currency"],
        "as_of": cutoff,
        "training_cutoff": max(sample.end for sample in samples),
        "p10": round(cuts[0] * current["price"]),
        "p50": round(cuts[4] * current["price"]),
        "p90": round(cuts[8] * current["price"]),
        "probability_lower": mean(ratio < 1 for ratio in ratios),
        "samples": len(samples),
        "provider": current["provider"],
        "persistence": current["price"],
        "backtest": historical_backtest(samples),
    }
