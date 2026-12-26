#!/usr/bin/env bash
# Succeeds when this install is a public server (.archcore/installation/public-server-mode.spec.md). Recipes that
# start host helpers ask first: those listen on every interface without a login, so a public server never runs them.
grep -Eq '^[[:space:]]*APP_DEPLOYMENT_MODE[[:space:]]*=[[:space:]]*["'\'']?production' "$(dirname "${BASH_SOURCE[0]}")/../api/.env" 2>/dev/null
