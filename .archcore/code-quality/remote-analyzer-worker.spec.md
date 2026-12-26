---
title: "Remote Analyzer Worker and SonarQube"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Purpose & Scope

This specification defines the optional, isolated analyzer worker that a project can run remotely beside SonarQube. There is no local worker (@.archcore/code-quality/sonarqube-only-through-remote-worker-joern-removed.adr.md).

## Surface

- Project settings and the consented worker target: @api/Python-Service/app/analyzer_worker/settings.py, stored in the assessment store's file.
- Worker transport: @api/Python-Service/app/analyzer_worker/client.py; SCIP and language-server jobs with their validation: @api/Python-Service/app/analyzer_worker/index_jobs.py
- Assessment jobs and their validation: @api/Python-Service/app/code_quality/remote_worker.py; analyzer capabilities and the SonarQube runner: @api/Python-Service/app/code_quality/external_analyzers.py
- Worker runtime and image: @api/analyzer-worker/
- Remote SonarQube services and the networks: @api/analyzer-worker/sonarqube-only.compose.yaml; the worker and its relay: @api/analyzer-worker/remote-worker.compose.yaml; the program both relays run: @api/analyzer-worker/relay.py
- Setup and deployment guidance: @web/src/components/checkins/ExternalAnalyzerSetup.vue and @README.md

## Normative Behavior

1. WHEN an administrator configures a worker, the settings API MUST scope its endpoint and certificate identity to the authorized project.
2. WHEN a project enables the worker, the project owner MUST consent to sending selected source to that worker.
3. WHEN an assessment starts, the API MUST send only the selected immutable revision files and effective exclusions.
4. WHEN the API connects to a remote worker, the API MUST authenticate with mutual TLS.
5. WHEN the API connects to a remote worker, the API MUST verify the saved certificate fingerprint.
6. WHEN the worker accepts a job, the worker MUST validate its schema, revision identity, bundle digest, inventory, and size limits.
7. WHEN the worker runs an analyzer, the worker MUST use fixed application-owned arguments.
8. WHEN the worker runs an analyzer, the worker MUST NOT execute project scripts.
9. WHEN the worker runs SonarScanner, the worker MUST require separate project consent for the configured SonarQube destination.
10. WHEN the worker runs a SonarQube job, the worker MUST keep its token in memory only for that job.
12. WHEN a worker job executes, the worker MUST enforce CPU, memory, disk, wall-time, concurrency, and output limits.
13. WHEN a worker completes or stops a job, the worker MUST delete source bundles and temporary artifacts.
14. WHEN the worker accepts a SonarQube endpoint, the worker MUST restrict it to the colocated approved SonarQube service.
15. WHEN the worker returns findings, the worker MUST include job identity, analyzer versions, coverage, and normalized results.
16. WHEN the API receives results, the API MUST validate schema, size, revision identity, paths, and line ranges.
19. WHEN a worker image is built, the build MUST pin analyzer versions and verify downloaded artifacts.
20. WHILE a worker job executes, the worker MUST NOT download analyzer binaries or rules.
26. WHEN the remote services start, the Compose files MUST attach the worker, SonarQube, and its database only to internal networks in isolated gateway mode.
27. WHEN a client connects to a published port, the relay MUST pass the bytes unchanged to the one service it was started for.
28. WHEN a relay starts, the Compose files MUST give it no certificate, key, or credential.
29. WHEN SonarQube reports any status other than `UP`, its health check MUST fail.

Rules 7, 8, 12, 19 and 20 also apply to language fact producers the worker runs (`ts-facts`): the API uses the worker's producer only at exactly its own version (@.archcore/code-quality/language-fact-producers.spec.md, rules 14–16).

## Constraints & Invariants

- The remote host runs SonarQube, PostgreSQL, the isolated analyzer-worker container, and a relay for each published port, not the Developer Assistant API or repository checkout.
- Fingerprint discovery verifies the worker certificate chain and endpoint hostname before returning only its SHA-256 fingerprint; it sends no source.
- Only an explicitly consented selected source bundle crosses from the application host to the remote worker.
- SonarQube source upload requires separate per-project consent.
- The remote worker API is reachable only over a private approved network and mutual TLS.
- The worker can open connections only to the colocated SonarQube service and the relay: not to the internet, public DNS, or the remote host (@.archcore/code-quality/analyzer-worker-has-no-way-out-except-sonarqube.adr.md). Checked by @api/Python-Service/app/tests/test_analyzer_worker_network.py.
- The remote host runs Docker Engine 28.0 or newer, which added the isolated gateway mode.
- SonarQube can open connections only to its database and to containers on the worker's and its relay's networks. Its management page stays on the remote host's loopback address, published by `sonarqube-relay`.
- SonarQube's telemetry and update checks are off, because they need the internet.
- Worker execution remains non-root, read-only where applicable, and resource-limited.
- SonarQube credentials remain in the application host OS credential store and are omitted from reports and logs.
- Worker results are untrusted until the API validates and normalizes them.
- Only the project's own enablement and consent settings gate its worker; there is no global switch.

## Failure Behavior

1. IF worker consent is absent, THEN the API MUST NOT transfer source to the worker.
2. IF worker TLS identity or fingerprint validation fails, THEN the API MUST stop before source transfer.
3. IF SonarQube consent is absent, THEN the worker MUST NOT submit source to SonarQube.
4. IF a worker job exceeds a configured limit, THEN the worker MUST stop it, remove temporary data, and return a bounded failure.
5. IF a worker response is malformed, oversized, or mismatched to the revision, THEN the API MUST reject it.
6. IF an analyzer fails, THEN the report MUST mark its coverage unavailable or partial without treating missing findings as zero findings.
9. IF worker transport fails, THEN the API MUST distinguish DNS, timeout, connection refusal, certificate verification, and other TLS failures without exposing raw exceptions.

## Conformance

A conforming setup runs the isolated worker and SonarQube services remotely, and uses mutual TLS and explicit project consent for source transfer.