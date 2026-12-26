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

1. [x] T1 Create the Gradle project with an empty plugin that loads in 2026.2 and newer

   - files: @ide/jetbrains/settings.gradle.kts @ide/jetbrains/build.gradle.kts @ide/jetbrains/gradle.properties @ide/jetbrains/gradlew @ide/jetbrains/src/main/resources/META-INF/plugin.xml @justfile @.gitignore
   - covers: none
   - done when: `./gradlew buildPlugin verifyPlugin` in @ide/jetbrains/ passes for PhpStorm, WebStorm and IntelliJ IDEA, 2026.2 and 2026.3
   - proof: `./gradlew buildPlugin verifyPlugin`, six IDEs compatible @ 1a89d88d

2. [x] T2 Write the shared cases from the extension's tests and run them in TypeScript

   - files: @ide/shared/cases/anchor.json @ide/shared/cases/sse.json @ide/shared/cases/events.json @ide/shared/cases/texts.json @ide/shared/cases/delivery.json @ide/shared/cases/marks.json @ide/vscode/src/marks.ts @ide/vscode/test/cases.test.ts @ide/vscode/test/fakeApi.ts
   - covers: jetbrains-api-alert-plugin#29-30
   - done when: `npm test` in @ide/vscode/ passes "every shared case file is known and passes"
   - proof: `npm test`, 122 of 122 @ 1a89d88d

3. [x] T3 Write the event list, texts, stream parser and line search in Kotlin

   - files: @ide/jetbrains/src/main/kotlin/core/Model.kt @ide/jetbrains/src/main/kotlin/core/Anchor.kt @ide/jetbrains/src/main/kotlin/core/Sse.kt @ide/jetbrains/src/main/kotlin/core/Marks.kt @ide/jetbrains/src/main/kotlin/core/Drafts.kt @ide/jetbrains/src/test/kotlin/core/SharedCasesTest.kt
   - covers: jetbrains-api-alert-plugin#11-12, jetbrains-api-alert-plugin#19, jetbrains-api-alert-plugin#24, jetbrains-api-alert-plugin#29-30
   - done when: `./gradlew test --tests '*SharedCasesTest'` passes for the anchor, sse, events and texts files
   - proof: `./gradlew test --tests '*SharedCasesTest'` @ 1a89d88d

4. [x] T4 Write the HTTP client and the delivery loops in Kotlin

   - files: @ide/jetbrains/src/main/kotlin/core/Api.kt @ide/jetbrains/src/main/kotlin/core/Delivery.kt @ide/jetbrains/src/test/kotlin/core/DeliveryTest.kt
   - covers: jetbrains-api-alert-plugin#9-10, jetbrains-api-alert-plugin#13, jetbrains-api-alert-plugin#F4
   - done when: `./gradlew test --tests '*DeliveryTest'` passes every case of the delivery file, plus one run against a local test server
   - proof: `./gradlew test --tests '*DeliveryTest'` @ 1a89d88d

5. [x] T5 Mark a call from a fixed event in PHP, TypeScript and Vue files

   - files: @ide/jetbrains/src/main/kotlin/ui/AffectedCallInspection.kt @ide/jetbrains/src/main/resources/META-INF/plugin.xml @ide/jetbrains/src/test/kotlin/ui/AffectedCallInspectionTest.kt
   - covers: jetbrains-api-alert-plugin#22, jetbrains-api-alert-plugin#27
   - done when: `./gradlew test --tests '*AffectedCallInspectionTest'` passes with PhpStorm as the test IDE, and the mark goes when the event is removed
   - proof: `./gradlew test --tests '*AffectedCallInspectionTest'` @ 1a89d88d

### Phase 2: First version

6. [x] T6 Sign in, find the projects and receive changes in one service per project

   - files: @ide/jetbrains/src/main/kotlin/AlertsService.kt @ide/jetbrains/src/main/kotlin/core/Git.kt @ide/jetbrains/src/main/kotlin/settings/TokenStore.kt @ide/jetbrains/src/main/kotlin/settings/AlertSettings.kt @ide/jetbrains/src/main/kotlin/settings/SignInDialog.kt @ide/jetbrains/src/main/kotlin/settings/AlertConfigurable.kt @ide/jetbrains/src/test/kotlin/AlertsServiceTest.kt @ide/jetbrains/src/test/kotlin/core/GitTest.kt
   - covers: jetbrains-api-alert-plugin#1-8, jetbrains-api-alert-plugin#F1-F2
   - done when: `./gradlew test --tests '*AlertsServiceTest' --tests '*GitTest'` passes, with an untrusted project that sends nothing
   - proof: `./gradlew test --tests '*AlertsServiceTest' --tests '*GitTest'` @ 10f3043b

7. [x] T7 Show the changes in a tool window, the status bar, notifications and marks

   - files: @ide/jetbrains/src/main/kotlin/ui/ChangesPanel.kt @ide/jetbrains/src/main/kotlin/ui/ChangesTree.kt @ide/jetbrains/src/main/kotlin/ui/StatusWidget.kt @ide/jetbrains/src/main/kotlin/ui/Actions.kt @ide/jetbrains/src/main/kotlin/ui/AffectedLines.kt @ide/jetbrains/src/main/kotlin/core/ChangePage.kt @ide/jetbrains/src/test/kotlin/core/ChangePageTest.kt
   - covers: jetbrains-api-alert-plugin#14-18, jetbrains-api-alert-plugin#20-21, jetbrains-api-alert-plugin#23, jetbrains-api-alert-plugin#25-26, jetbrains-api-alert-plugin#28, jetbrains-api-alert-plugin#F3, jetbrains-api-alert-plugin#F5
   - done when: `./gradlew test` passes, and a pushed change shows in a running IDE
   - proof: `./gradlew test`, 27 of 27, and by hand in IntelliJ IDEA 2026.2.7 with a stubbed data service @ 10f3043b

### Phase 3: Release

8. [x] T8 Build a signed zip and the update site's files

   - files: @ide/jetbrains/build.gradle.kts @ide/jetbrains/updatePlugins.xml @ide/jetbrains/README.md @justfile
   - covers: none
   - done when: PhpStorm installs the signed plugin from a local copy of the site, then finds and downloads a higher version
   - proof: `./gradlew updateSite verifyPluginSignature`, then `installPlugins` and `update` in PhpStorm 2026.2.7 @ 1a2e714f

9. [x] T9 Name the JetBrains plugin where the texts name only VS Code

   - files: @web/src/components/config/IdeTokensCard.vue @README.md
   - covers: none
   - done when: `npx vue-tsc --noEmit` in @web/ reports nothing for the changed file, and both texts name both clients
   - proof: `npx vue-tsc --noEmit`, no error in IdeTokensCard.vue @ 1a2e714f

10. [ ] T10 Publish the update site and a guide page on GitHub Pages

   - files: @ide/jetbrains/build.gradle.kts
   - covers: none
   - done when: PhpStorm installs the plugin from the public address, and an update runs after a restart
   - proof: —

### Phase 4: Second version

11. [x] T11 Check a served contract on save, and share the draft only on request

   - files: @ide/jetbrains/src/main/kotlin/DraftCheck.kt @ide/jetbrains/src/main/kotlin/core/Drafts.kt @ide/jetbrains/src/main/kotlin/ui/ContractDialogs.kt @ide/jetbrains/src/test/kotlin/ContractToolsTest.kt
   - covers: jetbrains-api-alert-plugin#31-32
   - done when: `./gradlew test --tests '*ContractToolsTest'` passes "only the developer shares it"
   - proof: `./gradlew test --tests '*ContractToolsTest'` @ a893afcb

12. [x] T12 Generate client code with differences and a confirmation, and notice outdated code

   - files: @ide/jetbrains/src/main/kotlin/ClientCode.kt @ide/jetbrains/src/main/kotlin/ui/ContractDialogs.kt @ide/jetbrains/src/test/kotlin/ContractToolsTest.kt @ide/shared/cases/texts.json @ide/vscode/src/extension.ts
   - covers: jetbrains-api-alert-plugin#33-34
   - done when: `./gradlew test --tests '*ContractToolsTest'` passes, and a refused review leaves every file unchanged
   - proof: `./gradlew test --tests '*ContractToolsTest'` @ a893afcb

13. [x] T13 Open a proposed contract update as an unsaved text

   - files: @ide/jetbrains/src/main/kotlin/ClientCode.kt @ide/jetbrains/src/test/kotlin/ContractToolsTest.kt
   - covers: jetbrains-api-alert-plugin#35
   - done when: `./gradlew test --tests '*ContractToolsTest'` passes, and the contract file is unchanged
   - proof: `./gradlew test --tests '*ContractToolsTest'` @ a893afcb

## Waiting on

- The merge of the alert delivery work, which adds `updates=1`, before T10 (owner: the user).
- Who creates and keeps the signing key, before T10 (owner: the user).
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
