---
title: "JetBrains IDEs Get API Change Alerts Through a Native Kotlin Plugin"
status: accepted
tags:
  - "api"
  - "frontend"
---

## Context

API change alerts reach developers only in VS Code. Teams that work in PhpStorm, WebStorm or IntelliJ IDEA get none. On 2026-12-25 the user asked for the same extension in JetBrains products, and asked for documents before code. The user approved this decision and the minimum version the same day.

What the existing extension (@ide/vscode/, version 0.2.0) shows:

- 828 of its 1,885 lines do not import `vscode`: events, polling, stream parsing, line matching and texts (@ide/vscode/src/model.ts, @ide/vscode/src/delivery.ts, @ide/vscode/src/sse.ts, @ide/vscode/src/anchor.ts, @ide/vscode/src/api.ts).
- The other 1,057 lines are VS Code UI, which no JetBrains IDE can run.
- The server side is plain HTTP with a bearer token (@web/src/server/ideRoutes.ts). Nothing in it is specific to VS Code.

What the JetBrains documentation says, read on 2026-12-25:

- A plugin that depends only on `com.intellij.modules.platform` uses modules that every product has ([compatibility](https://plugins.jetbrains.com/docs/intellij/plugin-compatibility.html)).
- New plugins should support the current and the previous major version, now 2026.3 and 2026.2. Both need Java 25; 2025.1 to 2026.1 need Java 21 ([build numbers](https://plugins.jetbrains.com/docs/intellij/build-number-ranges.html)).
- The IntelliJ Platform Gradle Plugin 2.x needs Gradle 9.0 and a Java 17 runtime at least ([build plugin](https://plugins.jetbrains.com/docs/intellij/tools-intellij-platform-gradle-plugin.html)).
- The language server API works in the commercial IDEs, including PhpStorm, WebStorm and IntelliJ IDEA. It is missing from IntelliJ IDEA open source builds and Android Studio. JetBrains calls it an added value, not a replacement for the native API ([LSP](https://plugins.jetbrains.com/docs/intellij/language-server-protocol.html)).

## Decision

Build a native plugin in Kotlin, in @ide/jetbrains/ (new), next to the VS Code extension.

- **One plugin for all products.** It depends on `com.intellij.modules.platform`. It reads the branch, commit and remotes from the files in `.git`, so it also works when Git support is disabled in the IDE.
- **Versions.** 2026.2 (build 262) and newer. It is built against 2026.2, the oldest supported version.
- **Same server.** It uses the existing `/api/ide` routes and IDE tokens. It adds no route.
- **Two implementations, one set of test cases.** The editor-independent logic is written again in Kotlin. JSON cases in @ide/shared/cases/ (new) hold inputs and expected results, and both test suites run all of them. A behavior change starts with a case.
- **Distribution in steps.** First a zip installed from disk. Then a plugin repository on our GitHub Pages site, so updates arrive by themselves. JetBrains Marketplace is a later, separate decision.

## Alternatives

- **One language server for both editors.** A server can publish warnings on lines. It has no panel, sign-in, status bar or notification with buttons, so each editor still needs its own plugin. It also adds a runtime to install.
- **The TypeScript logic in a bundled Node process.** One implementation of the 828 lines. But the plugin would ship Node for every system and processor type or require it on the computer, pass the token to a second process, and restart that process when it ends. The UI is still Kotlin.
- **The shared logic in Kotlin, compiled to JavaScript for VS Code.** Also one implementation. It rewrites tested TypeScript and makes the VS Code build depend on Gradle.
- **Support for 2025.x.** It reaches developers who do not update. It needs a Java 21 build and older platform calls. Lowering the version later is possible if a team asks.
- **Java instead of Kotlin.** JetBrains recommends Kotlin coroutines for background work since 2024.1, and they are hard to use from Java.
- **No plugin: an MCP server or a chat message.** Agents already get alerts through the MCP server (`get_api_changes`). That puts no warning on the affected line.

## Consequences

- Front-end and back-end developers in JetBrains IDEs get the same alerts, with the same tokens and projects.
- A later panel feature is built twice. This holds for the Requests section and the relay settings that are planned for VS Code.
- The shared cases catch different results for the same input. They do not catch differences in the UI, which stay a manual check.
- The repository gets a second build system (Gradle), and contributors to the plugin need Java 25. Contributors to anything else do not.
- JetBrains changes its platform with each major version. Each one needs a compatibility check and perhaps a release.
- In remote development the plugin runs on the remote side. Warnings work as usual, but JetBrains says that UI rendered there reacts more slowly. A version split into two parts is not planned.
- Reconsider this decision if a third editor is asked for, because three copies of the logic cost more than one shared process.
