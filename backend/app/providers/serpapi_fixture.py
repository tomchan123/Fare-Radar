"""Synthetic Google Flights API contract data for offline use."""

from datetime import UTC, datetime, time, timedelta

import httpx

from app.domain import SearchRequest, now
from app.providers.serpapi_mapping import airport_zone

CARRIERS = ("SQ", "CX", "QF", "JQ", "MH")


def fixture_transport(request: SearchRequest, sequence: int) -> httpx.MockTransport:
    def handle(call: httpx.Request) -> httpx.Response:
        parameters = call.url.params
        returning = "departure_token" in parameters
        day = request.return_date if returning else request.departure
        assert day is not None
        pairs = (
            (request.destination, request.origin)
            if returning
            else (request.origin, request.destination)
        )
        origin, destination = pairs
        departure = datetime.combine(day, time(14 if returning else 9), airport_zone(origin))
        arrival = (departure.astimezone(UTC) + timedelta(hours=4)).astimezone(
            airport_zone(destination)
        )
        included = parameters.get("include_airlines", "").split(",")
        excluded = parameters.get("exclude_airlines", "").split(",")
        carriers = [
            carrier
            for carrier in CARRIERS
            if (not included[0] or carrier in included) and carrier not in excluded
        ]
        results = [
            {
                "price": ((960 if sequence <= 1 else 829) + index * 18)
                * (request.adults + request.children),
                "departure_token": f"fixture-departure-{carrier}",
                "flights": [
                    {
                        "departure_airport": {
                            "id": origin,
                            "time": departure.strftime("%Y-%m-%d %H:%M"),
                        },
                        "arrival_airport": {
                            "id": destination,
                            "time": arrival.strftime("%Y-%m-%d %H:%M"),
                        },
                        "flight_number": f"{carrier} {index + 100}",
                    }
                ],
            }
            for index, carrier in enumerate(carriers)
        ]
        return httpx.Response(
            200,
            json={
                "search_metadata": {
                    "id": f"fixture-{request.canonical_key[:16]}-{sequence}-{'return' if returning else 'outbound'}",
                    "status": "Success",
                    "created_at": now().strftime("%Y-%m-%d %H:%M:%S UTC"),
                },
                "search_parameters": {"currency": parameters["currency"]},
                "best_flights": results[:1],
                "other_flights": results[1:],
            },
        )

    return httpx.MockTransport(handle)
