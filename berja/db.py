"""PostgreSQL connection factory. Credentials come from libpq environment."""
from contextlib import contextmanager

@contextmanager
def db():
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(row_factory=dict_row, connect_timeout=5) as conn:
        yield conn

def jsonb(value):
    from psycopg.types.json import Jsonb
    return Jsonb(value)
