import argparse
import asyncio
import getpass
import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

from procrastinate.jobs import Status

from pydantic import TypeAdapter

from app.api import Email, passwords
from app.config import secret, settings
from app.db import transaction
from app.domain import SearchRequest, Watch, now, today
from app.notifications import email_configuration, send_once, validate_email_configuration
from app.pipeline import dispatch, guarantee_mode, queue
from app.watches import save_watch

log = logging.getLogger("fareradar")


def bootstrap(email, timezone):
    email = TypeAdapter(Email).validate_python(email)
    ZoneInfo(timezone)
    password = secret("BOOTSTRAP_PASSWORD")
    if not password:
        password = getpass.getpass("Owner password: ")
        if password != getpass.getpass("Confirm password: "):
            raise SystemExit("Passwords differ")
    if not 14 <= len(password) <= 256:
        raise SystemExit("Use 14 to 256 characters")
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(40102)")
        guarantee_mode(conn)
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise SystemExit("The owner account already exists")
        conn.execute(
            "INSERT INTO users (email,password_hash,timezone) VALUES (%s,%s,%s)",
            (email, passwords.hash(password), timezone),
        )


def owner_status():
    with transaction() as conn:
        owner = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
    print("configured" if owner else "missing")


def seed():
    if settings.mode != "demo":
        raise SystemExit("Demo seed requires demo mode")
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(40101)")
        guarantee_mode(conn)
        owner = conn.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
        if not owner:
            raise SystemExit("Bootstrap an owner first")
        if conn.execute("SELECT 1 FROM flight_watches LIMIT 1").fetchone():
            raise SystemExit("Seed requires an installation without watches")
        for origin, destination, days in [
            ("ADL", "SIN", 45),
            ("ADL", "HND", 72),
            ("SYD", "AKL", 18),
        ]:
            when = today() + timedelta(days=days)
            watch = Watch.model_validate(
                {
                    "request": SearchRequest(
                        origin=origin,
                        destination=destination,
                        departure=when,
                        return_date=when + timedelta(days=8),
                    ).model_dump(),
                    "rules": {"target": 85000, "percent_change": 10},
                }
            )
            save_watch(conn, owner["id"], watch)
        dispatch(conn)


def scheduled_work(maintenance):
    with transaction() as conn:
        dispatch(conn)
        if not maintenance:
            return
        conn.execute("DELETE FROM sessions WHERE expires_at<=now()")
        conn.execute("DELETE FROM login_limits WHERE expires_at<=now()")
        conn.execute("DELETE FROM daily_usage WHERE day < current_date-30")
        conn.execute("""
            DELETE FROM alert_events a WHERE a.created_at<now()-interval '12 months'
            AND EXISTS (SELECT FROM notification_outbox o WHERE o.alert_id=a.id
                        AND o.status NOT IN ('queued','retry','sending'))
        """)
        conn.execute("""
            DELETE FROM search_runs WHERE started_at<now()-interval '12 months' AND synthetic
        """)
        conn.execute("""
            DELETE FROM itineraries i WHERE NOT EXISTS (
                SELECT FROM fare_observations o WHERE o.itinerary_id=i.id
            )
        """)


async def recover_stalled_jobs():
    for job in await queue.job_manager.get_stalled_jobs(seconds_since_heartbeat=90):
        if job.attempts < 6:
            await queue.job_manager.retry_job(job)
        else:
            await queue.job_manager.finish_job_by_id_async(
                job_id=job.id, status=Status.FAILED, delete_job=False
            )


async def scheduler():
    last_maintenance = None
    async with queue.open_async():
        while True:
            try:
                await recover_stalled_jobs()
                await asyncio.to_thread(scheduled_work, last_maintenance != today())
                last_maintenance = today()
            except Exception as exc:
                log.error("scheduler_tick_failed error=%s", type(exc).__name__)
            await asyncio.sleep(60)


async def delivery():
    while True:
        try:
            worked = await asyncio.to_thread(send_once)
        except Exception as exc:
            log.error("notification_tick_failed error=%s", type(exc).__name__)
            worked = False
        await asyncio.sleep(0.1 if worked else 5)


async def worker():
    try:
        validate_email_configuration()
        transport = email_configuration()[0]
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    with transaction() as conn:
        guarantee_mode(conn)
    async with queue.open_async():
        log.info("notification_worker_started transport=%s", transport)
        mail = asyncio.create_task(delivery())
        try:
            await asyncio.gather(
                queue.run_worker_async(
                    queues=["collection"],
                    concurrency=settings.concurrency,
                    install_signal_handlers=False,
                ),
                queue.run_worker_async(
                    queues=["evaluation"], concurrency=1, install_signal_handlers=False
                ),
            )
        finally:
            mail.cancel()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(prog="fareradar")
    actions = parser.add_subparsers(dest="action", required=True)
    owner = actions.add_parser("bootstrap")
    owner.add_argument("email")
    owner.add_argument("--timezone", default=settings.timezone)
    for action in ("scheduler", "worker", "tick", "seed", "owner-status"):
        actions.add_parser(action)
    args = parser.parse_args()
    if args.action == "bootstrap":
        bootstrap(args.email, args.timezone)
    elif args.action == "owner-status":
        owner_status()
    elif args.action == "seed":
        seed()
    elif args.action == "scheduler":
        asyncio.run(scheduler())
    elif args.action == "worker":
        asyncio.run(worker())
    else:
        scheduled_work(False)
        log.info("scheduler_tick_complete timestamp=%s", now().isoformat())


if __name__ == "__main__":
    main()
