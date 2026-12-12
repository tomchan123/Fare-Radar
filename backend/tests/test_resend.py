import json
from datetime import timedelta
from email.message import EmailMessage

import httpx
import pytest

from app import resend
from app.notifications import render


def message():
    email = EmailMessage()
    email["From"] = "FareRadar <alerts@example.test>"
    email["To"] = "owner@example.test"
    email["Subject"] = "FareRadar · ADL to MEL"
    email.set_content("Your fare alert")
    return email


def mock_response(monkeypatch, handler):
    original = httpx.Client
    monkeypatch.setattr(
        resend.httpx,
        "Client",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )


def test_sends_email_with_authorization_and_idempotency(monkeypatch):
    def respond(request):
        assert request.url == "https://api.resend.com/emails"
        assert request.method == "POST"
        assert request.headers["Authorization"] == "Bearer fixture-key"
        assert request.headers["Idempotency-Key"] == "stable-delivery-key"
        assert json.loads(request.content) == {
            "from": "FareRadar <alerts@example.test>",
            "to": ["owner@example.test"],
            "subject": "FareRadar · ADL to MEL",
            "text": "Your fare alert\n",
        }
        return httpx.Response(200, json={"id": "fixture-message"})

    mock_response(monkeypatch, respond)
    resend.send_resend(message(), "fixture-key", "stable-delivery-key")


@pytest.mark.parametrize(
    "status, name, retryable",
    [
        (403, "validation_error", False),
        (409, "invalid_idempotent_request", False),
        (409, "concurrent_idempotent_requests", True),
        (429, "rate_limit_exceeded", True),
        (500, "internal_server_error", True),
    ],
)
def test_resend_errors_are_sanitized_and_classified(monkeypatch, status, name, retryable):
    mock_response(
        monkeypatch,
        lambda request: httpx.Response(
            status,
            json={"name": name, "message": "sensitive remote detail"},
            headers={"Retry-After": "600"},
        ),
    )
    with pytest.raises(resend.ResendDeliveryError) as error:
        resend.send_resend(message(), "fixture-key", "stable-delivery-key")
    assert error.value.retryable == retryable
    assert "sensitive" not in str(error.value)
    if status == 429:
        assert error.value.retry_after == timedelta(minutes=10)


def test_success_requires_provider_message_id(monkeypatch):
    mock_response(monkeypatch, lambda request: httpx.Response(200, json={}))
    with pytest.raises(resend.ResendDeliveryError, match="no message ID") as error:
        resend.send_resend(message(), "fixture-key", "stable-delivery-key")
    assert error.value.retryable


def test_key_file_takes_precedence_over_environment(monkeypatch, tmp_path):
    key_file = tmp_path / "resend_api_key"
    key_file.write_text("fixture-from-file\n")
    monkeypatch.setenv("RESEND_API_KEY_FILE", str(key_file))
    monkeypatch.setenv("RESEND_API_KEY", "fixture-from-env")
    assert resend.api_key() == "fixture-from-file"
    key_file.unlink()
    assert resend.api_key() == ""


def test_daily_email_identifies_outbound_price_and_unverified_fees():
    email = render(
        {
            "watch_id": 2,
            "currency": "AUD",
            "current": 19200,
            "previous": None,
            "reasons": ["Daily price update"],
            "recipient": "owner@example.test",
            "delivery_key": "fixture-delivery",
            "payload": {
                "request": {
                    "origin": "ADL",
                    "destination": "SIN",
                    "departure": "2027-01-01",
                    "return_date": "2027-01-08",
                    "adults": 1,
                    "children": 0,
                    "infants": 0,
                    "cabin": "economy",
                },
                "synthetic": False,
                "seller": None,
                "segments": [],
                "outbound_only": True,
                "partial": True,
                "fees_unverified": True,
                "checked_at": "2026-12-12T00:00:00Z",
                "booking_url": None,
            },
        },
        "fares@example.test",
    )
    body = email.get_content()
    assert "Daily fare update" in email["Subject"]
    assert "Current outbound quote AUD 192.00" in body
    assert "round-trip total are unverified" in body
    assert "did not verify whether all fees are included" in body
