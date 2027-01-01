**Alerts for slow requests**

- Runtime can now show a system notification when a recorded request is slow, runs a slow query, repeats the same query many times or uses much memory. Turn it on under Settings → Runtime → **Performance alerts**, where you can also change the limits. It is off by default.
- With a Developer Assistant tab open, the browser shows the alert and a click opens the request. Without one, the desktop helper shows it (macOS and Linux). Run `just up` once after the update, so that the helper is replaced.

**Regression check on the Tests tab**

- Code Quality no longer has a separate **Regression check** tab. The whole check is now on the **Tests** tab, below **Where to test first**. Old links open the Tests tab, and earlier checks are kept.
- Weakened tests are the first section of the report, **Test changes**. You upload your test reports under **Replay & tests**, next to the test download.
- **Before an upgrade** is removed. To compare an upgrade, run a regression check between the old and the new version, and record the old one under **Replay & tests**.
- The coding-agent tool `api_fixtures`, which made front-end fixtures from those recordings, is removed too. Front-end mocks are now compared with an API contract only. Without one, the report says that the comparison was skipped.
- **Before a change**, coding agents can ask Developer Assistant whether tests cover the code, with the new tool `test_readiness`. If it finds none, the agent asks you whether to write tests first. If it finds some, it shows which lines they do not run and which mistakes they do not notice, from the agent's coverage and mutation reports. It also finds tests that reach Python and JavaScript code through other files, and names those files. When it cannot tell, it says so instead of "no tests".
- **After a change**, the same tool and the Tests tab show a result: **Behavior changed**, **No difference found** or **Not verified**, with the next steps and who does each one. It compares every test you ran on both versions, not only the downloaded ones.
- **In a repository with several apps**, such as `api` and `web`, the regression check and `test_readiness` now read every app that holds changed files. Before, they read one app and could not judge a change in another. Each app is judged by its own tests, and files are named from the repository's root. Code quality assessments and **Where to test first** still read one app.
- Code quality now finds the same Laravel problems when the app is in a folder, such as `back/`, as when it is at the root. Before, it missed some, such as a committed app key.
- An optional Claude Code hook pauses the first code edit of a session once when nobody asked about tests. See `ide/mcp/README.md`.
- **Replay & tests** now reminds you to use your project's fixtures instead of real users' data, and says what a recording and an imported HAR keep.
- **Where to test first** and **Existing tests to run** now find tests that use a PHP class or import a name from a Python file. Before, they missed many of them.
- **Mutation testing** now has its own part under **Verify the tests**. It says how to get a report from Stryker, Infection or mutmut, and lists the surviving mutants on the lines you changed (not for mutmut, whose report has totals only). Upload a report from the changed version to see them.

**Linked repositories**

- The browser extension fills in the Developer Assistant address by itself and offers your indexed projects in a list, so no project ID has to be typed. Download the extension again under Settings → Browser extension to get this; your connection is kept.
- The browser extension's inspector has a new **Performance** tab. It measures LCP, INP and CLS of the page you are on and shows them on a scale beside the usual values from the UI map's Live tab, and it lists the other screens of the component. After an edit, press **Reload and measure** to see the difference. Recorded figures are for the whole screen and for completed views. Download the extension again (version 0.6.0) to get this.
- The inspector's **Requests** now shows the requests the page really sent, with status and time. Other endpoints that only appear in the code are folded below them. When Runtime is set up for the linked back end, it also shows the controller method that OpenTelemetry recorded, with its duration and queries, even when the API is on another host. The match is by route, status and time. Download the extension again (version 0.7.0) to get this.
- The inspector names the right Vue component after the page updates. With Vue 3.5, picking the outermost element of a component could name its parent once that parent had rendered again. This is also in version 0.6.0 of the extension.
- When a project ID has never been indexed, for example because it is misspelled in the Live Screens extension, the message now names the ID and asks you to check it. Before, it said that the project had no indexed revision yet.
- A PHP project with binary strings, such as `"\xa3"` in a test, or with files that are not UTF-8, can now be indexed. Before, one such file cost the project all its PHP: a Git sync failed, and an upload was indexed without PHP. Update the app, then index the project again. If you run an analyzer worker, update it too.
- Finding references in a PHP project after indexing now takes minutes instead of many runs of 15 minutes. A project of 1,800 PHP files took 2 minutes, and 7 seconds after a change to one file. A new program, phrost, does this without network access; phpactor takes over when it fails. Run `bash install.sh` once to get it, then index the project again. Set `LSP_INDEX_PHP_PHROST=false` in `api/.env` to use phpactor only.
- phpactor itself is about twice as fast on a computer with 16 GB of memory or more, and items that took too long no longer hold up its next run.
- On Linux, an update no longer fails with "permission denied" on a folder under `app/snapshots` after an index run was cut off.
- While Knowledge Base completes an index in the background, the revision now shows **Ready to use** and says that search and chat already work, and what is still incomplete.
- Resetting a password with `just menu` now signs that account out of the app at once, on every device.
- `just menu` has **Connect a coding agent (MCP)**, which adds Developer Assistant to Claude Code, Codex or Cursor.
- On Linux, starting the app over SSH no longer stops the Runtime approval dialog and token saving from working: the helper uses the signed-in desktop session.
- On Linux, the system monitor shows memory and CPU core temperatures again (temperatures need `lm-sensors`), and GPU usage for Intel and AMD graphics as well as NVIDIA. For Intel, it counts the programs of the user who runs the app.
- With `just up-dev`, saving a repository and other changes no longer fail at random with a 502 or 503 at the HTTPS address. Run `just up-dev` again to apply it.
- On Linux, the installer installs `secret-tool`, which saving access tokens needs. On an existing install, run `sudo apt install libsecret-tools`.
- Installing the Runtime library no longer requires a clean checkout. Your uncommitted changes are kept and are not committed.
- Installing the Runtime library now runs Composer in your project's PHP container, so your computer needs neither PHP nor Composer. A changed `auth.json` no longer blocks the install; it is never committed.
- When another program holds the app's HTTPS port, `just up-dev` moves the app to a free one, such as 8443, updates sign-in and prints the new address.
- `just menu` has a new entry, **Get update** (`just update`). It downloads the latest commits of the default branch, rebuilds and restarts the services. It never moves a checkout to an older version.
- `just up-dev` serves the hot-reload app at the installed HTTPS address. Run `bash install.sh` once to apply it. `just up` and `just up-dev` now stop each other's Web service.
- On Linux, the Runtime host agent no longer restarts in a loop, which left the library install waiting for it.
- Link a front-end project to the back-end project it calls, under **API contracts**. DIA shows how many of the front end's requests match a back-end route.
- More Laravel routes are found. When a project builds the path of a route file at run time, its routes were missing; now they are read as they are written and shown as possible matches, and Code Quality does not report them as routes without authorization. Route files in `Route::group([], …)` are read too.
- When the front end's code does not show a common prefix such as `/api`, for example because a server template adds it, its requests are now linked to the back-end routes too. They are shown as possible matches.
- In a repository with more than one `tsconfig.json`, or with one that is not in the root, imports are now followed with the config nearest to each file. Many calls between front-end files, and the address of many requests, were missing before; one project of several apps gained a quarter more of them. Index the project again to get them.
- Change impact now also lists files that call the changed code outside every function, such as route files, configuration, Blade views and Pest tests. Pest tests can therefore appear under the tests to run. Index a PHP project again to get this; the first run finds all its references again, which takes a few minutes.
- A PHP project can now have 100,000 references instead of 50,000 before its graph is cut. `LSP_INDEX_PHP_MAX_REFERENCES` in `api/.env` changes the limit.
- The Knowledge Base now says what the code graph of a revision can miss, per language: files that could not be read, few calls between files, imports that lead nowhere, assumed routes and limits. Opening the list also shows calls that Runtime saw and the graph does not have. Index a revision again to get this.
- Change impact, and the regression check that uses it, now read *partial* when the graph of a changed language has such a gap, and name it.
- Calls between Python files are now followed: through imports, base classes, type annotations and constructors. Change impact names Python callers and tests, also without an analyzer worker, and chat finds them. Up to 5,000 Python files of a project are read instead of 400. Index a Python project again to get this.
- One Python file with a chain of hundreds of calls no longer costs a project all its Python.
- The API image and the analyzer worker can be built where gitlab.com refuses connections, and a change to DIA's PHP code no longer downloads the built-in embedding model and the language servers again. The next build downloads everything once.
- For maintainers: `just graph-gaps <folder>` compares the calls found in a project with those of Graphify, and `just graph-gaps --samples` fails when calls are lost on nine public projects. Graphify is not part of the app.
- Before you change a back-end route, the Regression check and the coding-agent tool `get_impact` show which screens call it, and whether a breaking change would reach users now or at the next release. Choose each repository's live branch or environment first.
- Chat can follow a request from a screen into the back end, and from a route back to its screens. Each link in the answer opens the right repository.
- The external model decides what each repository holds, and an operator can correct it. It works only for projects that allow their source to go to that model.
- In a workspace with several front-end applications, Chat now reads the UI map of all of them, not just the first.

**Installing on Linux**

- `just up` also starts the installer's HTTPS proxy and optional services, so the app is reachable after `just down`. `just stop` also stops the Runtime containers.
- A fresh installation on Ubuntu or Debian now finishes. It stopped at downloading the file storage images, at starting the services and at the final checks.
- The container that opens SSH tunnels for Runtime starts again. It restarted in a loop.
- On Linux, `just up` and `just up-dev` start the app's SSH agent when it is gone. The API container could not start without it.
- The `developer` bundle includes Runtime. In a developer-only install, roadmaps are read-only, and Planning's Inputs and Settings > Modules are hidden.
- The installer asks which modules to run. Run `just install` to change the answer later.
- The installer also installs `just` and `gum`, which `just menu` needs.
- `just menu` has a new entry, **Reset app password** (`just reset-password`). The Runtime and PHP telemetry entries are gone from the menu; their `just` commands still work.
- The installation report is now shown as tables, and the installer ends by naming the command that shows it again: `bash install.sh info`. Run `bash install.sh` once to get the new layout on an existing install.
- On Linux, newer versions of Chrome now trust the app's local certificate. Quit and reopen Chrome after installing.
- The installer installs Node.js, when apt offers version 22 or later, and Ollama. The new Ollama listens on every network interface without a password, so block port 11434 with a firewall.
- The installer no longer downloads `gemma3:4b`. To chat with a local model, run `ollama pull gemma3:4b`, or choose an external model in Settings.
- File storage now runs on the community images `pgsty/silo` and `pgsty/mc`, because MinIO's own images were removed. They use the same data folder.

**DIA on a public server**

- The installer can set up DIA on one public server for a team, with automatic HTTPS certificates. Only the app, sign-in and uploads are reachable from outside. See [DIA on a public server](server-installation.md).
- On a server, DIA doesn't start with missing, default or short secrets, and it keeps the Git source token encrypted in its own database, so no desktop helper is needed.
- On a server, only global administrators can change settings that affect every project.
- On every install, an upload is now checked before it starts, and the Dockerfile editor's service needs a sign-in.
- A new install's first administrator is no longer asked for a name at the first sign-in.

**Planning, a new tab**

- Import a roadmap from a spreadsheet, document, Markdown or text file, or a PDF with selectable text. You check what DIA read before it is saved, and a newer version first shows what changed.
- A roadmap that needs too much memory to read now always gets that message, with the advice to split it. On some computers the message said to save a new copy, which did not help.
- Get one ranked list of what the project should do next, from the roadmap, the team's requests, goals and the problems DIA found. Every row shows how its score was made.
- Accept, reject or move tasks; DIA records who decided, and why.
- Connect Jira Data Center to rank its issues together with the roadmap. Paste a link to a board, filter, search, epic or release; DIA only reads, except when an operator confirms an assignment.
- See who could take each open Jira issue, and why, then assign them in Jira after a review step. Velocity is off until a project admin switches it on, and each person can see their own.
- After a GitLab merge request is merged, its author gets a suggestion for their next task, on the page and in the VS Code and JetBrains plugins. They take it with one click, or skip it.
- A project admin can switch on developer measures: how each person's tasks, code changes, review comments and confirmed bugs turned out. Only admins see the figures, every member is told what is measured, and it is off by default. It is a separate module, `developer-measures`, so an install can leave it out.
- A project admin can switch on reasons written by the external model. This is off by default and never changes the order.
- Planning appears after the upgrade in installs that don't set `DIA_MODULES`, and in the `developer` and `team` bundles. Developer measures appears the same way, but isn't part of these bundles.

**Release gate removed**

- The Release gate tab, its API, its commit statuses, the coding-agent tool `get_release_gate` and the CI step `ide/ci/release-gate` are gone. The regression check stays, on the Tests tab; you start a check there yourself.
- **Before you upgrade:** delete the release gate job from your pipelines and its `release-gate/<environment>` status from branch protection, or merges will wait for it.
- If that job uploaded tool reports (ESLint, coverage, npm audit and others), use the new step `ide/ci/tool-reports`. The report inputs have the same names, and existing CI tokens keep working.
- An install whose `DIA_MODULES` still names `release-gate` starts normally and runs `regression` in its place.

**Changes to existing tabs:**

- When a repository holds small sample projects for its tests, examples or documentation, DIA no longer takes one of them for the application. Before, a Python project with only a `requirements.txt` could be read as the sample project in its `tests` folder, so its own routes and tests were missing. Run the check or assessment again to get the corrected result.
- **Extracted Definitions** gets the biggest upgrade. Next to each class and method you'll see how often it runs, when it last ran, how fast it is, and how often it fails. New filters let you find code that never runs (possibly dead) or runs a lot (hot). Opening a method shows who actually calls it, which pages or routes lead to it, and which database tables it uses.
- **Chat** learns to answer runtime questions, like "is this method still used?", "what uses the orders table?", or "what might break if I change this?". Search results in chat also show usage info next to the code.
- **Database Schema** shows how busy each table is (reads and writes), with busy tables highlighted. Clicking a table lists the code and routes that use it.
- **Knowledge Base (Files)** shows, for each project, whether it's running in Docker right now, and warns you if the running code differs from the code you uploaded.
- **Settings** gets a new "Runtime telemetry" card for the connection details, how long data is kept, and how much of the traffic is recorded.

**One new tab, Runtime,** is the control center for live data:

- Which Docker containers are running and which project each one belongs to.
- Whether data is flowing in properly, and how much of it could be matched to your code.
- A dead-code report listing code that hasn't run in a while.
- A list of routes and the database tables each one touches.

**Two small general improvements:**

- Each tab will have its own URL, so you can share a link that opens directly on a specific method, for example from a GitLab merge request comment.
- The upload flow will ask for (or detect) which project and Git commit a ZIP belongs to, so live data can be matched to the right code.