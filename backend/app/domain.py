import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta
from itertools import product
from pathlib import Path
from typing import Annotated, Literal, Protocol
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from babel.core import get_global
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.config import settings

AIRPORTS = frozenset(Path(__file__).with_name("iata.txt").read_text().splitlines())
CURRENCIES = get_global("all_currencies")
Code = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"(?i)^[A-Z0-9]{2,3}$")
]
CodeList = Annotated[set[Code], Field(max_length=24)]


def now() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    return now().astimezone(ZoneInfo(settings.timezone)).date()


def fingerprint(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def booking_link(value: str | None) -> str | None:
    if not value or len(value) > 4096 or any(char.isspace() for char in value):
        return None
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and not parsed.username
            and not parsed.password
        ):
            return value
    except ValueError:
        pass
    return None


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProviderFilters(Contract):
    include_airlines: tuple[Code, ...] = Field(default=(), max_length=24)
    exclude_airlines: tuple[Code, ...] = Field(default=(), max_length=24)
    maximum_stops: int | None = Field(default=None, ge=0, le=6)


class SearchRequest(Contract):
    origin: Code
    destination: Code
    departure: date
    return_date: date | None = None
    adults: int = Field(default=1, ge=1, le=9)
    children: int = Field(default=0, ge=0, le=8)
    infants: int = Field(default=0, ge=0, le=9)
    cabin: Literal["economy", "premium_economy", "business", "first"] = "economy"
    currency: Annotated[str, StringConstraints(to_upper=True, pattern=r"(?i)^[A-Z]{3}$")] = (
        settings.currency
    )
    market: Annotated[str, StringConstraints(to_upper=True, pattern=r"(?i)^[A-Z]{2}$")] = "AU"

    provider_filters: ProviderFilters | None = None

    @model_validator(mode="after")
    def validate_trip(self):
        if (
            self.origin not in AIRPORTS
            or self.destination not in AIRPORTS
            or self.origin == self.destination
        ):
            raise ValueError("Enter two distinct recognised IATA airports")
        if self.return_date and self.return_date < self.departure:
            raise ValueError("Return must be on or after departure")
        if self.adults + self.children > 9 or self.infants > self.adults:
            raise ValueError("At most nine seated passengers and one infant per adult")
        if self.currency not in CURRENCIES:
            raise ValueError("Unknown currency")
        return self

    @property
    def canonical_key(self) -> str:
        return fingerprint(
            {
                "version": 1,
                **self.model_dump(
                    mode="json",
                    exclude={"provider_filters"} if self.provider_filters is None else None,
                ),
            }
        )


class Filters(Contract):
    include_airlines: CodeList = Field(default_factory=set)
    exclude_airlines: CodeList = Field(default_factory=set)
    include_operating: CodeList = Field(default_factory=set)
    exclude_operating: CodeList = Field(default_factory=set)
    include_transit: CodeList = Field(default_factory=set)
    exclude_transit: CodeList = Field(default_factory=set)
    maximum_stops: int | None = Field(default=None, ge=0, le=6)
    maximum_minutes: int | None = Field(default=None, ge=1, le=10000)
    departure_from: time | None = None
    departure_through: time | None = None
    checked_bags: int | None = Field(default=None, ge=0, le=10)
    refundable: bool | None = None
    changeable: bool | None = None
    self_transfer: bool | None = None
    seller: str | None = Field(default=None, max_length=100)
    allow_unknown: bool = False

    @model_validator(mode="after")
    def local_clock_windows(self):
        if any(
            value is not None and value.tzinfo
            for value in (self.departure_from, self.departure_through)
        ):
            raise ValueError("Departure windows use airport-local clock time without an offset")
        if not (self.include_transit | self.exclude_transit).issubset(AIRPORTS):
            raise ValueError("Enter recognised IATA transit airports")
        return self


class AlertRules(Contract):
    target: int | None = Field(default=None, ge=1, le=10**10)
    absolute_change: int | None = Field(default=None, ge=1, le=10**10)
    percent_change: float | None = Field(default=None, gt=0, le=100)
    historical_low: bool = False
    initial_target: bool = True
    increases: bool = False
    digest: bool = False
    cooldown_hours: int = Field(default=12, ge=0, le=168)
    hysteresis_percent: float = Field(default=2, ge=0, le=100)
    quiet_start: time | None = None
    quiet_end: time | None = None

    @model_validator(mode="after")
    def quiet_window(self):
        if bool(self.quiet_start is not None) != bool(self.quiet_end is not None):
            raise ValueError("Give both quiet-hour endpoints")
        if any(value is not None and value.tzinfo for value in (self.quiet_start, self.quiet_end)):
            raise ValueError("Quiet hours use local clock time without an offset")
        return self


class Watch(Contract):
    request: SearchRequest
    flex_departure: int = Field(default=0, ge=0, le=3)
    flex_return: int = Field(default=0, ge=0, le=3)
    filters: Filters = Field(default_factory=Filters)
    rules: AlertRules = Field(default_factory=AlertRules)
    paused: bool = False

    def targets(self) -> tuple[list[SearchRequest], int]:
        first_day = today()
        if self.request.departure < first_day or self.request.departure > first_day + timedelta(
            days=365
        ):
            raise ValueError("Departure must be within the coming year")
        if self.flex_return and not self.request.return_date:
            raise ValueError("Flexible return dates require a return trip")
        if self.request.return_date and self.request.return_date > first_day + timedelta(days=365):
            raise ValueError("Return must be within the coming year")
        offsets = product(
            range(-self.flex_departure, self.flex_departure + 1),
            range(-self.flex_return, self.flex_return + 1),
        )
        ordered = sorted(offsets, key=lambda pair: (sum(map(abs, pair)), pair))
        targets = []
        for departure_offset, return_offset in ordered:
            departure = self.request.departure + timedelta(days=departure_offset)
            back = self.request.return_date
            if back:
                back += timedelta(days=return_offset)
            if first_day <= departure <= first_day + timedelta(days=365) and (
                back is None or departure <= back <= first_day + timedelta(days=365)
            ):
                targets.append(
                    self.request.model_copy(update={"departure": departure, "return_date": back})
                )
        return targets[: settings.max_flex], max(0, len(targets) - settings.max_flex)


class Segment(Contract):
    origin: str
    destination: str
    departure: datetime
    arrival: datetime
    departure_timezone: str
    arrival_timezone: str
    marketing: str | None = None
    operating: str | None = None
    flight_number: str | None = None

    @model_validator(mode="after")
    def valid_timing(self):
        if self.departure.utcoffset() is None or self.arrival.utcoffset() is None:
            raise ValueError("Segment times must include a timezone offset")
        if self.arrival.astimezone(UTC) <= self.departure.astimezone(UTC):
            raise ValueError("Segment arrival must follow departure")
        ZoneInfo(self.departure_timezone)
        ZoneInfo(self.arrival_timezone)
        return self


class Offer(Contract):
    segments: list[list[Segment]]
    seller: str | None = None
    itinerary_complete: bool = True
    price: int = Field(gt=0)
    currency: str
    checked_bags: int | None = None
    refundable: bool | None = None
    changeable: bool | None = None
    self_transfer: bool | None = None
    fare_brand: str | None = None
    fees_complete: bool | None = None
    booking_url: str | None = None


class SearchResult(Contract):
    status: str
    offers: list[Offer] = Field(default_factory=list)
    complete: bool = False
    indicative: bool = False
    retry_after: int | None = None
    warning: str | None = None
    upstream_id: str | None = None
    upstream_fetched_at: datetime | None = None
    cache_status: Literal["unknown", "recent", "cached"] = "unknown"
    price_insights: dict | None = None
    defer_until: datetime | None = None


class ProviderHealth(Contract):
    available: bool
    details: str


class FlightProvider(Protocol):
    name: str
    parser_version: str

    async def search(self, request: SearchRequest, sequence: int) -> SearchResult: ...

    async def health_check(self) -> ProviderHealth: ...


class MockProvider:
    name = "mock"
    parser_version = "1"

    async def health_check(self) -> ProviderHealth:
        return ProviderHealth(available=True, details="Deterministic synthetic offers")

    async def search(self, request: SearchRequest, sequence: int) -> SearchResult:
        def direct(origin, destination, day, number):
            departure = datetime.combine(day, time(9), UTC)
            return [
                Segment(
                    origin=origin,
                    destination=destination,
                    departure=departure,
                    arrival=departure + timedelta(hours=3),
                    departure_timezone="UTC",
                    arrival_timezone="UTC",
                    marketing="ZZ",
                    operating="ZZ",
                    flight_number=number,
                )
            ]

        segments = [direct(request.origin, request.destination, request.departure, "ZZ101")]
        if request.return_date:
            segments.append(
                direct(request.destination, request.origin, request.return_date, "ZZ102")
            )
        price = 960 if sequence <= 1 else 829 + (sequence - 2) % 5 * 11
        from babel.numbers import get_currency_precision

        price *= (request.adults + request.children) * 10 ** get_currency_precision(
            request.currency
        )
        return SearchResult(
            status="SUCCESS_WITH_OFFERS",
            complete=True,
            offers=[
                Offer(
                    segments=segments,
                    seller="Demo Air",
                    price=price,
                    currency=request.currency,
                    checked_bags=1,
                    refundable=False,
                    changeable=True,
                    self_transfer=False,
                    fare_brand="Demo Standard",
                    fees_complete=True,
                ),
                Offer(
                    segments=segments,
                    seller="Demo Travel",
                    price=price * 11 // 10,
                    currency=request.currency,
                    fees_complete=True,
                ),
            ],
        )


def matches(offer: Offer, filters: Filters) -> bool:
    def known(value, condition):
        return filters.allow_unknown if value is None else condition(value)

    def codes(values, include, exclude):
        available = {value for value in values if value is not None}
        if (
            include
            and not available.intersection(include)
            and not (filters.allow_unknown and None in values)
        ):
            return False
        return not exclude or (
            available.isdisjoint(exclude) and (None not in values or filters.allow_unknown)
        )

    if (
        not offer.itinerary_complete
        and not filters.allow_unknown
        and (
            filters.exclude_airlines
            or filters.exclude_operating
            or filters.exclude_transit
            or filters.maximum_stops is not None
            or filters.maximum_minutes is not None
            or filters.departure_from is not None
            or filters.departure_through is not None
        )
    ):
        return False
    segments = [segment for leg in offer.segments for segment in leg]
    if not codes(
        [s.marketing for s in segments], filters.include_airlines, filters.exclude_airlines
    ):
        return False
    if not codes(
        [s.operating for s in segments], filters.include_operating, filters.exclude_operating
    ):
        return False
    transit = [segment.destination for leg in offer.segments for segment in leg[:-1]]
    if not codes(transit, filters.include_transit, filters.exclude_transit):
        return False
    for leg in offer.segments:
        if filters.maximum_stops is not None and len(leg) - 1 > filters.maximum_stops:
            return False
        if filters.maximum_minutes is not None and leg[-1].arrival - leg[0].departure > timedelta(
            minutes=filters.maximum_minutes
        ):
            return False
        clock = leg[0].departure.astimezone(ZoneInfo(leg[0].departure_timezone)).time()
        start, end = filters.departure_from or time.min, filters.departure_through or time.max
        if not ((start <= clock <= end) if start <= end else (clock >= start or clock <= end)):
            return False
    for key in ("refundable", "changeable", "self_transfer"):
        expected = getattr(filters, key)
        if expected is not None and not known(getattr(offer, key), lambda value: value == expected):
            return False
    if filters.checked_bags is not None and not known(
        offer.checked_bags, lambda count: count >= filters.checked_bags
    ):
        return False
    return not filters.seller or known(
        offer.seller, lambda value: value.casefold() == filters.seller.casefold()
    )
