#!/bin/sh
# Copies the on-site certificate authority's ROOT certificate (public, not secret)
# to ./axar-kohtvork-root.crt. Install it once on every till/office device as a
# trusted root; after that https://<AXAR_LAN_NAMES> opens without warnings.
set -eu
cd "$(dirname "$0")"
docker compose ${AXAR_COMPOSE_ARGS:-} --profile lan exec -T caddy-lan \
  cat /data/caddy/pki/authorities/local/root.crt > axar-kohtvork-root.crt
echo "wrote $(pwd)/axar-kohtvork-root.crt"
