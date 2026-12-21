import logging
import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage
from hashlib import sha256
from uuid import uuid4

from app.alerts import format_price
from app.config import secret, settings
from app.db import transaction
from app.domain import now
from app.resend import ResendDeliveryError, api_key, send_resend
from app.resend_settings import read_settings

log = logging.getLogger(__name__)


def render(row, sender):
    payload = row["payload"]
    request = payload["request"]
    currency = row["currency"]
    route = f"{request['origin']} to {request['destination']}"
    prefix = "[Demo] " if payload["synthetic"] else ""
    email = EmailMessage()
    title = (
        "FareRadar · Daily fare update" if "Daily price update" in row["reasons"] else "FareRadar"
    )
    email["Subject"] = f"{prefix}{title} · {route} · {format_price(row['current'], currency)}"
    email["From"] = sender
    email["To"] = row["recipient"]
    email["Message-ID"] = f"<{row['delivery_key']}@fareradar.local>"
    manage = f"{settings.app_base_url}/watches/{row['watch_id']}"
    outbound_only = payload.get("outbound_only")
    price_label = "Current outbound quote" if outbound_only else "Current total"
    lines = [
        ", ".join(row["reasons"]),
        f"{route} · Depart {request['departure']}",
        f"Return {request['return_date']}" if request["return_date"] else "One way",
        f"{request['adults']} adults, {request['children']} children, {request['infants']} infants",
        f"Cabin {request['cabin']}"
        + (f" · Seller {payload['seller']}" if payload["seller"] else ""),
        f"{price_label} {format_price(row['current'], currency)}",
    ]
    previous = row["previous"]
    if previous is not None:
        difference = abs(row["current"] - previous)
        change = "unchanged"
        if difference:
            direction = "down" if row["current"] < previous else "up"
            change = (
                f"{direction} {format_price(difference, currency)} ({difference / previous:.2%})"
            )
        lines.append(f"Previous total {format_price(previous, currency)} · {change}")
    for leg in payload["segments"]:
        for segment in leg:
            lines.append(
                f"{segment['origin']} → {segment['destination']}  "
                f"{segment['departure']} – {segment['arrival']}"
            )
    lines.append(f"Checked {payload['checked_at']}")
    if payload["synthetic"]:
        lines.append("Synthetic demo prices.")
    if payload["partial"]:
        lines.append("Coverage was partial.")
    if outbound_only:
        lines.append("Outbound quote only. The return flight and round-trip total are unverified.")
    if payload.get("fees_unverified"):
        lines.append("The provider did not verify whether all fees are included.")
    if payload["booking_url"]:
        lines.append(f"Booking link {payload['booking_url']}")
    lines.append(f"Manage this watch and its alerts {manage}")
    email.set_content("\n".join(lines))
    return email


def validate_email_configuration():
    if settings.email_provider != "resend":
        return
    if settings.mode != "real":
        raise ValueError("Resend delivery requires live mode")
    if read_settings(settings.resend_settings_file) is not None:
        return
    if not settings.resend_from or not api_key():
        raise ValueError("Configure RESEND_FROM and RESEND_API_KEY_FILE for Resend delivery")


def email_configuration() -> tuple[str, str, str]:
    saved = read_settings(settings.resend_settings_file) if settings.mode == "real" else None
    resend = bool(saved.key) if saved is not None else settings.email_provider == "resend"
    if resend:
        key = saved.key if saved is not None else api_key()
        sender = saved.sender if saved is not None else settings.resend_from
        if settings.mode == "real" and key and sender:
            return "resend", sender, key
    elif settings.smtp_host:
        return "smtp", settings.smtp_sender, ""
    return "disabled", "", ""


def send_once():
    transport, sender, key = email_configuration()
    if transport == "disabled":
        return False
    resend = transport == "resend"
    token = uuid4()
    with transaction() as conn:
        conn.execute("""
            UPDATE notification_outbox o SET status='expired'
            FROM alert_events a JOIN flight_watches w ON w.id=a.watch_id
            WHERE a.id=o.alert_id AND o.status IN ('queued','retry','sending')
            AND (o.status <> 'sending' OR o.lease_until <= now())
            AND (a.created_at < now()-interval '24 hours' OR w.paused OR w.revision <> a.revision)
        """)
        row = conn.execute(
            """
            WITH next AS (
                SELECT o.id FROM notification_outbox o JOIN alert_events a ON a.id=o.alert_id
                JOIN flight_watches w ON w.id=a.watch_id WHERE NOT w.paused AND w.revision=a.revision
                AND coalesce(o.payload->>'delivery_transport', %s)=%s
                AND ((o.status IN ('queued','retry') AND o.next_retry<=now())
                    OR (o.status='sending' AND o.lease_until<=now()))
                ORDER BY o.next_retry,o.id LIMIT 1 FOR UPDATE OF o SKIP LOCKED
            ), claimed AS (
                UPDATE notification_outbox o SET status='sending', attempts=attempts+1,
                lease_until=now()+interval '5 minutes', lease_token=%s,
                payload=jsonb_build_object('delivery_transport', %s::text, 'delivery_from', %s::text)
                    || o.payload
                FROM next WHERE o.id=next.id RETURNING o.*
            )
            SELECT c.*, a.watch_id,a.previous,a.current,a.currency,a.reasons,a.created_at AS alert_created_at
            FROM claimed c JOIN alert_events a ON a.id=c.alert_id
        """,
            (transport, transport, token, transport, sender),
        ).fetchone()
    if not row:
        return False
    sender = row["payload"]["delivery_from"]
    status = "accepted"
    error = None
    error_type = None
    response_status = None
    retry_after = timedelta()
    if resend and row["payload"]["synthetic"]:
        status = "suppressed"
        error_type = "synthetic_message"
    elif row["attempts"] > 5:
        status, error = "failed", "Delivery attempt limit"
        error_type = "attempt_limit"
    else:
        try:
            if resend:
                fingerprint = f"{row['delivery_key']}:{row['alert_created_at'].timestamp():.6f}"
                send_resend(render(row, sender), key, sha256(fingerprint.encode()).hexdigest())
            else:
                with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as relay:
                    if settings.smtp_tls:
                        relay.starttls(context=ssl.create_default_context())
                    if settings.smtp_username:
                        if not settings.smtp_tls:
                            raise ValueError("SMTP authentication requires TLS")
                        relay.login(settings.smtp_username, secret("SMTP_PASSWORD"))
                    relay.send_message(render(row, sender))
        except ResendDeliveryError as exc:
            status = "retry" if exc.retryable and row["attempts"] < 5 else "failed"
            error = str(exc)
            error_type = type(exc).__name__
            response_status = exc.http_status
            retry_after = exc.retry_after or timedelta()
        except (OSError, smtplib.SMTPException, ValueError) as exc:
            code = getattr(exc, "smtp_code", None)
            if isinstance(exc, smtplib.SMTPRecipientsRefused):
                code = next(iter(exc.recipients.values()))[0]
            status = "failed" if row["attempts"] >= 5 or (code and code >= 500) else "retry"
            error_type = type(exc).__name__
            response_status = code
            error = error_type + (f" ({code})" if code else "")
    next_retry = now() + max(timedelta(minutes=5 ** row["attempts"]), retry_after)
    with transaction() as conn:
        updated = conn.execute(
            """
            UPDATE notification_outbox SET status=%s, error=%s, lease_until=NULL, lease_token=NULL,
            next_retry=%s, accepted_at=CASE WHEN %s='accepted' THEN now() ELSE NULL END
            WHERE id=%s AND lease_token=%s
        """,
            (
                status,
                error,
                next_retry,
                status,
                row["id"],
                token,
            ),
        ).rowcount
    if updated:
        level = logging.WARNING if status in {"retry", "failed"} else logging.INFO
        log.log(
            level,
            "notification_delivery outbox_id=%s transport=%s status=%s attempt=%s "
            "error_type=%s response_status=%s next_retry_at=%s",
            row["id"],
            transport,
            status,
            row["attempts"],
            error_type or "none",
            response_status if response_status is not None else "none",
            next_retry.isoformat() if status == "retry" else "none",
        )
    else:
        log.warning("notification_delivery_lease_lost outbox_id=%s", row["id"])
    return True
