#!/usr/bin/env bash
# Uploads your photo-frame collections and personal photos to your server. The folder is not part of the repository.
#   SERVICE_URL=https://e1002.example.com API_TOKEN=… ./scripts/upload-content.sh [folder=private-content]
set -euo pipefail
: "${SERVICE_URL:?}" "${API_TOKEN:?}"
DIR="${1:-$(dirname "$0")/../private-content}"
URL="${SERVICE_URL%/}"
send() { # $1 = API path, $2 = file
  local name enc code
  name="$(basename "$2")"
  enc="$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1]))' "$name")"
  code="$(curl -sS -m 120 -o /dev/null -w '%{http_code}' -X PUT -H "X-Token: $API_TOKEN" --data-binary @"$2" "$URL/api/$1/$enc")"
  echo "$code $1/$name"
  [ "$code" = 200 ]
}
shopt -s nullglob nocaseglob
for f in "$DIR"/*.yaml; do send content "$f"; done
for f in "$DIR"/photos/*.{jpg,jpeg,png,webp}; do send photos "$f"; done
