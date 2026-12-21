from pathlib import Path
import hashlib
from berja.db import db

def migrate():
    with db() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(98217341)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, sha text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
        for path in sorted((Path(__file__).resolve().parents[1]/"migrations").glob("*.sql")):
            raw = path.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            old = conn.execute("SELECT sha FROM schema_migrations WHERE name=%s",(path.name,)).fetchone()
            if old:
                if old["sha"] != sha:
                    raise RuntimeError(f"Миграция изменена: {path.name}")
                continue
            conn.execute(raw.decode("utf-8"), prepare=False)
            conn.execute("INSERT INTO schema_migrations(name,sha) VALUES(%s,%s)",(path.name,sha))
            print("Applied",path.name)

if __name__ == "__main__":
    migrate()
