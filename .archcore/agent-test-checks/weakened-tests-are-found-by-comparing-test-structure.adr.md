---
title: "Weakened Tests Are Found by Comparing Parsed Test Structure Across Revisions"
status: draft
tags:
  - "regression"
  - "agent-tools"
---

## Context

Coding agents write tests quickly, and when a test fails they often change the test instead of the code: a skip marker, a looser assertion, a new expected value, a mock of the code under test, a lower coverage threshold. A reviewer reading a large diff misses these. The regression check already loads the base and candidate revisions of a pair, and the language plugins already list tests (`test_conventions`). The PHP facts exporter records every `$this->...` call with literal arguments, and Python and JavaScript facts come from `ast` and Tree-sitter.

## Decision

1. A new capability, `test_assertions`, gives each test's marker, assertions (kind, strength, a digest of the expected value), mock targets and body digest. Language plugins provide it, because assertion styles belong to runners, not frameworks.
2. The checker matches tests across the pair by file and test id, and pairs a removed and an added test with the same body digest as a move.
3. Ten signals are computed from that structure (spec clauses 5-14). Six are certain from structure (`confirmed`): removed, skipped, focused, assertions dropped, assertion loosened, threshold lowered. Four need a person to look (`probable` or advisory): expectation changed, mock added, snapshot rewritten, coverage excluded. An eleventh signal, `mock_drift`, compares front-end mocks with the back end (@.archcore/agent-test-checks/front-end-mocks-are-checked-against-the-back-end-dia-indexes.adr.md).
4. An `expectation_changed` finding is joined with the regression check's own evidence: when a route the test reaches shows replay differences or a `suspected_regression` verdict, the finding says the test was updated to match a behavior change.
5. No model decides whether a test was weakened. Commit authors are not read.

## Alternatives

- **A model reviews each test diff.** Good at explaining intent, but its answers vary between runs, an agent can argue with it in comments and code, and the gate needs the same findings for the same pair (release gate clause 19). A model may later summarize findings for a person, never create or clear them.
- **Text diff heuristics** (a regex for `skip` or `assertEquals`). Cheap, but moved files, reformatting and renamed helpers produce noise, and expected values cannot be compared.
- **Require a mutation run on every change.** The best measure of test strength, but it needs the developer's run and minutes to hours of time, so it cannot be the first line. Mutation results still feed the tools and verification.
- **Detect agent-written commits and check only those.** Rejected: authorship is unreliable, people weaken tests too, and the Git history module deliberately drops authors.

## Consequences

- The check runs inside the regression check's static step, so every pair the release gate compares gets it, including commits the index hook indexes.
- The PHP provider reads assertion calls from existing facts; coverage-exclusion comments may need the exporter to keep comments (plan T3).
- Assertion helpers the provider does not recognize (a project's own `assertValidUser()`) count as one assertion of unknown strength; loosening inside them is not seen.
- Proposed 2026-12-19; `draft` until the user accepts it.
