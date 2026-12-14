#!/usr/bin/env bash
# Smoke check of a deployed web environment (run from web/): the page loads, sign-in is configured (/api/me,
# signed out: 401 with "configured":true), and a question without a session is refused (401). Usage: bash ../scripts/web_smoke.sh <environment>
set -euo pipefail
env="$1"
url=$(aws amplifygen3 env get -e "$env" | awk '$1 == "URL:" {print $2}')
[ -n "$url" ] && [ "$url" != "-" ] || { echo "no URL for environment $env"; exit 1; }
body=$(mktemp)
check() {  # expected-status expected-body-text method path [request-body]
  local got
  for _ in 1 2 3 4 5 6; do  # a new deployment can take a few seconds to reach every edge location
    got=$(curl -s -o "$body" -w '%{http_code}' -X "$3" -H 'Content-Type: application/json' ${5:+-d "$5"} "$url$4")
    [ "$got" = "$1" ] && grep -qF -- "$2" "$body" && { echo "ok $3 $4 -> $got"; return 0; }
    sleep 5
  done
  echo "FAIL $3 $url$4: expected $1 with '$2', got $got: $(head -c 200 "$body")"; return 1
}
check 200 "SCARA Run Copilot" GET /
check 401 '"configured":true' GET /api/me
check 401 "please sign in" POST /api/ask '{"question":"smoke"}'
echo "$env ok: $url"
