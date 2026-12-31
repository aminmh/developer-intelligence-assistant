---
title: "Python Calls Are Linked by Following Imports, Not by a Language Server"
status: draft
tags:
  - "agent-tools"
  - "api"
---

## Context

Python is the first language to improve after the comparison with Graphify (user, 2026-12-31). @.archcore/agent-tools/language-servers-feed-the-symbol-graph-at-index-time.adr.md intends a language server per language. For Python that would be Pyright, or its fork basedpyright, which installs from PyPI with its own Node. The other way is to follow imports in the parser DIA has.

Both were built as prototypes and measured on 2026-12-31 on the user's PC, against Graphify 0.9.139:

| | Today | Follow imports | basedpyright |
|---|---|---|---|
| Flask, of Graphify's 256 calls | 89 (35%) | 181 (71%) | 235 (92%) |
| Flask, between files, of 84 | 0 | 74 | 77 |
| Flask, missing without functions passed as values | 99 | 7 | 6 |
| Flask, time and peak memory | 0.6 s | 0.4 s, 37 MiB | 9 s, 717 MiB |
| DIA's API (1,039 files), of 7,688 | 2,015 (26%) | 6,681 (87%) | none: it stopped |
| DIA's API, between files, of 1,832 | 0 | 1,579 | none |
| DIA's API, time and peak memory | not measured apart | 8.5 s, 486 MiB | 541 s, 4,725 MiB |

On DIA's API, basedpyright ended after 541 s and 18,179 requests, before it gave a result. It was tried once.

A language server also counts a function that is passed as a value. That explains most of its lead on Flask: without those, both miss about the same.

basedpyright confirms 341 of the 351 calls that following imports found on Flask. Most of the other 10 come from `import json` inside `flask/json/`, which the prototype took for the package itself and the spec excludes. On DIA's API, 30 of 30 calls picked at random, which Graphify does not have, were right.

## Decision

- The Python parser follows imports, base classes, annotations and constructors (@.archcore/graph-gaps/python-calls-between-files.spec.md).
- No Python language server runs at index time.
- SCIP on an analyzer worker stays as it is and still wins over the parser.

Decided by the user on 2026-12-31, from these measurements. Built the same day; the finished parser takes 15.5 s and 136 MiB for DIA's API, because it reads each file twice instead of keeping every syntax tree.

## Alternatives

- **basedpyright at index time.** It knows more types and needs no rules of our own. Rejected for now: on DIA's API it peaked at three times the whole memory of the API container (1,536 MiB), it adds a second Node program to the image, and its advantage is small on the calls that matter to impact.
- **Both.** Rejected: two producers for a small gain.
- **Import Graphify's edges.** Ruled out by @.archcore/graph-gaps/graph-gaps.spec.md.

## Consequences

- Every install gets Python calls between files, also without a worker, within the parser's time.
- DIA keeps rules for Python's imports. A layout they do not know shows up as `few_cross_file_calls` or in `just graph-gaps`.
- Calls on values with inferred types stay missing. If a real project needs them, this decision is open again.
