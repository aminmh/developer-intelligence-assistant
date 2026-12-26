---
title: "Clean Uninstall: Remove Every Stored Credential and Revoke What the App Issued"
status: draft
tags:
  - "auth"
  - "security"
surface: behavior
---

## Purpose & Scope

Remove an installed Developer Assistant so that no credential it stored stays on the machine and no token it issued still works. Covers the OS credential store, generated secrets, app databases, host helpers, SSH agent identities, the local certificate authority, the hosts block, and files the app wrote into user projects. Third-party tokens are deleted locally and listed for the user to revoke at the provider; the uninstaller never calls a provider to revoke them (decided 2026-12-19). Uninstalling the VS Code and browser extensions, and editing coding-agent MCP configs, stay with the user and appear in the checklist.

## Surface

@install.sh and @scripts/installer/bootstrap.sh accept `uninstall`; @justfile exposes `uninstall`; @scripts/installer/uninstall.py owns the steps. @api/telemetry-dev/runtime_ssh_credentials.py owns the list of OS credential-store services and `purge_all_credentials`; @api/telemetry-dev/runtime_keychain.swift gains the `purge` action. @scripts/installer/system.py records whether the installer created the mkcert CA; @scripts/index-hook.sh records the checkouts it hooked. @docs/installation.md describes uninstalling.

## Normative Behavior

1. WHEN uninstall starts, it MUST list every step and require the operator to type `uninstall`, unless `--yes` is given.
2. BEFORE deleting anything, the uninstaller MUST collect a revoke checklist from the app's stores without reading any secret value: Git sources, Sentry, Outline and SonarQube connections, CI token project ids, and the names (never values) of provider keys in `api/.env` and `web/.env`.
3. WHEN Runtime setups are recorded, the uninstaller MUST run each setup's cleanup so that user Compose files and app env files, including `INDEXER_OTEL_PROFILE_TOKEN`, are restored.
4. WHEN index hooks are recorded, the uninstaller MUST remove only the hooks that carry the app's marker.
5. The uninstaller MUST remove SSH identities that the app added to the desktop SSH agent and stop the app's own agent.
6. The uninstaller MUST delete every item under every service in the credential-store list, on macOS Keychain and on Linux Secret Service, and report how many it deleted per kind.
6a. WHEN the IDE gateway and tunnel services are installed (@scripts/ide-services.py), the uninstaller MUST stop them and delete their launchd or systemd files, and the checklist MUST name a Cloudflare tunnel that was configured.
7. The uninstaller MUST stop the host helpers and remove the app's containers, volumes, networks and locally built images for every Compose profile.
8. The uninstaller MUST delete the files that hold secrets or issued tokens: `api/.env`, `web/.env`, `.install/` (including env backups and the credential report), Compose overrides, host certificates, analyzer-worker mTLS identities under `api/analyzer-worker/certs/`, `deploy/frp/frpc.env`, `deploy/cloudflare/tunnel.env`, `web/data/`, `api/minio-data/`, the API's data folders under `api/Python-Service/app/` and `api/Python-Service/logs/`, and `~/.local/state/devassistant/`. Deleting the auth store and registries revokes IDE tokens, CI tokens, check-in and calendar feed tokens, working-tree grants and webhook secrets.
9. The uninstaller MUST remove the installer's `/etc/hosts` block and leave other lines unchanged.
10. IF the installer recorded that it created the mkcert CA, THEN the uninstaller MUST run `mkcert -uninstall` and delete the CA folder; IF no record exists, THEN it MUST ask; IF the CA existed before installation, THEN it MUST leave it and say so.
11. WHEN all steps finish, the uninstaller MUST print the revoke checklist and a summary of the steps that failed.
12. IF the application folder is not a Git checkout, THEN the uninstaller MUST offer to delete it; IF it is, THEN it MUST NOT.

## Constraints & Invariants

- Each step is best-effort: a failed step is reported and the rest still run, because a partly uninstalled app holding live credentials is worse than one that reports a gap.
- The file step keeps the records a failed step's rerun needs: Runtime setup records, `.install/index-hooks.txt` and `.install/mkcert-ca.json`. Every other path is still deleted.
- The installer writes no mkcert record for an install that issued its certificates before the record existed, so uninstall asks.
- Output never contains a secret value. The checklist names providers, hosts, repositories and variable names only.
- The credential-store service list is the single source of truth: a new service added to `runtime_ssh_credentials.py` or `working_tree_sync.py` without a list entry fails a test.
- Uninstall holds the installer lock, so it cannot run during an install.

## Failure Behavior

1. IF the OS credential store is locked, THEN the uninstaller MUST stop before deleting app data and ask the operator to unlock it and rerun. Without the store, the checklist would be wrong and credentials would remain.
2. IF Docker is not running, THEN the uninstaller MUST still delete the files and credential-store items, and report that containers and volumes remain.
3. IF a Runtime cleanup fails, THEN the uninstaller MUST name the project and its Compose files in the summary.
4. IF a Runtime cleanup fails, THEN the uninstaller MUST still clean up the remaining setups.
5. IF no OS credential store is reachable from the session, THEN the uninstaller MUST report a failed step and continue.
6. IF a path cannot be deleted, THEN the uninstaller MUST still delete the remaining paths and name the failed path.
7. IF the revoke checklist cannot be built, THEN the uninstaller MUST still run every step.

## Conformance

@scripts/installer/tests/ covers step ordering, the locked-store stop, checklist collection from sample stores without secret values, hosts block removal, the mkcert decision and the Git-checkout guard. @api/telemetry-dev/test_runtime_ssh_credentials.py covers the purge on both providers with faked commands and the service-list completeness check. Live acceptance on a macOS Keychain and a Linux keyring still needs a real install.