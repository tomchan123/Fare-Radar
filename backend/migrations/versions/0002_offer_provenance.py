"""Track indicative results and index itinerary references."""

from alembic import op

revision = "0002_offer_provenance"
down_revision = "0001_foundation"


def upgrade():
    op.execute("ALTER TABLE search_runs ADD COLUMN indicative boolean NOT NULL DEFAULT false")
    op.execute("CREATE INDEX fares_itinerary ON fare_observations (itinerary_id)")


def downgrade():
    op.execute("DROP INDEX fares_itinerary")
    op.execute("ALTER TABLE search_runs DROP COLUMN indicative")
