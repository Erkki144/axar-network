# syntax=docker/dockerfile:1
# AXAR POS on your own server. Build context: products/axar-pos
#   docker build -f deploy/selfhost/Dockerfile -t axar-pos .
# Stage 1 collects PostgreSQL 16 client tools (pg_dump/pg_restore/psql) with
# their libraries, so backups always match the server's major version.
FROM postgres:16-bookworm AS pgclient
RUN set -eu; mkdir -p /opt/pg16/bin /opt/pg16/real /opt/pg16/lib; \
    for t in pg_dump pg_restore psql; do \
      cp /usr/lib/postgresql/16/bin/$t /opt/pg16/real/; \
      ldd /usr/lib/postgresql/16/bin/$t | awk '/=> \//{print $3}' >> /tmp/libs; \
      printf '#!/bin/sh\nLD_LIBRARY_PATH=/opt/pg16/lib exec /opt/pg16/real/%s "$@"\n' "$t" > /opt/pg16/bin/$t; \
      chmod 755 /opt/pg16/bin/$t; \
    done; \
    sort -u /tmp/libs | grep -vE '/(libc|libm|libresolv|libpthread|libdl)\.so' | xargs -I{} cp -L {} /opt/pg16/lib/

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    AXAR_POS_PG_BIN=/opt/pg16/bin AXAR_POS_PROFILE=pilot
COPY --from=pgclient /opt/pg16 /opt/pg16
WORKDIR /app
# Only the exact files of the lock (F206); --only-binary: no build step that would fetch unlisted tools.
COPY requirements.lock .
# Optional: behind a TLS-inspecting company proxy pass its CA as a build secret
#   docker build --secret id=pip_ca,src=/path/ca.crt ...   (never stored in the image)
RUN --mount=type=secret,id=pip_ca,required=false \
    if [ -f /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; \
    pip install --no-compile --require-hashes --only-binary :all: -r requirements.lock
COPY alembic.ini ./
COPY axar_pos ./axar_pos
COPY scripts ./scripts
RUN useradd --system --uid 10001 --home /app axar && mkdir -p /backups && chown axar /backups
USER axar
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2).status==200 else 1)"
# keep-alive above Caddy's 2 minutes: Caddy must be the one that closes an idle connection, or a payment sent at
# that moment meets a closed one (502).
CMD ["uvicorn", "axar_pos.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-keep-alive", "130"]
