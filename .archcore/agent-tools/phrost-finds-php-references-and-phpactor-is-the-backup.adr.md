---
title: "phrost Finds PHP References, and phpactor Is the Backup"
status: accepted
tags:
  - "api"
  - "code-quality"
---

## Context

The references stage asks a PHP language server who uses each definition. phpactor answered 3,747 of the 14,207 definitions of skiplanner in its 900 s, with three processes, so coverage of a large project never became complete. On 2026-12-30 two servers written in Rust ran over the same revision (i7-11700, one process, through the same driver), and their answers were compared with phpactor's on the 3,722 definitions that all three had answered.

| | phpactor | PHPantom 1.1.0 | phrost 0.1.6 |
|---|---|---|---|
| Answered | 3,747 of 14,207 | 15,688 of 15,688 | 16,644 of 16,644 |
| Time | 900 s, unfinished | 238 s | 165 s |
| Of phpactor's 4,275 use sites | all | 94% | 97% |
| Use sites that no other server has | 5 | 880 | 152 |

Of the 124 use sites that phrost lacks, 121 name the overriding method of the concrete class where phpactor names the abstract one. PHPantom credits a call to unrelated classes that have a method of the same name.

## Decision

- phrost runs first for PHP (`index.first` in @api/Python-Service/app/config/lsps.yml). phpactor runs when phrost is not installed, does not start, or leaves 50 requests in a row without an answer.
- Both images install one version, pinned by version and SHA-256.
- phrost runs without network access (@api/Python-Service/app/lsp/no_network.py): a seccomp filter refuses every socket that is not local. It does not start without that filter.
- phrost builds only on stored answers of its own version. phpactor may build on phrost's.
- `LSP_INDEX_PHP_PHROST=false` turns phrost off.
- Checks of generated PHP code stay with phpactor and PHPStan.

Decided by the user on 2026-12-30 ("phrost, phpactor backup").

## Alternatives

- **PHPantom.** Rejected: it is better known (about 1,400 stars), but it reports many wrong use sites.
- **phpactor alone, tuned.** Rejected: three processes with a JIT did not make coverage complete.
- **phpactor asked per call site.** Rejected: 17 lookups per second, for about 100,000 use sites in `src/`.
- **Intelephense.** Not tried: its licence needs a check before it can ship in the images.

## Consequences

- With the driver's final settings, skiplanner is complete in 121 s, and in 7 s after an edit to one file. The API container's process memory peaked at 615 MiB.
- Coverage of large PHP projects becomes complete, so the parser's PHP references are now replaced there. Of the parser's 14,002 references between project symbols, phrost lacks 150; the sampled ones are mostly the same call on another line of a statement.
- phrost was seven weeks old with no stars when it was chosen. If it is abandoned, phpactor remains and only speed is lost.
- phrost names every anonymous class `class@anonymous`, which the graph cannot hold. The driver leaves such classes out, and a use inside one belongs to the function around it.
- The filter does not limit which files phrost can read in the container.
- A run still keeps at most 50,000 references; skiplanner has 42,431. A larger project stays `partial`.
