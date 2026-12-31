#!/bin/sh
# End-to-end check of the self-hosted stack, isolated from a real install:
# own project name, own env file, own port, own backup folder; removed at the end.
#   ./smoke.sh            (builds the image)      SMOKE_NO_BUILD=1 ./smoke.sh  (uses axar-pos:local)
set -eu
cd "$(dirname "$0")"
P=axar-smoke-$$; WORK=$(mktemp -d); ENVF=$WORK/smoke.env; BK=$WORK/backups; PORT=${SMOKE_PORT:-18000}; LPORT=${SMOKE_LAN_PORT:-18443}
mkdir -p "$BK"
rnd() { python3 -c 'import secrets;print(secrets.token_urlsafe(24))'; }
KEY=$(python3 -c 'import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')
BKEY=$(python3 -c 'import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')
OWNERPW=$(rnd); APPPW=$(rnd)
cat > "$ENVF" <<ENV
AXAR_OWNER_DB_PASSWORD=$OWNERPW
AXAR_APP_DB_PASSWORD=$APPPW
AXAR_POS_SECRET_KEY=$KEY
AXAR_BACKUP_KEY=$BKEY
AXAR_PORT=$PORT
AXAR_BACKUP_UID=$(id -u)
AXAR_BACKUP_DIR=$BK
AXAR_LAN_NAMES=localhost 127.0.0.1
AXAR_LAN_PORT=${SMOKE_LAN_PORT:-18443}
AXAR_IMAGE=axar-smoke:$$
ENV
export AXAR_COMPOSE_ARGS="-p $P --env-file $ENVF" AXAR_BACKUP_DIR="$BK" AXAR_IMAGE="axar-smoke:$$"
dc() { docker compose $AXAR_COMPOSE_ARGS "$@"; }
pass=0; fail=0
ok()  { pass=$((pass+1)); echo "PASS $1"; }
bad() { fail=$((fail+1)); echo "FAIL $1"; }
cleanup() { dc --profile tools --profile lan down -v --remove-orphans >/dev/null 2>&1 || true; docker image rm -f "axar-smoke:$$" axar-smoke:previous "axar-smoke-new:$$" "axar-smoke-bad:$$" "axar-smoke-old:$$" "axar-smoke-keep:$$" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT

if [ -z "${SMOKE_NO_BUILD:-}" ]; then dc build app; else docker image tag axar-pos:local "$AXAR_IMAGE"; fi
dc up -d --no-build --wait --wait-timeout 120 db app

# 1 health
code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/health" || true)
[ "$code" = 200 ] && ok "health 200" || bad "health returned $code"

# 2 port bound to loopback only
b=$(dc port app 8000); case "$b" in 127.0.0.1:*) ok "app port bound to $b";; *) bad "app port bound to $b";; esac

# 3 request role is not superuser, cannot bypass RLS, does not own the tables
r=$(dc exec -T -e PGPASSWORD="$APPPW" db psql -h 127.0.0.1 -U axar_app -d axar -tAc \
  "select rolsuper::text||rolbypassrls::text||(select count(*) from pg_tables where schemaname='public' and tableowner=current_user) from pg_roles where rolname=current_user")
[ "$r" = "falsefalse0" ] && ok "axar_app: no superuser, no BYPASSRLS, owns 0 tables" || bad "axar_app privileges: $r"

# 4 migrations ran to the single head
n=$(dc exec -T db psql -U axar_owner -d axar -tAc "select count(*) from alembic_version")
[ "$n" = 1 ] && ok "alembic at one head ($(dc exec -T db psql -U axar_owner -d axar -tAc 'select version_num from alembic_version'))" || bad "alembic_version rows: $n"

# 5 pilot profile refuses an unsafe configuration (owner connection == app connection)
APPURL="postgresql+psycopg://axar_app:$APPPW@db:5432/axar"
if dc run --rm --no-deps -e AXAR_POS_ADMIN_DATABASE_URL="$APPURL" app \
     python -c "from axar_pos.api import create_app; create_app()" >"$WORK/neg.log" 2>&1; then
  bad "pilot started with owner==app connection"
else grep -q "refusing to start the pilot profile" "$WORK/neg.log" && ok "pilot refuses owner==app connection" || bad "unexpected failure: $(tail -1 "$WORK/neg.log")"; fi

# 6 owner bootstrap (non-interactive), then data survives a full stop/start
dc run --rm --no-deps -e AXAR_POS_BOOTSTRAP_PASSWORD="smoke-$(rnd)" -e AXAR_POS_BOOTSTRAP_PIN=4826 app \
  python -m axar_pos.cli bootstrap --tenant smoke --tenant-name "Smoke OÜ" --owner-name Omanik --login omanik >/dev/null 2>&1 \
  && ok "owner bootstrap" || bad "owner bootstrap"
dc down >/dev/null 2>&1; dc up -d --no-build --wait --wait-timeout 120 db app
s=$(dc exec -T db psql -U axar_owner -d axar -tAc "select count(*) from tenants where id='smoke'")
[ "$s" = 1 ] && ok "data persists across down/up" || bad "tenant rows after restart: $s"

# 7 backup + restore drill (scratch database, table-by-table compare)
./backup.sh >"$WORK/bk.log" 2>&1 && ls "$BK"/*.dump.sha256 >/dev/null 2>&1 && ok "backup written with checksum" || bad "backup: $(tail -2 "$WORK/bk.log")"
./backup.sh drill >"$WORK/drill.log" 2>&1 && grep -q "restore drill OK" "$WORK/drill.log" && ok "restore drill OK" || bad "drill: $(tail -3 "$WORK/drill.log")"

# the backup is encrypted, only its owner can read the files, and without the key it does not open
f=$(ls -1 "$BK"/*.dump | head -1)
[ "$(head -c 7 "$f")" = AXARBK1 ] && [ "$(head -c 7 "$f.manifest.json")" = AXARBK1 ] && ! grep -aqE 'PGDMP|Smoke' "$f" "$f.manifest.json" \
  && ok "backup and manifest are encrypted" || bad "the backup is readable without the key"
m=$(stat -c %a "$f" "$f.sha256" "$f.manifest.json" | sort -u)
[ "$m" = 600 ] && ok "backup files are mode 600" || bad "backup file modes: $m"
if dc --profile tools run --rm -e AXAR_POS_BACKUP_KEY= backup verify --dump "/backups/$(basename "$f")" >"$WORK/nokey.log" 2>&1; then bad "the backup opened without the key"
else grep -q "is encrypted; set" "$WORK/nokey.log" && ok "without the key the backup does not open" || bad "no key: $(tail -1 "$WORK/nokey.log")"; fi

# update.sh: a running version from before encrypted backups is not updated while a key is set
printf 'FROM %s\nUSER root\nRUN sed -i "s/MAGIC/OLDER/g" /app/axar_pos/backup.py\nUSER axar\n' "$AXAR_IMAGE" | docker build -q -t "axar-smoke-old:$$" - >/dev/null
docker image tag "$AXAR_IMAGE" "axar-smoke-keep:$$"; docker image tag "axar-smoke-old:$$" "$AXAR_IMAGE"
dc up -d --no-build --wait --wait-timeout 120 app >/dev/null 2>&1
n=$(ls -1 "$BK"/*.dump | wc -l); c=$(dc ps -q app)
if AXAR_UPDATE_IMAGE="axar-smoke-keep:$$" ./update.sh >"$WORK/older.log" 2>&1; then bad "updated although going back was impossible"
elif grep -q "Nothing was changed" "$WORK/older.log" && [ "$(dc ps -q app)" = "$c" ] && [ "$(ls -1 "$BK"/*.dump | wc -l)" = "$n" ]
then ok "update refuses while the old version could not open the backup"; else bad "older version: $(tail -3 "$WORK/older.log")"; fi
docker image tag "axar-smoke-keep:$$" "$AXAR_IMAGE"
dc up -d --no-build --wait --wait-timeout 120 app >/dev/null 2>&1

# update.sh: a good version comes in and the data stays; a bad one, which also spoils data, goes out again
label() { docker inspect --format '{{index .Config.Labels "axar.smoke"}}' "$(dc ps -q app)"; }
tenant() { dc exec -T db psql -U axar_owner -d axar -tAc "select name from tenants where id='smoke'"; }
health() { curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/health" || true; }
printf 'FROM %s\nLABEL axar.smoke=new\n' "$AXAR_IMAGE" | docker build -q -t "axar-smoke-new:$$" - >/dev/null
if AXAR_UPDATE_IMAGE="axar-smoke-new:$$" ./update.sh >"$WORK/up.log" 2>&1 && [ "$(label)" = new ] && [ "$(tenant)" = "Smoke OÜ" ] && [ "$(health)" = 200 ]
then ok "update: the new version runs, the data is there"; else bad "update: $(tail -3 "$WORK/up.log")"; fi
cat > "$WORK/bad.py" <<'PY'
import os
from sqlalchemy import create_engine, text
with create_engine(os.environ["AXAR_POS_ADMIN_DATABASE_URL"]).begin() as c:
    c.execute(text("UPDATE tenants SET name = 'spoiled' WHERE id = 'smoke'"))
raise SystemExit("this version is broken")
PY
printf 'FROM %s\nLABEL axar.smoke=bad\nCOPY bad.py /app/bad.py\nCMD ["python", "/app/bad.py"]\n' "axar-smoke-new:$$" > "$WORK/Dockerfile.bad"
docker build -q -t "axar-smoke-bad:$$" -f "$WORK/Dockerfile.bad" "$WORK" >/dev/null
if AXAR_WAIT=45 AXAR_UPDATE_IMAGE="axar-smoke-bad:$$" ./update.sh >"$WORK/bad.log" 2>&1; then bad "a broken version was reported as updated"
elif [ "$(label)" = new ] && [ "$(tenant)" = "Smoke OÜ" ] && [ "$(health)" = 200 ]; then ok "broken update: the old version and its data are back"
else bad "broken update: label=$(label) tenant=$(tenant) health=$(health) $(tail -3 "$WORK/bad.log")"; fi
k=$(dc exec -T db psql -U axar_owner -d postgres -tAc "select count(*) from pg_database where datname like 'axar_before_%'")
[ "$k" = 1 ] && ok "the replaced database is kept" || bad "kept databases: $k"

# 9 on-site HTTPS (Caddy internal CA): trusted with the exported root, refused without it
dc --profile lan up -d --no-build caddy-lan >/dev/null 2>&1
code=000; i=0
while [ $i -lt 30 ]; do
  if AXAR_COMPOSE_ARGS="$AXAR_COMPOSE_ARGS" ./lan-cert.sh >/dev/null 2>&1 && [ -s axar-kohtvork-root.crt ]; then
    code=$(curl -s -o /dev/null -w '%{http_code}' --cacert axar-kohtvork-root.crt "https://localhost:$LPORT/health" || true)
    [ "$code" = 200 ] && break
  fi
  i=$((i+1)); sleep 2
done
[ "$code" = 200 ] && ok "LAN HTTPS /health 200 with the exported root certificate" || bad "LAN HTTPS returned $code"
if curl -s -o /dev/null "https://localhost:$LPORT/health" 2>/dev/null; then bad "LAN HTTPS trusted without the root certificate"
else ok "LAN HTTPS untrusted without the root certificate"; fi

# while AXAR does not answer, Caddy logs each failed request: without the till's token and what was searched for (F209)
dc stop app >/dev/null 2>&1; TOK=$(rnd)
code=$(curl -sk -o /dev/null -w '%{http_code}' -H "X-Device-Token: $TOK" "https://localhost:$LPORT/api/v1/admin/search?q=Maasikas" || true)
dc logs --no-color caddy-lan >"$WORK/caddy-lan.log" 2>&1
dc run --rm --no-deps -T -e AXAR_SITES=http://localhost:8080 -e TOK="$TOK" caddy sh -c 'caddy run --config /etc/caddy/Caddyfile & sleep 3
  wget -q -O /dev/null --header "X-Device-Token: $TOK" "http://localhost:8080/api/v1/admin/search?q=Maasikas"; sleep 1; kill $!' >"$WORK/caddy.log" 2>&1 || true
docker volume rm "${P}_caddydata" >/dev/null 2>&1 || true      # its profile is not in cleanup
for w in caddy-lan caddy; do
  if ! grep http.log.error "$WORK/$w.log" | grep -q '"uri":"/api/v1/admin/search"'; then bad "$w: the failed request is not in the log ($code): $(tail -2 "$WORK/$w.log")"
  elif grep -qF -e "$TOK" -e Maasikas "$WORK/$w.log"; then bad "$w: the log holds the till's token or the search"
  else ok "$w: a failed request is logged without the token and the search"; fi
done
dc up -d --no-build --wait --wait-timeout 120 app >/dev/null 2>&1
rm -f axar-kohtvork-root.crt

# 8 no secret appears in any container log
if dc logs --no-color 2>&1 | grep -qF -e "$KEY" -e "$BKEY" -e "$OWNERPW" -e "$APPPW"; then bad "a secret appears in logs"; else ok "no secret in logs"; fi

# a row the database refuses is not copied into its log (F208)
if dc exec -T db psql -U axar_owner -d axar -c "insert into tenants (id, name) values ('Mari Maasikas', null)" >/dev/null 2>&1; then
  bad "the incomplete row was accepted"
elif ! dc logs --no-color db 2>&1 | grep -q 'null value in column "name"'; then bad "the refusal is not in the database log"
elif dc logs --no-color db 2>&1 | grep -q 'Failing row contains'; then bad "the database log holds the refused row"
else ok "a refused row is not in the database log"; fi
# 19 the image holds the libraries of requirements.lock, these versions and no others
cat > "$WORK/libs.py" <<'PY'
import re
from importlib.metadata import distributions
def name(raw): return re.sub(r"[-_.]+", "-", raw).lower()
lock = dict(re.findall(r"^([A-Za-z0-9._-]+)==([^\s;\\]+)", open("requirements.lock").read(), re.M))
lock = {name(k): v for k, v in lock.items()}
have = {name(d.metadata["Name"]): d.version for d in distributions()}
tools = {"pip", "setuptools", "wheel"}                      # come with the Python image itself
wrong = {k: (v, lock.get(k)) for k, v in have.items() if k not in tools and lock.get(k) != v}
missing = sorted(set(lock) - set(have))
print("wrong:", wrong, "missing:", missing) if wrong or missing or not lock else print("libraries as locked:", len(lock))
PY
r=$(dc run --rm --no-deps -T app python - < "$WORK/libs.py" 2>/dev/null || true)
case "$r" in "libraries as locked:"*) ok "$r";; *) bad "libraries: $r";; esac

echo "smoke: $pass passed, $fail failed"
[ "$fail" = 0 ]
