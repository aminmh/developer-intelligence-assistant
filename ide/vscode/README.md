# Developer Assistant: API change alerts (VS Code)

Warns developers in the editor when the other side of an API contract changes in a way that affects them:

- front-end developers about back-end contract changes, code drift and shared drafts;
- back-end developers about front-end usage changes.
Spec: `.archcore/frontend-assist/contract-change-notifications.spec.md`.

## Try it

1. Start the stack (`just api-up`, `just web-up-dev`) and open http://localhost:3000 → **Settings → IDE extension** → **Create token**. Copy it.
2. Open this folder (`ide/vscode`) in VS Code, run `npm install` once, then press **F5** ("Run Developer Assistant extension").
3. In the new window, open your front-end project, run **Developer Assistant: Sign in**, and paste the token.
4. The project is matched by its Git remote: GitHub, or any other host such as a self-hosted GitLab, if a Git source is configured for it. If it is not matched, run **Developer Assistant: Choose projects** and enter the project ID.

The front-end project must be attached to a contract as a **consumer** (Knowledge base → API contracts) and indexed, so warnings can point at the calling lines.

## What you get

- A notification for each breaking or risky change (setting `developerAssistant.notifyOn`).
- Problems-panel errors and warnings on the lines that call a changed operation, re-found after local edits.
- The **API changes** side panel: changes → operations → calls in this workspace. The number on its icon counts new breaking and risky changes. Acknowledged ones move to the **Seen** group.
- **AI review running:** when back-end code changes but the contract doesn't, AI checks in the background whether the API changes too. Until then the change is only listed, and marked as information on your lines, without a notification or a count. If the review finds an effect, you are notified once; if it finds none, the change disappears.
- **Your next task:** after your merge request is merged, DIA can suggest what to do next. The notification says why, and **Open in DIA** leads to the page where you take or skip it. Needs the Planning module and a personal token. Setting: `developerAssistant.nextTasks.notify`.
- Quick fixes: regenerate the typed client (`developerAssistant.generatedClient.*`), show details, acknowledge.

- Who changed what: each change shows its author, branch, commit and time, plus a timeline in its details.
- **Back-end developers** get these extras:
  - **Usage changes:** when a consumer's new commit calls an endpoint, method, body property or query parameter the contract lacks, or starts depending on a deprecated operation, you get a warning at the handler that serves it.
  - **Draft check:** saving the contract file of a project you serve (a repository-path contract) checks it against the committed version, without sharing anything. You see which consumer calls it would affect. **Warn consumers** sends it to them as a draft, and the draft closes when you commit. You can also run **Check Contract Draft Against Consumers**. Settings: `developerAssistant.drafts.checkOnSave`, `developerAssistant.drafts.notify`.

## Keep alerts automatic

A change in the contract file is noticed as soon as a commit is uploaded, and a change in the code once that commit is indexed. Run this once per checkout, in the Developer Assistant folder:

```bash
just install-index-hook ~/Projects/my-api my-api --configure-credentials
```

Every commit, merge and rebase is then indexed in the background. Progress is logged to `.git/developer-assistant-index.log`. Undo it with `just uninstall-index-hook ~/Projects/my-api`.

## Outside your network

The IDE gateway exposes only the IDE API. Give it an address that stays the same, with one of these:
- your own frp server: fill in `deploy/frp/frpc.env`, then run `just ide-services install --tunnel frp`;
- a named Cloudflare tunnel on your own domain: fill in `deploy/cloudflare/tunnel.env`, then run `just ide-services install --tunnel cloudflare`.

The gateway and the tunnel then start by themselves and restart when they end. `just ide-services status` checks every step from the app to the public address and names the first one that fails, with its fix. `just ide-services uninstall` removes both.

To only try it out, run `just ide-gateway` with a Cloudflare quick tunnel (`cloudflared tunnel --url http://localhost:3080`). Its address changes at every restart, and then every developer has to set the new one.

Some tunnels hold back live updates. The extension notices this and asks the server for each project separately, so an alert still arrives within seconds, and a project that can't be reached doesn't delay the others. If the server is down, the extension keeps trying by itself.

The address is `developerAssistant.serverUrl` in your **user** settings. Your token is sent there, so a value in a project's `.vscode/settings.json`, a workspace file or a remote machine's settings is ignored. If you had set it in one of those places, move it to your user settings. One address then applies to every window.

Give outside developers a teammate token, and have them set `developerAssistant.serverUrl` to the public address. The full walkthrough is in the user guide: [API change alerts in VS Code](https://aminmh.github.io/developer-intelligence-assistant/api-change-alerts.html). Draft checks send the whole contract file, so they work on the local network: the gateway caps requests at 64 KB.

## Develop

`npm test` compiles and runs the unit tests. `npm run package` builds a `.vsix` (needs `@vscode/vsce`).
