---
title: "AI Decides a Repository's Stack; Parsers Read It"
status: draft
tags:
  - "api"
  - "frontend"
---

## Context

Linked repositories need to know what each repository holds: which applications, which side of the API, which framework. Package-name rules in several places decided this (`find_apps`, `find_backend`, each plugin's `detect`). They miss workspaces and unknown frameworks, and each new stack needs another rule.

## Decision

A separate layer, @api/Python-Service/app/projects/stack/, collects evidence, lets the external model decide, checks the answer and stores it.

- The layer's code names no framework. The model picks a parser from the list the plugins register, or none.
- The model decides *what* a repository is. Parsers still extract routes and requests, so results stay exact and repeatable.
- For a stack without a parser, the model extracts routes or requests with file and line. Every line is checked against the source, and the results are marked as found by AI.
- The decision is stored by a hash of the evidence. The same source gives the same answer without a second call.
- An operator's correction wins and is kept.
- Linked features never fall back to the old rules. Without consent, a model or enough confidence, they ask an operator.

This reverses the note in `llm_detect.py` that static detection is the source of truth, for linked repositories only. Other features use a stored decision when there is one and otherwise behave as before.

## Alternatives

- **Extend the rules.** Repeatable and free, but every new stack needs code. The owner rejected it.
- **Let AI also extract routes everywhere.** One path for all stacks, but slower, costlier and not repeatable where a parser already exists.

## Consequences

- A project needs the setting that allows its source to go to the external model, or an operator's choice.
- The model can be wrong, so the screen shows the reason and confidence and offers a correction.
- In a trial on 2026-12-27 with the configured model, 15 synthetic repositories and three real ones got the right parsers after one prompt correction. Some full-stack frameworks were called both front end and back end.
- The old rules remain in other features. Removing them is separate work.
