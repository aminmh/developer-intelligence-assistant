#!/usr/bin/env bash
# Publish the IDE gateway through your own frp server instead of a Cloudflare quick tunnel.
# Decision: .archcore/frontend-assist/only-the-ide-api-is-exposed-through-a-gateway.adr.md
# Server setup: deploy/frp/frps.toml.example and deploy/frp/Caddyfile.example.
#
# Reads FRP_SERVER_ADDR, FRP_SERVER_PORT (default 7000), FRP_TOKEN and FRP_DOMAIN from the environment or
# from deploy/frp/frpc.env. Usage: ide-tunnel-frp.sh [GATEWAY_PORT]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
gateway_port="${1:-3080}"
env_file="$ROOT_DIR/deploy/frp/frpc.env"
if [[ -f "$env_file" ]]; then
  if [[ "$(stat -f '%Lp' "$env_file" 2>/dev/null || stat -c '%a' "$env_file")" != 600 ]]; then
    echo "$env_file holds the frp token; make it private first: chmod 600 \"$env_file\"" >&2
    exit 2
  fi
  set -a; source "$env_file"; set +a
fi
: "${FRP_SERVER_ADDR:?Set FRP_SERVER_ADDR (your frp server) in deploy/frp/frpc.env or the environment.}"
: "${FRP_TOKEN:?Set FRP_TOKEN (the auth.token from frps.toml).}"
: "${FRP_DOMAIN:?Set FRP_DOMAIN (the public name Caddy serves, e.g. dia.example.com).}"
server_port="${FRP_SERVER_PORT:-7000}"
[[ "$gateway_port" =~ ^[0-9]+$ && "$server_port" =~ ^[0-9]+$ ]] || { echo 'Ports must be numbers.' >&2; exit 2; }
[[ "$FRP_DOMAIN" =~ ^[A-Za-z0-9.-]+$ && "$FRP_SERVER_ADDR" =~ ^[A-Za-z0-9.:-]+$ ]] || { echo 'Invalid FRP_DOMAIN or FRP_SERVER_ADDR.' >&2; exit 2; }
command -v frpc >/dev/null || { echo 'frpc is not installed (brew install frpc, or the official release from github.com/fatedier/frp).' >&2; exit 2; }

# Only ever publish the gateway: it is what keeps everything except the IDE API private.
if ! curl -fsS --max-time 3 "http://127.0.0.1:$gateway_port/healthz" >/dev/null; then
  echo "No IDE gateway answers on 127.0.0.1:$gateway_port. Start it first: just ide-gateway $gateway_port" >&2
  exit 2
fi
if curl -fsS --max-time 3 -o /dev/null "http://127.0.0.1:$gateway_port/api/config" 2>/dev/null; then
  echo "127.0.0.1:$gateway_port serves more than the IDE API; refusing to publish it." >&2
  exit 2
fi

config="$(mktemp -t frpc-dia.XXXXXX)"
chmod 600 "$config"
trap 'rm -f "$config"' EXIT
toml() { printf '"%s"' "${1//\"/\\\"}"; }
cat > "$config" <<TOML
serverAddr = $(toml "$FRP_SERVER_ADDR")
serverPort = $server_port
auth.method = "token"
auth.token = $(toml "$FRP_TOKEN")
transport.tls.enable = true
log.to = "console"

[[proxies]]
name = "developer-assistant-ide"
type = "http"
localIP = "127.0.0.1"
localPort = $gateway_port
customDomains = [$(toml "$FRP_DOMAIN")]
TOML
echo "Publishing the IDE gateway (127.0.0.1:$gateway_port) at https://$FRP_DOMAIN through $FRP_SERVER_ADDR:$server_port"
echo "Point the extension's developerAssistant.serverUrl at https://$FRP_DOMAIN. Stop with Ctrl-C."
frpc -c "$config"
