#!/usr/bin/env bash
# Logical backup of a SmartServe PostgreSQL database (pg_dump custom format).
#
# Usage:
#   scripts/backup_db.sh [-d DBNAME] [-o OUTFILE]
#
# Produces three files:
#   OUTFILE              pg_dump -Fc archive (compressed, restorable with scripts/restore_db.sh)
#   OUTFILE.sha256       checksum of the archive
#   OUTFILE.manifest     exact row count per table + alembic heads, taken right after the dump
#                        (used by restore_db.sh --verify; under concurrent writes the counts are
#                        a lower bound check only, see docs/operations/RUNBOOK.md)
#
# Connection (libpq environment): PGHOST, PGPORT, PGUSER, PGPASSWORD (default: local dev).
# If SMARTSERVE_PG_CONTAINER is set (e.g. smartserve-pg), pg_dump/psql run inside that container
# via `docker exec`, which guarantees client and server major versions match.
# Local client tools must be the SAME OR NEWER major version than the server.
set -euo pipefail

DB="${PGDATABASE:-smartserve}"
OUT=""
while getopts "d:o:h" opt; do
  case "$opt" in
    d) DB="$OPTARG" ;;
    o) OUT="$OPTARG" ;;
    h|*) sed -n '2,20p' "$0"; exit 2 ;;
  esac
done
OUT="${OUT:-backups/${DB}_$(date -u +%Y%m%dT%H%M%SZ).dump}"
mkdir -p "$(dirname "$OUT")"

export PGUSER="${PGUSER:-smartserve}"
export PGPASSWORD="${PGPASSWORD:-smartserve}"
CONTAINER="${SMARTSERVE_PG_CONTAINER:-}"
if [[ -z "$CONTAINER" ]]; then
  export PGHOST="${PGHOST:-localhost}" PGPORT="${PGPORT:-55432}"
fi

pg() {  # run a PostgreSQL client tool locally or inside the container (feed stdin explicitly)
  if [[ -n "$CONTAINER" ]]; then
    docker exec -i -e PGUSER -e PGPASSWORD "$CONTAINER" "$@"
  else
    "$@"
  fi
}

server_major=$(pg psql -X -At -d "$DB" -c "show server_version_num" < /dev/null | cut -c1-2)
client_major=$(pg pg_dump --version < /dev/null | sed -E 's/.* ([0-9]+)(\.[0-9]+)*.*/\1/')
if (( client_major < server_major )); then
  echo "pg_dump $client_major is older than server $server_major; set SMARTSERVE_PG_CONTAINER or install newer client tools" >&2
  exit 3
fi

start=$(date +%s)
tmp="$OUT.partial"
# --no-owner/--no-privileges: restorable into any role/environment; roles are infra-managed.
pg pg_dump -d "$DB" -Fc -Z 6 --no-owner --no-privileges < /dev/null > "$tmp"
mv "$tmp" "$OUT"

pg psql -X -At -F $'\t' -d "$DB" > "$OUT.manifest" <<'SQL'
select 'table', table_name,
       (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', table_schema, table_name),
                                            false, true, '')))[1]::text
from information_schema.tables
where table_schema = 'public' and table_type = 'BASE TABLE'
order by table_name;
select 'alembic_head', version_num, '' from alembic_version order by 1;
SQL

if command -v shasum >/dev/null; then shasum -a 256 "$OUT" > "$OUT.sha256"; else sha256sum "$OUT" > "$OUT.sha256"; fi
# integrity: the archive's table of contents must be readable
pg pg_restore --list < "$OUT" > /dev/null

bytes=$(wc -c < "$OUT" | tr -d ' ')
tables=$(grep -c '^table' "$OUT.manifest" || true)
echo "backup ok: db=$DB file=$OUT bytes=$bytes tables=$tables seconds=$(( $(date +%s) - start ))"
