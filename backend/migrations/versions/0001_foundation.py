"""Create the FareRadar and pinned Procrastinate schemas."""

from importlib.resources import files
from pathlib import Path

from alembic import op

revision = "0001_foundation"
down_revision = None


def upgrade():
    cursor = op.get_bind().connection.driver_connection.cursor()
    with cursor:
        cursor.execute(files("procrastinate.sql").joinpath("schema.sql").read_text())
        cursor.execute(Path(__file__).with_name("foundation.sql").read_text())


def downgrade():
    raise RuntimeError("Restore a compatible backup to roll back the initial schema")
