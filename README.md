<p align="center">
  <img src="design-system/developer-assistant/logo.svg" alt="Developer Intelligence Assistant logo" width="96">
</p>

# Developer Intelligence Assistant

A developer assistant for exploring source code, assessing code quality, and investigating runtime
behavior. Upload a project, index its code, and ask questions in natural language. The application
retrieves relevant context and uses a locally configured language model to help answer.

https://github.com/user-attachments/assets/32b5506e-93f9-42e9-baa6-1e068a45313d


## Topics

- [Screenshots](#screenshots)
- [Installation and first use](#installation-and-first-use)
- [Features](#features-implemented)
- [Front-End Assistant](#front-end-assistant)
- [Coding agents (MCP)](#coding-agents-mcp)
- [Code Quality and analyzers](#code-quality-assessment)
- [Data checks and repair](#data-checks-and-repair)
- [Framework version support](#framework-version-support)
- [Check-ins, improvement plan and roadmap](#check-ins-improvement-plan-and-roadmap)
- [Planning](#planning)
- [Runtime telemetry and PHP packages](#runtime-telemetry)
- [Architecture](#architecture)
- [Configuration](#configuration)
- [Known limitations](#known-limitations--next-steps)

## Screenshots

The examples below show the frontend with a fictional project and simulated service responses.

**Demo** (chat, Code Quality, UI map, business rules in Outline)

<video src="https://github.com/aminmh/developer-intelligence-assistant/raw/release.1.0/docs/screenshots/demo.mp4" controls muted width="100%"></video>

[Watch the demo](docs/screenshots/demo.mp4) if the player does not load.

**Codebase chat**

![Codebase chat with example prompts](docs/screenshots/chat.png)

**Knowledge base**

![Knowledge base for uploading and indexing a project](docs/screenshots/knowledge-base.png)

## Installation and first use

The local installer supports macOS and Ubuntu/Debian. It requires Docker, Ollama, and other host
tools; allow at least 40 GiB of free disk space, four Docker CPUs, and 8 GiB of Docker memory
See the [installation guide](docs/installation.md) for the complete
requirements, supported versions, configuration, credentials, and recovery instructions.

**Local embedding resources.** The default Ollama `bge-m3` model uses about 1.2 GB of disk
space. Budget about 4 GiB of available host RAM for one embedding worker, separate from Docker's
memory allocation. This is a planning estimate; peak usage depends on input length and concurrency.
A GPU is optional. Allow more memory if you also run the chat model or analyzers locally.
For a machine without a GPU, answer `built-in` in the installer or choose **Built-in** as the embedding provider in
Settings: a 64 MB model inside the API embeds a large project in seconds. It does well together with an external chat
model, which guesses names of the code to search for. DIA also runs without an embedding model: answer `none`, or
choose **None**. Code is then found by keywords.

**Measured footprint with hosted models.** With hosted embedding and chat models, the stack uses
about 1.7 GiB of Docker memory when idle. While indexing a 14,000-chunk PHP project it peaked at about
3 GiB, including Keycloak and the web app. Indexing runs the PHP language server inside the API
container, so the API is limited to 1.5 GiB. Neo4j uses a 384 MiB heap and a 256 MiB page cache
within its 1 GiB limit. Budget memory for your own project's containers too; they used another
1.2–1.6 GiB in this measurement. A machine with 8 GB of RAM can run the application if Docker gets
4 GiB. 16 GB is recommended. The installer still checks for 8 GiB of Docker memory and Ollama.

Building the production web image takes about another 1 GB of Docker memory (measured with the other
containers stopped). `just up` and `just up-lite` run it on a fresh install, after the API containers start.
If Docker has only 4 GiB and your own project's containers leave less than that free, stop them while it runs.

### On a public server

DIA can run on one public Ubuntu or Debian server for a whole team. Answer `server` when the installer asks where DIA
runs. Only HTTPS is reachable from outside, and DIA doesn't start with weak or default secrets. See
[DIA on a public server](docs/server-installation.md).

### AI-assisted installation

Give your AI agent the [installation skill](agent/skills/install-developer-assistant/SKILL.md) and ask it
to install Developer Intelligence Assistant. The agent can download the project, check prerequisites,
guide configuration and verification, and help set up Laravel, Symfony, or standalone PHP telemetry.
It will ask for your installation location and any target PHP project.

### Manual installation

```bash
git clone https://github.com/aminmh/developer-intelligence-assistant.git
cd developer-intelligence-assistant
bash install.sh
```

The installer checks dependencies and asks you to review its proposed setup. When installation
finishes, run `bash install.sh info` to view the local application address and credentials. Sign
in, upload a source project through the app, index a revision, and use chat to ask about its code.
Explore **Code Quality** for source assessments and **Runtime** for configured telemetry.
Keep the generated credentials private.

To remove the app, run `bash install.sh uninstall`. It deletes every credential the app stored (Keychain
or keyring items, `.env` secrets, certificates), removes containers, volumes and app data (which revokes
every token the app issued), and ends with a checklist of the tokens you created at GitHub, GitLab,
Sentry, SonarQube, Outline or model providers, for you to revoke there. See
[docs/installation.md](docs/installation.md#uninstall).



## What this project does

It's a developer-assistant chat over uploaded source projects. ZIP archives can be parsed on demand
into PHP AST chunks, embedded, and indexed for code questions. Retrieval and generation run in a
Python service; a Node web app provides the chat UI and public API; the Python image also ships a
pure-PHP CLI that performs the AST chunking and project-structure extraction.

## Architecture

- **web** (Node/Express) — public entry point (`/api/query`), chat UI, config UI, file management.
- **python-api** (FastAPI + in-image PHP CLI, internal to the Compose network) — routing, retrieval, and answer generation (LlamaIndex,
  Qdrant, Neo4j, Ollama). Also owns MinIO storage, ZIP uploads, workspace extraction, and the
  pure-PHP CLI tools (`code-parse`, `project-export-structure`).
- **Qdrant** — vector store for code chunks.
- **Neo4j** — property graph of code symbols and `CALLS` edges (used for hybrid retrieval).
- **Ollama** — local models: `gemma3-4b` (LLM) and `BGE-M3` (embeddings).
- **MinIO + tusd** — object storage and resumable uploads.

## Features implemented

### Semantic Router
Routes each query by meaning (not keywords) into one of six intents (`code_explain`, `code_refactor`,
`debug`, `search`, `knowledge`, `chat`). A feedback loop stores corrections in Qdrant so the same or
similar queries route correctly later; uncertain cases fall back to an LLM-based selector.

### Query normalization
A shared normalization step runs on both the route examples and the incoming query: NFKC unicode
normalization, case folding, whitespace/punctuation cleanup, and domain-jargon expansion
(`api/Python-Service/app/config/domain_terms.json`). A typo-correction pass (SymSpell over a
domain-only dictionary) is **disabled by default** behind `ENABLE_TYPO_CORRECTION`.

### Hybrid retrieval (vector + graph)
Code is indexed into Qdrant *and* a Neo4j property graph. Retrieval does a vector search, then
walks the graph to pull callee/caller neighbours of the top hits, merges and reranks. If the graph
is unavailable it degrades to vector-only search.

### Change impact analysis
See what a change affects before you make it. Give the symbols you plan to change, a unified diff,
or an older revision to compare against, and the assistant walks the indexed symbol graph upstream:
callers, references, implementations, callers through subclasses that inherit the method, and calls
seen at runtime. The report lists each affected symbol with its distance from the change and the
producer of the edge (SCIP, language server, parser, or runtime), the routes that reach it, and the
tests that cover it. Coverage is reported as partial when a limit stops the walk or when language-server
or SCIP indexing did not finish. Files that call the changed code outside every function, such as route files,
configuration and Pest tests, are listed as files. The model uses it through the read-only `code_impact` tool; the same
report is available from `POST /api/code/impact`. Business-rule impact checks also review rules linked
to code up to two calls away from the change. Diff and revision comparisons need revisions with a commit.

#### How language-server indexing grows coverage
A language-server run is limited to 15 minutes per revision (`run_timeout` in `app/config/lsps.yml`), so a
large project's first revision usually reads `partial`. Each run is stored by its source archive checksum,
and the next revision of the project builds on it:
- Usages between files that did not change are kept.
- In a changed file, each name that matches a project definition is resolved with go-to-definition. This
  takes seconds for a typical edit.
- The rest of the run asks about definitions no earlier run covered, so coverage grows with every
  revision. Coverage reads `complete` once every definition has been asked or carried over.

Slow lookups are asked with a 3-second timeout first and retried with 15 seconds at the end of the run;
`retry_share` (default 25%) is the part of the run kept for those retries. The API container runs one
PHP language server; the analyzer worker runs three (`LSP_INDEX_PHP_SERVERS`). Raise it only with the
container's memory: each server uses about 400 MiB. A project keeps up to 100,000 references
(`LSP_INDEX_PHP_MAX_REFERENCES`); a larger one is indexed in part and says so. A stored run is deleted with the last revision that
shares its source archive.

### Intent & entity extraction
Before answering, an LLM extracts structured intent and entities (file, class, method, error code,
framework) via Instructor + Pydantic (`app/intent.py`), used to filter retrieval and enrich the prompt.

### Answer generation
The final answer is generated in Python (`app/answer.py`) from retrieved code context using the
local LLM. Prompts are logged to `logs/llm-prompts.log`.

### Code validation with language servers (LSP framework)
When the LLM emits code blocks in an answer, the Python service validates them with in-image
language servers over the Language Server Protocol (stdio). The framework is modular and
config-driven:

- `app/lsp/client.py` — generic stdio LSP client (framing, diagnostics settle-wait, auto-restart).
- `app/lsp/base.py` — the `LanguageAdapter` contract + shared helpers (block extraction, repair
  prompt, multi-language validation note).
- `app/lsp/adapters/<lang>.py` — one custom adapter per language (see `php.py` for the reference).
- `app/config/lsps.yml` — declarative per-language server config (`enabled`, `adapter`,
  `fence_tags`, `lsp:{binary, args, language_id, validate_dir, timeout}`); `${VAR:-default}` is
  resolved from the environment.

**PHP** uses **Phpactor** (syntax + worse-reflection diagnostics) with **PHPStan** (static
analysis) integrated. Unresolvable external references (classes/functions from the surrounding
project, which a snippet doesn't contain) are demoted to warnings.

Invalid blocks are fed back to the LLM with the diagnostics to auto-repair (up to
`LSP_MAX_RETRIES`, default 2); truncated/illustrative blocks (`...`) are annotated but not
repaired. The answer gets a compact per-language note, e.g. `> ✅ PHP validation passed — 1
block(s), 1 auto-repaired.` The `/answer` response also carries a structured `code_validation`
field (list of `{language, index, status, errors, warnings}`).

If a language server is unavailable, validation falls back to `bin/lint-php` (php-parser +
`php -l`) for PHP. Toggle the whole feature with `LSP_VALIDATION_ENABLED` (default `true`).

#### Adding a new language LSP
1. Install the language server binary in the image (Dockerfile).
2. Add an entry to `app/config/lsps.yml` (`enabled: true`, `adapter`, `fence_tags`, `lsp{...}`).
3. Create `app/lsp/adapters/<adapter>.py` implementing `LanguageAdapter` — copy `php.py` /
   `app/lsp/base.py` as the template (wrap fragments, map diagnostics + downgrade heuristics,
   optional non-LSP fallback, block extraction).
4. Add a test (see `tests/test_php_adapter.py`, `tests/test_lsp_registry.py`) and rebuild the
   image. Adapter + yml changes are live via the `/app` bind-mount; a **new server binary**
   requires `docker compose build python-api`.

For a guided walkthrough, use the `add-language-lsp` skill.

### Front-End Assistant

Explore Angular, React, and Vue projects alongside their back-end APIs:

- **UI map:** inspect indexed routes, components, stores, and HTTP requests, plus source-based quality checks.
  In an Nx or Angular CLI workspace, choose one application or see all of them.
  The [browser extension](extension/live-screens/README.md) shows the same details for a component you press in your running app.
  **Settings → Browser extension** offers it as a download and walks you through installing and connecting it (Chrome, Edge, Brave, Firefox 140+).
  Requests and stores are recognized by where their client or factory is imported from (Angular `HttpClient`,
  axios and its instances, generated `request({ path, method })` clients, Pinia, Redux, zustand, `QueryClient`),
  with URLs and route paths followed through constants in other files and tsconfig `extends`/`references`, with the tsconfig nearest to each file.
  Each request and store shows its `origin`; `name` marks one found only by a name pattern.
- **Front-end checks in ESLint:** accessibility (alt text, click handlers without keys, positive tabindex), `eval` and `new Function`, `v-html` and `dangerouslySetInnerHTML`, missing or index list keys, and `*ngFor` without `trackBy` run in a bundled, pinned ESLint with its React, JSX a11y, Vue, Vue a11y and Angular template plugins, under the app's own configuration. The project's ESLint configuration and inline `/* eslint */` comments are never used. Findings under an `eslint-disable` comment are counted as suppressed, not reported. Checks without a bundled ESLint rule (accessible names, form labels, `[innerHTML]`, tokens in web storage, intervals and listeners never cleared, deprecated APIs) still run in the app. Without Node, the ESLint checks are reported as not measured, never as clean.
- **API contracts:** upload a Swagger/OpenAPI document, load it from a repository path or URL, and attach its versions to consumer and provider projects.
- **Conformance and impact:** compare front-end calls and back-end routes with a contract, review live route and status-code observations, and see which front-end code a contract change affects.
- **Code generation:** generate TypeScript models, Angular services, React hooks, Vue composables, and mock handlers from a contract.
- **Live browser views:** inspect reported screen views and related requests when browser telemetry is configured; the supplied relay is available for Laravel. Screens are ranked by how many views had a poor Web Vital. A screen view shows where slow interactions spent their time (input delay, processing, paint), your own `performance.measure('app:…')` timings, and third-party resource and script time. **Compare** two revisions of the same screens to catch a regression after a release or confirm a fix; a change counts when it is over 10% with at least 20 values on each side. Script time per origin and connection type come from Chromium browsers only; everything else also works in Firefox.
- **Linked repositories:** when the front end and the back end are separate projects, link them under **API contracts → Linked repositories**. Both stay separate projects, and nothing is indexed again.
  - **Impact:** the regression check's **Routes** tab and the coding-agent tool `get_impact` show which components and screens call a changed route. If the live front end calls the route, a breaking change reaches users now; if only the newest code does, it reaches them at the next release. Name each repository's live branch or environment for this, otherwise the live version is reported as unknown.
  - **Chat:** an answer can follow a request from a screen to the controller, or from a route to its screens, with citations from both repositories. It reads only projects you can open and whose source may go to the external model.
  - **Stack:** the external model decides what each repository holds, and parsers then read its routes and requests. Stacks without a parser are read by the model, and those results are marked. An operator can correct a wrong answer.
  - **Limits:** "could not check" never means "not used", and requests whose address is built at run time can only be counted. When a Laravel project builds the path of a route file at run time, the routes under `routes/` that nothing else loads are read as written and marked as possible matches, because a prefix or middleware added where the file is loaded is not known. Requests that only fit a route with a prefix the front end's code does not show, such as `/api`, are marked the same way.
- **API change alerts in VS Code and JetBrains IDEs:** see the next section.

To get started, upload or sync and index a front-end project in **Knowledge Base**, add and attach its
API contract under **API contracts**, then open **UI map** or the contract's checks and generation panels.
Static analysis depends on what the index can resolve. Runtime contract checks compare observed routes
and status codes; they do not compare response bodies.

### API change alerts in VS Code and JetBrains IDEs

When the back end changes an API, the front-end developers who use it find out right away, in their editor, even on another network.

- **What counts as a change:**
  - **Contract changes:** a field, type, required parameter or operation changes in the OpenAPI file.
  - **Code changes behind an unchanged contract:** the changed code is followed through the code graph, and through identifiers it shares with route handlers, to the endpoints that use it. An AI model then reads the diff and each endpoint's contract, and says what changes for consumers. AI findings are warnings, never errors. The review runs in the background: until it ends, the change is marked "AI review running" and nobody is notified. You get a notification if it finds an effect, and the change disappears if it finds none. Findings that need no AI, such as a removed route, are sent at once. Without a model, the affected endpoints are still listed.
- **Fast for contract changes:** the OpenAPI file is read as soon as a commit is uploaded, before it is indexed. Alerts about code changes need the index, so they take a few minutes longer.
- **Who changed what, where, when:** every alert names the author, branch, commit and time.
- **In the editor** ([`ide/vscode/`](ide/vscode/README.md) for VS Code, [`ide/jetbrains/`](ide/jetbrains/README.md) for PhpStorm, WebStorm, IntelliJ IDEA and other JetBrains IDEs from 2026.2): a notification, an **API changes** panel with a count of new changes, a warning on each line of front-end code that calls the changed endpoint, and quick fixes to see the change, acknowledge it, or regenerate the typed client.
- **Both directions:** back-end developers hear when a front-end commit calls something the contract lacks, relies on a deprecated operation, or stops using one.
- **Contract behind the code:** when back-end code changes but the contract doesn't, the back-end developer is told too ("your code changed; the contract was not updated"), and **Propose contract update** asks the AI for the matching OpenAPI fragment to review. Nothing is written for you.
- **Drafts:** saving an uncommitted contract change shows its author what it would break. **Warn consumers** shares it as a draft alert, which closes when the change is committed.
- **Automatic:** `just install-index-hook <checkout> <project-id>` indexes each commit in the background. In Runtime, select the project and click **Index new commits** to do the same: you approve it in a dialog on your computer. A GitLab push webhook can do the same for the whole team.
- **Contracts generated by a library** (Nelmio, L5-Swagger, FastAPI, …): use a *Generated by the project's code* contract. The hook can run your generator after each clean commit and upload its output for that commit; add `--contract-cmd "bin/console nelmio:apidoc:dump --format=yaml" --contract-source "Orders API"`. Developer Assistant never runs project code.
- **Branches:** each contract follows one branch, adopted from the first indexed commit and changeable under **API contracts**. Changes on other branches appear as "on branch X (not merged)", are never pushed, and close when merged.
- **Freshness:** a change's details say which front-end commit its call sites come from and flag it when your checkout is elsewhere. Client code regenerated by the extension records its contract version, and you're offered a regeneration when the project follows a newer one.
- **Developers outside your network:** publish only the extension's API at a fixed address with `just ide-services install --tunnel frp` (your own frp server) or `--tunnel cloudflare` (a named Cloudflare tunnel). The gateway and the tunnel then start by themselves after a restart, and `just ide-services status` checks the whole path and names the first step that fails. Then give each developer a read-only **teammate token**. Alerts also arrive within seconds through tunnels that hold back live updates, each project on its own, and the extension reconnects by itself after an outage.

Step-by-step setup, for both the host and an outside developer: [API change alerts in VS Code](https://aminmh.github.io/developer-intelligence-assistant/api-change-alerts.html) in the user guide.

### Coding agents (MCP)

Claude Code, Codex and other MCP clients can ask Developer Assistant about the project before they change it, and have their change verified before they call it done. The server is one Python file with no dependencies (`ide/mcp/dia_mcp.py`). It runs on the developer's machine and calls the IDE API with their IDE token, so an agent sees only the projects its user can read.

- **Front end:** `get_ui_map` lists routes and the component each renders; with a search, each matching component comes with what it uses, what uses it, its stores and its HTTP requests. `get_component` gives one component in full. `get_selected_component` gives the one the developer pressed on the running page with the browser extension's component inspector.
- **API contracts:** `list_api_operations` and `get_api_operation` read the contracts a project owns or uses, with every schema an operation references. `check_api_contract` compares the project's code with them. `generate_api_client` returns typed models, an Angular service, React hooks, Vue composables or mocks.
- **Before changing code that calls an API:** `get_api_changes` returns the changes the editor shows as alerts, with their commits and the calls they reach. Drafts, unmerged branches and changes still under AI review are marked as not final.
- **Behind an endpoint:** `get_api_handler` names the back-end method that answers it, with file, line and commit, and with `source` its code without secrets (personal IDE token only; Laravel and Symfony).
- **Before changing an endpoint:** `get_api_consumers` lists the front ends that call it, from which files and on which screens. A component counts when it calls the function or service method that makes the request; one that imports the module but cannot be traced to the method is listed apart, since it may never make it.
- **Verifying a change:** `get_impact` before the change, which also names the callers in linked front ends; `validate_changes`, `submit_test_results` and `get_verification` after it. Starting a verification needs an operator's personal token; the other tools only read, so a teammate token works too.
- **Catching up and handing off:** `get_reentry_brief` answers "catch me up" with the user's own brief, `get_project_context` gives a newcomer the project's stack, busiest routes, rules, contracts, priorities and owners, and `get_handoff_notes` reads notes. `save_handoff_draft` saves a draft the user publishes in the app; agents cannot publish, withdraw or transfer work.
- **Work log:** when an agent finishes a task that changed code, `record_work_log` records one entry (goal, what it did, decisions, what it dropped, what is open, verification ids, commits); `get_work_log` reads them. Recording needs an operator's personal token. A snippet for `CLAUDE.md` or `AGENTS.md` that asks for both is in the MCP README.

Setup for Claude Code and Codex: [`ide/mcp/README.md`](ide/mcp/README.md).

### Project handoff and re-entry

Open **Handoff** in the sidebar, under Analyze, to see what changed on the selected project since you were last on it, and to hand work over when someone leaves.

- **Assignments.** Developer Assistant records when each member joins and leaves a project, from the project's memberships (checked again every 10 minutes). Records describe; they never grant access.
- **What changed.** Your brief starts where you left: when your membership ended, or the last time you opened the brief; a newcomer named in a handoff note starts from that note. It lists commits, changed code with its routes and tests, API contract changes, business-rule changes and drift, check-ins, roadmap moves, agent activity, the notes addressed to you first, and the open items that wait for you. Every item links to its source, and **coverage** says what could not be seen (an upload without Git history, a commit older than the kept history, a removed revision). A short written summary is optional and uses the external model only when the project allows it.
- **Project context.** For newcomers: the stack, the 10 busiest routes of the last 14 days, business-rule documents, provided and used API contracts, open P0/P1 tasks and owners per area (CODEOWNERS, the check-in owner map and the most frequent commit authors). It is assembled on request and cached 10 minutes, never stored.
- **Handoff notes.** A note has sections for what is in progress, decisions, dead ends, next steps and open questions, with links to the author's open check-ins, roadmap cards, plan tasks, verifications and work-log entries. DIA's model can draft the sections from those links. Only the author publishes, or an admin once the author has left, and the note then says it was not reviewed by its author. When a member leaves without a note, a pending draft is listed to admins.
- **Transfers.** In **Project access**, an admin chooses **Hand off** next to a member to move their open check-ins, roadmap cards and plan tasks to a current operator; every item's outcome is recorded and a transfer can be undone. **Unassigned** lists open items whose owner is no longer a member.
- **Baselines kept for returning members.** The revision a member left at, and the baseline of a note addressed to someone, are held from retention for 90 days or until that person opens their brief. A project holds at most 10 such revisions; past that, the oldest hold moves to the next newer held revision and the brief reports its impact as partial.
- **Work log and attribution.** The **Work log** tab lists what coding agents recorded through `record_work_log`, with the current verdict of each verification an entry cites. Every text field is scanned for secrets with the bundled Betterleaks, and an entry is refused when the scanner finds one or cannot run. Entries expire after 90 days unless a published note cites them. Commits carrying a `Co-authored-by` trailer from an agent address are marked *agent-assisted*; the addresses are the `agentIdentities` setting (default `noreply@anthropic.com`). Attribution describes; it never decides access or verdicts.
- **Digest.** The daily check-in digest adds one line when you joined a project or a note named you as successor.
- **Privacy.** Nothing here scores or ranks people. Data management deletes a project's handoff data with the project; your commit addresses stay with you.

### Data checks and repair

On the Database Schema page, **Data checks** finds rows that break a rule your code relies on and writes the SQL that repairs them. It works with PostgreSQL, MySQL and MariaDB, for a project in any language.

- **Where it runs:** on your computer through the Runtime helper, in containers that report to Runtime, and only in environments that a project administrator has allowed. Environments with a production name are always refused.
- **Finding bad rows:** accept a suggestion from the database, fill in a form, or describe the problem and let the external model draft a check from your source. Every check is explained in plain words, and none runs before you confirm it. Read a drafted check with care: a wrong one often finds no rows.
- **Your data stays with you:** sample rows are shown in your browser only. Developer Assistant stores counts, and for a check with a time column the earliest and latest time.
- **Repair files:** preview the old and new values, then download numbered SQL files that apply, verify and undo the repair. Developer Assistant never changes the database. A row is changed only while it still has its old value, and nothing is changed above the row limit you set. Repairs cover the common column types; approximate numbers such as `double` can be checked but not repaired. Tables where an undo could not work are refused, and the screen says what the database account could not see.
- **Before production:** the preview looks at your local or staging database. The tables must be defined the same way where you run the files; the `00_README.md` in the package says what to compare.

### Chat conversations

- **Memory:** follow-up questions use the last few questions and answers of the conversation, so "and where is it validated?" works. Memory is per signed-in user; **New conversation** starts clean.
- **Survives a reload:** the conversation and an answer still being written come back when you reload or switch tabs.

### Indexing and revisions

- **Every language is indexed:** a revision's PHP, Python, JavaScript/TypeScript (including Vue and Angular templates), Go, Java, C#, Ruby and Rust are all indexed, not only the most common language, so a Laravel app with a Vue frontend is searchable on both sides. Each language is read by its own parser: the PHP CLI and `ts-facts` for JavaScript, TypeScript and Vue script blocks (semantic: resolve names and types across files), Python's `ast` (follows imports, base classes, annotations and constructors between files, without running anything), and Tree-sitter for Vue and Angular templates and the other languages (syntax: one file at a time; also the fallback for JavaScript and TypeScript when Node is missing). Every chunk records its language, parser, parser version and tier. The index status lists, per language, the parser used and the files chunked, failed and unsupported; a language with no parser (C, C++) is reported as unsupported rather than skipped silently. A front-end import is followed with the `tsconfig.json` nearest to the file. In PHP source, bytes that are not valid UTF-8 are shown as `�`, and the rest of the file is indexed as usual.
- **What the code graph can miss:** a revision in the Knowledge Base lists, per language, where its graph of calls is thin. No warning is not proof of a complete graph.
  - *None of its files could be read:* search, chat and impact know nothing about that language.
  - *Few calls lead to another file:* callers in other files can be missing.
  - *Imports lead nowhere:* an alias or generated code was not found, so calls behind it are missing.
  - *Routes are loaded in a way that could not be followed:* a prefix or middleware can be missing from them.
  - *Reading stopped at a limit,* or *is close to one:* callers can be missing, or will be when the project grows.
  - Opening the list also shows calls that Runtime saw and the graph does not have. They are leads, not errors.
  - An impact report whose languages have such a gap reads *partial* and says why.
- **Cancel:** an indexing run shows live progress and a **Cancel** button; a cancelled revision reads "Cancelled".
- **One revision per update:** a Git webhook or hook re-indexes the project and replaces the old revision only when the new one finishes successfully. Failed or cancelled revisions that a newer revision replaced are removed automatically.
- **Long-running work stays running** when you leave a page or reload: assessments, data deletion, the Runtime helper and embedding rebuilds report their state when you return.

### Code Quality assessment

Assess a selected project revision with source analysis, semantic evidence, and optional performance
tests. Results show coverage and limitations; an optional remote SonarQube run adds evidence.
See the [Code Quality guide](docs/code-quality-overview.md) for setup, results, and data handling.

- **Live checks:** optionally test a running target you own. When they need authentication the run pauses and asks for a Bearer token or your app's login, tries it, and continues; nothing you enter is saved.
- **Progress:** while an assessment runs, each step is listed under the progress bar as agent, task and, where there is a count, percentage.
- **False positives:** mark a finding with a reason, for this project or all projects. It is left out of the score from the next assessment, listed under the report for transparency, and given to the AI as context for later assessments. **Unmark** reverses it.
- **Suggest fix:** ask the AI for a proposed fix for one finding. Nothing is applied for you.
- **Make plan:** the AI orders the whole report's findings into an improvement plan, leaving out false positives. A plan made before a later mark says so and can be remade.
- **Report tabs:** *Coverage and diagnostics*, *Improvement plan* and *Findings and evidence*.
- **Which parser fed each category:** a report lists, per language and category, the producer that read the source (for PHP, the bundled PHP CLI on nikic/php-parser), its version and tier (*semantic* when it resolves names across files, *syntax* when it sees one file), and where it ran. **Compare** marks a category's delta *non-equivalent* when its producers or tiers differ, and says what differs; running on the analyzer worker instead of the API never counts as a difference.
- **Sandboxed parsers:** the PHP CLI, `ts-facts`, Semgrep and other native tools run with an environment built from scratch (no host variables, an empty home folder), and with time, memory and output limits that kill the whole process group. `ts-facts` also runs under Node's permission model (reads only the revision and its own package; no child processes, workers or writes), never reads `node_modules`, and takes only data-only options from `tsconfig.json`.
- **Architecture and design for PHP, TypeScript/JavaScript, Python and Go:** design metrics (cohesion, complexity, nesting, parameters, type switches, infrastructure instantiations) are measured for PHP by the PHP CLI, for TypeScript, JavaScript and Vue script blocks by `ts-facts` (the TypeScript compiler, bundled with a pinned Node in the API image and on the analyzer worker), for Python by Python's own `ast`, and for Go by Tree-sitter (types with their methods; Go has no exceptions, so the unsupported-override rule is unavailable for Go), and the result is reported per language as well as combined. Python is read one file at a time, so the concrete-dependency and unsupported-override rules are reported *unavailable* for Python instead of passed. Rubric `clean-code-rubric-3` names no language: infrastructure types (for example PDO, Guzzle, Laravel's database layer, Doctrine DBAL, `requests`, `boto3`) and "not supported" exceptions come from the language and framework plugins. Reports scored with rubric 2 stay readable.
- **Request-to-sink call paths from parser facts:** security call paths start at request input (`$_GET`, `php://input`, Laravel `Request` readers and `request()`, Symfony request bags) and end at raw SQL, command execution, `eval` or `unserialize`. For TypeScript, JavaScript and Vue, paths start at browser input (`location.search` and `hash`, `document.cookie`, `document.referrer`, `window.name`, message data) and end at `eval`, `new Function`, `innerHTML`/`outerHTML` writes, `document.write` or Node's `child_process`. For Go, paths start at `net/http` request input (`FormValue`, `Body`, `URL`, `Header`, cookies) and end at `database/sql` queries, `os/exec` commands or `html/template` conversions that skip escaping; Go web frameworks (Gin, Echo, Chi) are not modelled yet. Each start and end is matched on the producers' call facts (with parameter, property and receiver types), never by searching source text. A language with call edges but no model for a flow is reported unavailable for it. Laravel routes, models, migrations, service wiring, jobs and events, exceptions and configuration are also read from the PHP CLI's facts (schema `php-facts-4`).
- **Tooling read from language plugins:** process and documentation evidence recognize each language's build tools, script runners (`composer`, `npm`, `yarn`, `pnpm`, `bun`), test runners, linters, version files and base images through data the PHP, TypeScript, Python, Go and Ruby plugins publish. A `vendor/bin/<tool>` call is checked against the tools `composer.lock` installs, and `composer <script>` or `npm run <script>` in the docs against the scripts the manifest defines. Adding a language's tooling needs no change to the checks.
- **No keyword scanning of source:** files with many branches are found from the parsers' cyclomatic complexity, review excerpts for each category start at the code the parsers rank highest for it (most modelled security calls, highest complexity, deepest nesting, most thrown exceptions, largest class), and locale-blind number formatting (`number_format`, `toFixed`) comes from call facts. Code inside templates (Blade, Twig) is not read for this.

### Framework version support

Code Quality, regression checks and the knowledge layer read Laravel, Symfony, Vue, React and Angular projects through framework plugins. Each plugin states the versions it is verified against, and tests prove them on each framework's official skeleton.

| Framework | Verified range | Newest verified release |
|---|---|---|
| Laravel (`laravel/framework`) | 12.x, 13.x | 13.46.0 |
| Symfony (`symfony/framework-bundle`) | 6.x, 7.x, 8.x | 8.2.1 |
| Vue | 3.x | 3.5.47 |
| Angular | 15.x | 15.2.10 |
| React | none yet | none |

- **The installed version comes from the lockfile** (`composer.lock`, `package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`), else from the lowest version the manifest allows. Reports show it under coverage.
- **Outside the verified range, nothing is hidden:** the plugin's findings are kept, the coverage reads *partial*, and its errors are shown as warnings with the reason.
- **New releases:** **Settings → Framework support** shows each framework's newest release against what is verified, with the upgrade notes that mention what the plugins rely on. A global administrator presses **Update now** or schedules the check daily, weekly or monthly. It is off by default; when it runs it contacts Packagist, npm and GitHub, and it never changes what is verified.
- **For maintainers:** framework names, file locations and other lists live in each plugin's `knowledge.yml`. `just framework-fixtures <framework> <version>` builds a fixture from the official skeleton, `just framework-fixtures-expected <framework>` writes its expected records, and `just framework-watch` builds and compares every new release and writes a report (`--open-issues` opens GitHub issues). Widening a range takes a passing fixture and a reviewed commit; the PHP parser's supported PHP versions are declared the same way.
- **Finding gaps in the code graph (maintainers):** `just graph-gaps <folder>` compares the calls that Developer Assistant finds in a project with those of [Graphify](https://pypi.org/project/graphifyy/) and lists, per language and kind of call, what only Graphify has.
  1. Read about 20 calls of the largest group in the source, and record what you find: `just graph-gaps --verdict <id> dia_gap`, `graphify_wrong` or `by_design`. A recorded call is not shown again.
  2. Fix the cause, not the call, and add a small fixture that fails without the fix.
  3. Run `just graph-gaps --samples`: it fails when Developer Assistant loses a call on one of nine public projects. `--accept` stores the new state.

  Graphify is a second opinion, not the truth, and never part of the app. Both tools run on a copy of the folder in containers without a network, so a private project stays on your computer; so do your verdicts on it.

### Planning

Open **Planning** in the sidebar, under Analyze, for one ranked list of what the selected project should do next.

- **Roadmap.** An operator imports `.xlsx`, `.csv`, `.docx`, `.md`, `.txt` or a `.pdf` with selectable text, up to 20 MB. DIA shows the tasks it read, and the columns can be corrected, before anything is saved. A newer version of the file first shows what was added, changed and removed. DIA keeps the tasks, not the file.
- **Jira.** A project admin connects one Jira Data Center with a shared account and names the Jira projects DIA may read. Operators paste links to a board, filter, search, epic or release, and DIA reads those issues every 10 minutes: their status, dates, points, assignee and what blocks them. Finished issues leave the list, and blocked ones say what they wait for. Issues with a security level are left out, and DIA doesn't store descriptions or comments. An Advanced Roadmaps plan can't be read by link; export it as CSV and import that.
- **Inputs.** Every member can add requests. Operators add goals, constraints and team capacity.
- **Recommendation.** The list joins roadmap tasks, open requests and the problems Check-ins collected; tasks with the same Jira key count once. DIA's code computes the order from goals, due date, priority, problems found and size, and every row shows where its points come from. With Check-ins off, the list works and says so.
- **Written reasons are optional.** A project admin can let the external model write a summary, reasons and risks, and propose goal links and duplicates. It is off by default, can't change the order, and a proposal counts only once an operator confirms it. DIA removes secrets, e-mail addresses and the names in the owner and capacity fields first; other names in free text can still be sent.
- **Assign.** Operators choose who belongs to the team from the people Jira names. For each open, unassigned issue DIA suggests someone who has room and knows the area, with its reasons. An operator reviews and confirms; only then DIA sets the assignee in Jira, and it skips an issue that someone took in the meantime. Jira shows the change under the shared account; DIA records who confirmed it.
- **Velocity is optional.** A project admin can switch it on. DIA then works out how much each person usually finishes, as a range from the last 6 sprints or 12 weeks: in story points when 80% of finished issues have them, otherwise in issues. Operators see it while assigning, everyone sees their own under **My work**, and it is never stored or sent to a model. Check first whether your team has to be told or has to agree.
- **Next task after a merge.** A project admin links the team's GitLab repositories, for example the front end and the back end. When a merge request is merged, DIA suggests its author one task and up to two alternatives: ready, unassigned, not blocked, in the area they work in, and highest on the list. The first is kept free for them for 24 hours. They take or skip it under **My work**; taking it assigns it in Jira. The VS Code and JetBrains plugins show it too, with a link. DIA checks for merges every 10 minutes. To hear of them at once, a webhook that was set up before this version needs **Merge request events** switched on in GitLab. GitHub repositories aren't supported yet.
- **Developer measures are optional** and a module of their own. A project admin can switch them on under **Measures**, a tab that only admins see. It compares how each developer's work turned out, over 30, 90 or 180 days: finished tasks, tasks that failed (rejected, reopened after done, or sent back from review or test), code they changed again within 30 days, review comments on their GitLab merge requests, and bugs an admin traced to their commits. There is no combined score, every figure opens the tasks and commits behind it, and an admin can leave an item out with a reason. While it is on, every member sees in Planning what is measured, without figures. DIA logs every look, deletes the data after 180 days, and never uses it to suggest tasks or sends it to a model. In many countries you must tell people, or get staff agreement, before you measure them.
- **Decisions.** Operators accept, reject or move tasks. DIA records who did it, why, and on which version of the list. A rejected task stays off new lists until it is reopened.

DIA refuses a Jira or GitLab on a private address, so that a public server can't be used to reach your internal network. For an install inside the company network, set `PLANNING_ALLOW_PRIVATE_HOSTS=1` in `api/.env`.

### Check-ins, improvement plan and roadmap

Problems from Sentry, route latency, GitHub (failed CI, stale pull requests, Dependabot) and custom events become **check-ins**: each has an owner and a due date, and closes only after its source stays quiet. Open **Check-ins** in the sidebar, under Analyze.

- **Week, List, Plan and Roadmap views.** The week shows what is due each day and what is overdue; check-ins held past an owner's weekly budget wait for the daily digest.
- **Old Sentry errors are not dumped on the calendar.** Errors Sentry already had when the project was connected go to the improvement plan; only new errors, or old ones that regress, open check-ins. A banner moves untouched backlog check-ins of earlier projects to the plan.
- **Improvement plan.** Choose an evidence period and the remote model writes a plan from everything the project collected: check-ins, untracked Sentry issues, regression and code-quality findings, slow routes and breaking contract changes. Priority bands (P0 do first, P1 next, P2 later) are computed, not chosen by the model. Each task shows why, numbered steps, when it is done, and one evidence line with one link that opens all its Sentry issues in Sentry.
- **Export.** Download the plan as PDF, Markdown or plain text.
- **Roadmap.** **Save as roadmap** turns the plan into a board (To do, In progress, Done). Developers move cards and tick steps; the evidence marks done cards *verified* or *still seen*, and flags cards whose issues *look fixed*. Saving a newer plan adds new tasks and keeps everyone's progress.

Writing a plan needs a remote model and the project's permission to send its data to it (**Project access → Allow source to go to the external model**).

### Analyzer worker and remote SonarQube

Optional SonarQube analysis runs in an isolated remote worker over mutual TLS with explicit project
consent; SonarQube source upload requires separate consent. There is no local worker. The worker also lists the language parsers it offers with their exact versions (`producers` in `/v1/capabilities`); the API uses a worker's parser only when its version matches the API's, so results never depend on whether a worker is configured. See the [analyzer and Git source guide](docs/analyzer-worker-and-git-source.md)
for certificates, deployment, Git synchronization, and webhook setup.

### Configurable settings
Settings live in a SQLite store and are editable from the UI without restarting: Ollama base URL,
LLM, embedding, and evaluation judge model dropdowns (populated from pulled Ollama models), Qdrant
connection, temperature, and top-P. The evaluation judge model is configurable independently and is
used only by RAGAS scoring.

### Upload and indexing
ZIP projects are stored in MinIO (via the internal Python service) and indexed on demand through the
chat orchestration flow or the file indexing action. New uploads require a project slug and full
lowercase Git commit SHA-1 or SHA-256. Exact-byte retries are accepted; different bytes for the same
project and commit are rejected. The Knowledge Base shows the stored identity. Older uploads stay
unattributed. Document uploads (PDF/Markdown/text) are not supported — the pipeline is code-archive
only.

The tab shell stores the selected tab in the `tab` query parameter, so a tab URL opens consistently
after refresh and participates in browser back/forward navigation.

Browser API access requires an OIDC sign-in. Configure the issuer, client, callback URI, session
secret and bootstrap administrator subject before starting the web service. The first administrator
can grant project roles (`viewer`, `operator`, `admin`) from the Project access control in the UI.
The Python service has no host-published port; browser calls go through the authenticated web API.

#### Sign in with GitLab or GitHub

Developers can also sign in with GitLab or GitHub, beside OIDC. They then open the projects whose Git
source is a repository they belong to, and can add their other repositories from the project switcher.
OIDC stays required: the first administrator comes from it.

| Role in Git | Role in the app |
|---|---|
| GitLab Developer or higher; GitHub write, maintain or admin | `operator` |
| GitLab Reporter; GitHub triage, or read on a private repository | `viewer` |
| GitLab Guest; a public repository the person does not belong to | No access |

- Git never grants `admin`. A role given by hand in Project access wins and does not expire.
- Membership is checked at each sign-in. Access from Git pauses 7 days after the last check, until the
  person signs in again.
- A Git source grants access only when an administrator connected it, or when the project was added from Git.
- Git tokens stay in server memory for the session and are never written to disk. To keep a private
  repository in sync after sign-out, save an access token under **Knowledge base → Git source**.
- A Git account and an OIDC account are separate people to the app, even with the same email address.

Set up the provider, put its values in `web/.env`, and restart the web service:

- **GitLab:** create a confidential OAuth application with the scopes `read_api` and `read_repository` and
  the callback `<WEB_ORIGIN>/api/auth/git/gitlab/callback`.
- **GitHub:** create a GitHub App (not an OAuth App) with read-only access to Metadata, Contents and Email
  addresses and the callback `<WEB_ORIGIN>/api/auth/git/github/callback`. Install it on the repositories.

Settings, logs, saved analyses and the evaluator cover every project, so only administrators can open them.

### Runtime telemetry

Runtime shows opted-in containers and sampled requests for an indexed project revision, including
request timing, database activity, method observations, and optional AI analysis. Coverage depends on
sampling and instrumentation; raw SQL, bindings, request bodies, and headers are not returned.
Choose Local, Remote, or Disabled ClickHouse storage in Settings & Connection. See the
[Runtime overview](docs/runtime-telemetry-overview.md) for behavior, setup, and limits.

#### Installing PHP telemetry manually

Install the adapter in your PHP application directory. Both adapters automatically install
`aminmh/developer-assistant-otel-core`, so you do not need to require it separately.

**Laravel** (PHP 8.1+, Illuminate 10–12):

```sh
composer require aminmh/developer-assistant-otel-laravel
```

The Laravel package has been submitted to Packagist, but its first release is still awaiting indexing.
See the [Laravel installation and configuration guide](https://github.com/aminmh/developer-assistant-otel-laravel/blob/main/docs/installation.md) for setup.

**Symfony** (PHP 8.1+, Symfony 6.4 or 7):

```sh
composer require aminmh/developer-assistant-otel-symfony
```

See the [Symfony installation and configuration guide](https://github.com/aminmh/developer-assistant-otel-symfony/blob/main/docs/installation.md) for setup.

**Core** (PHP 8.1+):

For a PHP application without a Laravel or Symfony adapter, install and integrate the core directly:

```sh
composer require aminmh/developer-assistant-otel-core
```

See the [core installation and configuration guide](https://github.com/aminmh/developer-assistant-otel-core/blob/main/docs/installation.md) for setup.

#### Setting up a PHP project in one step

For a Docker Compose PHP project, `just php-otel-setup ../my-php-app` can install telemetry, index
source, update configuration, and restart services after showing a plan. It can also commit Composer
files and upload the committed source. The current script uses the local `indexr-otel-library` package
names; check its `--help` and package source before selecting a published package. See the
[one-step setup guide](docs/runtime-telemetry-overview.md#setting-up-a-php-project-in-one-step)
for requirements, effects, and recovery.

### Choosing modules
An install can run only the parts it needs. `DIA_MODULES` in `api/.env` takes module names and the bundles
`developer`, `team` and `all`; without it, every module runs. The sidebar, tabs and Settings follow the selection, a
link to a page that is off says which module it needs, and **Settings > Modules** lists every module with its status and
missing settings. Data of a module that is off is kept. The same containers still start. See
[Choosing modules](docs/installation.md#choosing-modules).

### Misc
Feedback button in chat, step-by-step progress while a query runs, session-scoped skip of
re-indexing, exception logging to `logs/exceptions.log`, and a shared inset dropdown chevron on
single-select controls.

## Documentation rule

Every new feature and every bug fix must update this README in the same change. Describe the
user-visible behavior and, when relevant, its setup, configuration, and limitations. Treat the
README update as part of completing the feature or fix.

## Prompt lifecycle

What happens to a prompt from the moment you hit send, using
*"Explain the `planWeekly` method in `BookingSchedulePlanningService`"* (with `Archive.zip` attached):

1. **Normalize** — the raw text is normalized for routing (NFKC → lowercase → cleanup → jargon expansion):
   `explain the planweekly method in bookingscheduleplanningservice`
2. **Classify** — `/classify` (Semantic Router) returns a route, e.g. `code_explain`.
3. **Extract** — `/extract` (Instructor) returns structured entities:
   `{intent: "explain", class_name: "BookingSchedulePlanningService", method_name: "planWeekly"}`.
4. **Orchestrate** — `/orchestrate` runs the route's tool (`chunk_code`) via the in-image PHP CLI,
   parses the zip, and indexes chunks into Qdrant + Neo4j (`llamaindex_ingest`). The frontend polls
   for progress.
5. **Retrieve** — `/answer` runs hybrid retrieval: vector search in Qdrant, then graph traversal
   in Neo4j for callee/caller neighbours.
6. **Generate** — the answer is built from a final prompt and sent to the local LLM:

```text
[system] You are an expert developer assistant RAG system…

Retrieved code context:
[1] …/BookingSchedulePlanningService.php | planWeekly
```php
public function planWeekly(Offer $offer, …): Schedule { … }
```

Detected context: Intent: explain, Class: BookingSchedulePlanningService, Method: planWeekly

User question: Explain the planWeekly method in BookingSchedulePlanningService
```

7. **Answer** — the LLM response is returned to the UI; the final prompt is logged to
   `logs/llm-prompts.log`.

Without an attached file, steps 2–4 are skipped and the query goes straight to retrieve + generate.
This direct path searches existing Qdrant project collections; it does not make an unindexed upload
retrievable automatically.

## Evaluation

Per-response, reference-free Ragas evaluation is implemented. The UI can evaluate a completed
response through `/api/query/:queryId/evaluate`; it reports `faithfulness`, `answer_relevancy`,
and `context_precision` with human-readable score tiers. Evaluation uses the configured Ollama
LLM and embedding model and is cached in memory.

An offline regression suite with ground-truth fixtures and `context_recall` is **not implemented**.

## How to run locally

Prerequisites: Docker + Docker Compose, and Ollama with the models pulled:

```bash
ollama pull gemma3-4b
ollama pull BGE-M3
```

Install the local task runner and TUI menu. On macOS or Linux with Homebrew:

```sh
brew install just gum
```

From the repository root, run `just` to open the service/action menu. To start
the hot-reload development stack directly, run `just up-dev`; use `just up` for
the production Web service with local Keycloak. For lower idle memory, configure
an external OIDC provider in `web/.env` and run `just up-lite`. Set
`OIDC_LITE_INTERNAL_ISSUER` only when the Web container needs a provider URL
different from `OIDC_ISSUER`. Lite mode uses a 30-second Ollama model idle
timeout; override it for one run with `OLLAMA_KEEP_ALIVE=1m just up-lite`.
Run `just down` before switching between full, development, and lite modes.
`just --list` shows all direct actions.
Full-stack startup also checks the optional local Runtime host agent; if it
cannot start, Just prints a warning and continues with the remaining services.
It starts the Runtime Collector and ClickHouse on the API's private telemetry network so sampled
request details can be queried. This is separate from the synthetic-only Phase 0 telemetry sandbox.


Stop and remove the stack containers with:

```bash
just down
```

The corresponding direct Runtime actions are `just runtime-setup`,
`just runtime-status`, and `just runtime-cleanup`. Setup and cleanup are also
available in the browser under **Runtime**, with approval in a dialog on this computer.

You can also start API and Web separately:

```bash
make -C api up
make -C web dev
```

Services: web `:3000`; Python API is internal on `:9002`; Qdrant `:6333`; Neo4j `:7474`/`:7687`.

## Project structure

```
api/                # Python service + in-image PHP CLI, shared docker-compose, feature specs (*.MD)
  Python-Service/app/   # FastAPI app (router, orchestrator, retrieval, generation, settings, storage)
  Python-Service/app/lsp/   # Modular LSP framework (client, base contract, registry, adapters/)
  Python-Service/app/config/lsps.yml   # Declarative per-language LSP config
  Python-Service/php/   # Pure-PHP CLI composer project (code-parse, project-export-structure, lint-php)
  Python-Service/php/lsp/   # Phpactor + PHPStan toolchain (LSP validation of LLM-generated PHP)
  Python-Service/scripts/  # generate_domain_dictionary.py (rebuilds the typo-correction dictionary; runs automatically after code indexing)
web/                # Node/Express server + Vue frontend
  scripts/ide-gateway.mjs   # Exposes only the IDE extension API outside your network
ide/vscode/         # VS Code extension: API change alerts, drafts, regenerate-client quick fix
ide/jetbrains/      # The same for JetBrains IDEs (Kotlin)
ide/shared/cases/   # What both must do alike; both test suites run every case
deploy/frp/         # Example frps, frpc and Caddy configuration for a self-hosted tunnel
deploy/cloudflare/  # Example settings for a named Cloudflare tunnel
```

## Configuration

After a change in `api/.env`, run `just api-up`. It recreates the API container and keeps its access to your SSH agent,
which a plain `docker compose up` drops on macOS.

Key environment variables / flags (with defaults):

| Var | Default | Purpose |
|---|---|---|
| `DIA_MODULES` | empty (every module) | Modules and bundles this install runs, separated by commas |
| `APP_DEPLOYMENT_MODE` | `developer` | `production` for a public server; DIA then refuses to start with weak or missing secrets |
| `APP_SECRETS_KEY` | unset | Encrypts the tokens DIA keeps itself; required on a public server, at least 32 characters |
| `OLLAMA_BASE_URL` | `http://host.docker.internal:11434` | Ollama server |
| `OLLAMA_EMBED_MODEL` | `BGE-M3` | Embedding model |
| `EMBEDDING_PROVIDER` | empty (Ollama) | Embedding provider until one is chosen in Settings; `builtIn` uses the small model inside the API; `none` runs without an embedding model and finds code by keywords |
| `OLLAMA_LLM_MODEL` | `gemma3-4b` | Chat/LLM model |
| `OLLAMA_KEEP_ALIVE` | `5m` | Idle time before local Ollama chat and embedding models are unloaded from RAM (`0` unloads immediately) |
| `OLLAMA_EVAL_MODEL` | Falls back to `OLLAMA_LLM_MODEL` | RAGAS evaluation judge model |
| `QDRANT_URL` | `http://qdrant:6333` | Vector database URL |
| `ENABLE_TYPO_CORRECTION` | `false` | SymSpell typo correction (ship off) |
| `LLM_TEMPERATURE` / `LLM_TOP_P` | `0.7` / `0.9` | Sampling |
| `AWS_ENDPOINT` | `http://minio:9000` | MinIO/S3 endpoint for RAG uploads |
| `AWS_TUS_BUCKET` | `tus-uploads` | MinIO bucket holding uploads |
| `UPLOAD_TOKEN_SECRET` | `change-me` | JWT secret for TUS upload sessions |
| `LSP_VALIDATION_ENABLED` | `true` | Validate + auto-repair LLM-generated code |
| `LSP_WARMUP_ENABLED` | `false` | Start PHP language-server warmup during API startup instead of waiting for the first validation |
| `LSP_MAX_RETRIES` | `2` | LLM repair attempts per invalid block |
| `LSP_TIMEOUT` | `10` | Per-language server diagnostic wait (seconds) |
| `NEO4J_USER` / `NEO4J_PASSWORD` | `neo4j` / `password` | Graph DB auth |
| `RAG_CALLBACK_SECRET` | `change-me` | Internal service auth |
| `OIDC_ISSUER` | unset | OIDC issuer URL; HTTPS required except localhost development issuers |
| `OIDC_LITE_INTERNAL_ISSUER` | Falls back to `OIDC_ISSUER` | Optional provider URL reachable from the Web container when using `just up-lite` |
| `OIDC_CLIENT_ID` | unset | OIDC confidential client ID |
| `OIDC_CLIENT_SECRET` | unset | OIDC client secret |
| `OIDC_REDIRECT_URI` | unset | Exact web callback URI, ending in `/api/auth/callback` |
| `OIDC_BOOTSTRAP_ADMIN_SUB` | unset | OIDC `sub` claim for the first administrator; access is denied when unset |
| `SESSION_SECRET` | unset | Random secret of at least 32 characters for server-side session-key protection |
| `SESSION_TTL_MS` | `28800000` | Session lifetime in milliseconds |
| `SESSION_COOKIE_SECURE` | `true` | Set `false` only for local HTTP development |
| `AUTH_STORE_PATH` | `data/auth-store.json` | Persisted server-side sessions and project memberships |
| `WEB_ORIGIN` | `http://localhost:3000` | Allowed browser origin for credentialed API requests |
| `GITLAB_LOGIN_URL` | `https://gitlab.com` | GitLab address for sign-in; HTTPS, without a path |
| `GITLAB_LOGIN_CLIENT_ID` / `GITLAB_LOGIN_CLIENT_SECRET` | unset | GitLab OAuth application; both are needed to show the button |
| `GITLAB_LOGIN_GROUPS` | unset | Comma-separated groups whose repositories people may add; required for gitlab.com |
| `GITHUB_LOGIN_CLIENT_ID` / `GITHUB_LOGIN_CLIENT_SECRET` | unset | GitHub App; both are needed to show the button |
| `GITHUB_LOGIN_OWNERS` | unset | Comma-separated owners whose repositories people may add; unset turns adding off |

Most UI-visible settings are stored in SQLite and editable from the app — see `api/Python-Service/app/settings_store.py`.

## Known limitations / next steps

- Typo correction ships disabled; review `logs/typo-corrections.log` before enabling.
- Graph influence on answers is only partially observable through the `via_graph` result flag; a
  a fuller comparison harness is not yet available.
- Neo4j node IDs are not project-scoped, so identical symbols from separate projects can collide
  or contribute cross-project graph neighbours.
- Runtime request details are sampled observations; missing instrumentation, upstream sampling, or
  older spans can leave fields unavailable. Spans recorded before the sampling ratio was reported
  make the Runtime summary withhold its estimated real volume until they age out of the window.
- Runtime summaries round their window down to whole hours, and a span arriving more than 5 minutes
  after its hour closed is not counted until that hour is rolled up again.
- `just php-otel-setup` covers PHP projects in Docker Compose; projects outside Compose cannot reach a
  ready revision because the host agent only reports containers. Excimer profile upload still
  authenticates with the API's internal secret, so it is not configured automatically; a
  per-project profile token is a follow-up.
- The Symfony adapter's request handling is covered by unit tests but has not yet been verified
  against a live Symfony application.
- Existing `route_feedback` embeddings predate query normalization and may need re-submitting.
- Safety and guardrails are not fully implemented.
