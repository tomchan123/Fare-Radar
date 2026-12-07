import asyncio
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.alerts import format_price, next_delivery
from app.domain import (
    AlertRules,
    Filters,
    MockProvider,
    SearchRequest,
    Watch,
    booking_link,
    matches,
    today,
)


def trip(**fields):
    return SearchRequest(
        **(
            {"origin": "ADL", "destination": "SIN", "departure": today() + timedelta(days=45)}
            | fields
        )
    )


def test_canonical_keys_and_flexibility():
    base = trip()
    assert base.canonical_key == trip(origin="adl").canonical_key
    assert (
        len(
            {
                base.canonical_key,
                trip(market="GB").canonical_key,
                trip(adults=2).canonical_key,
                trip(cabin="business").canonical_key,
            }
        )
        == 4
    )
    targets, omitted = Watch(
        request=trip(return_date=base.departure + timedelta(days=7)),
        flex_departure=3,
        flex_return=3,
    ).targets()
    assert len(targets) == 7 and omitted == 42
    assert targets[0].departure == base.departure
    with pytest.raises(ValidationError):
        trip(destination="XXX")
    with pytest.raises(ValueError):
        Watch(request=trip(departure=today() - timedelta(days=1))).targets()


def test_mock_drop_and_baggage():
    first = asyncio.run(MockProvider().search(trip(), 1))
    second = asyncio.run(MockProvider().search(trip(), 2))
    before, after = first.offers[0].price, second.offers[0].price
    assert before - after == 13100
    assert round((before - after) / before * 100, 2) == 13.65
    assert matches(first.offers[0], Filters(checked_bags=1))
    assert not matches(first.offers[1], Filters(checked_bags=1))
    assert matches(first.offers[1], Filters(checked_bags=1, allow_unknown=True))
    jpy = asyncio.run(MockProvider().search(trip(currency="JPY"), 1))
    assert jpy.offers[0].price == 960
    assert format_price(960, "JPY") == "JPY 960"


def test_booking_and_dst():
    assert booking_link("javascript:alert(1)") is None
    assert booking_link("https://user:password@example.com") is None
    assert booking_link("https://example.com/offer") == "https://example.com/offer"
    zone = ZoneInfo("Australia/Adelaide")
    late = datetime(2026, 10, 3, 23, tzinfo=zone).astimezone(UTC)
    delivery = next_delivery(late, AlertRules(quiet_start=time(22), quiet_end=time(7)), zone)
    assert delivery.astimezone(zone).hour == 7
    assert delivery - late == timedelta(hours=7)


def test_forecast_pairing_and_backtest_use_only_known_earlier_departures():
    from app.forecast import Sample, historical_backtest, pair_prices

    first = today()
    departure = first + timedelta(days=50)
    prices = {(departure, first): 100, (departure, first + timedelta(days=7)): 80}
    assert pair_prices(prices, 50, 7) == [
        Sample(departure, first, first + timedelta(days=7), 100, 80)
    ]
    samples = [
        Sample(
            first + timedelta(days=50 + index % 6),
            first + timedelta(days=index),
            first + timedelta(days=index + 7),
            100,
            80,
        )
        for index in range(42)
    ]
    later = Sample(
        first + timedelta(days=100), first + timedelta(days=50), first + timedelta(days=57), 100, 80
    )
    metrics = historical_backtest(samples + [later])
    assert metrics["samples"] > 0 and metrics["mae_minor_units"] == 0
    assert metrics["persistence_mae_minor_units"] == 20
    assert historical_backtest(samples[:28]) == {"samples": 0}


def test_initial_below_target_can_require_later_crossing():
    from app.alerts import alert_reasons
    from app.domain import now

    rules = AlertRules(target=85000, initial_target=False)
    blank = {
        "last_price": None,
        "last_notified": None,
        "armed": True,
        "historic_low": None,
        "last_alert_at": None,
        "last_digest_date": None,
    }
    timestamp = now()
    reasons, armed = alert_reasons(rules, blank, 82900, True, timestamp, today())
    assert not reasons and not armed
    state = blank | {"last_price": 82900, "last_notified": 82900, "armed": armed}
    assert alert_reasons(rules, state, 82000, True, timestamp, today()) == ([], False)
    assert alert_reasons(rules, state, 96000, True, timestamp, today()) == ([], True)
    assert alert_reasons(
        rules, state | {"armed": True, "last_price": 96000}, 82900, True, timestamp, today()
    )[0] == ["Target reached"]
