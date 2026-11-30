---
title: "API Change Alerts Through an Outbound Event Relay (Enterprise)"
status: draft
tags:
  - "api"
  - "frontend"
  - "security"
---

## Summary

Proposal for the enterprise edition: outside front-end developers receive contract change alerts without Cloudflare Tunnel and without any inbound path into the customer's network. The on-prem Developer Assistant opens outbound HTTPS only, and publishes each change event, with impact already computed for each consuming project, to an **event relay**. IDEs read from the relay by long-polling. The relay is one program. We host it multi-tenant, or the customer runs it themselves.

Nothing here is built. The recommendation is at the end, followed by the decisions it needs from the user.

## Motivation

Today an outside developer reaches the instance through the IDE gateway (@web/scripts/ide-gateway.mjs, decided in @.archcore/frontend-assist/only-the-ide-api-is-exposed-through-a-gateway.adr.md), with a Cloudflare quick tunnel in front of it and a teammate token (@.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md). That works for a pilot. An enterprise customer runs into four problems with it:

- **It is an inbound path.** The tunnel is dialled from inside, but it forwards requests from the internet into the network. Security reviews treat it as inbound exposure, and many customers forbid running `cloudflared` at all.
- **It depends on the instance being up.** While the gateway, the tunnel or the instance is down, extensions get nothing. They catch up only when it comes back.
- **The transport is fragile.** Where QUIC is blocked, cloudflared over HTTP/2 delivered no server-sent-event data at all, even with 4 KB padding per chunk (finding of 2026-11-29 in the gateway ADR). Long-polling (`GET /api/ide/projects/{p}/events?after=&wait=25`, @web/src/server/ideRoutes.ts) is what actually delivered alerts, 226 ms after the upload.
- **The address is not ours.** A quick tunnel's address changes on every restart. A named tunnel needs the customer's Cloudflare account.

The user asked whether Developer Assistant itself can take Cloudflare's place. This RFC compares the ways to do that.

### What exists today and constrains the design

- Events carry a sequence number. `contract_change_events.seq` is an autoincrement over the whole instance (@api/Python-Service/app/api_contracts/store.py). Listing with `after` returns only higher `seq` values, which is already a cursor protocol.
- Push is in-process only. `publish_change` (@api/Python-Service/app/api_contracts/events.py) writes into per-stream queues of 100 messages and drops a message when a queue is full. Recovery is by polling. `ChangeWaiter` implements the long poll.
- Impact is computed when someone reads it. Event detail computes impact from the consumer's newest ready revision at request time (spec clause 14 of @.archcore/frontend-assist/contract-change-notifications.spec.md). A relay that never calls back into the network cannot do that, so impact has to be computed before publishing.
- The extension already falls back from the stream to long-polling after 10 s of silence (@ide/vscode/src/api.ts, spec clause 13b). It deduplicates by event and keeps a cursor.
- The installation has already chosen a maintainer-run relay once. Product bug reports go through one, so that GitHub credentials are not shipped (@.archcore/installation/automatic-bug-reporting.spec.md).

## Detailed Design

### Options compared

**(a) Push-only hosted relay.** The on-prem instance makes outbound HTTPS calls to a relay we run. It publishes events and per-consumer impact (file, line, operation, never source code), and it pulls back acknowledgements and token changes. IDEs long-poll the relay, and may stream from it. No request ever travels from the relay into the network.

**(b) Generic reverse tunnel run by us.** A connector inside the network dials our edge and holds the connection open. The edge forwards `/api/ide/*` back through it to the gateway. This is cloudflared with our name on it.

**(c) Customer-hosted relay.** The same program as (a), run by the customer in a DMZ or in their own cloud account. Data does not reach us, and they operate it.

**(d) Status quo.** The gateway plus a named Cloudflare tunnel owned by the customer. This is the baseline.

| Concern | (a) Hosted relay | (b) Our reverse tunnel | (c) Self-hosted relay | (d) Gateway + Cloudflare |
|---|---|---|---|---|
| Inbound path into the network | None. Outbound publish and pull only | Yes, logically: internet requests reach the instance | None from the internet. The DMZ is the customer's own | Yes, logically |
| Alerts while on-prem is offline | Stored events stay readable | Nothing | Stored events stay readable | Nothing |
| What leaves the network | Only what the customer opted into. Can be end-to-end encrypted | Every IDE request and response, decrypted at our edge unless we build TLS passthrough | Stays in the customer's perimeter | Every request, decrypted at Cloudflare |
| Live impact and code generation | Impact precomputed. Code generation not available in phase 1 | Everything works unchanged | Same as (a) | Everything works |
| Fragile proxies and HTTP/2-only egress | Plain request/response. No stream needed | We inherit cloudflared's buffering problem | Same as (a) | Known to break SSE |
| New work | Outbox, impact precompute, relay service, enrollment | Tunnel protocol, edge, connector, routing | Same as (a), plus packaging | None |
| Running cost to us | Small and predictable (see Cost) | Grows with request volume and connection count | None | None |
| Security review for customers | Easiest: outbound HTTPS to one host, opt-in data list | Hardest: a vendor-run inbound channel | Easy, but they run a service | Hard, and some forbid it |

(b) is rejected. It removes the Cloudflare dependency but keeps every problem in the Motivation list. It also adds one: we would see all of the customer's IDE traffic. The rest of this section describes (a). (c) is the same software.

### Architecture of the relay (options a and c)

```
 customer network (no inbound)                        relay (ours, or the customer's)         outside developer
 ┌─────────────────────────────┐   HTTPS, outbound    ┌──────────────────────────┐            ┌───────────────┐
 │ Python service              │   POST /v1/publish   │ tenant-scoped inbox log  │  GET       │ VS Code       │
 │  events → relay outbox      │ ───────────────────▶ │ token registry (hashes)  │ ◀───────── │ extension     │
 │ relay publisher (worker)    │   GET  /v1/pull      │ ack queue                │ /v1/inbox  │ (long-poll)   │
 │  acks, token sync           │ ◀─────────────────── │                          │ ?after&wait│               │
 └─────────────────────────────┘   (long-poll)        └──────────────────────────┘            └───────────────┘
```

- **Outbox (on-prem).** When an event is recorded, the service also writes one outbox row per recipient token that can read the consuming project. The row holds a sealed envelope (see Encryption). A publisher worker sends unsent rows in batches and marks them sent once the relay confirms. The worker takes the place of `publish_change` for remote recipients. In-network IDEs keep using `/api/ide` directly.
- **Pull (on-prem).** The same worker long-polls `GET /v1/pull?after=&wait=25` on the relay. That brings back acknowledgements to record (spec clause 17: recorded for the token owner) and enrollment requests. Every exchange is started by the on-prem side.
- **Inbox (relay).** An append-only log for each tenant, partitioned by recipient. `GET /v1/inbox?after=<cursor>&wait=25` returns envelopes with a higher relay sequence, or holds the request up to 25 s. `POST /v1/inbox/{envelope}/ack` queues an acknowledgement.

### Tenancy and isolation

- A **tenant** is one on-prem installation. When it is created, the installation generates an Ed25519 key pair and registers the public key. It signs every publish and pull request. The private key never leaves the instance. Rotation is a signed request carrying the new key.
- Every row on the relay carries the tenant id, and every query is scoped by it from the authenticated principal, never from a request parameter. No code path lists across tenants.
- Recipient ids are random. Consumer project ids are sent as an HMAC keyed by a tenant secret that only the instance holds. The relay can route without learning project names or people's names.
- Each tenant gets its own quotas: publish rate, inbox size, open long polls per token. One noisy tenant cannot starve the others.
- Offboarding deletes all of a tenant's rows. Retention per tenant defaults to 30 days [assumption].

### Token issuance and revocation across the boundary

- The instance stays the only issuer. A project administrator issues a **relay teammate token** in Settings, much like today's teammate tokens. Issuing produces an enrollment code: `idr_<tenant>.<id>.<secret>`, plus the relay address.
- The relay credential is separate from `ide_…` tokens. The hash of an `ide_` token never leaves the network, and a relay credential cannot be used against an instance that is reachable some other way.
- The instance pushes a **registry entry** to the relay: the SHA-256 of the credential, the recipient id, the HMACs of the allowed consumer projects, and an expiry of 90 days or less, matching the IDE token ADR. The relay checks bearer credentials against this registry.
- **Revocation.** Revoking in Settings publishes a signed revocation on the next exchange. On a connected instance that takes seconds. The publisher also stops writing envelopes for that recipient immediately. Removing the issuer's access to a project is treated as revoking that project for every token the issuer gave out, the same rule teammate tokens follow today.
- **Lease.** Registry entries stay valid only while the instance keeps renewing them. Each pull renews the lease, and the default lease is 72 hours [assumption]. If an instance is offline longer than that, its tokens are suspended, so a revocation made while it was offline cannot be outrun forever. This sets how long the relay keeps serving during an outage (see Availability).
- A tenant administrator can also revoke a token from the relay's own console, for emergencies when the instance is unreachable.

### What data leaves the customer network

Nothing leaves until a project opts in. The consent follows the pattern of @.archcore/agent-tools/remote-model-source-access-requires-project-consent.adr.md: one setting per consumer project, **Send API change alerts through the relay**, off for every project, existing ones included. There is no reason to keep old behaviour here, because nothing is sent today. The setting is separate from the remote-model consent because the recipient is different, and a single check runs before any outbox row is written. With the setting on, an administrator picks one of three levels for the project:

| Level | Envelope contents | Developer experience |
|---|---|---|
| Notice | Contract name, severity counts, event time, event id | "Pets API changed: 2 breaking." Details only on the internal network |
| Contract (default once enabled) | Notice plus headline and full items: `code`, `operation`, `pointer`, `message` (contract content only) | Full change list in the IDE |
| Impact | Contract plus impact entries: workspace-relative file path, line, operation | Diagnostics at the call sites, same as today |

The following never appear at any level: source code or snippets, handler bodies, generated code, repository URLs, branch names, people's names or e-mail addresses, and absolute host paths. The publisher builds envelopes from an allow-list of fields, not by copying the event row. Prompt-guardrail secret redaction (@.archcore/security/prompt-guardrails.spec.md) runs over `message` and `pointer` before sealing, because contract descriptions can contain example tokens.

### End-to-end encryption

On by default for the hosted relay. Off by default for self-hosted, where the customer may prefer an inspectable relay.

- At enrollment, the extension generates an X25519 key pair and keeps the private key in VS Code secret storage. It submits the public key with its enrollment code, through the relay's enrollment queue. The instance shows the request to the issuing administrator, who confirms it. This also binds the token to one device.
- The publisher seals each envelope to the recipient's public key (libsodium sealed box). The relay sees only routing metadata: tenant, recipient id, project HMAC, relay sequence, size, time. It cannot read severity, so it cannot filter. All filtering (follow-latest, severity, spec clause 11) happens on-prem before sealing.
- Revocation needs no key rotation. The publisher stops sealing for that key, and envelopes the relay already holds are deleted together with the registry entry.
- Cost: one seal per recipient per event. Envelopes are a few KB [assumption], so this is negligible for teams in the hundreds.
- Acknowledgements are not sensitive. Ack payloads are an envelope id, signed with the token. They are not encrypted.

### Delivery semantics

- **On-prem to relay: at least once.** Outbox rows are retried with backoff until the relay confirms them. The relay deduplicates on `(tenant, recipient, event_id, impact_revision)`, so a retry is harmless.
- **Relay to IDE: at least once, cursor-based.** Each recipient's inbox gets a monotonic **relay sequence**. The IDE stores the last sequence it has processed and asks with `after=`. It deduplicates by `event_id`, which it already does. Gaps are allowed; reordering is not.
- **Backfill.** At enrollment the publisher seeds the inbox with the newest 50 events of each allowed project. That matches today's listing limit in @web/src/server/ideRoutes.ts. After a long absence, the IDE reads everything still within retention from its cursor. If the cursor is older than retention, the relay answers `410` with the oldest sequence it still has, and the IDE shows that some alerts expired.
- **Impact updates.** Impact is computed when the event is published, from the consumer's newest ready revision. When that consumer project gets a new ready revision while an event is still unacknowledged, the instance publishes an `impact.updated` envelope that replaces the earlier entries. This changes spec clause 14 (impact computed at read time) to "computed at publish and refreshed on revision". The spec needs that amendment if this RFC is accepted.
- **Queue overflow.** Today a full in-process queue drops the message (spec failure clause 3). The relay keeps a durable log instead, so a slow IDE never loses an event that is still within retention.

### HTTP/2-only and inspecting proxies

- Long-poll is the primary protocol on both sides of the relay, not a fallback. It is a plain request and response with `Content-Length`, which survives HTTP/1.1, HTTP/2, TLS-inspecting proxies, and the cloudflared-over-HTTP/2 path that delivered no SSE data.
- SSE stays an optional upgrade. The extension tries it, and falls back after 10 s of silence as it does now. WebSockets are not used.
- The on-prem publisher needs outbound TCP 443 to one host name. It works through a CONNECT proxy configured with `HTTPS_PROXY`. UDP and QUIC are not needed.
- Latency target: the same order as the 226 ms measured through the tunnel. The publisher sends as soon as the outbox row commits, and the relay completes waiting inbox polls when the envelope lands.

### Availability when on-prem is offline

- Envelopes already published stay readable for the length of the lease (72 h [assumption]). After that, tokens suspend until the instance reconnects.
- The relay answers each inbox poll with `source_last_seen`. The extension shows "Source offline since …" when it is older than 10 minutes, so silence is not mistaken for "nothing changed".
- When the relay is down, the outbox holds the rows and the publisher retries. In-network IDEs are unaffected because they use `/api/ide`. Nothing in the instance depends on the relay being up.

### Cost (hosted relay)

[assumption] figures for sizing, to be checked by a load test in phase 2:

- Traffic: 1,000 connected IDEs polling every 25 s is about 40 requests per second, almost all held and idle. Ten tenants publishing 200 events a day each, with 20 recipients per event, comes to about 40,000 envelopes a day, a few hundred MB a month in total.
- Hosting: one small container behind TLS plus a managed Postgres, or SQLite with a persistent volume at first. Roughly EUR 30–80 a month for the first customers. Long-held polls cost memory, not CPU, so connection count is the scaling limit.
- A serverless option (one durable actor per tenant) fits the tenant model, but bills held connections by duration. Decide after the load test.

### Phased path from today's gateway

1. **Phase 0 (now).** Keep the gateway with a named Cloudflare tunnel for pilots. Document that this is the interim path.
2. **Phase 1, on-prem only.** Add the outbox, impact computed at publish time with `impact.updated`, the per-project relay consent and levels, and an inbox-shaped `/api/ide/inbox?after=&wait=` route. Teach the extension the inbox protocol. Everything can be tested through the existing gateway, and nothing new is hosted yet.
3. **Phase 2, relay program, self-host first.** Build the relay service (option c), the publisher worker, enrollment with administrator confirmation, registry sync with leases, and acknowledgements through pull. Ship it as a container. It doubles as our development and test environment.
4. **Phase 3, hosted multi-tenant relay (option a).** Add tenant creation and key registration, end-to-end sealing on by default, quotas, the tenant console with emergency revocation, retention jobs, and the load test that settles the cost figures.
5. **Phase 4, optional.** Optional SSE on the relay, and generated client code delivered as a sealed envelope, if customers ask and opt in per project.

The gateway stays in the product throughout, for customers who prefer a tunnel. The relay adds a path and does not replace the gateway.

## Drawbacks

- **More moving parts.** There are new outbox, publisher, relay, enrollment and lease mechanisms, plus a service we run with an availability promise.
- **Impact stops being lazy.** Precomputing per consumer, and recomputing on new revisions, costs CPU on the instance and changes spec clause 14.
- **Features not available outside the network.** Code generation (`/api/ide/contracts/.../generate`) and impact computed on the fly do not go through the relay in phases 1–3.
- **Encryption limits relay features.** The relay cannot do server-side filtering or search, and a lost device key means re-enrolling.
- **Hosted relay obligations.** We become a processor of contract metadata for customers who choose the hosted relay, even when it is encrypted. That brings data-processing terms and a security review of our own.

## Alternatives

- **(b) Reverse tunnel run by us.** Rejected, for the reasons above the comparison table.
- **(d) Named Cloudflare tunnel only.** Kept as an option and as Phase 0. Not an enterprise answer.
- **Notify through e-mail, chat or a webhook to the customer's chat tool.** That is outbound only and trivial to build, but there are no in-editor diagnostics at the call sites. Worth adding as a separate sink that uses the same outbox.
- **Host the whole Developer Assistant for the customer.** This is @.archcore/platform/organization-platform-later.plan.md. It removes the problem by moving everything, which an on-prem customer has already declined.

## Recommendation

Build **(a)** and **(c)** as one relay program, delivered in the phases above. Self-host comes first because it is our test bed and the answer for customers who forbid third parties. The hosted relay follows, with end-to-end sealing on by default. Long-poll is the primary protocol, and the on-prem side only ever dials out. Reject (b). Keep the gateway as the interim and fallback path.

Decisions needed from the user before phase 1:

1. Default level once a project enables relay alerts: Contract (proposed) or Notice.
2. Lease length during an on-prem outage: 72 h (proposed), or shorter for stricter revocation.
3. Whether end-to-end sealing is mandatory on the hosted relay or a per-tenant choice (proposed: mandatory).
4. Whether code generation through the relay belongs in scope at all (proposed: not before phase 4).
