CREATE TABLE installation (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    mode text NOT NULL CHECK (mode IN ('demo', 'real'))
);
CREATE TABLE users (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    timezone text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE sessions (
    token_hash text PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES users ON DELETE CASCADE,
    csrf text NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX session_expiry ON sessions (expires_at);
CREATE TABLE login_limits (
    address text PRIMARY KEY,
    attempts integer NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE TABLE search_targets (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    canonical_key text NOT NULL UNIQUE,
    request jsonb NOT NULL,
    departure date NOT NULL
);
CREATE TABLE flight_watches (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_id bigint NOT NULL REFERENCES users ON DELETE CASCADE,
    request jsonb NOT NULL,
    filters jsonb NOT NULL,
    rules jsonb NOT NULL,
    paused boolean NOT NULL DEFAULT false,
    revision integer NOT NULL DEFAULT 1,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    unsearched integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX watches_owner ON flight_watches (owner_id, id);
CREATE TABLE watch_targets (
    watch_id bigint REFERENCES flight_watches ON DELETE CASCADE,
    target_id bigint REFERENCES search_targets ON DELETE CASCADE,
    PRIMARY KEY (watch_id, target_id)
);
CREATE INDEX target_watches ON watch_targets (target_id, watch_id);
CREATE TABLE providers (
    name text PRIMARY KEY,
    enabled boolean NOT NULL DEFAULT false,
    paused boolean NOT NULL DEFAULT false,
    demo boolean NOT NULL DEFAULT false,
    daily_budget integer NOT NULL DEFAULT 200 CHECK (daily_budget > 0),
    capabilities jsonb NOT NULL
);
INSERT INTO providers (name, enabled, demo, capabilities) VALUES
    ('mock', true, true, '{"historical_retention":true,"background":true,"synthetic":true}');
CREATE TABLE provider_state (
    provider text PRIMARY KEY REFERENCES providers,
    failures integer NOT NULL DEFAULT 0,
    circuit_until timestamptz,
    probe_job bigint,
    last_success timestamptz,
    last_error text
);
INSERT INTO provider_state (provider) VALUES ('mock');
CREATE TABLE daily_usage (
    day date,
    provider text REFERENCES providers,
    searches integer NOT NULL,
    outbound_requests integer NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider)
);
CREATE TABLE target_provider_state (
    target_id bigint REFERENCES search_targets ON DELETE CASCADE,
    provider text REFERENCES providers,
    due_at timestamptz NOT NULL DEFAULT now(),
    last_attempt timestamptz,
    last_success timestamptz,
    active_job bigint,
    interval_hours integer,
    PRIMARY KEY (target_id, provider)
);
CREATE INDEX provider_due ON target_provider_state (due_at, target_id);
CREATE TABLE search_runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id bigint NOT NULL,
    attempt integer NOT NULL,
    worker_id bigint NOT NULL,
    target_id bigint NOT NULL REFERENCES search_targets ON DELETE CASCADE,
    provider text NOT NULL REFERENCES providers,
    status text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    fetched_at timestamptz,
    complete boolean NOT NULL DEFAULT false,
    truncated boolean NOT NULL DEFAULT false,
    synthetic boolean NOT NULL,
    parser_version text NOT NULL,
    warning text,
    UNIQUE (job_id, attempt, worker_id)
);
CREATE INDEX target_history ON search_runs (target_id, provider, fetched_at DESC);
CREATE TABLE itineraries (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    fingerprint text NOT NULL UNIQUE,
    segments jsonb NOT NULL
);
CREATE TABLE fare_observations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id bigint NOT NULL REFERENCES search_runs ON DELETE CASCADE,
    itinerary_id bigint NOT NULL REFERENCES itineraries,
    fingerprint text NOT NULL,
    seller text NOT NULL,
    price bigint NOT NULL CHECK (price > 0),
    currency char(3) NOT NULL,
    attributes jsonb NOT NULL,
    booking_url text,
    UNIQUE (run_id, fingerprint)
);
CREATE TABLE watch_state (
    watch_id bigint PRIMARY KEY REFERENCES flight_watches ON DELETE CASCADE,
    revision integer NOT NULL,
    last_price bigint,
    last_target bigint,
    last_provider text,
    last_notified bigint,
    historic_low bigint,
    last_alert_at timestamptz,
    armed boolean NOT NULL DEFAULT true,
    evaluated_run bigint NOT NULL DEFAULT 0,
    last_digest_date date,
    pending_drop_price bigint,
    pending_drop_run bigint
);
CREATE TABLE alert_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    watch_id bigint NOT NULL REFERENCES flight_watches ON DELETE CASCADE,
    revision integer NOT NULL,
    event_key text NOT NULL UNIQUE,
    observation_id bigint REFERENCES fare_observations ON DELETE SET NULL,
    previous bigint,
    current bigint NOT NULL,
    currency char(3) NOT NULL,
    reasons text[] NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE notification_outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert_id bigint UNIQUE NOT NULL REFERENCES alert_events ON DELETE CASCADE,
    delivery_key text UNIQUE NOT NULL,
    recipient text NOT NULL,
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued',
    attempts integer NOT NULL DEFAULT 0,
    next_retry timestamptz NOT NULL DEFAULT now(),
    lease_until timestamptz,
    lease_token uuid,
    accepted_at timestamptz,
    error text
);
CREATE INDEX outbox_due ON notification_outbox (next_retry, id)
    WHERE status IN ('queued', 'retry', 'sending');
