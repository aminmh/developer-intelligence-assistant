---
title: "The Analyzer Worker Has No Way Out Except SonarQube; a Relay Publishes Its Port"
status: draft
tags:
  - "analyzer-worker"
  - "code-quality"
  - "security"
---

## Context

The analyzer worker receives project source and runs third-party analyzers on it. @.archcore/code-quality/remote-analyzer-worker.spec.md said it reaches only SonarQube, but the worker joined an ordinary Docker network so its port could be published. A test on 2026-12-25 with the real worker image and the same network layout opened a public website, resolved public names, and reached the Docker host. The worker's code needs none of that.

## Decision

- The worker joins only two networks, `analyzer_worker_sonar` and `analyzer_relay`. Both are `internal` and use the gateway mode `isolated` (@api/analyzer-worker/sonarqube-only.compose.yaml).
- A separate container, `analyzer-relay`, publishes the worker port and passes bytes through (@api/analyzer-worker/relay.py). Mutual TLS still ends in the worker; the relay holds no certificate.
- The relay runs from the worker image, so the remote host still loads one image.

Decided by the user on 2026-12-25.

## Alternatives

- **Turn off address translation on the ordinary network.** Rejected: public DNS lookups still worked in the test, so data could leave through them, and the Docker host stayed reachable.
- **`internal` networks without `isolated`.** Rejected: the Docker host's own address stayed reachable from the worker.
- **Firewall rules on the remote host.** Rejected: they live outside the repository, and nothing here can test them.
- **Leave it open and correct the spec.** Rejected by the user.

## Consequences

- The remote host needs Docker Engine 28.0 or newer, which added the `isolated` mode.
- An existing installation needs the new worker image before the new Compose files, because the relay runs from it.
- The worker sees the relay's address, not the API's, as the source of each connection. The client certificate still identifies the API.
- An analyzer that needs a download at run time fails in the worker. Clause 20 of the worker spec already forbids such downloads.
- SonarQube also holds uploaded source and still has a network with an exit. This decision does not cover it.
