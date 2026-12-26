#!/usr/bin/env bash
# Publish the IDE gateway through your own named Cloudflare tunnel, at an address that never changes.
# Decision: .archcore/frontend-assist/only-the-ide-api-is-exposed-through-a-gateway.adr.md
# Setup: deploy/cloudflare/tunnel.env.example.
#
# The tunnel must be managed from this computer (cloudflared tunnel create). A tunnel managed in Cloudflare's
# dashboard decides there which ports it publishes, so this script could not promise that only the gateway is.
# Reads CLOUDFLARE_TUNNEL, CLOUDFLARE_HOSTNAME and CLOUDFLARE_PROTOCOL (default auto) from the environment or from
# deploy/cloudflare/tunnel.env. Usage: ide-tunnel-cloudflare.sh [GATEWAY_PORT]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT_DIR/scripts/lib-ide-gateway.sh"
gateway_port="${1:-3080}"
env_file="$ROOT_DIR/deploy/cloudflare/tunnel.env"
if [[ -f "$env_file" ]]; then set -a; source "$env_file"; set +a; fi
: "${CLOUDFLARE_TUNNEL:?Set CLOUDFLARE_TUNNEL (the name you gave cloudflared tunnel create) in deploy/cloudflare/tunnel.env.}"
: "${CLOUDFLARE_HOSTNAME:?Set CLOUDFLARE_HOSTNAME (the public name, e.g. dia.example.com) in deploy/cloudflare/tunnel.env.}"
protocol="${CLOUDFLARE_PROTOCOL:-auto}"
[[ "$gateway_port" =~ ^[0-9]+$ ]] || { echo 'The port must be a number.' >&2; exit 2; }
[[ "$CLOUDFLARE_TUNNEL" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && "$CLOUDFLARE_HOSTNAME" =~ ^[A-Za-z0-9.-]+$ ]] \
  || { echo 'Invalid CLOUDFLARE_TUNNEL or CLOUDFLARE_HOSTNAME.' >&2; exit 2; }
[[ "$protocol" =~ ^(auto|http2|quic)$ ]] || { echo 'CLOUDFLARE_PROTOCOL must be auto, http2 or quic.' >&2; exit 2; }
command -v cloudflared >/dev/null || { echo 'cloudflared is not installed (brew install cloudflared, or see developers.cloudflare.com).' >&2; exit 2; }

require_ide_gateway "$gateway_port" || exit 2

config="$(mktemp -t cloudflared-dia.XXXXXX)"
trap 'rm -f "$config"' EXIT
cat > "$config" <<YAML
ingress:
  - hostname: $CLOUDFLARE_HOSTNAME
    service: http://127.0.0.1:$gateway_port
  - service: http_status:404
YAML
echo "Publishing the IDE gateway (127.0.0.1:$gateway_port) at https://$CLOUDFLARE_HOSTNAME through the tunnel $CLOUDFLARE_TUNNEL"
echo "Point the extension's developerAssistant.serverUrl at https://$CLOUDFLARE_HOSTNAME. Stop with Ctrl-C."
cloudflared tunnel --config "$config" --protocol "$protocol" run "$CLOUDFLARE_TUNNEL"
