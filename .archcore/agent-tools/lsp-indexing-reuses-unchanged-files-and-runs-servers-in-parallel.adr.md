---
title: "LSP Indexing Reuses Unchanged Files, Runs Servers in Parallel per Host, and Retries Slow Requests Last"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Context

Index-time language servers feed the symbol graph (@.archcore/agent-tools/language-servers-feed-the-symbol-graph-at-index-time.adr.md). The driver (@api/Python-Service/app/lsp/indexer.py) asks one phpactor process, one definition at a time, for `references`, then `implementation`, within `request_timeout: 15` and `run_timeout: 900` seconds (@api/Python-Service/app/config/lsps.yml).

Measured on 2026-12-07 on skiplanner `develop` d1053a3d4907 (2,033 PHP files, none under `vendor/`), running the step alone as indexing runs it:

- Prepare (`phpactor index:build`) 9 s; `documentSymbol` 2,033 requests in 15 s (p50 6 ms).
- `references` 2,019 requests in 882 s, then the 900 s run timeout: 2,019 of 17,256 definitions (12%) were queried; `implementation` never ran; status `partial`.
- `references` latency p50 72 ms, p95 1.06 s, mean 437 ms; 24 requests hit the 15 s timeout (about 360 s, 41% of the step). The timed-out definitions are base-class and interface members (`AbstractNotification::getTokens`, `EmailNotificationInterface::setTo`), whose callers are high-value edges.
- The whole index took 16 minutes, so this step is about 94% of it. Every skiplanner revision repeats it from scratch, and each one stops at the same first 12%.
- Querying every definition one at a time would take about 2 hours (17,256 × 0.44 s).

Memory: python_api is capped at 1.5 GiB for the 8 GB laptop target and already peaks at about 1.1 GiB with one phpactor of about 390 MiB (@.archcore/installation/local-mode-fits-an-8-gb-machine-with-hosted-models.adr.md). The analyzer worker has 4 GiB and 2 CPUs (@api/analyzer-worker/remote-worker.compose.yaml).

## Decision

- **Reuse across revisions.** Each LSP run stores its export, with every definition's query state, keyed by the revision's source archive checksum. The next revision of the project starts from the previous stored export: references whose source file is unchanged are kept; in each changed file, every identifier that spells a project definition is looked up with go-to-definition, and each answer becomes a reference from that file; only definitions no earlier run answered (new ones first) get a project-wide `references` query; files that disappeared drop their references. A server without go-to-definition falls back to re-querying every definition whose name appears in a changed file.
- **Amended 2026-12-08.** The first version re-queried every definition named in a changed file. On skiplanner one edited controller named 684 definitions, mostly common, slow names (`get`, `Request`), and the run spent its whole 15 minutes on 308 of them. The user chose per-call-site lookups ("Yes, switch").
- **Coverage grows.** Time left after the changed set goes to definitions the previous run never queried, so coverage accumulates across revisions instead of stopping at the same first 12%.
- **Parallel servers per host.** The driver runs N language-server processes over one shared queue of definitions. N is a setting per host: 1 inside python_api by default (the 8 GB budget stands), 3 on the analyzer worker. An operator may raise it with the container's memory.
- **Amended 2026-12-30.** In python_api, N follows the container's memory limit: 1 at the default 1,536 MiB, one more for each 450 MiB above it, at most 3 and at most half the CPUs. The installer sets the limit to 2,560 MiB where Docker has 16 GB; smaller machines keep the 8 GB budget. The user asked for the number to follow the machine's memory. phpactor also runs with PHP's opcache and JIT on. Measured on skiplanner (i7-11700, the same 600 definitions, `references` time): 1 server with JIT 130 s, 3 with JIT 60 s, 6 with JIT 68 s, 6 without JIT 112 s.
- **Slow requests last.** `references` uses a short timeout (3 s); a definition that times out is retried after all others with the long timeout (15 s) while run time remains, so high-value but slow definitions are not lost. Since 2026-12-30 the stored export also names the definitions that timed out, and the next run asks them after the rest of the backlog: in a 180 s trial that continued a stored export, they took the whole run (43 requests, 40 timeouts, no new answer). With 3 servers and the slow ones last, a 100 s run on the same export added 407 answers. An export stored before this change does not name them; there, what is unanswered before the last answered definition counts as slow.

Decided by the user on 2026-12-07 ("Plan all three"; parallelism "per host").

## Alternatives Considered

- **Rewrite the driver, or replace phpactor with a Go or Rust indexer.** Rejected for now: the time is phpactor's per-definition answers, not the Python around them; a replacement would have to match phpactor's precision first. The Oxc spike reached the same conclusion for JS/TS (@.archcore/frontend-assist/tree-sitter-stays-the-js-ts-facts-parser.adr.md).
- **Raise `run_timeout`.** Rejected alone: a full serial run takes about 2 hours per revision.
- **Short timeout only, no retry.** Rejected: the definitions that time out are base-class and interface members whose callers matter most.
- **Three servers everywhere.** Rejected by the user: python_api would need about 3 GiB, past the 8 GB laptop target.

## Consequences

- A re-index after a small change costs the changed set plus a share of the backlog, not a full 15-minute run [expected].
- Coverage is reported complete only once every definition is queried or reused, so early revisions of a large project still read `partial`.
- A reused reference can be stale only if a change in one file alters what an unchanged file's call resolves to (for example a new overriding method); those edges stay until the target is queried again from the backlog.
- A call site that the server cannot resolve by go-to-definition (dynamic calls) is lost for that changed file until a later `references` query on its target.
- Stored exports add storage per distinct archive; revision removal deletes them with the repo map.
- Since 2026-12-30 phrost answers for PHP first, with one process; the server count, the JIT and the slow-last order matter for PHP when phpactor runs (@.archcore/agent-tools/phrost-finds-php-references-and-phpactor-is-the-backup.adr.md).
- With N=1 in python_api, local speed comes from reuse, the JIT and the retry pass; parallel speed needs the worker or more container memory.
