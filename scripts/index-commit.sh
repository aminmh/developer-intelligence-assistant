#!/usr/bin/env bash
# Index a checkout's committed HEAD at once (any language), with who committed it and on which branch.
# Run by the Git hooks that `just install-index-hook` writes; safe to run by hand. Never prompts.
#
# Usage: index-commit.sh --project-path PATH --project-id ID
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
project_path=''
project_id=''
while [[ $# -gt 0 ]]; do
  case "$1" in
    --project-path) project_path="${2:?}"; shift 2 ;;
    --project-id) project_id="${2:?}"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
[[ -n "$project_path" && -n "$project_id" ]] || { echo 'Usage: index-commit.sh --project-path PATH --project-id ID' >&2; exit 2; }

# Git exports these to hooks; they would point the commands below at the wrong repository in worktrees.
unset GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE GIT_PREFIX

log() { printf '%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*"; }

repo_root="$(git -C "$project_path" rev-parse --show-toplevel)"
commit_sha="$(git -C "$repo_root" rev-parse --verify HEAD)"
[[ "$commit_sha" =~ ^([0-9a-f]{40}|[0-9a-f]{64})$ ]] || { log "Not a full commit: $commit_sha"; exit 2; }

# One upload at a time per checkout; a later commit waits for the earlier one (up to 10 minutes).
lock="$(git -C "$repo_root" rev-parse --absolute-git-dir)/developer-assistant-index.lock"
for _ in $(seq 1 600); do
  mkdir "$lock" 2>/dev/null && break
  sleep 1
done
[[ -d "$lock" ]] || { log 'Another index run is still holding the lock; skipping.'; exit 1; }
trap 'rmdir "$lock" 2>/dev/null || true' EXIT

log "Indexing $project_id at $commit_sha"
if ! (cd "$ROOT_DIR/api" && docker compose ps --status running --services 2>/dev/null | grep -qx python-api); then
  log 'The local API is not running (start it with `just up-dev`); this commit was not indexed.'
  exit 1
fi
status="$(bash "$ROOT_DIR/scripts/ensure-local-api-credentials.sh" "$project_id" --status)" || exit 1
if [[ "$status" != ready ]]; then
  log "No upload credential for '$project_id'. Run: just install-index-hook $repo_root $project_id --configure-credentials"
  exit 1
fi

commit_meta="$(python3 "$ROOT_DIR/scripts/commit-meta.py" "$repo_root")" || commit_meta=''
git -C "$repo_root" archive --format=tar "$commit_sha" \
  | python3 "$ROOT_DIR/scripts/package-git-source-zip.py" \
  | (cd "$ROOT_DIR/api" && docker compose exec -T -e COMMIT_META="$commit_meta" python-api \
      python -c "$(cat "$ROOT_DIR/scripts/upload-php-source-snapshot.py")" "$project_id" "$commit_sha" --index-now --no-wait)
# Indexing continues in the API; the hook does not wait for it.
log 'Uploaded; indexing continues in Developer Assistant.'
