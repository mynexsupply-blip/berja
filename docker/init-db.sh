#!/bin/sh
set -eu
psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set=ON_ERROR_STOP=1 --set=app_password="$BERJA_DB_PASSWORD" <<'SQL'
CREATE ROLE berja LOGIN PASSWORD :'app_password';
ALTER DATABASE berja OWNER TO berja;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO berja;
SQL
