---
title: "The Analyzer Worker and SonarQube Have No Way Out; Relays Publish Their Ports"
status: accepted
tags:
  - "analyzer-worker"
  - "code-quality"
  - "security"
---

## Context

The analyzer worker receives project source and runs third-party analyzers on it. @.archcore/code-quality/remote-analyzer-worker.spec.md said it reaches only SonarQube, but the worker joined an ordinary Docker network so its port could be published. A test on 2026-12-25 with the real worker image and the same network layout opened a public website, resolved public names, and reached the Docker host. The worker's code needs none of that. SonarQube stores the source sent to it and had the same access through the network that published its management page; a test with SonarQube 26.9 the same day opened a public website from it. A scan needs only the worker, SonarQube, and its database.

## Decision

- The worker joins only two networks, `analyzer_worker_sonar` and `analyzer_relay`. Both are `internal` and use the gateway mode `isolated` (@api/analyzer-worker/sonarqube-only.compose.yaml).
- A separate container, `analyzer-relay`, publishes the worker port and passes bytes through (@api/analyzer-worker/relay.py). Mutual TLS still ends in the worker; the relay holds no certificate.
- SonarQube and its database join only networks of the same kind. A second relay container, `sonarqube-relay`, publishes the management page on the host's loopback address.
- SonarQube's telemetry and update checks are turned off.
- Both relays run from the worker image, so the remote host loads no extra image.

Decided by the user on 2026-12-25, first for the worker and then for SonarQube.

## Alternatives

- **Turn off address translation on the ordinary network.** Rejected: public DNS lookups still worked in the test, so data could leave through them, and the Docker host stayed reachable.
- **`internal` networks without `isolated`.** Rejected: the Docker host's own address stayed reachable from the worker.
- **Firewall rules on the remote host.** Rejected: they live outside the repository, and nothing here can test them.
- **Leave it open and correct the spec.** Rejected by the user.

## Consequences

- The remote host needs Docker Engine 28.0 or newer, which added the `isolated` mode.
- An existing installation needs the new worker image before the new Compose files, because the relays run from it.
- Changing a network's options makes Compose rebuild it. In the test, Compose 5.5.0 reattached the unchanged database container without its service name, and SonarQube could not start. The database service therefore lists its name as an alias, which makes an update recreate it; the guide also runs `down` first.
- The worker sees the relay's address, not the API's, as the source of each connection. The client certificate still identifies the API.
- An analyzer that needs a download at run time fails in the worker. Clause 20 of the worker spec already forbids such downloads.
- SonarQube cannot use its marketplace, or reach GitHub, GitLab, or an outside sign-in service. A plugin is added by copying its file into the `sonarqube-extensions` volume.
- SonarQube sees its relay's address as the source of every management-page connection.
