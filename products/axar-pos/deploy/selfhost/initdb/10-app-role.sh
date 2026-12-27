#!/bin/sh
# Runs once, on the first start of an empty database volume.
# Creates the request role axar_app: not owner, not superuser, no BYPASSRLS,
# so PostgreSQL row-level security applies to every request.
set -eu
psql -v ON_ERROR_STOP=1 -v pw="$AXAR_APP_DB_PASSWORD" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
CREATE ROLE axar_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD :'pw';
GRANT CONNECT ON DATABASE axar TO axar_app;
SQL
