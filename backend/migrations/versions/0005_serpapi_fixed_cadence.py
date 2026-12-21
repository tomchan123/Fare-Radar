"""Apply the saved SerpApi interval to existing return schedules."""

from alembic import op
from sqlalchemy import text

revision = "0005_serpapi_fixed_cadence"
down_revision = "0004_provider_fetch_interval"


def reschedule(legacy: bool):
    op.execute("SELECT pg_advisory_xact_lock(40101)")
    op.execute(
        text("""
            UPDATE target_provider_state s
            SET interval_hours = CASE WHEN :legacy THEN 48 ELSE p.fetch_interval_hours END,
                due_at = CASE WHEN (
                    SELECT r.status FROM search_runs r
                    WHERE r.target_id=s.target_id AND r.provider=s.provider
                      AND r.fetched_at IS NOT NULL
                    ORDER BY r.fetched_at DESC, r.id DESC LIMIT 1
                ) = 'SCHEDULED_BUDGET_EXHAUSTED' THEN s.due_at
                ELSE greatest(now(), s.due_at + make_interval(hours =>
                    CASE WHEN :legacy THEN 48 - p.fetch_interval_hours
                    ELSE p.fetch_interval_hours - 48 END)) END
            FROM providers p, search_targets t
            WHERE s.provider=p.name AND s.target_id=t.id
              AND p.name='google_flights_serpapi' AND p.fetch_interval_hours BETWEEN 24 AND 47
              AND t.request->>'return_date' IS NOT NULL
              AND s.interval_hours = CASE WHEN :legacy THEN p.fetch_interval_hours ELSE 48 END
        """).bindparams(legacy=legacy)
    )


def upgrade():
    reschedule(legacy=False)


def downgrade():
    reschedule(legacy=True)
