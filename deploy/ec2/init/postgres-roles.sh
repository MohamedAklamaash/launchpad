#!/bin/bash
# One login role per service, owning only its own database. Idempotent: deploy.sh runs it
# on every release (inside the postgres container), so passwords rotate by editing
# env/data.env and redeploying. Also runs once on first init via docker-entrypoint-initdb.d.
#
# A service that is compromised can then reach its own database only: no superuser, no
# COPY ... TO PROGRAM, and CONNECT is revoked from PUBLIC on every database.
set -euo pipefail

psql_admin() { psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres "$@"; }

ensure_db() {
    local role="$1" pw="$2" db="$3"
    [ -n "$pw" ] || { echo "missing password for $role" >&2; exit 1; }
    psql_admin -v role="$role" -v pw="$pw" -v db="$db" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L', :'role', :'pw')
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'role') \gexec
SELECT format('ALTER ROLE %I PASSWORD %L', :'role', :'pw') \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'db', :'role')
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db') \gexec
SELECT format('ALTER DATABASE %I OWNER TO %I', :'db', :'role') \gexec
SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', :'db') \gexec
SQL
}

ensure_db auth_app           "${AUTH_DB_PASSWORD:-}"           auth_db
ensure_db application_app    "${APPLICATION_DB_PASSWORD:-}"    application_db
ensure_db infrastructure_app "${INFRASTRUCTURE_DB_PASSWORD:-}" infrastructure_db
ensure_db payments_app       "${PAYMENTS_DB_PASSWORD:-}"       payments_db

# Platform DNS writer (read on three tables, read/write on the ledger). The per-table
# GRANTs need the tables to exist: run `manage.py apply_dns_writer_grants` in
# infrastructure-service after its migrations (deploy.sh does).
[ -n "${DNS_WRITER_DB_PASSWORD:-}" ] || { echo "missing DNS_WRITER_DB_PASSWORD" >&2; exit 1; }
psql_admin -v pw="$DNS_WRITER_DB_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE launchpad_dns_writer LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L', :'pw')
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'launchpad_dns_writer') \gexec
SELECT format('ALTER ROLE launchpad_dns_writer PASSWORD %L', :'pw') \gexec
GRANT CONNECT ON DATABASE infrastructure_db TO launchpad_dns_writer;
SQL

echo "postgres roles ensured"
