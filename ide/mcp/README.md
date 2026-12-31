# Developer Assistant MCP server

Lets a coding agent (Claude Code, Codex, or any MCP client) work with what Developer Assistant knows about the project:

- **Project knowledge, before a change.** The front end's routes, components, stores and HTTP requests; the API contracts the project owns or uses, with their schemas; how the code agrees with them; which front ends call an endpoint; and typed client code generated from a contract.
- **Independent verification, after a change.** Developer Assistant compares the change with its base commit, checks it against the agent's declared intent, and answers `pass`, `attention`, `block` or `incomplete`, with the evidence behind it.
- **Test tools.** What to test first, the tests a change weakened (removed, skipped, focused or loosened), the verdicts on the reports of your test runs, and uploading those reports.

The server is one Python file with no dependencies (Python 3.9+). It runs on your machine over stdio and calls the Developer Assistant IDE API with your IDE token. It stores nothing.

## Before you start

1. **An IDE token.** Create a personal one in Developer Assistant under **Settings → IDE tokens**. Reading tools need read access to the project, so a teammate token works for them too. Starting a verification or uploading test results needs a personal token and operator access.
2. **An indexed project.** The UI map, contract checks and consumers come from the newest indexed revision.
3. **For verification: working-tree sync** for the folder the agent edits. Start it in the desktop helper, so uncommitted changes reach Developer Assistant. Without it, verify a pushed commit instead (`candidate` = its SHA).

On the computer that runs Developer Assistant, `just mcp-setup` (or **Connect a coding agent (MCP)** in `just menu`) does the setup below for you.

## Claude Code

```bash
claude mcp add developer-assistant \
  --env DIA_URL=https://dia.example.com --env DIA_TOKEN=ide_… \
  -- python3 /path/to/ide/mcp/dia_mcp.py
```

## Cursor

In `.cursor/mcp.json` (the project) or `~/.cursor/mcp.json` (every project):

```json
{
  "mcpServers": {
    "developer-assistant": {
      "command": "python3",
      "args": ["/path/to/ide/mcp/dia_mcp.py"],
      "env": { "DIA_URL": "https://dia.example.com", "DIA_TOKEN": "ide_…" }
    }
  }
}
```

## Codex

In `~/.codex/config.toml`:

```toml
[mcp_servers.developer-assistant]
command = "python3"
args = ["/path/to/ide/mcp/dia_mcp.py"]
env = { DIA_URL = "https://dia.example.com", DIA_TOKEN = "ide_…" }
```

`DIA_PROJECT` is optional. Without it, the project is matched from the folder's `origin` git remote.

## Tools

Every tool takes an optional `project`; without it, the project is matched from the folder's git remote.

### Project knowledge (read-only)

| Tool | What it does |
|---|---|
| `get_ui_map` | Routes of an Angular, React, Vue or Svelte project and the component each renders, with totals and the components nothing uses (`unused_components`). A route with resolvers, guards or data functions (`resolve`, `canActivate`, `loader`, `beforeEnter`…) lists them under `hooks`, and the requests they make under `route_requests`. With `search` (a route, component or file), each matching component comes with what it uses, what uses it, its stores and its requests. |
| `get_component` | One component by name or file: its `inputs`, `outputs` and `slots`, the routes that render it (`layout_of` for a layout), the components it uses and that use it, its stores, and its requests, marked `through_imports` when an imported module makes them. `field_reads` lists the response fields it reads per request; `field_reads_incomplete` names the requests whose result it passes on where the map cannot follow it. |
| `get_selected_component` | The component the user selected in their running app with the browser extension's component inspector: its file (as a path in the agent's checkout), the pressed element's tag and classes, the screens a change reaches, what uses it, its requests and the back-end code that answers them. `user_request` is what they typed for the agent in the panel, and `suggestion` the answer of Developer Assistant's AI to it, which nobody has checked. `problem` is a failed request or an error they handed over from the page. A selection lasts an hour, and the extension and this server need tokens of the same person. |
| `list_api_operations` | The operations of every contract the project owns or uses, with summaries. Filter with `search`, choose a contract with `contract`. |
| `get_api_operation` | One operation (`method`, `path`), with its parameters, request body, responses and every schema they reference. `path` may be the template or a concrete path. |
| `check_api_contract` | Compares the project's code with each attached contract: requests, parameters, body fields, the response fields the code reads (`field-unknown`), and models for a consumer; routes for a provider. At most 20 findings per contract, most severe first. |
| `get_api_consumers` | For an operation of this project's contracts: each front end that calls it, the request sites, the components that make the call or call the function or service method that makes it (`components_calling`), and their screens. Components that import the module making the request, where the map cannot trace which of its functions they call, are listed apart (`components_importing`), since they may never make it. Screens whose resolver, guard or data function makes the request are listed under `screens_from_route_hooks`, and are part of `screens`. With `field` (for example `customer.name` or `items[].id`), only components that read that field or a field below it are listed, each with `fields_read`; components whose reads could not be traced are listed apart under `components_fields_unknown`. Only projects you can read are listed. |
| `get_api_changes` | What changed in the APIs the project uses, newest first, at most 20: the same changes VS Code shows as alerts. Each has its kind, severity, commit and time, the operations it touches, and the calls in this project it reaches, with file and line. `path` and `method` keep one operation; `after` (the `cursor` of an earlier answer) keeps only later changes. `final: false` marks a draft, a change on an unmerged branch, or a change whose AI review is still running, and `not_final_because` says which. Reading marks nothing as seen: that stays your action. |
| `get_api_handler` | The back-end code that answers an endpoint (`method`, `path`), also one the front end does not call yet: handler, file, line, commit and where the route is declared, per back end you can read. `path` may be the template or an address, with or without the contract's base path. Up to three handlers are marked `possible` when it is not certain which one answers. `source: true` adds the handler's own lines, at most 200, with detected secrets removed; it needs a personal IDE token. Back ends you cannot read are counted, not named. Only Laravel and Symfony routes can be read; for others the answer says so. |
| `generate_api_client` | Typed code from the contract: `models`, `angular`, `react`, `vue` or `mocks`. Pass `search` for part of a large contract, and `contract` when the project has several. |
| `get_quality_report` | The newest code quality assessment (or one by `report` id): each category's score and reason, and the 20 most severe findings with file and line. Read-only; running an assessment is the user's action. |
| `find_existing_implementation` | Before building a feature: the routes, components, stores, requests and API operations matching its `description`, ranked, each with the words it `matched`. |
| `setup_live_screens` | The changes that set up Live screen views for a front end and the back end that relays them, built from their indexed code: per repository a diff to apply with `git apply --3way`, the commands to run after, and the local `.env` lines. Pass `backend` when no API contract names it. The back end's part appears only when your account can open that project. |
| `get_live_screens_status` | Whether screen views arrive, and which setup step is missing if not: nothing arriving, a back end sending views without naming this front end, unnamed screens, or no FCP and TTFB. `ready` turns true once views arrive. |
| `get_component_impact` | What changing one `component` (name, file or id) reaches: its screens, through embedding components and the routes it wraps as a layout, its requests and their API operations. `source` says whether the code graph or the cached UI map answered. |

### Change verification

| Tool | What it does |
|---|---|
| `validate_changes` | Verifies the candidate (default: the synced working tree) against its base commit. Waits up to `wait_seconds` (default 180) for the verdict. Optional `intent`: `summary`, `paths`, `symbols`, `contract` (`none`, `additive`, `breaking`), `prediction_id`. |
| `get_verification` | Reads a verification again, for example when it was still running. |
| `get_impact` | Predicts which symbols, routes and tests a change to given paths or symbols affects, and which linked front ends call those routes. Pass its `prediction_id` in the intent of `validate_changes`. |
| `submit_test_results` | Uploads JUnit XML from your test run (`junit_path` or `junit_xml`), so test results count as evidence. Developer Assistant never runs tests itself. |

### Test tools

They take the same arguments as the tools in Developer Assistant's chat, plus `project` and `commit`. `commit` defaults to the folder's `HEAD`; it can also be a revision id. A commit Developer Assistant has not indexed answers `not_indexed`. Give a regression check as `check_id`, or as `base_revision_id` to use the newest check of that base and this commit. Every answer names the project, the revision, the commit and the check it is for.

| Tool | What it does |
|---|---|
| `test_targets` | What to test in this commit, ranked with reasons: routes, pages and files by risk, with routes an existing test reaches cut down. With a check, it adds changed lines no uploaded coverage run reached, surviving mutants (file, line, mutator) and the existing tests to run. |
| `test_readiness` | Ask before you change code, and again after. **Before** (`paths`, `symbols`): for each, `tested`, `no_tests_found` or `unknown`, with the tests and the next steps. When it finds no tests, the agent asks you: "Do you want to write tests for this first?" When it finds tests, pass their coverage and mutation reports (`report_paths`, 10 MB in all) to see lines no test runs and mistakes no test notices. These reports are read, not stored. **After** (`check_id` from `validate_changes`): `behavior_changed`, `no_difference_found` or `not_verified`, what nobody checked, and the next steps with who does each one. It never says that a change is safe. |
| `test_changes` | The tests a check found weakened: removed, skipped or focused tests, dropped or loosened assertions, rewritten expected values, new mocks of changed code, rewritten snapshots, coverage exclusions and lowered thresholds, each with file, test, line, before and after. Found by comparing parsed tests, not by a model. While the check runs, it answers with its state. |
| `test_verification` | The verdicts on uploaded reports: per test, whether it holds on the base version and whether behavior changed on the candidate; how much of the change the tests ran; the mutation score and the survivors on changed lines. |
| `upload_test_report` | Uploads a report from your run (`report_path`, or `content`): JUnit XML, Cobertura, Clover or lcov, or a Stryker, Infection or mutmut JSON, with `role` `base` or `candidate`. Needs a personal IDE token of a project operator. Developer Assistant never runs tests itself. |

To compare the two versions, the agent checks out the old commit in a separate `git worktree`, runs the same test files there and on the new version, and uploads both JUnit reports. Fill each version's own database from the project's fixtures, never with real users' data. Replaying requests stays something you start yourself on the Tests tab; no agent tool starts it.

Weakened tests show on **Code Quality → Tests**. A person should look at each confirmed one before the change is merged.

### Project handoff and work log

| Tool | What it does |
|---|---|
| `get_project_context` | What a newcomer needs: the stack, the busiest routes of the last 14 days, business rules, API contracts, open P0/P1 tasks and owners per area, each with its source. A section that cannot be read says why. |
| `get_reentry_brief` | Catch up: what changed since you last looked (commits with agent attribution, changed code, contracts, rules, check-ins, roadmap, agent activity), handoff notes addressed to you first, and the open items waiting for you. Always the token owner's own brief. `coverage` names what could not be seen. `prose: true` adds a short summary from DIA's model. |
| `get_handoff_notes` | Published handoff notes, newest first, and your own drafts. |
| `save_handoff_draft` | Saves `sections` (`in_progress`, `decisions`, `dead_ends`, `next_steps`, `open_questions`, `other`) as your draft. Needs a personal IDE token. You review and publish it in the app; agents cannot publish, withdraw or transfer work. |
| `record_work_log` | Records one entry when a task that changed code is finished: `goal`, `done`, `decisions`, `dropped`, `open`, `verification_ids`, `commits`, `branch`. Needs a personal IDE token of a project operator. Every text field is scanned for secrets; an entry with a match, or when the scanner cannot run, is refused and nothing is saved. Entries expire after 90 days unless a published note cites them. |
| `get_work_log` | Entries of the project, newest first, filtered by `author` or `since`. An entry is a claim; DIA's verdicts are shown next to the verifications it cites. |

The client name and version your agent sends when it connects are stored with each entry as description only. DIA never asks for or stores agent transcripts.

To have your agent use these tools without being asked each time, add this to the project's `CLAUDE.md` or `AGENTS.md`:

```markdown
## Developer Assistant
- Before you change code that calls an API, call `get_api_changes`. Call it again with `after` set to the first
  answer's `cursor` before you report that work as done. Do not build on a change with `final: false` without asking me.
- Before you change or refactor code, call `test_readiness` with the files you plan to change. If it finds no tests,
  ask me "Do you want to write tests for this first?" and wait for my answer. If it finds tests, run them with coverage
  and mutation testing and call it again with the reports. Use the project's fixtures, never real users' data.
- After the change, call `validate_changes`, then `test_readiness` with its `check_id`, and do its next steps. Bring me
  the steps marked `developer`.
- When I ask to catch up on this project, or I am new to it, call `get_reentry_brief` and tell me what changed,
  what waits for me and what its coverage could not see.
- When you finish a task that changed code, call `validate_changes`, then `record_work_log` once with the goal,
  what you did, decisions, what you tried and dropped, what is still open, the verification ids and the commits.
- Never put secrets, credentials or our conversation in a work-log entry or a handoff draft.
```

### Optional: Claude Code hooks

To have Claude Code remind itself without the snippet, use the hooks in [`hooks/dia_hooks.py`](hooks/dia_hooks.py) (Python 3, no other dependency). Copy the file into the project, for example to `.claude/hooks/dia_hooks.py`, and add this to the project's `.claude/settings.json`:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Edit|Write|MultiEdit|NotebookEdit",
        "hooks": [{ "type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR\"/.claude/hooks/dia_hooks.py pre-edit", "timeout": 10 }]
      }
    ],
    "SessionStart": [
      {
        "matcher": "startup|resume|clear|compact",
        "hooks": [{ "type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR\"/.claude/hooks/dia_hooks.py session-start", "timeout": 10 }]
      }
    ],
    "Stop": [
      {
        "hooks": [{ "type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR\"/.claude/hooks/dia_hooks.py stop", "timeout": 30 }]
      }
    ]
  }
}
```

- **PreToolUse** pauses the first code edit of a session when `test_readiness` was not called, and tells Claude to call it first. It pauses once per session, so an unreachable Developer Assistant or a "no" from you never blocks the work. Tests, documents and configuration files are not paused. It keeps an empty marker file per session in the temporary folder. Leave this block out if you do not want the pause.
- **SessionStart** adds a line of context saying that `get_reentry_brief` and `record_work_log` are available.
- **Stop** reads the session transcript. When Claude edited files (`Edit`, `Write`, `MultiEdit`, `NotebookEdit`) after the last `record_work_log` call of the session, it asks Claude to record one entry before it finishes. It asks only once in a row: when Claude is already continuing because of a Stop hook (`stop_hook_active`), it lets it stop, and Claude may decline when the change is unfinished or you asked it not to record.
- The script never fails a session: on any error it prints nothing.
- It expects the server registered as `developer-assistant`, as in [Claude Code](#claude-code) above. If you used another name, set `DIA_MCP_SERVER` to it in the hook command, for example `DIA_MCP_SERVER=dia python3 …`.
- Check that the hooks load with `/hooks` in Claude Code. The format follows the [Claude Code hooks reference](https://code.claude.com/docs/en/hooks), as checked in December 2026.

## Reading the verdict

- `block`: deterministic evidence says the change is wrong. Examples: a breaking API change the intent ruled out, a new ERROR-level Semgrep finding, a forbidden module dependency, or a failing uploaded test. Fix it.
- `attention`: someone should look. Examples: a risky contract change, or replayed responses that differ.
- `pass`: nothing blocks. The `unverified` list says what could not be checked.
- `incomplete`: not finished, or evidence was missing. It is never a pass.

Model judgments and Sentry history are advisory: they inform, but they never decide the verdict.

## Test

```bash
python3 -m unittest ide/mcp/test_dia_mcp.py ide/mcp/test_dia_hooks.py
```
