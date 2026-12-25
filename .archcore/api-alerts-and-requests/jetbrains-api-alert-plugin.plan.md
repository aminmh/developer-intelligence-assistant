---
title: "Build the JetBrains Plugin for API Change Alerts"
status: draft
tags:
  - "api"
  - "frontend"
---

## Goal

Bring API change alerts to PhpStorm, WebStorm and IntelliJ IDEA, as @.archcore/api-alerts-and-requests/jetbrains-api-alert-plugin.spec.md specifies and with the design in @.archcore/api-alerts-and-requests/jetbrains-alerts-use-a-native-kotlin-plugin.adr.md.

| Phase | Result | Size | Can stop here? |
|---|---|---|---|
| 1. Foundation | The logic runs in Kotlin with the same results as in VS Code, and one mark shows in a real file | Medium | Yes: the shared cases also protect the VS Code extension |
| 2. First version | Sign-in, list, notifications, marks and acknowledge work in the IDE | Large | — |
| 3. Release | Developers install it from a zip, and updates arrive by themselves | Small | Yes |
| 4. Second version | Regenerate client, draft check, contract proposals | Medium | Yes |

## Tasks

### Phase 1: Foundation

1. [ ] T1 Create the Gradle project with an empty plugin that loads in 2026.2 and newer

   - files: @ide/jetbrains/settings.gradle.kts @ide/jetbrains/build.gradle.kts @ide/jetbrains/gradle.properties @ide/jetbrains/gradlew @ide/jetbrains/src/main/resources/META-INF/plugin.xml @justfile @.gitignore
   - covers: none
   - done when: `./gradlew buildPlugin verifyPlugin` in @ide/jetbrains/ passes for PhpStorm, WebStorm and IntelliJ IDEA, 2026.2 and 2026.3
   - proof: —

2. [ ] T2 Write the shared cases from the extension's tests and run them in TypeScript

   - files: @ide/shared/cases/anchor.json @ide/shared/cases/sse.json @ide/shared/cases/events.json @ide/shared/cases/texts.json @ide/shared/cases/delivery.json @ide/vscode/test/cases.test.ts
   - covers: jetbrains-api-alert-plugin#29-30
   - done when: `npm test` in @ide/vscode/ passes "every shared case file is known and passes"
   - proof: —

3. [ ] T3 Write the event list, texts, stream parser and line search in Kotlin

   - files: @ide/jetbrains/src/main/kotlin/core/Model.kt @ide/jetbrains/src/main/kotlin/core/Anchor.kt @ide/jetbrains/src/main/kotlin/core/Sse.kt @ide/jetbrains/src/test/kotlin/core/SharedCasesTest.kt
   - covers: jetbrains-api-alert-plugin#11-12, jetbrains-api-alert-plugin#19, jetbrains-api-alert-plugin#24, jetbrains-api-alert-plugin#29-30
   - done when: `./gradlew test --tests '*SharedCasesTest'` passes for the anchor, sse, events and texts files
   - proof: —

4. [ ] T4 Write the HTTP client and the delivery loops in Kotlin

   - files: @ide/jetbrains/src/main/kotlin/core/Api.kt @ide/jetbrains/src/main/kotlin/core/Delivery.kt @ide/jetbrains/src/test/kotlin/core/DeliveryTest.kt
   - covers: jetbrains-api-alert-plugin#9-10, jetbrains-api-alert-plugin#13, jetbrains-api-alert-plugin#F4
   - done when: `./gradlew test --tests '*DeliveryTest'` passes every case of the delivery file, plus one run against a local test server
   - proof: —

5. [ ] T5 Mark a call from a fixed event in PHP, TypeScript and Vue files

   - files: @ide/jetbrains/src/main/kotlin/ui/AffectedCallInspection.kt @ide/jetbrains/src/main/resources/META-INF/plugin.xml @ide/jetbrains/src/test/kotlin/ui/AffectedCallInspectionTest.kt
   - covers: jetbrains-api-alert-plugin#22, jetbrains-api-alert-plugin#27
   - done when: `./gradlew test --tests '*AffectedCallInspectionTest'` passes with PhpStorm as the test IDE, and the mark goes when the event is removed
   - proof: —

### Phase 2: First version

Covers: jetbrains-api-alert-plugin#1-8, jetbrains-api-alert-plugin#14-18, jetbrains-api-alert-plugin#20-21, jetbrains-api-alert-plugin#23, jetbrains-api-alert-plugin#25-26, jetbrains-api-alert-plugin#28, jetbrains-api-alert-plugin#F1-F3, jetbrains-api-alert-plugin#F5; expand when Phase 1 is proven.

### Phase 3: Release

Covers: none, only the conformance examples in real IDEs; expand when Phase 2 is proven.

The release needs: a signed zip; a plugin repository file on the GitHub Pages site; the user guide; and the texts that name only VS Code (@web/src/components/config/IdeTokensCard.vue and @README.md).

### Phase 4: Second version

Covers: jetbrains-api-alert-plugin#31-35; expand when Phase 3 is proven.

## Waiting on

- The answer to the native plugin decision, before T1 (owner: the user).
- The minimum version: 2026.2, or older for teams that have not updated, before T1 (owner: the user).
- The merge of the alert delivery work, which adds `updates=1`, before T4 is released (owner: the user).
- Who creates and keeps the signing key, before Phase 3 (owner: the user).
- Whether the plugin goes to JetBrains Marketplace, after Phase 3 (owner: the user).

## Acceptance Criteria

- Phase 1: one changed expectation in a shared case makes both test suites fail.
- Phase 2: a developer signs in with a token in PhpStorm and WebStorm, and sees a real change in the list, as a notification and on the calling line.
- Phase 3: a developer with no copy of this repository installs the plugin, and a second version reaches them as an update.
- Phase 4: generated files are written only after the developer confirms.
- The VS Code extension behaves as before, and the server has no new route.

## Risks

| Risk | Handling |
|---|---|
| Marks work differently in PHP, TypeScript and Vue files | T5 tests this before any UI is built |
| The two clients drift apart | Shared cases (T2, T3, T4). A behavior change starts with a case |
| Timing makes delivery cases unstable | Cases are ordered steps, and both clients run them with short, injected times |
| A new IDE version breaks the plugin | `verifyPlugin` runs against each new major version before its release |
| No continuous integration exists in this repository | `just` runs both suites. An automatic run needs a separate decision |
| Two clients cost more to maintain | Phase 1 can end the project with something useful, and the decision record says when to reconsider |

## Dependencies

- Java 25 for the build. This Mac has no separate Java. PhpStorm 2026.2.1 brings Java 25.0.3 with a compiler, which T1 tries first.
- Internet access for Gradle, the Kotlin tools and the test IDEs, which are large downloads.
- @.archcore/api-alerts-and-requests/api-change-alert-delivery.plan.md: its Phase 1 behavior is what T2 turns into cases.
- JetBrains Marketplace, if chosen: a vendor account and accepted agreement, a license text, a privacy policy if personal data is collected, and a manual review of every version. The name may not contain "Plugin", "JetBrains" or a product name ([rules](https://plugins.jetbrains.com/docs/marketplace/jetbrains-marketplace-approval-guidelines.html)).

## Declared Delta

- `create` — the plugin's behavior, in the spec this plan implements.
- `create` — the decision for a native Kotlin plugin with shared test cases.
- `amend` — the alerts spec names the VS Code extension as the only client; it gets the plugin as a second one, when Phase 2 ships.
- `amend` — the delivery spec excludes IDEs other than VS Code; it links to the plugin's spec, when Phase 2 ships.
- `none` — events, severities, tokens and server routes.
