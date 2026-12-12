from copy import deepcopy
from datetime import UTC, date, datetime
from math import log
from statistics import stdev
from zoneinfo import ZoneInfo

import pytest

from app.flight_prices import flight_key, summarize_flights


def quote(identifier, price=100, day=10, **overrides):
    return {
        "id": identifier,
        "price": price,
        "fetched_at": datetime(2026, 12, day, 19, tzinfo=UTC),
        "segments": [
            [
                {
                    "marketing": "QF",
                    "airline_name": "Qantas",
                    "flight_number": "QF 2",
                    "origin": "ADL",
                    "destination": "SIN",
                    "departure": "2027-01-01T01:00:00Z",
                    "arrival": "2027-01-01T10:00:00Z",
                }
            ]
        ],
        "provider": "google_flights_serpapi",
        "requested_return": None,
        "attributes": {},
        "stale": False,
        "indicative": False,
    } | overrides


def test_flight_identity_uses_each_segment_and_its_instant():
    original = quote(1)
    same = quote(2, price=150)
    same["segments"][0][0].update(
        flight_number="QF-2", departure="2027-01-01T11:30:00+10:30", operating="AA"
    )
    assert flight_key(original) == flight_key(same)
    same["segments"][0][0]["flight_number"] = "002"
    assert flight_key(original) == flight_key(same)
    for change in (
        {"destination": "MEL"},
        {"flight_number": "QF3"},
        {"arrival": "2027-01-01T10:01:00Z"},
    ):
        different = deepcopy(same)
        different["segments"][0][0].update(change)
        assert flight_key(original) != flight_key(different)
    original["segments"][0][0]["flight_number"] = None
    same["segments"][0][0]["flight_number"] = None
    assert flight_key(original) != flight_key(same)


def test_daily_lows_history_and_volatility_respect_scope_and_local_dates():
    quotes = [
        quote(1, 80, 9),
        quote(2, 100, 10),
        quote(3, 160, 10),
        quote(4, 120, 11),
        quote(5, 90, 12),
        quote(6, 40, 12, indicative=True),
        quote(7, 30, 11, attributes={"itinerary_complete": False}, requested_return="2027-02-01"),
        quote(8, 100, 12, stale=True),
    ]
    other = quote(9, 50, 12)
    other["segments"][0][0].update(
        marketing="SQ", flight_number="SQ8", airline_name="Singapore Airlines"
    )
    different_return = deepcopy(quotes[6]) | {"id": 10, "requested_return": "2027-02-02"}
    assert flight_key(quotes[6]) != flight_key(different_return)

    result = summarize_flights(
        [quotes[4], quotes[5], quotes[6], quotes[7], other],
        [*quotes, other],
        ZoneInfo("Australia/Adelaide"),
        date(2026, 12, 13),
    )
    flight = next(row for row in result["flights"] if row["offer_ids"][0] == 5)
    assert flight["offer_ids"] == [5, 6, 8]
    assert flight["lowest_price"] == 80
    assert flight["week"] == [None, None, None, 80, 100, 120, 90]
    assert flight["volatility"] == pytest.approx(
        stdev([log(100 / 80), log(120 / 100), log(90 / 120)])
    )
    assert result["airlines"] == [
        {
            "code": "QF",
            "partial": False,
            "name": "Qantas",
            "days": [
                (date(2026, 12, day), price)
                for day, price in [(10, 80), (11, 100), (12, 120), (13, 90)]
            ],
        },
        {"code": "QF", "partial": True, "name": "Qantas", "days": [(date(2026, 12, 12), 30)]},
        {
            "code": "SQ",
            "partial": False,
            "name": "Singapore Airlines",
            "days": [(date(2026, 12, 13), 50)],
        },
    ]


def test_record_low_outside_week_and_no_volatility_across_gaps():
    old = quote(1, 20, 1)
    recent = [quote(2, 70, 7), quote(3, 60, 9), quote(4, 40, 11)]
    result = summarize_flights(recent[-1:], [old, *recent], UTC, date(2026, 12, 12))
    assert result["flights"][0] == {
        "offer_ids": [4],
        "lowest_price": 20,
        "week": [None, 70, None, 60, None, 40, None],
        "volatility": None,
    }
