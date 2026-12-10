#!/usr/bin/env bash
# Row/document counts per table and collection, one "engine:db.table<TAB>count" line each,
# sorted. Sourced by backup.sh (counts recorded next to the dumps) and restore.sh (counts of
# the restored copy). Each function takes the command that runs a shell inside the datastore
# container, e.g. `counts_postgres docker compose exec -T postgres` or
# `counts_postgres docker exec -i lprestore-postgres`. Credentials come from the container's
# own environment, so nothing secret passes through this script.

# shellcheck disable=SC2016  # the $VARS below expand inside the container, not here
_COUNTS_POSTGRES='
for db in $(psql -U "$POSTGRES_USER" -d postgres -Atc "select datname from pg_database where not datistemplate order by 1"); do
  psql -U "$POSTGRES_USER" -d "$db" -At -F "	" -q <<SQL
select format(\$f\$select %L, count(*) from %I.%I\$f\$, '\''postgres:'\'' || current_database() || '\''.'\'' || schemaname || '\''.'\'' || relname, schemaname, relname)
from pg_stat_user_tables order by schemaname, relname
\gexec
SQL
done'

# shellcheck disable=SC2016
_COUNTS_MYSQL='
export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"
mysql -uroot -N -B -e "select concat(\"select \", char(39), \"mysql:\", table_schema, \".\", table_name, char(39), \", count(*) from \", char(96), table_schema, char(96), \".\", char(96), table_name, char(96), \";\") from information_schema.tables where table_type = \"BASE TABLE\" and table_schema not in (\"mysql\", \"sys\", \"information_schema\", \"performance_schema\") order by table_schema, table_name" \
  | mysql -uroot -N -B'

# shellcheck disable=SC2016
_COUNTS_MONGO='
if [ -n "${MONGO_INITDB_ROOT_USERNAME:-}" ]; then
  set -- -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin
else
  set --
fi
mongosh --quiet "$@" --eval "
db.getMongo().getDBNames().filter(function (n) { return [\"admin\", \"config\", \"local\"].indexOf(n) < 0; }).sort().forEach(function (d) {
  var s = db.getSiblingDB(d);
  s.getCollectionNames().filter(function (c) { return c.indexOf(\"system.\") !== 0; }).sort().forEach(function (c) {
    print(\"mongo:\" + d + \".\" + c + \"\\t\" + s.getCollection(c).countDocuments({}));
  });
});"'

counts_postgres() { "$@" sh -c "$_COUNTS_POSTGRES" | tr -d '\r' | LC_ALL=C sort; }
counts_mysql() { "$@" sh -c "$_COUNTS_MYSQL" | tr -d '\r' | LC_ALL=C sort; }
counts_mongo() { "$@" sh -c "$_COUNTS_MONGO" | tr -d '\r' | LC_ALL=C sort; }
