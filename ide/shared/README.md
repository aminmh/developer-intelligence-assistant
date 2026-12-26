# Shared cases for the IDE clients

The VS Code extension (`ide/vscode`) and the JetBrains plugin (`ide/jetbrains`) have the same logic, written twice. The files in `cases/` say what it must do. Both test suites run every case, and fail on a file they do not know.

To change behavior, change or add a case first. Then make both clients pass it.

| File | What it covers |
|---|---|
| `anchor.json` | Finding a request in a file that was edited, and an operation in a contract file |
| `sse.json` | Reading the live stream from pieces of text |
| `events.json` | Which copy of an event is kept, and what counts as open |
| `texts.json` | Titles, notifications, status text and the notes shown with a change |
| `marks.json` | Which lines are marked, how severe, and with what text |
| `next_tasks.json` | Which suggested next tasks are told, with what text and link |
| `delivery.json` | The live stream, long-polling, lost access and reconnecting, step by step |

Run them with `npm test` in `ide/vscode` and `./gradlew test` in `ide/jetbrains`.

Two things are left out on purpose, because each editor has its own: icons (the cases name a `level` instead) and the format of dates.
