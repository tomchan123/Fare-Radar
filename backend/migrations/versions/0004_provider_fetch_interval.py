"""Allow a fixed fetch interval per provider."""

from alembic import op

revision = "0004_provider_fetch_interval"
down_revision = "0003_serpapi_provider"


def upgrade():
    op.execute("""
        ALTER TABLE providers ADD COLUMN fetch_interval_hours integer
            CHECK (fetch_interval_hours BETWEEN 1 AND 168)
    """)


def downgrade():
    op.execute("ALTER TABLE providers DROP COLUMN fetch_interval_hours")
