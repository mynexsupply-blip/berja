"""Prevent integration tests from touching an existing BERJA database."""
import os
from berja.db import db


def require_empty_test_db():
    if os.getenv("BERJA_TEST_DB") != "1" or not os.getenv("PGDATABASE", "").endswith("_test"):
        raise RuntimeError("Use BERJA_TEST_DB=1 and a new PostgreSQL database ending in _test.")
    with db() as conn:
        actual = conn.execute("SELECT current_database() AS name").fetchone()["name"]
        existing = conn.execute("""SELECT 1 FROM pg_class c JOIN pg_namespace n
          ON n.oid=c.relnamespace WHERE n.nspname NOT LIKE 'pg_%'
          AND n.nspname <> 'information_schema' AND c.relkind IN ('r','p','v','m','f','S')
          LIMIT 1""").fetchone()
        if actual != os.environ["PGDATABASE"] or existing:
            raise RuntimeError("Refusing to run against a non-empty or unexpected database.")
