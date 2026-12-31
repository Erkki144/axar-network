#!/bin/sh
# ./update.sh   (after "git pull")
# Builds the new version while the old one still sells, then stops AXAR, takes a backup, and starts the
# new version (it migrates the database itself). If the new version does not come up healthy, the old
# version and the data of the backup are put back. Tills are without a server from "stopping" to the end.
#   AXAR_UPDATE_IMAGE=<image>  use a ready image instead of building one
set -eu
cd "$(dirname "$0")"
dc() { docker compose ${AXAR_COMPOSE_ARGS:-} --profile tools "$@"; }
BK=${AXAR_BACKUP_DIR:-backups}
IMG=${AXAR_IMAGE:-axar-pos:local}
PREV="${IMG%:*}:previous"
start() { dc up -d --no-build --wait --wait-timeout "${AXAR_WAIT:-120}" app; }

running=$(dc ps -q app)
[ -n "$running" ] || { echo "AXAR is not running; start it first (docker compose up -d), then update" >&2; exit 2; }
docker image tag "$(docker inspect --format '{{.Image}}' "$running")" "$PREV"
# If the update fails, the OLD version reads the backup. One from before encrypted backups could not.
if ! AXAR_IMAGE="$PREV" dc run --rm --no-deps --entrypoint python backup -c \
  'import os, sys; from axar_pos import backup; sys.exit(bool(os.environ.get("AXAR_POS_BACKUP_KEY")) and not hasattr(backup, "MAGIC"))'; then
  echo "the running version can not open encrypted backups, so a failed update could not go back." >&2
  echo "Take AXAR_BACKUP_KEY out of .env, update, then put it back. Nothing was changed." >&2; exit 2
fi
if [ -n "${AXAR_UPDATE_IMAGE:-}" ]; then docker image tag "$AXAR_UPDATE_IMAGE" "$IMG"; else dc build app; fi

echo "stopping AXAR for the backup and the update"
dc stop app                                        # nothing is sold after the backup and before the update
if ! ./backup.sh; then
  echo "no backup, no update: starting the old version again" >&2
  docker image tag "$PREV" "$IMG"; start; exit 1
fi
dump=$(ls -1t "$BK"/*.dump | head -1)
if start; then
  echo "updated. The backup of before: $dump; the old version stays as the image $PREV."
  exit 0
fi
echo "the new version did not start; putting back the old version and the data of $dump" >&2
dc logs --no-color --tail 40 app >&2 || true
docker image tag "$PREV" "$IMG"
./restore.sh "$dump"
echo "the OLD version is running again; the update was not done" >&2
exit 1
