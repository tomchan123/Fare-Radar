import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage
from uuid import uuid4

from app.alerts import format_price
from app.config import secret, settings
from app.db import transaction
from app.domain import now


def render(row):
    payload = row["payload"]
    request = payload["request"]
    currency = row["currency"]
    route = f"{request['origin']} to {request['destination']}"
    prefix = "[Demo] " if payload["synthetic"] else ""
    email = EmailMessage()
    email["Subject"] = f"{prefix}FareRadar · {route} · {format_price(row['current'], currency)}"
    email["From"] = settings.smtp_sender
    email["To"] = row["recipient"]
    email["Message-ID"] = f"<{row['delivery_key']}@fareradar.local>"
    manage = f"{settings.app_base_url}/watches/{row['watch_id']}"
    lines = [
        ", ".join(row["reasons"]),
        f"{route} · Depart {request['departure']}",
        f"Return {request['return_date']}" if request["return_date"] else "One way",
        f"{request['adults']} adults, {request['children']} children, {request['infants']} infants",
        f"Cabin {request['cabin']} · Seller {payload['seller']}",
        f"Current total {format_price(row['current'], currency)}",
    ]
    previous = row["previous"]
    if previous is not None:
        difference = abs(row["current"] - previous)
        sign = "down" if row["current"] <= previous else "up"
        lines.append(
            f"Previous total {format_price(previous, currency)} · "
            f"{sign} {format_price(difference, currency)} ({difference / previous:.2%})"
        )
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
    if payload["booking_url"]:
        lines.append(f"Booking link {payload['booking_url']}")
    lines.append(f"Manage this watch and its alerts {manage}")
    email.set_content("\n".join(lines))
    return email


def send_once():
    if not settings.smtp_host:
        return False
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
                AND ((o.status IN ('queued','retry') AND o.next_retry<=now())
                    OR (o.status='sending' AND o.lease_until<=now()))
                ORDER BY o.next_retry,o.id LIMIT 1 FOR UPDATE OF o SKIP LOCKED
            ), claimed AS (
                UPDATE notification_outbox o SET status='sending', attempts=attempts+1,
                lease_until=now()+interval '5 minutes', lease_token=%s
                FROM next WHERE o.id=next.id RETURNING o.*
            )
            SELECT c.*, a.watch_id,a.previous,a.current,a.currency,a.reasons
            FROM claimed c JOIN alert_events a ON a.id=c.alert_id
        """,
            (token,),
        ).fetchone()
    if not row:
        return False
    status = "accepted"
    error = None
    if row["attempts"] > 5:
        status, error = "failed", "Delivery attempt limit"
    else:
        try:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as relay:
                if settings.smtp_tls:
                    relay.starttls(context=ssl.create_default_context())
                if settings.smtp_username:
                    if not settings.smtp_tls:
                        raise ValueError("SMTP authentication requires TLS")
                    relay.login(settings.smtp_username, secret("SMTP_PASSWORD"))
                relay.send_message(render(row))
        except (OSError, smtplib.SMTPException, ValueError) as exc:
            code = getattr(exc, "smtp_code", None)
            if isinstance(exc, smtplib.SMTPRecipientsRefused):
                code = next(iter(exc.recipients.values()))[0]
            status = "failed" if row["attempts"] >= 5 or (code and code >= 500) else "retry"
            error = type(exc).__name__ + (f" ({code})" if code else "")
    with transaction() as conn:
        conn.execute(
            """
            UPDATE notification_outbox SET status=%s, error=%s, lease_until=NULL, lease_token=NULL,
            next_retry=%s, accepted_at=CASE WHEN %s='accepted' THEN now() ELSE NULL END
            WHERE id=%s AND lease_token=%s
        """,
            (
                status,
                error,
                now() + timedelta(minutes=5 ** row["attempts"]),
                status,
                row["id"],
                token,
            ),
        )
    return True
