---
title: "JetBrains Plugin for API Change Alerts"
status: draft
tags:
  - "api"
  - "frontend"
surface: behavior
---

## Purpose & Scope

Give developers in PhpStorm, WebStorm and IntelliJ IDEA the API change alerts that VS Code users have.

What counts as a change, and its severity, stays in @.archcore/frontend-assist/contract-change-notifications.spec.md (the *alerts spec*). How events are delivered stays in @.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md (the *delivery spec*). This spec says which of their client clauses hold for the plugin, and what differs in a JetBrains IDE.

Excluded: IDEs older than 2026.2, Android Studio, the Requests section, the relay, and a plugin split into two parts for remote development.

## Surface

- Plugin: @ide/jetbrains/. Name: "Developer Assistant". Runs in every IDE that has `com.intellij.modules.platform`, build 262 or newer.
- Shared cases: @ide/shared/cases/, JSON files with inputs and expected results for both clients.
- Server: the existing `/api/ide` routes in @web/src/server/ideRoutes.ts. No route is added or changed.

| Part | In VS Code | In a JetBrains IDE |
|---|---|---|
| Token | Secret storage | Password store (`PasswordSafe`) |
| List of changes | Side panel | Tool window "API Changes" |
| Affected lines | Problems panel, for every file | Inspection, for files open in an editor. The tool window lists every call |
| Count | Number on the sidebar icon | Status bar and the tool window's title |
| Details | Markdown preview | Details page beside the list, with the same content |
| Settings | `developerAssistant.*` | Settings → Tools → Developer Assistant |

Settings and their defaults: server address (`http://localhost:3000`), notify on (`risky`), notify about drafts (on), notify about other branches (off), check a contract file on save (on). Project IDs and the folder and kind of generated code are stored per IDE project, outside version control.

## Normative Behavior

### Connecting

1. The plugin MUST store the IDE token only in the IDE's password store.
2. The plugin MUST read the server address from application settings only, never from a file in the opened project.
3. WHEN a pasted value is not in the IDE token format, the plugin MUST refuse it without sending it.
4. WHILE the IDE does not trust a project, the plugin MUST NOT send any request for that project.
5. WHEN a trusted project opens and a token is stored, the plugin MUST connect without user action.
6. The plugin MUST take project IDs from the first source that has any: chosen IDs, the teammate token's projects, Git remotes.
7. WHEN no source has a project ID, the tool window MUST offer to enter one.
8. The plugin MUST use the IDE's proxy and certificate settings for every request.

### Receiving

9. The plugin MUST satisfy clauses 1–6 of the delivery spec wherever they name the extension.
10. IF the live stream does not report `connected` within 10 s, THEN the plugin MUST switch to long-polling.
11. WHEN an event arrives again with a higher `seq`, the plugin MUST replace the copy that it shows.
12. WHEN an event arrives as `cleared`, the plugin MUST remove it from the list, the count and the editor.
13. WHEN a project's first answer arrives, the plugin MUST list its events without notifying.

### Showing changes

14. The plugin MUST satisfy clauses 53 and 55–57 of the delivery spec in its tool window.
15. The status bar and the tool window's title MUST show the number that clause 54 of the delivery spec defines.
16. WHEN a user opens a listed call, the plugin MUST open the file at the re-found line.
17. The plugin MUST notify at most once per event and session, and only at or above the chosen severity.
18. The plugin MUST NOT notify about acknowledged events, or about events under review that are not breaking.
19. The plugin MUST satisfy clauses 38 and 47 of the alerts spec for drafts and other branches.
20. WHEN a notification is about a breaking change, the plugin MUST keep it on screen until the user closes it.
21. WHEN text from the server is shown in a component that renders HTML, the plugin MUST escape it first.

### Marking affected lines

22. WHEN an open file holds an affected call, the plugin MUST mark the call's text: breaking as error, risky as warning.
23. WHILE an event is under review and not breaking, the plugin MUST mark its lines as weak warnings.
24. The plugin MUST find a call in the editor's current text, unsaved edits included, by the rules of @ide/vscode/src/anchor.ts.
25. WHEN the event is a usage change or the provider's own change, the plugin MUST mark the handler's line instead.
26. WHEN the contract no longer agrees with a test mock, the plugin MUST mark the mock's line as a warning.
27. WHEN events change, the plugin MUST refresh the marks in open files without waiting for an edit.
28. Each mark MUST offer the quick fixes "Show what changed" and "Acknowledge".

### Both clients alike

29. The test suites of both clients MUST run every shared case and fail on a case file they do not know.
30. WHEN a shared case fails in one client, the build of that client MUST fail.

### Second version

31. WHEN a contract file of a served project is saved, the plugin MUST check it against the committed version without sharing it.
32. WHEN the user presses "Warn consumers", the plugin MUST share the checked draft with the consumers.
33. WHEN client code is generated, the plugin MUST show the differences and write files only after the user confirms.
34. WHEN generated code is older than the followed contract version, the plugin MUST say so once per session.
35. WHEN a contract update is proposed, the plugin MUST open it as an unsaved text and leave the contract file unchanged.
36. IF the path of a generated file leaves the chosen folder, THEN both clients MUST write none of the files.
37. WHEN a client sends a Git remote to the server, it MUST remove a user name and password from it first.

## Constraints & Invariants

- Network and file access never run on the UI thread.
- The token appears in no log, notification, error text or exported setting.
- The plugin uses no API marked internal, sends no usage data, and installs and uninstalls without a restart.
- The plugin writes nothing in the project except generated client code (33).
- An older or newer server never breaks the plugin: unknown fields are ignored.

## Failure Behavior

- F1. IF the password store keeps nothing after a restart, THEN the plugin MUST ask for the token again and give this reason.
- F2. IF the project has no Git remote, THEN the plugin MUST offer to enter project IDs.
- F3. IF the file of a call is not in the project, THEN the plugin MUST still list the call, without a mark.
- F4. IF one event cannot be read or shown, THEN the plugin MUST log it and go on with the others.
- F5. IF an acknowledgement fails, THEN the plugin MUST keep the event as new and say why.

## Conformance

- Given a front-end project in WebStorm whose Git remote is known, When the developer signs in, Then the tool window lists its changes without a project ID typed.
- Given a breaking change to `GET /pets`, When it arrives, Then one notification stays on screen and the line that calls `/pets` is marked as an error.
- Given that call was moved 20 lines down and not saved, When the file is shown, Then the mark is on the moved call.
- Given a change under review, When the review finds no effect, Then the mark and the list entry disappear and no notification was shown.
- Given a commit message that holds an HTML link, When its change is shown, Then the link is plain text.
- Given a cloned project that holds a settings file with another server address, When it is opened, Then no request goes to that address.

Check map (`./gradlew` in @ide/jetbrains/, `npm test` in @ide/vscode/):

- 1–8, 14–28, F1–F5: `./gradlew test`, with the platform's test framework
- 9–13: `./gradlew test`, shared delivery cases and a local test server
- 29–30: `./gradlew test` and `npm test`
- 31–37: `./gradlew test`, and shared cases for the rules of 36 and 37
- Installing in PhpStorm and WebStorm, the look of the tool window, and use through a real tunnel: by hand

## Clarifications

- 2026-12-25: the IDE shows inspection results for open files. VS Code marks every file at once. "Inspect Code" can cover the whole project, but the tool window is the complete list.
- 2026-12-25: clause 2 exists because the token is sent to that address. The VS Code extension let a project's settings change it. It now reads user settings only, too.
- 2026-12-25: the user approved 2026.2 as the oldest version. The plugin reads Git's own files, so disabled Git support changes nothing. Open: the use in remote development, and the name on JetBrains Marketplace.
