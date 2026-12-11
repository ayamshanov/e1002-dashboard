#!/usr/bin/env bash
# Deploys the server to Dokploy: tests → zip → upload (source type "drop") → wait for the build → check /healthz → layout check.
#
# Required environment variables:
#   DOKPLOY_URL      panel address, e.g. https://dokploy.example.com   (no trailing slash)
#   DOKPLOY_KEY      API key (Dokploy → Settings → Profile → API/CLI)
#   DOKPLOY_APP_ID   application id (application.all, or the application's URL in the panel)
#   SERVICE_URL      public address of the service to check, e.g. https://e1002.example.com
# Optional: SKIP_TESTS=1 skips the fast tests; CHECK_DEVICE=<id> device for the layout check (default demo);
#           PYTHON=<path> interpreter with Playwright (default server/.venv/bin/python).
set -euo pipefail
cd "$(dirname "$0")/.."

: "${DOKPLOY_URL:?}" "${DOKPLOY_KEY:?}" "${DOKPLOY_APP_ID:?}" "${SERVICE_URL:?}"
URL="${DOKPLOY_URL%/}"

if [ "${SKIP_TESTS:-}" != "1" ]; then
  echo "▶ fast tests"; make test-fast
fi

ZIP="$(mktemp -t e1002-server).zip"
trap 'rm -f "$ZIP"' EXIT
(cd server && zip -qr "$ZIP" Dockerfile requirements.txt .dockerignore .env.example app \
   -x "*/__pycache__/*" "*.pyc" ".DS_Store")
echo "▶ archive $(du -h "$ZIP" | cut -f1), uploading"
curl -fsS -m 180 -H "x-api-key: $DOKPLOY_KEY" -X POST "$URL/api/application.dropDeployment" \
     -F "applicationId=$DOKPLOY_APP_ID" -F "zip=@$ZIP" >/dev/null

echo "▶ waiting for the build"
sleep 20
for _ in $(seq 1 60); do
  st=$(curl -fsS -m 15 -H "x-api-key: $DOKPLOY_KEY" "$URL/api/application.one?applicationId=$DOKPLOY_APP_ID" \
       | python3 -c 'import sys,json; print(json.load(sys.stdin).get("applicationStatus"))')
  [ "$st" = "done" ] && break
  [ "$st" = "error" ] && { echo "✗ the build failed; see the deployment logs in Dokploy"; exit 1; }
  sleep 10
done
[ "$st" = "done" ] || { echo "✗ timed out waiting for the build"; exit 1; }

echo "▶ checking the service"
for _ in $(seq 1 12); do
  curl -fsS -m 10 "$SERVICE_URL/healthz" >/dev/null 2>&1 && { echo "✓ $SERVICE_URL/healthz ok"; break; } || sleep 5
done
curl -fsS -m 10 "$SERVICE_URL/healthz" >/dev/null
echo "▶ layout check on live data (device ${CHECK_DEVICE:-demo})"
if (cd server && "${PYTHON:-.venv/bin/python}" tools/check_layout.py "$SERVICE_URL" "${CHECK_DEVICE:-demo}" "" >/tmp/e1002-layout.txt 2>&1); then
  echo "✓ layout: every page fits 800×480"
else
  grep -v " ok" /tmp/e1002-layout.txt | head -5; echo "✗ layout: something leaves the screen"; exit 1
fi
