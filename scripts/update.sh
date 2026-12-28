#!/usr/bin/env bash
# Get the latest commits of the repository's default branch, rebuild, and restart every service.
# Used by `just update` and the menu's "Get update". It never moves a checkout backwards.
set -euo pipefail

# Everything is inside main: the update replaces this file while bash is reading it.
main() {
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  cd "$root"
  export PATH="$PATH:$root/.install/bin"
  log="$(mktemp)"
  pending="$(git rev-parse --git-dir)/update-pending" # an update whose rebuild or restart did not finish

  [[ -z "$(git status --porcelain --untracked-files=no)" ]] \
    || fail "This folder has uncommitted changes. Commit or undo them, then update again."

  step "Looking for the default branch" git ls-remote --symref origin HEAD
  branch="$(sed -n 's#^ref: refs/heads/\(.*\)\tHEAD$#\1#p' "$log")"
  [[ -n "$branch" ]] || fail "The remote names no default branch."
  step "Downloading $branch" git fetch origin "+refs/heads/$branch:refs/remotes/origin/$branch"

  if git merge-base --is-ancestor "origin/$branch" HEAD; then
    if [[ ! -f "$pending" ]]; then
      echo "Already up to date: this checkout has everything in $branch."
      return
    fi
  elif git merge-base --is-ancestor HEAD "origin/$branch"; then
    touch "$pending"
    step "Updating to $branch" apply "$branch"
  else
    fail "This checkout has commits that $branch does not have, so it was left as it is."
  fi

  web=up
  if docker ps --format '{{.Names}}' | grep -qx web-dev; then web=up-dev; fi
  # An installation's generated files can change with the code; writing them again keeps every password and choice.
  if [[ -f .install/choices.json && -x .install/venv/bin/python ]]; then
    step "Applying the configuration" .install/venv/bin/python scripts/installer/cli.py configuration
  fi
  # Built while the app still runs, so that it is down only for the restart, and a failed build changes nothing.
  step "Building the API (this can take several minutes)" \
    docker compose --project-directory api --profile runtime --profile runtime-local build
  if [[ "$web" == up-dev ]]; then
    step "Building the Web app" make -C web dev-build
  else
    step "Building the Web app" make -C web build
  fi
  step "Stopping the services" just down
  step "Starting the services" just "$web"
  rm -f "$pending"
  echo "Update finished: $(git log -1 --format='%h %s')"
}

apply() {
  if git show-ref --verify --quiet "refs/heads/$1"; then
    git switch "$1" && git merge --ff-only "origin/$1"
  else
    git switch --create "$1" --track "origin/$1"
  fi
}

# Run one step with a loading indicator. Its output goes to the log, which is shown only when it fails.
step() {
  local title="$1" pid frame=0 frames='|/-\'
  shift
  if [[ -t 1 ]]; then
    "$@" >"$log" 2>&1 </dev/null &
    pid=$!
    while kill -0 "$pid" 2>/dev/null; do
      printf '\r%s %s' "${frames:frame++%4:1}" "$title"
      sleep 0.2
    done
    printf '\r\033[K'
    wait "$pid" || failed_step "$title"
  else
    "$@" >"$log" 2>&1 </dev/null || failed_step "$title"
  fi
  echo "✓ $title"
}

failed_step() {
  tail -n 30 "$log" >&2
  fail "Failed: $1. The full output is in $log. Run the update again after fixing it."
}

fail() {
  echo "$1" >&2
  exit 1
}

main "$@"
