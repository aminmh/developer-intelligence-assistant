---
title: "Check-in Plan Evidence Lines, Exports and the Roadmap Board"
status: draft
tags:
  - "component:check-ins"
---

## Purpose & Scope

How an improvement plan is read, exported and tracked: one evidence line per task with one Sentry link, Markdown, text and PDF exports, and the roadmap board developers move. Decision: @.archcore/check-in-calendar/roadmap-progress-is-set-by-developers-and-verified-by-evidence.adr.md. Writing and ranking the plan stays in @.archcore/check-in-calendar/check-in-improvement-plan.spec.md.

## Surface

- Python: `checkins/plan_links.py` (`evidence_summary`, `sentry_search_url`), `checkins/plan_export.py` (`plan_markdown`, `markdown_to_text`, `export`), `checkins/roadmap.py` (`RoadmapStore`, `verification`, `progress`).
- Internal routes: `GET /checkins/projects/{p}/plan/export?format=md|txt`; `GET` and `POST /checkins/projects/{p}/roadmap`; `PUT` and `DELETE /checkins/projects/{p}/roadmap/cards/{card_id}` (`{column?, before?, step?, done?, assign?, owner_sub?}`).
- Web proxy: the same paths under `/api/runtime/projects/:projectId/checkins/`; views `CheckInPlan.vue`, `CheckInRoadmap.vue`; `planExport.ts` (`markdownBlocks`, `markdownPdf`, `downloadFile`).
- Tables in `checkins.sqlite`: `improvement_roadmaps`, `improvement_roadmap_cards`, `improvement_roadmap_evidence`, `improvement_roadmap_activity`.

## Normative Behavior

1. WHEN the plan or roadmap is read, the service MUST add one evidence summary to each task or card.
2. The evidence summary MUST count cited items per source and how many are resolved, accepted or dismissed.
3. The evidence summary MUST report the Sentry issues behind the cited items as one count, their event total and one link.
4. WHEN a task cites one Sentry issue, the link MUST be its stored permalink.
5. WHEN a task cites several Sentry issues, the link MUST be one Sentry issue search for all of them.
6. The link builder MUST take the Sentry base from a stored http(s) permalink and give no link without one.
7. WHEN a plan is exported, the service MUST write it as Markdown or plain text, never another format.
8. The export MUST order tasks by band, number them, and leave dropped tasks out.
9. The export MUST give each task its why, numbered steps, done-when line, evidence line, effort, owner and status.
10. WHEN a PDF is requested, the web app MUST draw it from the exported Markdown.
11. WHEN a plan is saved as a roadmap, the store MUST add a card for each task lineage the board does not hold.
12. WHEN a plan is saved as a roadmap, the store MUST keep the column and ticked steps of cards already on the board.
13. WHEN a card is moved or a step ticked, the store MUST record the acting user in the roadmap activity.
14. The evidence check MUST NOT move a roadmap card.
15. WHEN every item a done card cites is closed, the roadmap MUST label it `verified`, else `still_seen`.
16. WHEN every item a card not yet done cites is closed, the roadmap MUST label it `looks_fixed`.
17. WHEN the roadmap is read, the service MUST recheck its evidence at most once every 15 minutes.
18. The web server MUST let members export, read the roadmap, move cards and tick steps.
19. The web server MUST let only operators save a plan to the roadmap, assign cards and remove cards.

## Constraints & Invariants

- One roadmap per project; cards are keyed by plan task lineage, so a regenerated plan never duplicates a card.
- The plan view offers no task status moves; tracking happens on the roadmap.
- The Plan and Roadmap views show each task's evidence summary, not its cited items; the responses still carry `evidence_ids`.
- Exports carry summaries and links only, the same redacted text the plan shows.

## Failure Behavior

- F1: IF the project has no plan, THEN export and save MUST answer 404.
- F2: IF a card belongs to another project, THEN the card routes MUST answer 404.
- F3: IF a move names an unknown column, THEN the web proxy MUST answer 400 and the internal card route 422.
- F4: IF a tick names a step outside the card or omits `done`, THEN the card route MUST answer 400.
- F5: IF the Sentry store cannot be read, THEN the summary MUST fall back to recorded event counts and give no link.

## Conformance

Python: `app/tests/test_checkin_roadmap.py`. Web: `web/tests/planExport.test.ts`, the roadmap tests in `web/tests/checkinRoutes.test.ts` and the plan and roadmap tests in `web/tests/checkinViews.test.ts`.
