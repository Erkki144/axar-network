#!/bin/sh
# ./restore.sh backups/axar-YYYY-MM-DD-HHMMSS.dump
# Puts one backup in place of the current data and starts AXAR again. The current database is not
# deleted: it stays on the server as axar_before_<time>. If the backup cannot be restored, or is not
# table by table what was backed up, the current database is put back.
#   AXAR_PLAIN_BACKUP=1 ./restore.sh ...   takes a backup from before AXAR_BACKUP_KEY was set
set -eu
cd "$(dirname "$0")"
dc() { docker compose ${AXAR_COMPOSE_ARGS:-} --profile tools "$@"; }
BK=${AXAR_BACKUP_DIR:-backups}
[ $# = 1 ] || { echo "usage: ./restore.sh backups/<file>.dump" >&2; exit 2; }
name=$(basename "$1")
[ -f "$BK/$name" ] || { echo "no such backup: $BK/$name" >&2; exit 2; }
admin() { dc exec -T db psql -q -v ON_ERROR_STOP=1 -U axar_owner -d postgres "$@" >/dev/null; }
leave() { admin -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'axar' AND pid <> pg_backend_pid()"; }
start() { dc up -d --no-build --wait --wait-timeout "${AXAR_WAIT:-120}" app; }
kept="axar_before_$(date +%Y%m%d_%H%M%S)"

dc up -d --no-build --wait --wait-timeout "${AXAR_WAIT:-120}" db
dc stop app
leave
admin -c "ALTER DATABASE axar RENAME TO $kept" -c "CREATE DATABASE axar" -c "GRANT CONNECT ON DATABASE axar TO axar_app"
plain=${AXAR_PLAIN_BACKUP:+--allow-plain}
if dc run --rm backup restore --dump "/backups/$name" $plain && dc run --rm backup verify --dump "/backups/$name" $plain; then
  start
  echo "restored: $name. The data of before is kept as the database $kept."
  exit 0
fi
echo "the backup could not be restored; putting the current data back" >&2
leave
admin -c "DROP DATABASE axar" -c "ALTER DATABASE $kept RENAME TO axar"      # only the copy made above goes
start
exit 1
