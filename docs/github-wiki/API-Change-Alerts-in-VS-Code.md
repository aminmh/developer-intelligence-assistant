# API Change Alerts in VS Code: Step-by-Step Setup

When a back-end developer changes an API, the front-end developers who use it find out right away, in their editor. That holds even when they work on another network. This page shows how to set it up from start to finish.

- [How it works](#how-it-works)
- [What you need](#what-you-need)
- [Part 1: The host (the back-end side)](#part-1-the-host-the-back-end-side)
- [Part 2: Make it reachable from outside your network](#part-2-make-it-reachable-from-outside-your-network)
- [Part 3: Invite a developer](#part-3-invite-a-developer)
- [Part 4: The outside developer](#part-4-the-outside-developer)
- [Part 5: Check that it works](#part-5-check-that-it-works)
- [What the alerts look like](#what-the-alerts-look-like)
- [Troubleshooting](#troubleshooting)
- [Security notes and limits](#security-notes-and-limits)

---

## How it works

```
back-end repo ──commit──▶ Developer Assistant (your machine)
                           │  indexes the commit
                           │  compares it with the previous one
                           │  (contract diff + code graph + AI review)
                           ▼
                        change event ──▶ IDE gateway ──▶ HTTPS tunnel ──▶ VS Code extension
                                         (only /api/ide)                 (front-end developer)
```

1. Your API is described by an OpenAPI or Swagger file kept in the back-end repository. Developer Assistant calls it the **contract**.
2. Every commit to the back end is indexed automatically, through a Git hook or a GitLab webhook.
3. Developer Assistant compares the new commit with the previous one:
   - **Contract changes:** fields, types, required parameters or operations that changed in the OpenAPI file.
   - **Code changes behind an unchanged contract:** the changed code is followed through the code graph to the endpoints that use it. An AI model then reads the diff and each endpoint's contract, and says whether the request or response changes.
4. Each change becomes an **alert** that names who made it, on which branch, in which commit, and when. The alert goes to every project that consumes the contract.
5. The VS Code extension shows the alert as a notification, an entry in the side panel, and a warning on the exact line of front-end code that calls the changed endpoint.

It also works the other way: when a front-end commit starts calling something the contract doesn't define, the back-end developers get an alert.

---

## What you need

**On the host machine** (the one that runs Developer Assistant):
- Developer Assistant installed and running (`just up-dev`). See [Installation](https://github.com/aminmh/developer-intelligence-assistant#installation-and-first-use).
- The back-end project and the front-end project, both indexed in Developer Assistant.
- An OpenAPI or Swagger file committed in the back-end repository (for example `openapi.yaml`).
- For AI review of code changes: a remote model configured under **Settings → Models and providers**, with **Send source to the external model** switched on for the back-end project. Without it you still get alerts, just without the AI explanation.
- For developers outside your network, one of these:
  - `cloudflared`, which needs nothing hosted;
  - a small public server you control, for [frp](https://github.com/fatedier/frp), which gives a stable address.

**On the outside developer's machine:**
- VS Code 1.90 or newer.
- A checkout of the front-end project.

Below, `my-api` stands for your back-end project ID and `my-web` for the front-end project ID in Developer Assistant.

---

## Part 1: The host (the back-end side)

### 1.1 Start Developer Assistant

```bash
just up-dev
```

Open http://localhost:3000 to check that the web app answers.

### 1.2 Add the contract and link the projects

1. In Developer Assistant, open **Knowledge base → API contracts**.
2. Select the back-end project `my-api` and **add a source**:
   - **Kind:** *File in this project's code*
   - **Path in the project:** the file's path inside the repository, for example `openapi.yaml`
3. **Attach** the source:
   - to `my-api` as **provider**;
   - to `my-web` as **consumer**. New attachments follow the latest version; keep it that way. A consumer *pinned* to one version still sees alerts in its list, but isn't notified.

The contract gets its first version the next time a back-end commit is indexed (step 1.3). There's no alert for a first version, because there is nothing earlier to compare with.

### 1.3 Index every commit automatically

Choose one way, or both.

**A. Git hook (recommended for local repositories).** Run this once per checkout:

```bash
just install-index-hook ~/Projects/my-api my-api --configure-credentials
```

- `--configure-credentials` creates the upload credential the first time. You don't need it later.
- Every commit, merge and rebase is then indexed in the background. `git commit` doesn't wait for it.
- Progress is logged to `.git/developer-assistant-index.log` in that checkout.
- To skip a single commit: `DEVELOPER_ASSISTANT_SKIP_INDEX=1 git commit -m "…"`
- To remove the hooks: `just uninstall-index-hook ~/Projects/my-api`

Do the same for the front-end checkout (`my-web`) if you also want alerts in the other direction (front end to back end).

**B. GitLab push webhook (for pushes from the whole team).**

1. Configure the project's Git source in Developer Assistant: the repository URL, the branch and a read-only token.
2. Set a long random secret for the API, and restart it:
   ```bash
   echo "GIT_GITLAB_WEBHOOK_SECRET=$(openssl rand -hex 32)" >> api/.env
   ```
3. In GitLab, open **Settings → Webhooks → Add new webhook** and fill in:
   - **URL:** `https://<your public address>/api/git/gitlab/webhook` (Part 2 sets up the public address)
   - **Secret token:** the same secret
   - **Trigger:** *Push events*, for the branch you configured
4. A verified push makes Developer Assistant fetch that branch and index it. Every 10 minutes a scheduled check also catches any push whose webhook was missed.

### 1.4 Check the first version

Make a commit in the back end, or push if you use the webhook. When indexing finishes, **API contracts** should show the source with a valid version.

---

## Part 2: Make it reachable from outside your network

Never expose the whole web app. Expose only the **IDE gateway**. It forwards just the extension's API (`/api/ide/*`) and the GitLab webhook, never sends cookies, and answers *404* to everything else: the UI, settings, token management and admin APIs.

### 2.1 Start the gateway

```bash
just ide-gateway
```

It listens on `127.0.0.1:3080`. Keep it running for as long as outside developers should receive alerts.

### 2.2 Put an HTTPS address in front of it

Choose one.

**Option A: Cloudflare quick tunnel (nothing to host)**

```bash
cloudflared tunnel --protocol http2 --url http://localhost:3080
```

- It prints an address like `https://random-words.trycloudflare.com`.
- The address **changes every time you restart it**, and developers then have to update their setting.
- On some networks the quick tunnel holds back live updates. The extension notices and switches to checking every few seconds, so alerts still arrive within about 25 seconds.

**Option B: Your own frp server (stable address, no third-party tunnel)**

You need a server with a public IP address, and a DNS name such as `dia.example.com` that points at it.

*On the server:*

1. Install `frps` and Caddy.
2. Copy `deploy/frp/frps.toml.example` to `/etc/frp/frps.toml` and set the token:
   ```bash
   openssl rand -hex 32   # use the output as auth.token
   ```
3. Copy `deploy/frp/Caddyfile.example` to `/etc/caddy/Caddyfile` and replace `dia.example.com` with your name. Caddy gets the HTTPS certificate on its own.
4. Open only ports **443** (Caddy) and **7000** (the frp connection) in the firewall.
5. Start both services, for example with `systemctl enable --now frps caddy`.

*On the host machine:*

1. Install `frpc`:
   ```bash
   brew install frpc
   ```
2. Copy `deploy/frp/frpc.env.example` to `deploy/frp/frpc.env`, fill in `FRP_SERVER_ADDR`, `FRP_TOKEN` and `FRP_DOMAIN`, and make the file private:
   ```bash
   chmod 600 deploy/frp/frpc.env
   ```
3. Start the tunnel. It refuses to publish anything except the gateway.
   ```bash
   just ide-tunnel-frp
   ```

Your public address is `https://dia.example.com`.

### 2.3 Check it from outside

From any machine:

```bash
curl -s https://<your public address>/healthz          # {"detail":"ok"}
curl -s -o /dev/null -w '%{http_code}\n' https://<your public address>/api/ide/me   # 401: needs a token
curl -s -o /dev/null -w '%{http_code}\n' https://<your public address>/            # 404: the UI is not exposed
```

---

## Part 3: Invite a developer

### 3.1 Issue a teammate token

1. Open http://localhost:3000, then **Settings → IDE extension → Tokens for teammates**.
2. Fill in:
   - **Teammate:** their name, for example `Sara (front end)`;
   - **Front-end projects:** the projects they work on, for example `my-web`.
3. Copy the token (`ide_…`). **It is shown only once.**

How teammate tokens behave:
- They can only **read** alerts for the listed projects and acknowledge them. They can't change anything or open the rest of the app.
- They stop working as soon as you lose access to the project, or when you revoke them on the same page.
- They expire after 90 days.

### 3.2 Build the extension

The extension isn't on the VS Code Marketplace yet. Build it once:

```bash
cd ide/vscode
npm install
npx @vscode/vsce package --no-dependencies
```

This creates `developer-assistant-api-changes-0.1.0.vsix`.

### 3.3 Send them three things

1. the `.vsix` file;
2. the token, through a private channel, never in a public chat or issue;
3. the public address from Part 2.

---

## Part 4: The outside developer

1. **Install the extension.** In VS Code, open the Extensions view, then **… → Install from VSIX…**, and pick the file.
2. **Point it at the server.** Open **Settings**, search for *Developer Assistant*, and set **Server Url** (`developerAssistant.serverUrl`) to the public address, for example `https://dia.example.com`.
3. **Open the front-end project** folder.
4. **Sign in.** Run **Developer Assistant: Sign in** from the Command Palette and paste the token. The token already names your projects, so you don't have to choose any.
5. The **API changes** panel appears in the activity bar. The status bar shows **API OK** when connected, or the number of open changes.

Optional settings:

| Setting | Default | What it does |
|---|---|---|
| `developerAssistant.notifyOn` | `risky` | Which changes show a notification: `breaking`, `risky` or `safe` |
| `developerAssistant.drafts.notify` | `true` | Notify about uncommitted changes a back-end developer chose to share |
| `developerAssistant.generatedClient.target` | *(ask)* | Client code the quick fix regenerates: `models`, `angular`, `react` or `vue` |
| `developerAssistant.generatedClient.outputDir` | `src/api/generated` | Where regenerated client code is written |

---

## Part 5: Check that it works

1. On the host, change a response in the contract file. For example, remove a property that the front end reads. Then commit.
2. Follow indexing in `.git/developer-assistant-index.log`. A commit takes a few minutes to index.
3. When it finishes, the outside developer sees:
   - a notification such as *"API changed (by Amin on main): Response property `tag` was removed"*;
   - the change in the **API changes** panel, with who, branch, commit and time;
   - a warning in the **Problems** panel on each line that calls the changed endpoint.
4. Undo the test change with another commit. That produces its own, safe alert.

To test a code-only change, edit the code behind an endpoint without touching the contract file, and commit. The alert then carries an **AI review** explanation.

---

## What the alerts look like

| Alert | Comes from | Highest severity |
|---|---|---|
| **Contract changed** | The OpenAPI file changed between commits | breaking |
| **Back-end code changed** | A route disappeared, or code behind an endpoint changed while the contract stayed the same. With AI review, the alert explains what changes for consumers. | breaking for a removed route; **risky** for AI findings |
| **Draft (not committed)** | A back-end developer shared an uncommitted contract change | risky |
| **Consumer changed how it uses the API** | Sent to back-end developers: a front-end commit calls something the contract lacks, or relies on a deprecated operation | risky |

- **Breaking** shows as an error, **risky** as a warning, **safe** only in the panel.
- AI findings are never shown as errors: they come with the model's explanation and its confidence.

**Quick fixes on a warning:**
- *Regenerate API client from the new contract*
- *Show what changed*
- *Acknowledge this API change*

**For back-end developers**, when the extension runs in the back-end project:
- Saving the contract file checks it against the committed version and lists the consumer calls it would affect. Nothing is shared at that point.
- **Warn consumers** sends it to them as a draft. The draft closes when you commit, or after 72 hours.

---

## Troubleshooting

| Symptom | What to check |
|---|---|
| Sign-in says the token is invalid | It was revoked or expired, or it was issued for another server. Ask for a new teammate token. |
| Status bar says *Reconnecting* | Is the host machine on? Are `just ide-gateway` and the tunnel running? Did the quick-tunnel address change? If so, update `serverUrl`. |
| No alert after a commit | Read `.git/developer-assistant-index.log`. Indexing must finish first, which takes a few minutes. The log also says when the API was down or a credential is missing. |
| Alert arrives but has no warning on my code | The front-end project must be attached as a **consumer** and indexed recently, so that its calls are known. |
| Code change gave *"not reviewed by AI"* | No remote model is configured, sending source is turned off for the project, or the model was unavailable. The alert still lists the affected endpoints. |
| Alerts arrive with a delay of about 25 seconds | The tunnel holds back live updates and the extension switched to periodic checks. That's expected with the quick tunnel; frp usually streams live. |
| The first contract commit gave no alert | Expected: a first version has nothing to compare with. |

---

## Security notes and limits

- **What is exposed:** only the IDE gateway: the token-checked extension API and the secret-checked GitLab webhook. The web app, settings and token management stay private.
- **Teammate tokens** are read-only, scoped to named projects, revocable, and valid only while you, the issuer, keep access.
- **What leaves your machine:**
  - AI review sends the changed code and the affected endpoints' contracts to the configured model, and only when the project allows it.
  - Draft checks send the whole contract file, so they run only on the host's own network: the gateway caps requests at 64 KB.
- **Availability:** alerts reach outside developers only while the host machine, the gateway and the tunnel are up. After an outage the extension catches up on what it missed.
- **Timing:** an alert arrives after the commit is indexed (minutes, not seconds). AI review adds about 40 seconds.
