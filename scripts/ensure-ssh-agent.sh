#!/usr/bin/env bash
# The containers mount the app's SSH agent socket. When it is missing, Docker creates an empty folder in its place
# and the API container cannot start. macOS containers use Docker's own agent socket instead.
set -euo pipefail
[[ "$(uname -s)" == Darwin ]] && exit 0

socket="$HOME/.local/state/devassistant/runtime-host/ssh-agent.sock"
status=0
SSH_AUTH_SOCK="$socket" ssh-add -l >/dev/null 2>&1 || status=$?
[[ "$status" == 2 ]] || exit 0  # 0: an agent with keys, 1: an agent without; 2: no agent answers

mkdir -p "$(dirname "$socket")"
chmod 700 "$(dirname "$socket")"
if [[ -d "$socket" ]]; then rmdir "$socket"; else rm -f "$socket"; fi
ssh-agent -a "$socket" >/dev/null
echo "==> Started the app's SSH agent"
