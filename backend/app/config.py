import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo


def integer(name: str, default: int, low: int, high: int) -> int:
    value = int(os.getenv(name, default))
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def secret(name: str) -> str:
    path = os.getenv(f"{name}_FILE")
    return Path(path).read_text().strip() if path else ""


def database_url() -> str:
    if explicit := os.getenv("DATABASE_URL"):
        return explicit
    password = secret("DATABASE_PASSWORD")
    if password:
        return f"postgresql://fareradar:{quote(password, safe='')}@db/fareradar"
    return "postgresql://fareradar@localhost/fareradar"


@dataclass(frozen=True)
class Settings:
    database_url: str = database_url()
    app_base_url: str = os.getenv("APP_BASE_URL", "http://localhost:8080").rstrip("/")
    timezone: str = os.getenv("DEFAULT_TIMEZONE", "Australia/Adelaide")
    currency: str = os.getenv("DEFAULT_CURRENCY", "AUD")
    mode: str = os.getenv("FARERADAR_MODE", "demo")
    serpapi_fixture: bool = os.getenv("SERPAPI_FIXTURE", "0") == "1"
    serpapi_enabled: bool = os.getenv("SERPAPI_ENABLED", "0") == "1"
    max_targets: int = integer("MAX_ACTIVE_TARGETS", 50, 1, 200)
    daily_budget: int = integer("DAILY_SEARCH_BUDGET", 200, 1, 2000)
    max_offers: int = integer("MAX_OFFERS_PER_RUN", 20, 1, 100)
    max_flex: int = integer("MAX_FLEX_COMBINATIONS", 7, 1, 49)
    concurrency: int = integer("HTTP_CONCURRENCY", 2, 1, 4)
    data_budget: int = integer("DB_BUDGET_MIB", 5120, 1, 100000) * 1024 * 1024
    email_provider: str = os.getenv("EMAIL_PROVIDER", "smtp")
    resend_from: str = os.getenv("RESEND_FROM", "").strip()
    resend_settings_file: str = os.getenv("RESEND_SETTINGS_FILE", "")
    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = integer("SMTP_PORT", 587, 1, 65535)
    smtp_tls: bool = os.getenv("SMTP_TLS", "1") == "1"
    smtp_sender: str = os.getenv("SMTP_SENDER", "fareradar@localhost")
    smtp_username: str = os.getenv("SMTP_USERNAME", "")
    demo_recipient: str = os.getenv("DEMO_RECIPIENT", "")
    forecast_enabled: bool = os.getenv("FORECAST_ENABLED", "0") == "1"
    static_directory: Path = Path(os.getenv("STATIC_DIRECTORY", "frontend/dist"))

    @property
    def secure_cookie(self) -> bool:
        return self.app_base_url.startswith("https://")


settings = Settings()
ZoneInfo(settings.timezone)
if settings.mode not in {"demo", "real"}:
    raise ValueError("FARERADAR_MODE must be demo or real")

base = urlsplit(settings.app_base_url)
if (
    base.scheme not in {"https", "http"}
    or not base.hostname
    or base.username
    or base.password
    or base.path
    or base.query
    or base.fragment
):
    raise ValueError("APP_BASE_URL must be an HTTP(S) site origin")
if base.scheme == "http" and base.hostname not in {"localhost", "127.0.0.1", "::1"}:
    raise ValueError("A non-loopback APP_BASE_URL requires HTTPS")

if settings.serpapi_fixture and settings.mode != "demo":
    raise ValueError("The SerpApi fixture requires demo mode")
if settings.serpapi_enabled and settings.mode != "real":
    raise ValueError("Live SerpApi requires a separate real-mode database")

if settings.email_provider not in {"smtp", "resend"}:
    raise ValueError("EMAIL_PROVIDER must be smtp or resend")
