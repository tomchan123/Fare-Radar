from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

pool = ConnectionPool(
    settings.database_url,
    kwargs={"row_factory": dict_row},
    min_size=0,
    max_size=5,
    open=False,
    timeout=5,
)


@contextmanager
def transaction():
    if pool.closed:
        pool.open()
    with pool.connection() as connection:
        with connection.transaction():
            yield connection
