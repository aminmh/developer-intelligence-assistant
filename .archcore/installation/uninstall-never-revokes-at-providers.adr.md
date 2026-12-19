---
title: "Uninstall Deletes Credentials Locally and Never Revokes at Providers"
status: draft
tags:
  - "auth"
  - "security"
---

## Context

Users paste their own GitHub/GitLab, Sentry, SonarQube and Outline tokens into the app, and set model-provider keys in `.env`. The app keeps the tokens in the OS credential store (@api/telemetry-dev/runtime_ssh_credentials.py). The installer also runs `mkcert -install`, which trusts a local root CA and leaves its private key in the mkcert folder (@scripts/installer/system.py). A clean uninstall must leave no credential behind (@.archcore/clean-uninstall.spec.md). Two questions had no default: whether to revoke third-party tokens at the provider, and what to do with the mkcert CA.

## Decision

- Uninstall deletes every third-party token from this machine and prints a checklist that names each provider, host, repository and key variable, with the page to revoke it on. It never calls a provider to revoke a token.
- The installer records, once and before `mkcert -install`, whether the mkcert CA already existed (`.install/mkcert-ca.json`). Uninstall removes the CA only when the installer created it, asks when no record exists, and keeps a CA that existed before.

Decided by the project owner on 2026-12-19.

## Alternatives

- **Opt-in provider revocation (`--revoke-provider-tokens`).** Rejected: revoking is permanent and breaks every other tool that uses the same token, and only some providers offer a self-revoke API, so the checklist is still needed.
- **Always revoke at the provider.** Rejected for the same reason, made worse by being the default.
- **Always ask about the mkcert CA.** Rejected: on new installs the record answers the question, and the prompt blocks `--yes`.
- **Never touch the mkcert CA.** Rejected: a trusted root CA whose key stays on disk after the app is gone is a risk the uninstall exists to remove.

## Consequences

- Third-party tokens stay valid at the provider until the user acts on the checklist. The checklist must stay complete as new connections are added.
- Installs from before this change have no mkcert record, so their uninstall asks once.
- Adding provider revocation later needs a new decision that supersedes this one.