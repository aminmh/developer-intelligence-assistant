---
title: "Automatic product bug reporting to GitHub"
status: draft
tags:
  - "api"
  - "frontend"
---

## Purpose & Scope
Developer Assistant reports its own unexpected failures to its product issue tracker. Reports about monitored applications are outside this contract.

## Surface
Settings & Connection controls installation-wide consent. The installation queues sanitized events; a maintainer-operated relay publishes GitHub issues without distributing GitHub credentials.

## Normative Behavior
1. The installation MUST default automatic reporting to inactive.
2. WHEN a global administrator disables reporting, the installation MUST discard pending reports and stop further delivery.
3. WHEN reporting is active, the installation MUST capture supported unexpected product failures using only approved diagnostic fields.
4. The relay MUST verify the release and submitted fields before publishing.
5. The relay MUST group repeated failures into one issue and distinguish observed evidence from unknown reproduction steps.
6. The settings interface MUST distinguish the saved preference from delivery status.

## Constraints & Invariants
Keep raw exception text, prompts, headers, project source, request data, and host paths out of persisted events and outbound reports. Only the relay holds GitHub credentials.

## Failure Behavior
1. IF delivery fails, THEN the installation MUST preserve the failing operation's normal behavior.
2. IF an abrupt exit lacks direct cause evidence, THEN the relay MUST describe the cause as unknown.

## Conformance
Exercise UI, server, API, and job failures with a published test manifest. Verify duplicate delivery, queue persistence, admin restrictions, removal of sensitive input, disabling during an outage, and graceful shutdown.