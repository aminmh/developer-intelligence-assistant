#!/usr/bin/env bash
# Composer for the Runtime library install.
#
# It runs in the project's own running PHP container when that has Composer and the project folder mounted: the
# app's PHP version and extensions, and none needed on this computer. Otherwise it runs on this computer.
#
# The app's own Composer scripts (cache:clear, assets:install...) are skipped: the container's cache can belong to
# another user, and on this computer they can fail or run out of memory. INDEXR_COMPOSER_HOST=1 keeps to this computer.
set -euo pipefail

subcommand=''
directory="$PWD"
arguments=()
for argument in "$@"; do
  case "$argument" in
    --working-dir=*) directory="${argument#--working-dir=}"; continue ;;
    -*) ;;
    *) [[ -n "$subcommand" ]] || subcommand="$argument" ;;
  esac
  arguments+=("$argument")
done
resolves=0
case "$subcommand" in require|update|install|remove) resolves=1 ;; esac

# The running container that has the project folder and Composer, as "<id> <path of the folder inside it>".
project_container() {
  command -v docker >/dev/null 2>&1 || return 1
  local id destination
  for id in $(docker ps -q 2>/dev/null); do
    destination="$(docker inspect --format '{{range .Mounts}}{{.Source}}|{{.Destination}}{{println}}{{end}}' "$id" 2>/dev/null \
      | awk -F'|' -v folder="$directory" '$1 == folder || $1 == "/host_mnt" folder { print $2; exit }')"
    [[ -n "$destination" ]] || continue
    docker exec "$id" sh -c 'command -v composer' >/dev/null 2>&1 || continue
    printf '%s %s\n' "$id" "$destination"
    return 0
  done
  return 1
}

if [[ "${INDEXR_COMPOSER_HOST:-0}" != 1 ]] && found="$(project_container)"; then
  id="${found%% *}"
  folder="${found#* }"
  # As the owner of the files, so that nothing in the checkout becomes root's.
  owner="$(docker exec -w "$folder" "$id" sh -c 'stat -c %u:%g vendor 2>/dev/null || stat -c %u:%g composer.json')"
  # A token kept on this computer for a private registry; passed by name, so it is not on the command line.
  if [[ -z "${COMPOSER_AUTH:-}" ]]; then
    for file in "${COMPOSER_HOME:-$HOME/.composer}/auth.json" "${XDG_CONFIG_HOME:-$HOME/.config}/composer/auth.json"; do
      [[ -f "$file" ]] && { COMPOSER_AUTH="$(cat "$file")"; export COMPOSER_AUTH; break; }
    done
  fi
  options=(--user "$owner" --workdir "$folder" --env COMPOSER_NO_INTERACTION=1)
  [[ "$owner" == 0:* ]] || options+=(--env HOME=/tmp)
  [[ -z "${COMPOSER_AUTH:-}" ]] || options+=(--env COMPOSER_AUTH)
  # ext-opentelemetry is installed by its own step, which may come after the library.
  [[ "$resolves" == 0 ]] || arguments+=(--ignore-platform-req=ext-opentelemetry --no-scripts)
  exec docker exec "${options[@]}" "$id" composer "${arguments[@]}"
fi

composer_bin="${INDEXR_COMPOSER:-composer}"
if ! command -v "$composer_bin" >/dev/null 2>&1; then
  echo "Composer was not found. Start the project's PHP container (it needs Composer in it), or install Composer on this computer." >&2
  exit 127
fi
# This computer's PHP often differs from the container's, so platform checks are skipped when resolving.
[[ "$resolves" == 0 ]] || arguments+=(--ignore-platform-reqs --no-scripts)
exec "$composer_bin" --working-dir="$directory" "${arguments[@]}"
