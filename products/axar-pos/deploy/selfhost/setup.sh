#!/bin/sh
# Writes .env with fresh random secrets. Refuses to overwrite an existing one
# (losing AXAR_POS_SECRET_KEY makes stored secrets unreadable).
set -eu
cd "$(dirname "$0")"
if [ -e .env ]; then echo ".env already exists; not overwriting" >&2; exit 1; fi
rnd() { python3 -c 'import secrets;print(secrets.token_urlsafe(32))'; }
key() { python3 -c 'import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'; }
umask 077
cat > .env <<ENV
AXAR_OWNER_DB_PASSWORD=$(rnd)
AXAR_APP_DB_PASSWORD=$(rnd)
AXAR_POS_SECRET_KEY=$(key)
# Backups are encrypted with this key. Without it they can not be opened by anyone.
AXAR_BACKUP_KEY=$(key)
AXAR_POS_TIMEZONE=Europe/Tallinn
AXAR_PORT=8000
AXAR_BACKUP_UID=$(id -u)
# On-site computer (recommended): names/IP the tills use, then: docker compose --profile lan up -d
# AXAR_LAN_NAMES=axar.lan 192.168.1.10
# AXAR_DOMAIN=kassa.example.ee   (only for: docker compose --profile public up -d)
ENV
mkdir -p backups
echo "wrote $(pwd)/.env (mode 600)."
echo "Keep a copy of .env offline and APART from the backups: without it the backups can not be opened,"
echo "and next to them it opens them for anyone."
