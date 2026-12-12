"""Normalise the documented Google Flights response into FareRadar's contract."""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal, TypedDict
from zoneinfo import ZoneInfo

from babel.numbers import get_currency_precision

from app.airports import airport_data
from app.domain import Offer, SearchRequest, SearchResult, Segment, fingerprint, now

CABIN_CLASSES = {"economy": 1, "premium_economy": 2, "business": 3, "first": 4}
RESPONSE_ID = re.compile(r"[a-zA-Z0-9_-]{1,96}")
FLIGHT_NUMBER = re.compile(r"([A-Z0-9]{2})\s*-?\s*\d{1,5}[A-Z]?")
NO_RESULTS = {
    "google flights hasn't returned any results for this query.",
    "google flights hasn't returned any results for this query",
}


def search_parameters(request: SearchRequest) -> dict[str, str | int]:
    parameters: dict[str, str | int] = {
        "engine": "google_flights",
        "departure_id": request.origin,
        "arrival_id": request.destination,
        "outbound_date": request.departure.isoformat(),
        "type": 1 if request.return_date else 2,
        "travel_class": CABIN_CLASSES[request.cabin],
        "adults": request.adults,
        "children": request.children,
        "infants_on_lap": request.infants,
        "currency": request.currency,
        "gl": request.market.lower(),
        "hl": "en",
    }
    if request.return_date:
        parameters["return_date"] = request.return_date.isoformat()
    filters = request.provider_filters
    if not filters:
        return parameters
    if filters.include_airlines and filters.exclude_airlines:
        raise ValueError("SerpApi accepts either an airline inclusion list or an exclusion list")
    for key in ("include_airlines", "exclude_airlines"):
        values = getattr(filters, key)
        if not all(re.fullmatch(r"(?!\d{2})[A-Z0-9]{2}", code) for code in values):
            raise ValueError("SerpApi requires two-character carrier codes")
        if values:
            parameters[key] = ",".join(sorted(set(values)))
    if filters.maximum_stops is not None:
        if filters.maximum_stops > 2:
            raise ValueError("SerpApi supports exact stop limits of zero, one or two")
        parameters["stops"] = filters.maximum_stops + 1
    return parameters


def airport_zone(code: str) -> ZoneInfo:
    return ZoneInfo(airport_data()[code]["tz"])


def local_time(raw: str, zone: ZoneInfo) -> datetime:
    naive = datetime.strptime(raw, "%Y-%m-%d %H:%M")
    local = naive.replace(tzinfo=zone)
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError("The airport-local timestamp is ambiguous or nonexistent")
    return local


def minor_amount(value, currency: str) -> int:
    if type(value) not in (float, int):
        raise ValueError("Price must be numeric")
    amount = Decimal(str(value)).scaleb(get_currency_precision(currency))
    if not amount.is_finite() or not 0 < amount <= 10**12 or amount != amount.to_integral_value():
        raise ValueError("Invalid provider price")
    return int(amount)


def map_segment(raw: dict) -> Segment:
    origin = raw["departure_airport"]["id"]
    destination = raw["arrival_airport"]["id"]
    origin_zone, destination_zone = airport_zone(origin), airport_zone(destination)
    number = raw.get("flight_number")
    match = FLIGHT_NUMBER.fullmatch(number) if isinstance(number, str) else None
    name = raw.get("airline")
    return Segment(
        origin=origin,
        destination=destination,
        departure=local_time(raw["departure_airport"]["time"], origin_zone),
        arrival=local_time(raw["arrival_airport"]["time"], destination_zone),
        departure_timezone=origin_zone.key,
        arrival_timezone=destination_zone.key,
        marketing=match[1] if match else None,
        airline_name=name.strip()[:100] or None if isinstance(name, str) else None,
        flight_number=number if match else None,
    )


def leg_matches(segments: list[Segment], request: SearchRequest, returning: bool) -> bool:
    start, end, day = (
        (request.destination, request.origin, request.return_date)
        if returning
        else (request.origin, request.destination, request.departure)
    )
    if not segments or segments[0].origin != start or segments[-1].destination != end:
        return False
    if segments[0].departure.date() != day or any(
        first.destination != second.origin
        or first.arrival.astimezone(UTC) > second.departure.astimezone(UTC)
        for first, second in zip(segments, segments[1:])
    ):
        return False
    filters = request.provider_filters
    if not filters:
        return True
    codes = {segment.marketing for segment in segments}
    return (
        (not filters.include_airlines or bool(codes.intersection(filters.include_airlines)))
        and (
            not filters.exclude_airlines
            or (None not in codes and codes.isdisjoint(filters.exclude_airlines))
        )
        and (filters.maximum_stops is None or len(segments) - 1 <= filters.maximum_stops)
    )


def metadata_time(value) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def contextual_prices(data, currency: str) -> dict | None:
    if not isinstance(data, dict):
        return None
    output: dict = {"currency": currency}
    for field in ("lowest_price", "typical_price_range"):
        value = data.get(field)
        try:
            if field == "typical_price_range":
                if not isinstance(value, list) or len(value) != 2:
                    continue
                output[field] = [minor_amount(price, currency) for price in value]
            else:
                output[field] = minor_amount(value, currency)
        except (ValueError, InvalidOperation):
            continue
    level = data.get("price_level")
    if level in ("low", "typical", "high"):
        output["price_level"] = level
    return output if len(output) > 1 else None


class Provenance(TypedDict):
    upstream_id: str | None
    upstream_fetched_at: datetime | None
    cache_status: Literal["unknown", "recent", "cached"]
    indicative: bool


def map_results(
    payload: dict,
    request: SearchRequest,
    outbound: list[Segment] | None = None,
) -> tuple[SearchResult, list[tuple[Offer, str | None]]]:
    """Return the result and in-memory candidate tokens. Never persist the latter."""
    metadata = payload.get("search_metadata")
    if not isinstance(metadata, dict) or metadata.get("status") != "Success":
        return SearchResult(status="PARSER_ERROR", warning="Unsuccessful provider response"), []
    raw_id = metadata.get("id")
    upstream_id = raw_id if isinstance(raw_id, str) and RESPONSE_ID.fullmatch(raw_id) else None
    reported_at = metadata_time(metadata.get("created_at"))
    cached = bool(reported_at and now() - reported_at > timedelta(minutes=2))
    details: Provenance = {
        "upstream_id": upstream_id,
        "upstream_fetched_at": reported_at,
        "cache_status": "cached" if cached else "recent" if reported_at else "unknown",
        "indicative": cached or not upstream_id or not reported_at,
    }
    parameters = payload.get("search_parameters")
    if not isinstance(parameters, dict) or parameters.get("currency") != request.currency:
        return SearchResult(status="PARSER_ERROR", warning="Unverified provider currency"), []
    error = payload.get("error")
    if error is not None:
        if isinstance(error, str) and error.lower().strip() in NO_RESULTS:
            return SearchResult(status="SUCCESS_NO_OFFERS", complete=True, **details), []
        return SearchResult(status="PARSER_ERROR", warning="Provider reported a search error"), []
    arrays = [payload[field] for field in ("best_flights", "other_flights") if field in payload]
    if not arrays or any(not isinstance(groups, list) for groups in arrays):
        return SearchResult(status="PARSER_ERROR", warning="Missing or malformed result arrays"), []
    if not any(arrays):
        return SearchResult(status="SUCCESS_NO_OFFERS", complete=True, **details), []

    options = []
    seen = set()
    malformed = 0
    for groups in arrays:
        for raw in groups:
            try:
                segments = [map_segment(item) for item in raw["flights"]]
                if not leg_matches(segments, request, returning=outbound is not None):
                    raise ValueError("Flight does not match the requested leg")
                if outbound and outbound[-1].arrival.astimezone(UTC) >= segments[
                    0
                ].departure.astimezone(UTC):
                    raise ValueError("Return departs before outbound arrival")
                price = minor_amount(raw["price"], request.currency)
                offer = Offer(
                    segments=[outbound, segments] if outbound else [segments],
                    itinerary_complete=not request.return_date or outbound is not None,
                    price=price,
                    currency=request.currency,
                )
                key = fingerprint(offer.model_dump(mode="json"))
                if key not in seen:
                    seen.add(key)
                    token = raw.get("departure_token")
                    options.append(
                        (
                            offer,
                            token if isinstance(token, str) and 0 < len(token) <= 8192 else None,
                        )
                    )
            except (AttributeError, KeyError, TypeError, ValueError, InvalidOperation):
                malformed += 1
    if not options:
        return SearchResult(status="PARSER_ERROR", warning="No valid flight groups"), []
    complete = not malformed and (not request.return_date or outbound is not None)
    result = SearchResult(
        status="SUCCESS_WITH_OFFERS" if complete else "PARTIAL_RESULT",
        offers=[offer for offer, _ in options],
        complete=complete,
        price_insights=contextual_prices(payload.get("price_insights"), request.currency),
        warning="Some flight groups were invalid"
        if malformed
        else (
            "Outbound quotes only; return options require another request" if not complete else None
        ),
        **details,
    )
    return result, options
