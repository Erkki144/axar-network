#!/bin/sh
# ./backup.sh          -> backups/axar-YYYY-MM-DD-HHMM.dump (+ .sha256 + .manifest.json)
# ./backup.sh drill    -> newest dump is restored into a scratch database,
#                         compared table by table, and the scratch database dropped.
set -eu
cd "$(dirname "$0")"
dc() { docker compose ${AXAR_COMPOSE_ARGS:-} --profile tools "$@"; }
BK=${AXAR_BACKUP_DIR:-backups}
psql_owner() { dc exec -T db psql -v ON_ERROR_STOP=1 -U axar_owner -d axar "$@"; }

if [ "${1:-}" = "drill" ]; then
  dump=$(ls -1t "$BK"/*.dump 2>/dev/null | head -1) || true
  [ -n "$dump" ] || { echo "no dump in $BK/" >&2; exit 1; }
  name=$(basename "$dump")
  psql_owner -c "DROP DATABASE IF EXISTS axar_drill" -c "CREATE DATABASE axar_drill"
  trap 'psql_owner -c "DROP DATABASE IF EXISTS axar_drill" >/dev/null' EXIT
  AXAR_BACKUP_DB=axar_drill dc run --rm backup restore --dump "/backups/$name"
  AXAR_BACKUP_DB=axar_drill dc run --rm backup verify --dump "/backups/$name"
  echo "restore drill OK: $name"
  exit 0
fi

name="axar-$(date +%Y-%m-%d-%H%M%S).dump"
dc run --rm backup dump --out "/backups/$name"
echo "backup written: $BK/$name"
echo "Copy backups/ to another machine or disk; a backup on the same server is not a backup. Keep .env apart from it."
