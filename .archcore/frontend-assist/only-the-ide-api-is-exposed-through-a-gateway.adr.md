---
title: "Only the IDE API Is Exposed Outside the Network, Through a Gateway"
status: draft
tags:
  - "api"
  - "frontend"
  - "security"
---

## Context

Front-end developers who should receive API change alerts may work outside the network that runs Developer Assistant. The web app holds chat, settings, token management and admin APIs. Locally it runs in development mode, which skips sign-in. On 2026-11-29 the user chose to expose only the IDE API, rather than the whole app or a hosted deployment.

## Decision

- **The gateway.** A small gateway (@web/scripts/ide-gateway.mjs, `just ide-gateway`) listens on 127.0.0.1:3080. It forwards only these requests to the web app:
  - `/api/ide/*` with GET, POST and OPTIONS;
  - the GitLab push webhook `POST /api/git/gitlab/webhook`. It is checked with its shared secret (`X-Gitlab-Token`), and the gateway forwards its two `X-Gitlab-*` headers for this path only.

  Every other path answers 404, including `/api/ide-tokens` and the UI.
- **What passes through.** The gateway:
  - forwards only the authorization, accept, content-type, content-length, user-agent and last-event-id headers, and never cookies;
  - strips `Set-Cookie` and CORS headers from answers, so a browser session is unusable through it;
  - caps bodies at 64 KB;
  - streams server-sent events through.
- **The tunnel.** An HTTPS tunnel points at the gateway; the gateway does not terminate TLS. Three options:
  - **Cloudflare quick tunnel:** nothing to host, but the address changes on every restart. For trying it out only.
  - **Named Cloudflare tunnel** (added 2026-12-25): a stable address on the team's own domain. `just ide-tunnel-cloudflare` runs it with its own ingress rules, which publish the gateway port and nothing else. A tunnel managed in Cloudflare's dashboard is not supported, because the dashboard then decides which ports are published.
  - **Self-hosted frp** (added 2026-11-29): `frps` and Caddy run on a server the team controls (@deploy/frp/), and `just ide-tunnel-frp` runs `frpc` on the laptop. `frpc` publishes only the gateway port and refuses to start if the port serves more than the IDE API. Caddy terminates TLS with `flush_interval -1`, so events are not buffered. This gives a stable address with no third-party tunnel provider.
- **Who connects.** Outside developers authenticate with teammate tokens (@.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md) and set `developerAssistant.serverUrl` to the public address. The extension reads that address from user settings only (since 2026-12-25), because the token is sent there: before, a project's own settings could name another server.

Verified on 2026-11-29 against the running web app:
- own project: 200;
- another project: 403;
- no token or a revoked token: 401;
- the UI, settings, token routes and a `../` path: 404;
- DELETE: 405;
- no cookies passed, and SSE delivered.

## Alternatives

- **Expose the whole web app with Keycloak sign-in:** a larger attack surface, plus a public identity provider to run.
- **Host Developer Assistant on a server:** the most durable option, but outside what this setup provides.
- **An outbound event relay:** the enterprise direction, in @.archcore/frontend-assist/api-change-alerts-through-an-event-relay.rfc.md. frp still exposes a path into the laptop, through the team's server.

## Consequences

- **The public surface** is the token-authenticated IDE API plus one secret-checked webhook path.
- **Uptime.** The tunnel and gateway must run whenever outside developers should receive alerts. `just ide-services` keeps both running as launchd or systemd user services (added 2026-12-25). While they are down, extensions poll and catch up later.
- **Stable address.** A quick tunnel's address changes on restart. A stable address needs a named Cloudflare tunnel or the frp setup. The GitLab webhook needs a stable address.
- **Finding, 2026-11-29: Cloudflare over HTTP/2 delivered no events.**
  - Where outbound UDP 7844 (QUIC) is blocked, cloudflared falls back to HTTP/2. `--protocol http2` must be passed, or it keeps retrying QUIC.
  - In that mode it delivered no server-sent-event data at all, even from a minimal stream and with 4 KB of padding per chunk.
  - Extensions therefore fall back to long-polling (`GET /api/ide/projects/{p}/events?after=&wait=25`) when the stream says nothing within 10 s. Measured through the public address, an alert arrived 226 ms after the upload.
  - frp forwards plain HTTP over its TCP control connection and is expected to stream. Long-polling remains the fallback either way.
