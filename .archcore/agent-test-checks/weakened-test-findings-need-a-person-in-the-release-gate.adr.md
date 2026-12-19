---
title: "Weakened-Test Findings Go to the Release Gate and Only a Person Accepts Them"
status: draft
tags:
  - "release"
  - "agent-tools"
---

## Context

A weakened test is sometimes right: a feature was removed, a requirement changed, a flaky test was parked with a ticket. The check cannot know the intent, so a person has to decide. The release gate already turns regression evidence into findings with effects (`blocks`, `needs_acceptance`, `advisory`), and only an operator or admin in a browser session can accept a finding (release gate clause 16). Coding agents now act with IDE tokens, and CI acts with CI tokens.

## Decision

1. The gate gains a check, `tests`, owning the category `test_integrity`. Each weakened-test finding becomes one gate finding.
2. Effects: the six `confirmed` signals and an `expectation_changed` with a behavior change behind it are `needs_acceptance`, so the gate is `conditional` until a person accepts them. The other `probable` signals and `coverage_excluded` are `advisory`.
3. No weakened-test finding is `blocks`. A person can always accept a weakening with a reason.
4. An acceptance is keyed by signal, file and test id, so it carries to later checks against the same baseline until it expires (release gate clause 25).
5. Acceptance stays browser-only. A request to accept with an IDE, CI or agent token is refused, and the tools expose no accept or dismiss action.

## Alternatives

- **Block the gate on every weakened test.** Too strict: legitimate test removals would stop releases, and teams would turn the check off.
- **Advisory only.** Easy to ignore, which is the failure this feature exists to prevent.
- **Let the agent explain and accept with a reason.** Rejected: the agent that weakened the test would grade itself.

## Consequences

- Teams see weakened tests where they already decide releases, with no new place to look.
- Signal precision can be measured from acceptance reasons; a signal people accept most of the time can be demoted to advisory with a policy version bump.
- Proposed 2026-12-19; `draft` until the user accepts it.
