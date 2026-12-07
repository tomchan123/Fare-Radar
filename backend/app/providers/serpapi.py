"""Google Flights via the SerpApi JSON API."""

import asyncio
import json
import logging
import os
from datetime import UTC, timedelta
from email.utils import parsedate_to_datetime

import httpx

from app.config import secret
from app.domain import ProviderHealth, SearchRequest, SearchResult, now
from app.providers.serpapi_mapping import map_results, search_parameters
from app.providers.serpapi_quota import NAME, Account, QuotaError, before_account, reserve, settle

BASE_URL = "https://serpapi.com"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def retry_delay(value: str | None) -> int | None:
    if not value:
        return None
    if value.isascii() and value.isdecimal():
        return max(1, int(value[:9]))
    try:
        return max(1, round((parsedate_to_datetime(value).astimezone(UTC) - now()).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None


def response_error(payload: dict) -> str | None:
    raw = payload.get("error")
    if not isinstance(raw, str):
        return None
    message = raw.casefold()
    if (
        "run out of searches" in message
        or "no searches left" in message
        or "searches per month" in message
    ):
        return "QUOTA_EXHAUSTED"
    if (
        "invalid api key" in message
        or "invalid api_key" in message
        or "account is suspended" in message
    ):
        return "ACCESS_DENIED"
    if "throughput" in message or "rate limit" in message:
        return "RATE_LIMITED"
    return None


class SerpApiProvider:
    name = NAME
    parser_version = "1"

    def __init__(self, *, fixture: bool = False, policy_ref: str = ""):
        self.fixture = fixture
        self.policy_ref = policy_ref

    def key(self) -> str:
        if not os.getenv("SERPAPI_KEY_FILE"):
            return os.getenv("SERPAPI_KEY", "").strip()
        try:
            return secret("SERPAPI_KEY")
        except (OSError, ValueError):
            return ""

    async def health_check(self) -> ProviderHealth:
        if self.fixture:
            return ProviderHealth(available=True, details="Synthetic HTTP responses")
        if not self.policy_ref:
            return ProviderHealth(available=False, details="POLICY_DISABLED")
        if not self.key():
            return ProviderHealth(available=False, details="NOT_CONFIGURED")
        return ProviderHealth(available=True, details="Configured; account verified before search")

    async def get_json(self, client: httpx.AsyncClient, path: str, params: dict) -> dict:
        async with client.stream("GET", path, params=params) as response:
            code = response.status_code
            if code == 429:
                raise QuotaError(
                    "RATE_LIMITED", retry_after=retry_delay(response.headers.get("Retry-After"))
                )
            if code in (401, 403):
                raise QuotaError("ACCESS_DENIED")
            if code >= 500:
                raise QuotaError("PROVIDER_ERROR")
            if code >= 400:
                raise QuotaError("INVALID_REQUEST")
            if code != 200:
                raise QuotaError("PROVIDER_ERROR")
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise QuotaError("PARSER_ERROR")
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise QuotaError("PARSER_ERROR") from None
        if not isinstance(payload, dict):
            raise QuotaError("PARSER_ERROR")
        return payload

    async def fetch(self, client, params, key, *, manual):
        request = {**params, "api_key": key}
        if self.fixture:
            return await self.get_json(client, "/search.json", request)
        await asyncio.to_thread(before_account, manual=manual)
        account = Account.parse(await self.get_json(client, "/account", {"api_key": key}))
        reservation = await asyncio.to_thread(reserve, account, manual=manual)
        payload = await self.get_json(client, "/search.json", request)
        status = response_error(payload)
        if status:
            raise QuotaError(
                status, until=account.next_cycle if status == "QUOTA_EXHAUSTED" else None
            )
        await asyncio.to_thread(settle, reservation)
        return payload

    async def search(
        self, request: SearchRequest, sequence: int, *, manual: bool = False
    ) -> SearchResult:
        health = await self.health_check()
        if not health.available:
            return SearchResult(status=health.details)
        try:
            parameters = search_parameters(request)
        except ValueError as exc:
            return SearchResult(status="UNSUPPORTED_FILTERS", warning=str(exc))
        # HTTPX's request logs include query parameters. Restrict these loggers before using a key.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
        transport = None
        if self.fixture:
            from app.providers.serpapi_fixture import fixture_transport

            transport = fixture_transport(request, sequence)
        key = "fixture" if self.fixture else self.key()
        try:
            async with httpx.AsyncClient(
                base_url=BASE_URL,
                timeout=httpx.Timeout(15, connect=5),
                transport=transport,
                trust_env=False,
                follow_redirects=False,
                limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
            ) as client:
                payload = await self.fetch(client, parameters, key, manual=manual)
                result, candidates = map_results(payload, request)
                if not manual or not request.return_date or not candidates:
                    return result
                candidate = min(
                    (item for item in candidates if item[1]),
                    key=lambda item: item[0].price,
                    default=None,
                )
                if not candidate:
                    return result
                offer, token = candidate
                try:
                    following = await self.fetch(
                        client, {**parameters, "departure_token": token}, key, manual=True
                    )
                    resolved, _ = map_results(following, request, outbound=offer.segments[0])
                except QuotaError as exc:
                    if exc.status == "ACCESS_DENIED":
                        raise
                    return result.model_copy(
                        update={
                            "warning": f"Return lookup deferred ({exc.status})",
                            "defer_until": exc.until
                            or (
                                now() + timedelta(seconds=exc.retry_after)
                                if exc.retry_after
                                else None
                            ),
                        }
                    )
                except httpx.HTTPError:
                    return result.model_copy(update={"warning": "Return lookup did not finish"})
                if not resolved.offers:
                    return result.model_copy(
                        update={"warning": "Return lookup returned no verified itinerary"}
                    )
                upstream = None
                if result.upstream_id and resolved.upstream_id:
                    upstream = f"{result.upstream_id}:{resolved.upstream_id}"
                return result.model_copy(
                    update={
                        "offers": [
                            *resolved.offers,
                            *(item for item in result.offers if item != offer),
                        ],
                        "upstream_id": upstream,
                        "upstream_fetched_at": min(
                            result.upstream_fetched_at, resolved.upstream_fetched_at
                        )
                        if result.upstream_fetched_at and resolved.upstream_fetched_at
                        else None,
                        "indicative": result.indicative or resolved.indicative,
                        "cache_status": "cached"
                        if "cached" in (result.cache_status, resolved.cache_status)
                        else result.cache_status,
                        "warning": "Return leg resolved for one outbound option; overall coverage is partial",
                    }
                )
        except QuotaError as exc:
            return SearchResult(
                status=exc.status, retry_after=exc.retry_after, defer_until=exc.until
            )
        except httpx.TimeoutException:
            return SearchResult(status="TIMEOUT")
        except httpx.HTTPError:
            return SearchResult(status="PROVIDER_ERROR")
