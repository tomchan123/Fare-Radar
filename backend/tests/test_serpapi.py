import asyncio
from datetime import timedelta

import httpx
import pytest

from app.domain import ProviderFilters, SearchRequest, today
from app.providers import serpapi
from app.providers.serpapi import SerpApiProvider
from app.providers.serpapi_fixture import fixture_transport
from app.providers.serpapi_mapping import search_parameters
from app.providers.serpapi_quota import Account, QuotaError


def trip(**fields):
    return SearchRequest.model_validate(
        {
            "origin": "ADL",
            "destination": "HKG",
            "departure": today() + timedelta(days=40),
        }
        | fields
    )


def account_payload(**fields):
    return {
        "account_status": "Active",
        "plan_monthly_price": 0,
        "plan_renewal_date": (today() + timedelta(days=15)).isoformat(),
        "searches_per_month": 250,
        "plan_searches_left": 250,
        "account_rate_limit_per_hour": 50,
        "this_hour_searches": 0,
        **fields,
    }


def use_transport(monkeypatch, handler):
    original = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return original(*args, **kwargs)

    monkeypatch.setattr(serpapi.httpx, "AsyncClient", client)


def test_google_flights_parameters_and_normalisation():
    trip_request = trip(
        adults=2,
        children=1,
        infants=1,
        cabin="business",
        provider_filters=ProviderFilters(include_airlines=("QF", "CX"), maximum_stops=0),
    )
    params = search_parameters(trip_request)
    assert params["type"] == 2 and "return_date" not in params
    assert params["travel_class"] == 3 and params["engine"] == "google_flights"
    assert params["adults"] == 2 and params["children"] == params["infants_on_lap"] == 1
    assert params["include_airlines"] == "CX,QF" and params["stops"] == 1
    assert (params["gl"], params["hl"], params["currency"]) == ("au", "en", "AUD")
    result = asyncio.run(SerpApiProvider(fixture=True).search(trip_request, 1))
    assert result.status == "SUCCESS_WITH_OFFERS"
    assert [item.price for item in result.offers] == [288000, 293400]
    assert [item.segments[0][0].marketing for item in result.offers] == ["CX", "QF"]
    for item in result.offers:
        assert item.seller is None and item.fees_complete is None
        assert item.segments[0][0].departure_timezone == "Australia/Adelaide"
        assert item.segments[0][0].arrival_timezone == "Asia/Hong_Kong"
        assert item.segments[0][0].operating is None


def test_unsupported_filters_do_not_make_http_requests(monkeypatch):
    def fail(*_):
        pytest.fail("Unsupported filters opened HTTP")

    use_transport(monkeypatch, fail)
    result = asyncio.run(
        SerpApiProvider(fixture=True).search(
            trip(
                provider_filters=ProviderFilters(include_airlines=("QF",), exclude_airlines=("SQ",))
            ),
            1,
        )
    )
    assert result.status == "UNSUPPORTED_FILTERS"


def test_missing_key_does_not_make_http_requests(monkeypatch):
    def fail(*_):
        pytest.fail("An unconfigured provider opened HTTP")

    use_transport(monkeypatch, fail)
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    monkeypatch.delenv("SERPAPI_KEY_FILE", raising=False)
    assert asyncio.run(SerpApiProvider().search(trip(), 1)).status == "NOT_CONFIGURED"


def test_return_follow_up_uses_a_separate_reserved_search(monkeypatch, caplog):
    request = trip(return_date=today() + timedelta(days=47))
    mock = fixture_transport(request, 1)
    outbound_queries = []
    reservations = []
    accounted = []
    key = "test-key-never-expose"
    monkeypatch.setenv("SERPAPI_KEY", key)

    def respond(call):
        assert call.url.host == "serpapi.com"
        assert call.url.params["api_key"] == key
        if call.url.path == "/account":
            accounted.append(True)
            return httpx.Response(200, json=account_payload())
        outbound_queries.append(call.url.params)
        return mock.handler(call)

    use_transport(monkeypatch, respond)
    monkeypatch.setattr(serpapi, "before_account", lambda **_: None)
    monkeypatch.setattr(
        serpapi, "reserve", lambda account, manual: reservations.append(manual) or 1
    )
    monkeypatch.setattr(serpapi, "settle", lambda reservation: None)
    with caplog.at_level("INFO"):
        result = asyncio.run(SerpApiProvider().search(request, 1, manual=True))
    assert len(outbound_queries) == len(accounted) == 2 and reservations == [True, True]
    assert outbound_queries[0]["type"] == "1"
    assert outbound_queries[1]["departure_token"].startswith("fixture-departure-")
    assert result.status == "PARTIAL_RESULT" and not result.complete
    assert any(item.itinerary_complete and len(item.segments) == 2 for item in result.offers)
    assert any(not item.itinerary_complete for item in result.offers)
    assert key not in caplog.text + result.model_dump_json()
    assert "fixture-departure-" not in result.model_dump_json()


def test_exhausted_follow_up_retains_partial_outbound(monkeypatch):
    request = trip(return_date=today() + timedelta(days=47))
    mock = fixture_transport(request, 1)
    searches = []

    def respond(call):
        if call.url.path == "/account":
            return httpx.Response(200, json=account_payload())
        searches.append(call)
        return mock.handler(call)

    def reserve(account, *, manual):
        if searches:
            raise QuotaError("QUOTA_EXHAUSTED", until=account.next_cycle)
        return 1

    monkeypatch.setenv("SERPAPI_KEY", "unused-test-secret")
    use_transport(monkeypatch, respond)
    monkeypatch.setattr(serpapi, "before_account", lambda **_: None)
    monkeypatch.setattr(serpapi, "reserve", reserve)
    monkeypatch.setattr(serpapi, "settle", lambda reservation: None)
    result = asyncio.run(SerpApiProvider().search(request, 1, manual=True))
    assert result.status == "PARTIAL_RESULT" and result.defer_until
    assert len(searches) == 1 and all(not item.itinerary_complete for item in result.offers)


@pytest.mark.parametrize(
    ("response", "expected", "retry_after"),
    [
        (httpx.Response(200, json={"error": "Provider-local error text"}), "PARSER_ERROR", None),
        (
            httpx.Response(200, json={"search_metadata": {"status": "Success"}}),
            "PARSER_ERROR",
            None,
        ),
        (httpx.Response(429, headers={"Retry-After": "179"}), "RATE_LIMITED", 179),
        (httpx.Response(302, headers={"Location": "https://example.test"}), "PROVIDER_ERROR", None),
        (httpx.Response(403), "ACCESS_DENIED", None),
    ],
)
def test_bad_responses_are_categorised_without_hiding_failures(
    monkeypatch, response, expected, retry_after
):
    use_transport(monkeypatch, lambda call: response)
    result = asyncio.run(SerpApiProvider(fixture=True).search(trip(), 1))
    assert result.status == expected and result.retry_after == retry_after and not result.offers


def test_account_verifies_free_active_renewal_and_limits():
    assert Account.parse(account_payload()).hour_remaining == 50
    with pytest.raises(QuotaError, match="UNSUPPORTED_ACCOUNT"):
        Account.parse(account_payload(plan_monthly_price=25))
    with pytest.raises(QuotaError, match="QUOTA_UNKNOWN"):
        Account.parse(account_payload(plan_renewal_date=None))
    with pytest.raises(QuotaError, match="QUOTA_UNKNOWN"):
        Account.parse(account_payload(plan_searches_left=999))


def test_free_account_accepts_higher_reported_hourly_allowance():
    account = Account.parse(
        account_payload(
            plan_name="Free Plan",
            plan_monthly_price=0.0,
            account_rate_limit_per_hour=250,
            this_hour_searches=3,
        )
    )
    assert account.limit == 250
    assert account.hour_remaining == 247


def test_explicit_empty_response_remains_distinct_from_invalid_payload():
    request = trip(provider_filters=ProviderFilters(include_airlines=("ZZ",)))
    result = asyncio.run(SerpApiProvider(fixture=True).search(request, 1))
    assert result.status == "SUCCESS_NO_OFFERS" and result.complete


def test_paid_account_stops_before_search_without_local_setup_reference(monkeypatch):
    calls = []

    def respond(call):
        calls.append(call.url.path)
        return httpx.Response(200, json=account_payload(plan_monthly_price=25))

    monkeypatch.setenv("SERPAPI_KEY", "unused-test-secret")
    use_transport(monkeypatch, respond)
    monkeypatch.setattr(serpapi, "before_account", lambda **_: None)
    result = asyncio.run(SerpApiProvider().search(trip(), 1))
    assert result.status == "UNSUPPORTED_ACCOUNT"
    assert calls == ["/account"]
