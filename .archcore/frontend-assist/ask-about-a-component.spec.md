---
title: "Ask AI About the Selected Component"
status: draft
tags:
  - "api"
  - "frontend"
surface: behavior
---

## Purpose & Scope

Normative for questions a developer asks DIA's own AI in the component inspector's panel, about the component they selected on their running page. The answer comes from the same service as the chat; it explains or suggests, and changes nothing.

Not covered: edits. The developer hands a request to their own coding agent (@.archcore/frontend-assist/agent-project-reads.spec.md), which edits their checkout.

## Surface

- `POST /api/ide/projects/{project}/ask`: `component`, `app`, `revision_id`, `element` as for the selection, plus `question` and `conversation_id`. Answers with the chat's server-sent events.
- `POST /answer/stream` and `POST /answer` take `selected_component` (`id`, `app`, `element`). Code: @api/Python-Service/app/projects/frontend/component_context.py.
- Panel: @extension/live-screens/inspect/panel.js; stream and Markdown: @extension/live-screens/inspect/answer.js.

## Normative Behavior

1. WHEN a question names a selected component, the answer service MUST give the model that component's place in the UI map, the source of its file and, for Angular, its template and up to two style files, all from the answering revision.
2. WHEN code is retrieved for such a question, the search MUST include the component's name and file. Rationale: "why is this slow?" finds nothing by itself.
3. The page MUST supply only the component's id and the pressed element's tag and class names. Everything else the model reads about it MUST come from the project.
4. WHEN a file is a credential file, is excluded or lies outside the project, it MUST be left out; secrets in the other files MUST be redacted.
5. The model MUST be told that it cannot edit files, and that the source may be older than the working copy.
6. WHEN the question continues a conversation, the earlier questions and answers of its owner MUST be given to the model.
7. The panel MUST write answers as text, never as HTML.
8. WHEN the developer presses Stop, closes the panel or leaves the page, the model's answer MUST be stopped.
9. WHEN the developer sends a request or an answer to their coding agent, the extension MUST save it with the selection, and the agent MUST be told that nobody has checked the answer.

## Constraints & Invariants

- Only personal IDE tokens may ask: every question uses the owner's model. At most two questions of a person are answered at a time.
- The project's consent for the external model applies before anything is read (@.archcore/agent-tools/remote-model-source-access-requires-project-consent.adr.md).
- Business rules are not part of these answers.
- What is typed in the panel does not reach the page's own handlers in the bubbling phase.

## Failure Behavior

1. IF the component is not in the revision's UI map, THEN the answer MUST be an error that asks to select it again, and the model MUST NOT be called.
2. IF the AI pauses for a tool approval, THEN the panel MUST send the developer to DIA's chat, where approvals work.
3. IF the stream ends without a result, THEN the panel MUST say that the answer is not finished.

## Conformance

`tests/test_frontend_component_context.py` (clauses 1 to 5, failure 1, consent); @web/tests/ideImpactRoutes.test.ts (tokens, limits); @extension/live-screens/inspect/answer.test.js (clause 7, failure 2); `ide/mcp/test_dia_mcp.py` `SelectedComponentTest` (clause 9). Clauses 6 to 8 and typing were checked on 2026-12-23 in Chromium with a scripted model; that run is not in the repository.
