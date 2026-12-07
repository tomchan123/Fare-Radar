"""Record provider provenance and atomic SerpApi budget reservations."""

from alembic import op

revision = "0003_serpapi_provider"
down_revision = "0002_offer_provenance"


def upgrade():
    op.execute("""
        INSERT INTO providers (name, enabled, demo, daily_budget, capabilities)
        VALUES ('google_flights_serpapi', false, false, 250, '{"upstream":"Google Flights"}');
        INSERT INTO provider_state (provider) VALUES ('google_flights_serpapi');
        ALTER TABLE fare_observations ALTER COLUMN seller DROP NOT NULL;
        ALTER TABLE search_runs ADD COLUMN upstream_id text;
        ALTER TABLE search_runs ADD COLUMN upstream_fetched_at timestamptz;
        ALTER TABLE search_runs ADD COLUMN cache_status text NOT NULL DEFAULT 'unknown';
        ALTER TABLE search_runs ADD COLUMN price_insights jsonb;
        CREATE INDEX serpapi_responses ON search_runs (target_id, provider, upstream_id)
            WHERE upstream_id IS NOT NULL;
        CREATE TABLE serpapi_reservations (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            renewal_day date NOT NULL,
            reserved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            manual boolean NOT NULL,
            settled boolean NOT NULL DEFAULT false
        );
        CREATE INDEX serpapi_renewal ON serpapi_reservations (renewal_day);
        CREATE INDEX serpapi_hour ON serpapi_reservations (reserved_at);
        CREATE TABLE serpapi_account_state (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            renewal_day date NOT NULL,
            remaining int NOT NULL CHECK (remaining >= 0),
            verified_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
    """)


def downgrade():
    raise RuntimeError("Restore a compatible backup to roll back provider provenance")
