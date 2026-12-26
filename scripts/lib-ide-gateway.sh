# Checks both tunnel scripts share. Source it; it needs curl.

# The permission bits of a file, on Linux (GNU stat) and macOS (BSD stat).
file_mode() { stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1"; }

# Only ever publish the gateway: it is what keeps everything except the IDE API private.
require_ide_gateway() {
  local port="$1" status
  if ! curl -fsS --max-time 3 -o /dev/null "http://127.0.0.1:$port/healthz" 2>/dev/null; then
    echo "No IDE gateway answers on 127.0.0.1:$port. Start it first: just ide-gateway $port" >&2
    return 2
  fi
  status="$(curl -s --max-time 3 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/api/config" || true)"
  if [[ "$status" != 404 ]]; then
    echo "127.0.0.1:$port serves more than the IDE API (/api/config answered ${status:-nothing}); refusing to publish it." >&2
    return 2
  fi
}
