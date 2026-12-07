"""Provision database roles inside the private Compose network."""

import os
from pathlib import Path

import psycopg
from psycopg import sql

password = Path(os.environ["POSTGRES_PASSWORD_FILE"]).read_text().strip()
app_password = Path(os.environ["DATABASE_PASSWORD_FILE"]).read_text().strip()
with psycopg.connect(
    host="db", dbname="fareradar", user="postgres", password=password
) as connection:
    if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname='fareradar'").fetchone():
        connection.execute("CREATE ROLE fareradar LOGIN")
        connection.execute(
            sql.SQL("ALTER ROLE fareradar PASSWORD {}").format(sql.Literal(app_password))
        )
    if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname='fareradar_backup'").fetchone():
        connection.execute("CREATE ROLE fareradar_backup LOGIN")
        connection.execute("GRANT pg_read_all_data TO fareradar_backup")
    connection.execute("ALTER DATABASE fareradar OWNER TO fareradar")
    connection.execute("REVOKE CONNECT ON DATABASE fareradar FROM PUBLIC")
    connection.execute("GRANT CONNECT ON DATABASE fareradar TO fareradar_backup")
