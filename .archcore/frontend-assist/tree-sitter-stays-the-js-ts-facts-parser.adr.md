---
title: "Tree-sitter Stays the JS/TS Facts Parser; Recognizers Check Import Origin Instead of Names"
status: accepted
tags:
  - "api"
  - "frontend"
---

## Context

The UI map (@api/Python-Service/app/projects/ui_source/ui_map.py) reads JS/TS with Tree-sitter in-process and recognizes HTTP clients by a name regex (`_HTTP_CLIENT`) and stores by function name (`_STORE_CALLS`), so it missed all 19 Vue generated-client calls, all 19 React routes whose paths are constants in other files, and 6 of 19 held-out axios calls. A spike on branch `spike/oxc-facts` (commits d700d6f–856ab90) compared it with an Oxc producer in the analyzer worker on four pinned RealWorld front ends: Oxc reached 100% recall on HTTP calls plus components against 86% for Tree-sitter, but every Tree-sitter miss traced to recognizer logic, not to the parser. Oxc resolved local imports at the same rate (100/78/100/100% against 99/76/100/99%), ran no faster (0.037–0.055 s against 0.029–0.045 s per sample), and returned an empty AST on any syntax error.

## Decision

Keep Tree-sitter (`tree-sitter-language-pack` 1.22.1, @api/Python-Service/requirements.txt) as the in-process JS/TS parser of the front-end facts layer, and port the spike's import-aware recognizers into Python on top of it: client, store and component recognition by import origin, constant values followed across files, object-configured `request({path|url, method})` calls, and tsconfig `extends`/`references` resolution with a fallback to `_Resolver`.

## Alternatives Considered

1. Oxc (`oxc-parser` 0.159.0, `oxc-resolver` 11.24.2) in the analyzer worker — rejected because its measured gains came from the recognizer design that Tree-sitter can carry, while it ties the UI map to the worker's per-project consent and Developer Mode, adds a second language for extractor code, keeps 0% of AST facts from truncated Angular files against 10% for Tree-sitter, and exposes no scope analysis on npm.
2. SWC (`@swc/core`) — rejected because it needs the same Node or Rust toolchain that the Python service image lacks, parses no Vue or Angular templates, and ships no import resolver.
3. Keep the current name-based recognizers unchanged — rejected because they miss generated clients, cross-file route constants and `new QueryClient()` stores on current React and Vue code (recall 0/19 on Vue HTTP calls and React routes in the spike).

## Consequences

Positive:

- The UI map keeps running in-process for every project, without worker consent or Developer Mode (@api/Python-Service/app/projects/frontend/service.py).
- [expected] Recall on the spike samples reaches the Oxc producer's level: HTTP calls plus components from 86% to 100%, React routes from 0% to 100%, measured with `python -m spike_oxc.compare` against the gold sets.
- Files with syntax errors keep the facts Tree-sitter recovers (10% of AST facts on the truncated Angular files, 80% on Vue).

Negative:

- The import-origin and cross-file constant logic is written in Python over Tree-sitter nodes; the spike's `facts.mjs` (500 lines of JavaScript, @api/analyzer-worker/oxc_spike/facts.mjs on `spike/oxc-facts`) is a reference, not reusable code.
- Scope analysis stays approximate: bindings come from import declarations and module-level constants, not from a semantic model, so shadowed names inside functions can be misread [expected].
- JSX `<Route path>` routes through wrapper components (`GuestOnlyRoute` in the held-out sample) stay a recognizer gap for both parsers until a plugin handles them.

## Superseded when

- The facts layer moves into the analyzer worker for another reason, so a Node dependency there costs no extra consent or isolation.
- A recognizer needs scope analysis that import declarations cannot give, measured as a held-out sample where binding errors cost more than 5 points of recall, and `oxc_semantic` or a type checker becomes worth a Rust or Node binary.
- `tree-sitter-language-pack` drops or freezes the `typescript`, `tsx` or `vue` grammars.
