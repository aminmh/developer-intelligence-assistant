#!/usr/bin/env bash
# Run scripts/installer/free_port.py on an installed checkout; do nothing on any other.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ -f "$root/.install/choices.json" && -x "$root/.install/venv/bin/python" ]] || exit 0
PYTHONDONTWRITEBYTECODE=1 exec "$root/.install/venv/bin/python" "$root/scripts/installer/free_port.py" "$1"
