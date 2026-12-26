# Developer Assistant for JetBrains IDEs

Warns you in PhpStorm, WebStorm, IntelliJ IDEA and the other JetBrains IDEs (2026.2 or newer) when a change to a back-end API affects your code.

- **Notification** with who changed what. One about a breaking change stays until you close it.
- **Marks** on the lines that call the changed operation, also when you moved them and have not saved. Alt+Enter shows what changed or acknowledges it.
- **API Changes** tool window: every change, what it breaks and the calls it affects. Double-click a call to open it.
- **Status bar**: the number of new changes, and which project can't be reached.
- **Your next task**: after your merge request is merged, DIA can suggest what to do next. The notification says why, and **Open in DIA** leads to the page where you take or skip it. Needs the Planning module and a personal token.
- **Regenerate API Client…** on a change makes TypeScript models, an Angular service, React hooks or Vue composables from the new contract. You see the differences first, and nothing is written before you confirm. You are told once when the generated code falls behind the contract.

For back-end developers:

- **Contract drafts**: saving a contract file checks it against the committed version and marks what would break for consumers. Nothing is shared until you choose **Warn consumers**.
- **Propose Contract Update** on a code change asks the AI for the matching part of the contract, and opens it as a text of its own.

## Set up

1. Build the zip with `just ide-jetbrains-build`. It is in `ide/jetbrains/build/distributions/`.
2. In the IDE: Settings → Plugins → ⚙ → **Install Plugin from Disk…**. No restart is needed.
3. Open **API Changes** at the bottom, press **Sign in…**, and enter the server address and an IDE token. Create the token in Developer Assistant under Settings → IDE extension.

The plugin finds the project by its Git remotes. If it can't, it offers to enter the project IDs.

| Setting (Settings → Tools → Developer Assistant) | Default |
|---|---|
| Server address | `http://localhost:3000` |
| Notify about | Breaking and risky changes |
| Notify about uncommitted drafts | On |
| Notify about my suggested next task after a merge | On |
| Notify about branches that are not merged | Off |
| Check a contract file when I save it | On |

The token is kept in the IDE's password store. It is sent only to the server address in these settings, which a project cannot change. In a project that you do not trust (safe mode), the plugin sends nothing. It uses the IDE's proxy and certificates.

## Release

`just ide-jetbrains-release` makes the files of an update site in `ide/jetbrains/build/update-site/`: the zip and `updatePlugins.xml`. Put both in one folder of a web server, for example on GitHub Pages. Developers add the address of `updatePlugins.xml` once, under Settings → Plugins → ⚙ → **Manage Plugin Repositories**. After that their IDE offers the plugin and each new version.

1. Raise `version` in `gradle.properties`. An IDE only offers a higher version.
2. Run `just ide-test` and `just ide-jetbrains-verify`.
3. Sign it. Without a signature the IDE shows a warning when a developer installs the plugin. Set these three variables, or none of them:

| Variable | Value |
|---|---|
| `PLUGIN_CERTIFICATE_FILE` | Path of the certificate chain (PEM) |
| `PLUGIN_KEY_FILE` | Path of the encrypted private key (PEM) |
| `PLUGIN_KEY_PASSWORD` | Its password |

JetBrains explains [how to create the key](https://plugins.jetbrains.com/docs/intellij/plugin-signing.html). Keep it outside this repository and use the same one for every version.

## Develop

You need Java 25 (`JAVA_HOME`). The one inside a JetBrains IDE works, for example `/Applications/PhpStorm.app/Contents/jbr/Contents/Home`. The first build downloads PhpStorm for the tests, about 1 GB.

| Command | What it does |
|---|---|
| `./gradlew test` | All tests, with the platform's test framework and a local server |
| `./gradlew runIdea` | Starts IntelliJ IDEA with the plugin and its own settings. On macOS a token you enter there goes to your keychain |
| `just ide-test` | The tests of both clients, VS Code and JetBrains |
| `just ide-jetbrains-verify WebStorm:2026.3.2` | JetBrains' compatibility check against one IDE. Without a name: all six. Run only one at a time |

- `core/` has no IDE classes. It is the same logic as in `ide/vscode/src`. The cases in `ide/shared/cases` hold both to the same behavior, so change a case first.
- `AlertsService` is one project's connection. It publishes an `AlertsView`, and the tool window and the status bar only show that.
- The plugin may only use what every IDE has (`com.intellij.modules.platform`), and nothing that JetBrains marks as internal.

What it must do: [`jetbrains-api-alert-plugin.spec.md`](../../.archcore/api-alerts-and-requests/jetbrains-api-alert-plugin.spec.md).
