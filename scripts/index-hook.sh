#!/usr/bin/env bash
# Install or remove the Git hooks that index each new commit of a checkout in the background.
# Decision: .archcore/frontend-assist/contract-change-notifications.spec.md (automatic triggers).
#
# Usage: index-hook.sh install PATH PROJECT_ID [--force] [--configure-credentials]
#        index-hook.sh uninstall PATH
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MARKER='# developer-assistant-index-hook'
HOOKS=(post-commit post-merge post-rewrite)

action="${1:-}"; repo_input="${2:-}"
[[ "$action" == install || "$action" == uninstall ]] && [[ -n "$repo_input" ]] || {
  echo 'Usage: index-hook.sh install PATH PROJECT_ID [--force] [--configure-credentials] | uninstall PATH' >&2; exit 2; }
repo_root="$(git -C "$repo_input" rev-parse --show-toplevel 2>/dev/null)" || { echo "Not a Git checkout: $repo_input" >&2; exit 2; }
hooks_dir="$(git -C "$repo_root" config core.hooksPath || true)"
if [[ -n "$hooks_dir" ]]; then
  [[ "$hooks_dir" = /* ]] || hooks_dir="$repo_root/$hooks_dir"
else
  hooks_dir="$(git -C "$repo_root" rev-parse --absolute-git-dir)/hooks"
fi

if [[ "$action" == uninstall ]]; then
  for hook in "${HOOKS[@]}"; do
    if [[ -f "$hooks_dir/$hook" ]] && grep -qF "$MARKER" "$hooks_dir/$hook"; then
      rm "$hooks_dir/$hook"; echo "Removed $hooks_dir/$hook"
    fi
  done
  exit 0
fi

project_id="${3:-}"
[[ "$project_id" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ ]] || { echo 'Give a valid project ID.' >&2; exit 2; }
force=0; configure=0
for flag in "${@:4}"; do
  case "$flag" in
    --force) force=1 ;;
    --configure-credentials) configure=1 ;;
    *) echo "Unknown option: $flag" >&2; exit 2 ;;
  esac
done

for hook in "${HOOKS[@]}"; do
  if [[ -f "$hooks_dir/$hook" ]] && ! grep -qF "$MARKER" "$hooks_dir/$hook" && [[ $force != 1 ]]; then
    echo "$hooks_dir/$hook already exists and is not ours. Pass --force to replace it." >&2
    exit 2
  fi
done
if [[ $configure == 1 ]]; then
  bash "$ROOT_DIR/scripts/ensure-local-api-credentials.sh" "$project_id"
fi

mkdir -p "$hooks_dir"
quote() { printf '%q' "$1"; }
for hook in "${HOOKS[@]}"; do
  cat > "$hooks_dir/$hook" <<HOOK
#!/bin/sh
$MARKER (installed by \`just install-index-hook\`; remove with \`just uninstall-index-hook\`)
# Indexes the new commit in the background so Developer Assistant can tell API consumers what changed.
# Set DEVELOPER_ASSISTANT_SKIP_INDEX=1 to skip one commit.
[ -n "\$DEVELOPER_ASSISTANT_SKIP_INDEX" ] && exit 0
nohup bash $(quote "$ROOT_DIR/scripts/index-commit.sh") --project-path $(quote "$repo_root") \\
  --project-id $(quote "$project_id") >>"\$(git rev-parse --absolute-git-dir)/developer-assistant-index.log" 2>&1 </dev/null &
exit 0
HOOK
  chmod +x "$hooks_dir/$hook"
done
echo "Installed ${HOOKS[*]} in $hooks_dir for project '$project_id'."
echo "Each commit is indexed in the background; progress goes to $(git -C "$repo_root" rev-parse --absolute-git-dir)/developer-assistant-index.log"
