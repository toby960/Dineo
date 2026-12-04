#!/usr/bin/env bash
# Restore a scripts/backup_db.sh archive into a NEW (or explicitly replaced) database.
#
# Usage:
#   scripts/restore_db.sh -f BACKUP.dump -d TARGET_DB [--force] [--verify]
#
#   --force    drop TARGET_DB first if it exists (never the default; refuse otherwise)
#   --verify   compare per-table row counts and alembic heads with BACKUP.dump.manifest
#              and the sha256 of the archive with BACKUP.dump.sha256
#
# The restore runs in a single transaction (--single-transaction --exit-on-error): it either
# completes or leaves an empty database, never a half-restored one. ANALYZE runs afterwards so
# the planner has statistics before traffic is pointed at the restored database.
#
# Connection and SMARTSERVE_PG_CONTAINER: same as scripts/backup_db.sh.
set -euo pipefail

FILE="" DB="" FORCE=0 VERIFY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    -f) FILE="$2"; shift 2 ;;
    -d) DB="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --verify) VERIFY=1; shift ;;
    *) sed -n '2,16p' "$0"; exit 2 ;;
  esac
done
[[ -n "$FILE" && -n "$DB" ]] || { sed -n '2,16p' "$0"; exit 2; }
[[ -f "$FILE" ]] || { echo "no such backup: $FILE" >&2; exit 2; }
[[ "$DB" =~ ^[A-Za-z0-9_]+$ ]] || { echo "invalid database name: $DB" >&2; exit 2; }

export PGUSER="${PGUSER:-smartserve}"
export PGPASSWORD="${PGPASSWORD:-smartserve}"
CONTAINER="${SMARTSERVE_PG_CONTAINER:-}"
if [[ -z "$CONTAINER" ]]; then
  export PGHOST="${PGHOST:-localhost}" PGPORT="${PGPORT:-55432}"
fi
pg() {
  if [[ -n "$CONTAINER" ]]; then
    docker exec -i -e PGUSER -e PGPASSWORD "$CONTAINER" "$@"
  else
    "$@"
  fi
}

if [[ $VERIFY -eq 1 && -f "$FILE.sha256" ]]; then
  expected=$(awk '{print $1}' "$FILE.sha256")
  if command -v shasum >/dev/null; then actual=$(shasum -a 256 "$FILE" | awk '{print $1}'); else actual=$(sha256sum "$FILE" | awk '{print $1}'); fi
  [[ "$expected" == "$actual" ]] || { echo "checksum mismatch for $FILE" >&2; exit 4; }
fi

exists=$(pg psql -X -At -d postgres -c "select 1 from pg_database where datname = '$DB'" < /dev/null)
if [[ "$exists" == "1" ]]; then
  if [[ $FORCE -ne 1 ]]; then
    echo "database $DB exists; refusing to overwrite without --force" >&2
    exit 5
  fi
  pg psql -X -q -d postgres -c "drop database \"$DB\" with (force)" < /dev/null
fi

start=$(date +%s)
pg psql -X -q -d postgres -c "create database \"$DB\"" < /dev/null
pg pg_restore -d "$DB" --no-owner --no-privileges --single-transaction --exit-on-error < "$FILE"
pg psql -X -q -d "$DB" -c "analyze" < /dev/null
restore_s=$(( $(date +%s) - start ))

if [[ $VERIFY -eq 1 ]]; then
  manifest="$FILE.manifest"
  [[ -f "$manifest" ]] || { echo "no manifest $manifest" >&2; exit 4; }
  actual=$(pg psql -X -At -F $'\t' -d "$DB" <<'SQL'
select 'table', table_name,
       (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', table_schema, table_name),
                                            false, true, '')))[1]::text
from information_schema.tables
where table_schema = 'public' and table_type = 'BASE TABLE'
order by table_name;
select 'alembic_head', version_num, '' from alembic_version order by 1;
SQL
)
  if ! diff <(sort "$manifest") <(echo "$actual" | sort) > /dev/null; then
    echo "verification FAILED: restored contents differ from manifest" >&2
    diff <(sort "$manifest") <(echo "$actual" | sort) >&2 || true
    exit 6
  fi
  rows=$(awk -F'\t' '$1=="table"{s+=$3} END{print s+0}' "$manifest")
  echo "verify ok: $(grep -c '^table' "$manifest") tables, $rows rows, heads match"
fi
echo "restore ok: db=$DB file=$FILE seconds=$restore_s"
