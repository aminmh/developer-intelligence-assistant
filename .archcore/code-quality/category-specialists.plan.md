---
title: "Turn Category Reviews into Specialists, Security First"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Declared Delta

- Creates: specialist configuration per category, read-only category tools over collected results, lead handoff between categories with a handoff round, probe proposals, and an optional per-project review memory.
- Modifies: @api/Python-Service/app/code_quality/category_review.py (configuration loading, tools offered, trace, merging), the review report block, and the Code Quality view.
- Retires: the hard-coded `CHECKLISTS` as the only source of a category's checklist (kept as the built-in default).
- Decision: @.archcore/code-quality/category-reviews-become-specialists.adr.md; contract: @.archcore/code-quality/budgeted-exploratory-review.spec.md clauses 13–30.

## Goal

Raise recall of the panel's decisive findings with verified citations, starting with Security, without a second scorer or separately coded agents, and keep one assessment under 10% of the panel's cost.

Baseline (task 30 of @.archcore/code-quality/close-assessment-gaps-with-panel-review.plan.md, skiplanner `09c17755`): recall by panel location 16 of 45 (36%) with reviews on; Security 20 against the panel's 30; about $0.55 per assessment.

## Architecture

One review loop runs every specialist. A specialist is an entry under `code_quality_review.specialists` naming checklist sources, extra tools, allowed probe kinds and budgets. Category tools read results this assessment already collected and return locations only, so citation checks are unchanged. `pass_lead` and `propose_probe` are request tools: the review service validates leads, and the probe planner of the live part validates proposals. The single scoring call stays the only scorer.

## Tasks

### Phase 0 — Contract

1. Accept the ADR and the amended review spec; confirm the `[assumption]` limits (handoff round size, proposals per category, written-assessment length). — @.archcore/code-quality/category-reviews-become-specialists.adr.md, @.archcore/code-quality/budgeted-exploratory-review.spec.md

### Phase 1 — Specialist configuration

2. Load `code_quality_review.specialists` with validation: unknown categories, unknown or non-read-only tools and over-limit budgets refuse the category's review with a configuration error; categories without an entry keep today's behaviour. — @api/Python-Service/app/code_quality/category_review.py (`load_config`), @api/Python-Service/app/config/orchestrator.yml
3. Move the built-in checklists into the default configuration without changing their text, so today's reports compare as before when no specialist entry changes them. — @api/Python-Service/app/code_quality/category_review.py (`CHECKLISTS`)
4. Record specialist configuration and review version in the report; mark comparisons non-equivalent when they differ (spec clause 12).

### Phase 2 — Category tools (Security first)

5. Security tools: taint paths (source, sink, intermediate locations), route authorization summary (protected, public, unprotected routes with handlers), and flow tracing from a handler. — @api/Python-Service/app/agent_tools/ (new), reading @api/Python-Service/app/code_quality/taint_analysis.py, @api/Python-Service/app/code_quality/route_authorization.py, @api/Python-Service/app/code_quality/flow_tracing.py
6. Configure the Security specialist with these tools and measure (Phase 6) before adding the others.
7. Remaining category tools: Performance (static findings by route, live benchmark and span results), Testing (test-to-code map), Architecture and Maintainability (design metrics, LCOM4 method groups), Accessibility (template findings, browser-audit results), Reliability (error-handling findings, live 5xx results). — @api/Python-Service/app/agent_tools/ (new), reading @api/Python-Service/app/code_quality/testing_checks.py, @api/Python-Service/app/code_quality/design_metrics.py and the live part

### Phase 3 — Leads between categories

8. Add `pass_lead` with citation checks; deliver leads to loops not yet started; run one bounded handoff round per category that received late leads. — @api/Python-Service/app/code_quality/category_review.py (`run_reviews`)
9. Merge overlapping findings within a category and link them across categories. — @api/Python-Service/app/code_quality/category_review.py

### Phase 4 — Probe proposals

10. Add `propose_probe`, offered only with a live target; hand proposals to the probe planner; record accepted and refused proposals; set confirmation states after the follow-up round. — @api/Python-Service/app/code_quality/category_review.py, the live module from @.archcore/code-quality/implement-live-target-evidence.plan.md (depends on its Phases 1 and 2)

### Phase 5 — Optional memory

11. Add the per-project review memory setting, off by default, changeable by project operators and admins. — @api/Python-Service/app/code_quality/public_routes.py (settings storage pattern), @web/src/components/code-quality/PublicRouteSettings.vue
12. When on, seed each specialist with its category's kept findings from the most recent completed report; record the source report id; fall back to no memory with a reason when it cannot be loaded. — @api/Python-Service/app/code_quality/service.py (`ReportStore`), @api/Python-Service/app/code_quality/category_review.py

### Phase 6 — Measurement (Security first)

13. Run the Security specialist on skiplanner `09c17755` with reviews on; record recall with @api/Python-Service/scripts/panel_recall.py `--report`, the Security score, rejected citations, tokens, cost and time; compare with the baseline. — needs the remote model; user approval before running
14. Rerun on pizza-builder `1670d9e` without retuning; check that error-severity findings in a sample are real and the report is not flooded.
15. If Security improves, add the other specialists' tools and repeat tasks 13–14 for the whole assessment; otherwise record why in Clarifications and stop.
16. Run once with handoffs on and once off on skiplanner to measure what leads between categories add. — user approval before running

### Phase 7 — View

17. Show per specialist: tools used, handoffs given and received, proposals and their outcomes, written assessment, and whether memory was used and from which report. — @web/src/components/CodeQualityView.vue
18. Add the memory setting to the project's Code Quality settings.

## Acceptance Criteria

- With no specialist entries, reports match today's review behaviour and compare as equivalent apart from the review version.
- With the Security specialist, Security recall by panel location on skiplanner rises above the baseline, and the Security score lies within one panel point of 30 or the report explains the difference with evidence. [assumption: no fixed recall target for Security alone]
- Whole-assessment recall reaches the existing 40% target (counting one-call-hop locations) with every accepted finding's citation verified.
- One full assessment with all specialists costs under 10% of the panel's $98.6 and finishes within the agreed time.
- No specialist sends HTTP, scores a category, or changes another category's findings itself.
- Memory is used only when the project turned it on, and the report says so.

## Dependencies

- @.archcore/code-quality/assessment-review-explores-code-with-budgeted-tools.adr.md — the review loop this plan extends.
- @.archcore/code-quality/close-assessment-gaps-with-panel-review.plan.md — baseline, gold set and harness.
- @.archcore/code-quality/implement-live-target-evidence.plan.md — live findings as leads and the follow-up round for proposals.
- False-positive marks in @api/Python-Service/app/code_quality/false_positives.py — unchanged and independent of memory.
- Hazard: tuning the Security specialist on skiplanner overfits it → task 14 runs pizza-builder without retuning.
- Hazard: handoff rounds and proposals raise token use → bounded per category and counted in the global token cap; measured in task 16.
- Hazard: memory repeats old findings that were fixed → findings from memory are leads to recheck, kept only with fresh citations.

## Clarifications
