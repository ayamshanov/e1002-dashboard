# Base image pinned by digest (reproducible build); the tag is kept for readability. Dependabot bumps it.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
# PLAYWRIGHT_BROWSERS_PATH: root installs Chromium into a shared directory, not root's ~/.cache, so that user app can see it.
# FORWARDED_ALLOW_IPS (read by uvicorn): the service runs behind a reverse proxy, so X-Forwarded-For/-Proto are trusted (client IP for rate limits).
#   If port 8000 is exposed without a proxy, set this to the proxy's address, otherwise clients can spoof their IP.
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data TZ=Europe/Sofia \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright FORWARDED_ALLOW_IPS=* \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 fonts-dejavu-core fonts-noto-core tzdata && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --create-home --home-dir /home/app app \
 && mkdir -p /data && chown app:app /data
# requirements.txt is a full lock (direct + transitive dependencies), see AGENTS.md
COPY requirements.txt .
RUN pip install -r requirements.txt && playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*
# Entrypoint (generated here rather than kept as a separate file: scripts/deploy-dokploy.sh uploads a fixed set of files).
# It starts as root for one reason only: to hand the /data volume to user app (older volumes were created while the
# service ran as root: database, caches, firmware, collections). chown runs only if something is owned by someone else.
# Then it drops privileges (setpriv from util-linux) and runs the service as app. Not started as root
# (docker run --user ...)? Then it just starts.
RUN printf '%s\n' \
      '#!/bin/sh' \
      'set -e' \
      'D="${DATA_DIR:-/data}"' \
      'if [ "$(id -u)" != 0 ]; then exec "$@"; fi' \
      'mkdir -p "$D"' \
      'if [ -n "$(find "$D" \( ! -user app -o ! -group app \) -print -quit)" ]; then' \
      '  echo "entrypoint: chown -R app:app $D"; chown -R app:app "$D"' \
      'fi' \
      'export HOME=/home/app' \
      'exec setpriv --reuid=app --regid=app --init-groups -- "$@"' \
      > /usr/local/bin/docker-entrypoint.sh \
 && chmod 755 /usr/local/bin/docker-entrypoint.sh && sh -n /usr/local/bin/docker-entrypoint.sh && command -v setpriv
COPY app ./app
VOLUME /data
EXPOSE 8000
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
