import asyncio
import hashlib
import secrets
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, Field, SecretStr, StringConstraints

from app.airports import Airport, search_airports
from app.config import settings
from app.db import transaction
from app.domain import MAX_ADVANCE_DAYS, Watch, today
from app.flight_prices import flight_prices
from app.forecast import forecast
from app.pipeline import (
    PROVIDERS,
    available_budget,
    disk_usage,
    dispatch,
    guarantee_mode,
    provider_minimum_interval,
    set_fetch_interval,
)
from app.providers.serpapi_quota import NAME as SERPAPI, budget_status
from app.resend_settings import InvalidResendKey, read_settings, save_settings, settings_status
from app.watches import current_offers, history, owned_watch, save_watch


def validate_installation():
    with transaction() as conn:
        guarantee_mode(conn)


@asynccontextmanager
async def lifespan(app):
    await asyncio.to_thread(validate_installation)
    yield


app = FastAPI(title="FareRadar", version="0.1.0", docs_url=None, redoc_url=None, lifespan=lifespan)
router = APIRouter(prefix="/api/v1")
passwords = PasswordHasher(time_cost=3, memory_cost=32768)
dummy_hash = passwords.hash(secrets.token_urlsafe(32))
origin = urlsplit(settings.app_base_url)


def error(status, message):
    return HTTPException(status, message)


@app.exception_handler(HTTPException)
def http_error(request, exc):
    return JSONResponse(
        {"error": {"code": exc.status_code, "message": exc.detail}},
        exc.status_code,
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
def validation_error(request, exc):
    return JSONResponse(
        {
            "error": {
                "code": 422,
                "message": "Invalid input",
                "fields": [{"path": item["loc"], "message": item["msg"]} for item in exc.errors()],
            }
        },
        422,
    )


@app.middleware("http")
async def response_headers(request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        size = request.headers.get("content-length", "0")
        if (
            not size.isdecimal()
            or len(size) > 6
            or int(size) > 65536
            or request.headers.get("transfer-encoding")
        ):
            return JSONResponse(
                {"error": {"code": 413, "message": "Request body exceeds the allowed size"}}, 413
            )
        source = request.headers.get("origin")
        expected = f"{origin.scheme}://{origin.netloc}"
        if source is not None and source != expected:
            return JSONResponse({"error": {"code": 403, "message": "Invalid origin"}}, 403)
    try:
        response = await call_next(request)
    except (OperationalError, PoolTimeout):
        response = JSONResponse({"error": {"code": 503, "message": "Database unavailable"}}, 503)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https://www.gstatic.com/flights/airline_logos/70px/; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def authenticated(request: Request):
    token = request.cookies.get("fare_session", "")
    if not token or len(token) > 128:
        raise error(401, "Sign in required")
    with transaction() as conn:
        user = conn.execute(
            """
            SELECT u.id,u.email,u.timezone,s.csrf FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.token_hash=%s AND s.expires_at>now()
        """,
            (token_hash(token),),
        ).fetchone()
    if not user:
        raise error(401, "Sign in required")
    if request.method not in {"GET", "HEAD"} and not secrets.compare_digest(
        user["csrf"].encode(),
        request.headers.get("X-CSRF-Token", "").encode(),
    ):
        raise error(403, "Invalid CSRF token")
    return user


Owner = Annotated[dict, Depends(authenticated)]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$"
    ),
]


class Credentials(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=256)


class WatchEdit(BaseModel):
    revision: int = Field(ge=1)
    watch: Watch


class ResendForm(BaseModel):
    sender: Email
    api_key: SecretStr | None = None


class ProviderFetchInterval(BaseModel):
    fetch_interval_hours: int | None = Field(strict=True, ge=1, le=168)


def session_details(user, csrf):
    first_day = today()
    return {
        "id": user["id"],
        "email": user["email"],
        "timezone": user["timezone"],
        "mode": settings.mode,
        "currency": settings.currency,
        "csrf": csrf,
        "first_travel_date": first_day,
        "last_travel_date": first_day + timedelta(days=MAX_ADVANCE_DAYS),
    }


@router.get("/session")
def session(user: Owner):
    return session_details(user, user["csrf"])


@router.get("/airports")
def airports(user: Owner, q: Annotated[str, Query(min_length=2, max_length=64)]) -> list[Airport]:
    return search_airports(q)


@router.post("/session")
def login(credentials: Credentials, request: Request, response: Response):
    address = request.client.host if request.client else "local"
    with transaction() as conn:
        entry = conn.execute(
            """
            INSERT INTO login_limits VALUES (%s,1,now()+interval '15 minutes')
            ON CONFLICT (address) DO UPDATE SET
            attempts=CASE WHEN login_limits.expires_at<=now() THEN 1 ELSE login_limits.attempts+1 END,
            expires_at=CASE WHEN login_limits.expires_at<=now() THEN EXCLUDED.expires_at ELSE login_limits.expires_at END
            RETURNING attempts
        """,
            (address,),
        ).fetchone()
        user = conn.execute("SELECT * FROM users WHERE email=%s", (credentials.email,)).fetchone()
    if entry["attempts"] > 8:
        raise error(429, "Too many attempts. Try again in 15 minutes.")
    try:
        passwords.verify(user["password_hash"] if user else dummy_hash, credentials.password)
    except VerificationError:
        raise error(401, "Invalid email or password") from None
    if not user:
        raise error(401, "Invalid email or password")
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with transaction() as conn:
        conn.execute("DELETE FROM login_limits WHERE address=%s", (address,))
        conn.execute(
            "DELETE FROM sessions WHERE token_hash=%s",
            (token_hash(request.cookies.get("fare_session", "")),),
        )
        conn.execute(
            "INSERT INTO sessions VALUES (%s,%s,%s,now()+interval '3 days')",
            (token_hash(token), user["id"], csrf),
        )
        if passwords.check_needs_rehash(user["password_hash"]):
            conn.execute(
                "UPDATE users SET password_hash=%s WHERE id=%s",
                (passwords.hash(credentials.password), user["id"]),
            )
    response.set_cookie(
        "fare_session",
        token,
        max_age=int(timedelta(days=3).total_seconds()),
        httponly=True,
        samesite="strict",
        secure=settings.secure_cookie,
    )
    return session_details(user, csrf)


@router.delete("/session", status_code=204)
def logout(user: Owner, request: Request, response: Response):
    with transaction() as conn:
        conn.execute(
            "DELETE FROM sessions WHERE token_hash=%s",
            (token_hash(request.cookies["fare_session"]),),
        )
    response.delete_cookie("fare_session")


def require_watch(conn, user, watch_id, lock=False):
    watch = owned_watch(conn, user["id"], watch_id, lock=lock)
    if not watch:
        raise error(404, "Watch not found")
    return watch


@router.get("/watches")
def list_watches(user: Owner, limit: int = 50, offset: int = 0):
    with transaction() as conn:
        return conn.execute(
            """
            SELECT w.*, CASE WHEN state.revision=w.revision THEN state.last_price END AS last_price,
                schedule.next_check, schedule.last_success
            FROM flight_watches w LEFT JOIN watch_state state ON state.watch_id=w.id
            LEFT JOIN LATERAL (
                SELECT min(s.due_at) AS next_check,max(s.last_success) AS last_success
                FROM watch_targets wt JOIN target_provider_state s ON s.target_id=wt.target_id
                WHERE wt.watch_id=w.id
            ) schedule ON true
            WHERE w.owner_id=%s ORDER BY w.id DESC LIMIT %s OFFSET %s
        """,
            (user["id"], min(100, max(1, limit)), max(0, offset)),
        ).fetchall()


@router.post("/watches", status_code=201)
def create_watch(watch: Watch, user: Owner):
    try:
        with transaction() as conn:
            watch_id = save_watch(conn, user["id"], watch)
            dispatch(conn, watch_id)
            return require_watch(conn, user, watch_id)
    except ValueError as exc:
        raise error(422, str(exc)) from exc


@router.get("/watches/{watch_id}")
def watch_detail(watch_id: int, user: Owner):
    with transaction() as conn:
        return require_watch(conn, user, watch_id)


@router.patch("/watches/{watch_id}")
def edit_watch(watch_id: int, edit: WatchEdit, user: Owner):
    try:
        with transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(40101)")
            previous = require_watch(conn, user, watch_id, lock=True)
            if edit.revision != previous["revision"]:
                raise error(409, "Watch changed. Reload before saving.")
            save_watch(conn, user["id"], edit.watch, previous)
            return require_watch(conn, user, watch_id)
    except ValueError as exc:
        raise error(422, str(exc)) from exc


@router.delete("/watches/{watch_id}", status_code=204)
def delete_watch(watch_id: int, user: Owner):
    with transaction() as conn:
        require_watch(conn, user, watch_id)
        conn.execute(
            "DELETE FROM flight_watches WHERE id=%s AND owner_id=%s", (watch_id, user["id"])
        )


@router.post("/watches/{watch_id}/refresh", status_code=202)
def refresh_watch(watch_id: int, user: Owner):
    with transaction() as conn:
        watch = require_watch(conn, user, watch_id)
        if watch["paused"]:
            raise error(409, "Resume this watch before refreshing")
        jobs = dispatch(conn, watch_id, manual=True)
        if not jobs:
            raise error(
                409, "No refresh is eligible. Check for queued work, cooldown or quota limits."
            )
        return {"job_id": jobs[0], "job_ids": jobs}


@router.get("/watches/{watch_id}/offers")
def offers(watch_id: int, user: Owner, flight_table: bool = False):
    with transaction() as conn:
        watch = require_watch(conn, user, watch_id)
        rows, states, complete = current_offers(conn, watch)
        baseline = conn.execute(
            """
            SELECT historic_low,pending_drop_price FROM watch_state WHERE watch_id=%s AND revision=%s
        """,
            (watch_id, watch["revision"]),
        ).fetchone()
        result = {
            "offers": rows,
            "coverage": states,
            "complete": complete,
            "unsearched": watch["unsearched"],
            "mode": settings.mode,
            "baseline": baseline,
            "paused": watch["paused"],
        }
        if flight_table:
            result["flight_table"] = flight_prices(conn, watch, rows, user["timezone"])
        return result


@router.get("/watches/{watch_id}/history")
def watch_history(watch_id: int, user: Owner, limit: int = 120):
    with transaction() as conn:
        return history(conn, require_watch(conn, user, watch_id), limit=min(1000, max(1, limit)))


@router.get("/watches/{watch_id}/forecast")
def watch_forecast(watch_id: int, user: Owner, horizon: Literal["7", "14", "30"] = "7"):
    with transaction() as conn:
        watch = require_watch(conn, user, watch_id)
        return forecast(conn, watch | {"timezone": user["timezone"]}, int(horizon))


@router.get("/jobs/{job_id}")
def job_detail(job_id: int, user: Owner):
    with transaction() as conn:
        job = conn.execute(
            """
            SELECT j.id,j.status,j.attempts,j.scheduled_at,r.status AS search_status
            FROM procrastinate_jobs j LEFT JOIN LATERAL (
                SELECT status FROM search_runs WHERE job_id=j.id ORDER BY id DESC LIMIT 1
            ) r ON true WHERE j.id=%s AND j.queue_name='collection'
            AND EXISTS (
                SELECT FROM watch_targets wt JOIN flight_watches w ON w.id=wt.watch_id
                WHERE wt.target_id=(j.args->>'target')::bigint AND w.owner_id=%s
            )
        """,
            (job_id, user["id"]),
        ).fetchone()
        if not job:
            raise error(404, "Job not found")
        return job


@router.get("/notifications")
def notifications(user: Owner, limit: int = 50, offset: int = 0):
    with transaction() as conn:
        return conn.execute(
            """
            SELECT a.*,o.status,o.attempts,o.error,o.next_retry,o.accepted_at
            FROM alert_events a JOIN flight_watches w ON w.id=a.watch_id
            JOIN notification_outbox o ON o.alert_id=a.id
            WHERE w.owner_id=%s ORDER BY a.id DESC LIMIT %s OFFSET %s
        """,
            (user["id"], min(100, max(1, limit)), max(0, offset)),
        ).fetchall()


@router.get("/notifications/resend")
def resend_configuration(user: Owner):
    require_installation_owner(user)
    try:
        saved = read_settings(settings.resend_settings_file) if settings.mode == "real" else None
    except (OSError, ValueError, TypeError):
        raise error(503, "Resend settings are unavailable") from None
    return settings_status(settings, saved)


def require_installation_owner(user):
    with transaction() as conn:
        owner = conn.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
    if owner is None or owner["id"] != user["id"]:
        raise error(403, "Only the installation owner can configure email delivery")


def update_resend(user, sender: str, key: str = ""):
    require_installation_owner(user)
    if settings.mode != "real" or not settings.resend_settings_file:
        raise error(409, "Web configuration for Resend is unavailable on this installation")
    try:
        saved = save_settings(settings.resend_settings_file, sender, key)
    except InvalidResendKey as exc:
        raise error(422, str(exc)) from None
    except (OSError, ValueError, TypeError):
        raise error(503, "Resend settings could not be saved") from None
    return settings_status(settings, saved)


@router.put("/notifications/resend")
def configure_resend(form: ResendForm, user: Owner):
    key = form.api_key.get_secret_value().strip() if form.api_key else ""
    return update_resend(user, form.sender, key)


@router.delete("/notifications/resend")
def disable_resend(user: Owner):
    return update_resend(user, "")


@router.get("/admin/providers")
def providers(user: Owner):
    with transaction() as conn:
        rows = conn.execute("""
            SELECT p.*, ps.failures, ps.circuit_until, ps.last_success, ps.last_error
            FROM providers p JOIN provider_state ps ON ps.provider=p.name
        """).fetchall()
        for row in rows:
            row["available"] = row["enabled"] and row["name"] in PROVIDERS
            row["searches_today"] = available_budget(conn, row["name"])[1]
            row["minimum_fetch_interval_hours"] = provider_minimum_interval(row["name"])
            row["minimum_return_fetch_interval_hours"] = provider_minimum_interval(
                row["name"], True
            )
            if row["name"] == SERPAPI:
                row["quota"] = budget_status(conn) if row["available"] and not row["demo"] else None
        return {
            "providers": rows,
            "disk": disk_usage(conn),
            "total_today": available_budget(conn)[0],
            "daily_budget": settings.daily_budget,
        }


@router.post("/admin/providers/{provider}/{action}")
def provider_action(provider: str, action: str, user: Owner):
    if action not in {"pause", "resume"}:
        raise error(404, "Action not found")
    if action == "resume" and provider not in PROVIDERS:
        raise error(409, "Provider is unavailable for this installation")
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(40101)")
        row = conn.execute(
            "UPDATE providers SET paused=%s WHERE name=%s RETURNING name,paused",
            (action == "pause", provider),
        ).fetchone()
        if not row:
            raise error(404, "Provider not found")
        return row


@router.put("/admin/providers/{provider}/fetch-interval")
def configure_fetch_interval(provider: str, form: ProviderFetchInterval, user: Owner):
    minimum = provider_minimum_interval(provider)
    if form.fetch_interval_hours is not None and form.fetch_interval_hours < minimum:
        raise error(422, f"This provider requires a fetch interval of at least {minimum} hours")
    with transaction() as conn:
        saved = set_fetch_interval(conn, provider, form.fetch_interval_hours)
        if saved is None:
            raise error(404, "Provider not found")
        return saved


@router.get("/admin/jobs")
def admin_jobs(user: Owner, limit: int = 50, offset: int = 0):
    with transaction() as conn:
        return conn.execute(
            """
            SELECT j.id,j.status,j.queue_name,j.attempts,j.scheduled_at,j.args,
                r.status AS search_status,r.warning
            FROM procrastinate_jobs j LEFT JOIN LATERAL (
                SELECT status,warning FROM search_runs WHERE job_id=j.id ORDER BY id DESC LIMIT 1
            ) r ON true ORDER BY j.id DESC LIMIT %s OFFSET %s
        """,
            (min(100, max(1, limit)), max(0, offset)),
        ).fetchall()


@router.post("/admin/jobs/{job_id}/replay", status_code=202)
def replay_job(job_id: int, user: Owner):
    with transaction() as conn:
        job = conn.execute(
            """
            SELECT args,status FROM procrastinate_jobs WHERE id=%s AND queue_name='collection'
        """,
            (job_id,),
        ).fetchone()
        if not job:
            raise error(404, "Collection job not found")
        if job["status"] != "failed":
            raise error(409, "Only failed jobs can be replayed")
        # Use normal dispatch to enforce expiry, active-job fencing and refresh quotas.
        watch = conn.execute(
            """
            SELECT w.id FROM flight_watches w JOIN watch_targets wt ON wt.watch_id=w.id
            WHERE wt.target_id=%s AND w.owner_id=%s AND NOT w.paused ORDER BY w.id LIMIT 1
        """,
            (job["args"]["target"], user["id"]),
        ).fetchone()
        if not watch:
            raise error(409, "No active watch for this job")
        jobs = dispatch(
            conn,
            watch["id"],
            execution=(job["args"]["target"], job["args"]["provider"]),
            manual=True,
        )
        if not jobs:
            raise error(409, "Target is ineligible for retry")
        return {"job_id": jobs[0]}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    validate_installation()
    return {"status": "ready"}


app.include_router(router)


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith(("api/", "docs/", "redoc/")):
        raise error(404, "Resource not found")
    root = settings.static_directory.resolve()
    asset = (root / path).resolve()
    if root in asset.parents and asset.is_file():
        return FileResponse(asset)
    index = root / Path("index.html")
    if index.is_file() and not path.startswith("assets/"):
        return FileResponse(index)
    raise error(404, "Frontend build unavailable")
