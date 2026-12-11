#!/usr/bin/env bash
# Redeploys the server in Dokploy from the GitHub repository and checks the result:
# tests → Dokploy builds `main` (server/Dockerfile) → wait for the build → check /healthz → layout check.
#
# Normally nothing needs to be run: a push to `main` that touches server/** is deployed by the CI's last job once all
# checks pass. Use this script to redeploy by hand (for example after changing the environment) and to verify a deploy.
# It never uploads code: Dokploy always builds what is on GitHub, so push first.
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

app() {
  curl -fsS -m 20 -H "x-api-key: $DOKPLOY_KEY" "$URL/api/application.one?applicationId=$DOKPLOY_APP_ID" \
    | python3 -c "import sys, json; d = json.load(sys.stdin); $1"
}

src=$(app 'print(d.get("sourceType"))')
[ "$src" = "git" ] || [ "$src" = "github" ] || {
  echo "✗ the application's source is '$src', not the Git repository: set it in Dokploy (Provider → Git or GitHub, branch main, build path /server)"; exit 1; }

git fetch -q origin main
head=$(git rev-parse origin/main)
[ "$(git rev-parse HEAD)" = "$head" ] || echo "! local HEAD differs from origin/main: deploying origin/main ${head:0:7} (push first if that is not what you want)"

if [ "${SKIP_TESTS:-}" != "1" ]; then
  echo "▶ fast tests"; make test-fast
fi

echo "▶ deploying origin/main ${head:0:7}"
curl -fsS -m 30 -H "x-api-key: $DOKPLOY_KEY" -H 'Content-Type: application/json' -X POST "$URL/api/application.deploy" \
     -d "{\"applicationId\":\"$DOKPLOY_APP_ID\",\"title\":\"Manual deploy ${head:0:7}\"}" >/dev/null

echo "▶ waiting for the build"
sleep 20
for _ in $(seq 1 60); do
  st=$(app 'print(d.get("applicationStatus"))')
  [ "$st" = "done" ] && break
  [ "$st" = "error" ] && { echo "✗ the build failed; see the deployment logs in Dokploy"; exit 1; }
  sleep 10
done
[ "$st" = "done" ] || { echo "✗ timed out waiting for the build"; exit 1; }
built=$(app 'ds = sorted(d.get("deployments", []), key=lambda x: x["createdAt"]); print((ds[-1].get("description") or "") if ds else "")')
case "$built" in *"$head"*) echo "✓ built ${head:0:7}" ;; *) echo "! the last deployment does not name ${head:0:7}: '$built'" ;; esac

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
