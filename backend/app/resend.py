"""Deliver an outbox message through Resend's email API."""

import os
from datetime import timedelta
from email.message import EmailMessage

import httpx

from app.config import secret

ENDPOINT = "https://api.resend.com/emails"


class ResendDeliveryError(Exception):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool,
        retry_after: timedelta | None = None,
        http_status: int | None = None,
    ):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after
        self.http_status = http_status


def api_key() -> str:
    if os.getenv("RESEND_API_KEY_FILE"):
        try:
            return secret("RESEND_API_KEY")
        except (OSError, ValueError):
            return ""
    return os.getenv("RESEND_API_KEY", "").strip()


def response_object(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def send_resend(message: EmailMessage, key: str, idempotency_key: str):
    try:
        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
            response = client.post(
                ENDPOINT,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Idempotency-Key": idempotency_key,
                },
                json={
                    "from": str(message["From"]),
                    "to": [str(message["To"])],
                    "subject": str(message["Subject"]),
                    "text": message.get_content(),
                },
            )
    except httpx.RequestError:
        raise ResendDeliveryError("Resend connection failed", retryable=True) from None

    code = response.status_code
    if response.is_success:
        message_id = response_object(response).get("id")
        if not isinstance(message_id, str) or not message_id.strip():
            raise ResendDeliveryError(
                "Resend returned no message ID", retryable=True, http_status=code
            )
        return

    if code == 429:
        header = response.headers.get("Retry-After", "")
        delay = (
            timedelta(seconds=min(86400, int(header)))
            if 0 < len(header) <= 9 and header.isdecimal()
            else None
        )
        raise ResendDeliveryError(
            "Resend rate limited (429)", retryable=True, retry_after=delay, http_status=code
        )

    pending = (
        code == 409 and response_object(response).get("name") == "concurrent_idempotent_requests"
    )
    raise ResendDeliveryError(
        f"Resend rejected the request ({code})",
        retryable=code == 408 or code >= 500 or pending,
        http_status=code,
    )
