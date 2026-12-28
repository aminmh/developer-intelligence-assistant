#!/usr/bin/env bash
# Start what only the installer adds to the Web stack: the HTTPS proxy and the optional services it was asked for.
# Without them `just up` leaves the installed app unreachable. Does nothing on a checkout that was not installed.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
choices="$root/.install/choices.json"
override="$root/web/docker-compose.override.yml"
[[ -f "$choices" ]] && grep -q '^  local-https:' "$override" 2>/dev/null || exit 0

read -ra optional <<<"$(python3 -c 'import json,sys; print(*json.load(open(sys.argv[1])).get("optional", []))' "$choices")"
profiles=(--profile local-auth)
for name in ${optional[@]+"${optional[@]}"}; do profiles+=(--profile "$name"); done

docker compose --project-directory "$root/web" "${profiles[@]}" up -d local-https ${optional[@]+"${optional[@]}"}
