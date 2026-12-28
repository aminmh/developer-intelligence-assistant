---
title: "DIA Can Run on a Public Server for One Organization, with Connector Tokens Encrypted on the Server"
status: draft
tags:
  - "auth"
  - "installation"
  - "security"
---

## Context

The user decided on 2026-12-26 that Planning is used by the whole team on a public server. The installer excludes public hosting (@.archcore/installation/resumable-local-installer.spec.md). Four things block it today:

- @api/docker-compose.yml publishes Qdrant, Neo4j, MinIO and tusd on every interface, sets no Qdrant key, and falls back to the Neo4j password `password`.
- The installer's override (@scripts/installer/config.py) closes those ports and adds an HTTPS proxy, but binds it to 127.0.0.1, uses a local certificate, and also gives hostnames to the internal consoles.
- Connector tokens, the Git source token included, live in the desktop helper's keychain. A server without a desktop session has none, so Git sync cannot run there.
- `isAdmin` in @web/src/server/oidcAuth.ts lets the admin of any one project change settings of the whole server.

## Decision

1. DIA supports one public server for one organization. The multi-organization platform stays deferred (@.archcore/platform/organization-platform-later.plan.md).
2. Server mode is a choice of the existing installer, not a second deployment path. It reuses the generated override, proxy and secrets.
3. In server mode only the HTTPS proxy is reachable from outside. It serves the app, sign-in and uploads. Qdrant, Neo4j, MinIO and other consoles get no public address. Keycloak's administration answers on the server itself only, through an SSH tunnel.
4. The proxy uses a publicly trusted certificate that renews itself.
5. The stack refuses to start in server mode while a required secret is missing, a known default, or too short.
6. Connector tokens can be kept encrypted on the server with AES-GCM. The code moves from @api/Python-Service/app/telemetry/webhook_secrets.py into the core as `infra/app_secrets.py`. Each token is bound to its connector and credential, because projects can share a credential.
7. In server mode the key comes from `APP_SECRETS_KEY` only. A key file beside the data would expose the tokens to anyone who copies the data folder.
8. In server mode, settings of the whole server are for global admins only.
9. A server runs neither the desktop helper nor the system monitor. Both listen on every interface, and the monitor has no login. Runtime needs the helper, so a new server starts with the modules `team,chat,frontend,schema,data-checks,test-checks`.
10. Every install checks an upload's session token before the upload starts. Until now it was checked only after the last byte.

Local installs keep the desktop helper and their current behavior.

## Alternatives Considered

- **A separate server Compose file.** Rejected: two descriptions of ports, proxy and secrets would drift apart.
- **Reach DIA over a VPN only.** Not chosen by the user, who wants a public server. It remains the safer option for a team that has a VPN.
- **Run the desktop helper on the server.** Rejected: its keychain needs a desktop session, and it approves actions on the person's own machine.
- **An external secret manager.** Rejected for now: it adds a service to run for a few tokens. `APP_SECRETS_KEY` can still be filled from one.

## Consequences

- Whoever can read both the server's environment and its data can read the connector tokens. Losing `APP_SECRETS_KEY` means entering every token again, so backups keep the key apart from the data.
- Features whose token stays in the desktop helper, such as Sentry, do not sync on a server. They have to say so.
- Project admins lose access to whole-server settings in server mode.
- A public address brings scanning and password guessing, so sign-in limits and updates become the operator's concern.
