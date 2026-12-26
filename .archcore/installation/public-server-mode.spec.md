---
title: "Public Server Mode"
status: draft
tags:
  - "auth"
  - "installation"
  - "security"
surface: runtime
---

## Purpose & Scope

Run DIA on one public Linux server for one organization. It follows @.archcore/installation/dia-runs-on-a-public-server-for-one-organization.adr.md.

Excluded: several organizations, several servers, Kubernetes, macOS servers, and moving the Sentry, Outline, SonarQube and live-check tokens off the desktop helper.

## Surface

- `APP_DEPLOYMENT_MODE`: `developer` (default) or `production`. `production` is server mode, for the API and the web server.
- `APP_SECRETS_KEY` in `api/.env`: encrypts the connector tokens.
- @scripts/installer/config.py: `mode` in `.install/choices.json`, `local` (default) or `server`, and `acme_email`.
- @scripts/installer/system.py, @scripts/installer/verify.py: preflight and checks for each mode.
- @api/Python-Service/app/infra/app_secrets.py: encryption shared by the core and the modules.
- @api/Python-Service/app/telemetry/connector_tokens.py: the stored tokens. Projects can share a credential, so a token belongs to the credential.
- @api/Python-Service/app/infra/server_mode.py and @web/src/server/serverMode.ts: the startup checks and the body limit.
- @api/Python-Service/app/index/upload_service.py: whether an upload may start.
- @scripts/is-server-mode.sh: asked by the recipes that start host helpers.
- @docs/server-installation.md: setup, backup and restore.
- @web/src/server/oidcAuth.ts: who may change settings of the whole server.
- @web/src/server/codeQualityRoutes.ts: where the Git source token is saved and read.

Public addresses in server mode, all HTTPS on port 443: the app, sign-in and uploads. Keycloak's administration answers on `http://localhost:8180` of the server only, for an SSH tunnel. The first administrator manages accounts in the realm's own console, because the `master` realm is not public.

## Normative Behavior

1. WHEN the installer runs in server mode, it MUST publish only the proxy's ports 80 and 443 beyond the server itself.
2. WHEN the proxy serves sign-in, it MUST pass only this realm's sign-in paths and answer 404 to the rest.
3. WHEN the proxy starts in server mode, it MUST obtain and renew publicly trusted certificates for its addresses.
4. WHEN the installer runs in server mode, it MUST NOT change `/etc/hosts` or the system's trusted certificates.
5. WHEN the installer runs in server mode, it MUST NOT start the desktop helper or the system monitor.
6. WHEN the API or the web server starts in server mode, it MUST check its secrets and addresses before it serves requests.
7. WHEN a connector token is stored, the API MUST encrypt it bound to its connector and credential.
8. WHEN server mode is on, the API MUST take the encryption key from `APP_SECRETS_KEY` only.
9. WHEN server mode is on, the web server MUST save and read the Git source token through the API, not the desktop helper.
10. WHEN a person saves a token, the web server MUST answer only whether one is saved.
11. WHEN server mode is on, the web server MUST allow whole-server settings and reads to global admins only.
12. WHEN the last Git source that uses a token is deleted or changed, the API MUST delete that token.
13. WHEN verification runs in server mode, it MUST check through the public address that DIA's internal ports are closed.
14. WHEN an upload is about to start, the API MUST refuse one without a valid session token or above that session's size.
15. WHEN an unknown caller sends a body above 5 MB in server mode, the web server MUST refuse it.
16. WHEN a request without a sign-in reaches the Dockerfile editor's service, the web server MUST refuse it.

## Constraints & Invariants

- With `APP_DEPLOYMENT_MODE` unset or `developer`, only clauses 14 and 16 change an install.
- A token never appears in an answer to the browser, a log, or an error text.
- The tokens and `APP_SECRETS_KEY` are never in the same backup file.

## Failure Behavior

- F1. IF a required secret is missing, a known default or too short, THEN the server MUST refuse to start and name the setting, never its value.
- F2. IF `WEB_ORIGIN` is not HTTPS or the session cookie is not secure, THEN the web server MUST refuse to start in server mode.
- F3. IF a stored token cannot be decrypted, THEN the API MUST report that it has to be entered again.
- F4. IF a hostname does not resolve to a public address, THEN the installer MUST stop before starting containers and name it.

## Conformance

- 1–5, F4: `python3 -m unittest discover -s tests/installer -p 'test_server_mode.py'`
- 6, 8, F1: `python -m pytest tests/test_server_mode.py`
- 7, 12, F3: `python -m pytest tests/test_app_secrets.py`
- 6, 9–11, 15, F1, F2: `npx tsx --test tests/serverMode.test.ts`
- 14: `python -m pytest tests/test_upload_authorization.py`
- 13, 16: no automated test; the installer's verification on a test server covers 13 and has not been run.
