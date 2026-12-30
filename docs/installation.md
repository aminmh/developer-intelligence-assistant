# Local installation and recovery

For a server that a team reaches over the internet, see [DIA on a public server](server-installation.md).

From the complete downloaded application folder, run:

```bash
bash install.sh
```

The bootstrap checks Just first. It accepts stable Just 1.40+ and otherwise downloads
Just 1.58.0 for macOS Intel/Apple Silicon or Linux x86-64/ARM64 into `.install/bin`.
Each archive has a pinned SHA-256 digest. Verified archives and partial downloads
remain in `.install/downloads`. Nothing is installed into a system binary directory.

The installer reports host dependencies, asks for optional components and editable
addresses, checks published ports, then presents one review. Type `yes` to approve
the displayed dependency, hosts-file and certificate-trust changes. Choosing no
stops before those changes. A first interactive run requires a terminal, including
on headless hosts. Existing installations retain their credentials and data.

## Host requirements

Supported targets are macOS Intel/Apple Silicon and Ubuntu/Debian x86-64/ARM64.
Use a local Docker Linux engine, Docker 24+, Compose 2.24.4+ (required for
`!override` port replacement), Buildx and BuildKit 0.12+, Python 3.10+ with venv,
Node 22+, Ollama 0.11+, mkcert 1.4.4+, curl, tar, OpenSSL, Make, SSH and sudo.
Allow at least 40 GiB free disk, four Docker CPUs and 8 GiB Docker memory.
Ollama also needs host memory.
Where Docker has 16 GB or more, the installer sets `PYTHON_API_MEM_LIMIT=2560m` in `api/.env`, so that three PHP
analyzers find references at a time instead of one. Change the value there and run `just up` to apply it.
The report distinguishes host tools from container-provided application runtimes.

On macOS the approved automatic package step uses existing Homebrew for
mkcert, NSS, Node 22 and Ollama. Install Homebrew and Docker Desktop manually
if missing, start Docker and finish its permission dialogs. Install/select a
supported Python when prompted. Versioned Python executables are detected when
the default macOS Python is too old.

On Ubuntu/Debian the approved package step uses apt for utilities, Python/venv,
mkcert and NSS. It also installs Node.js when apt offers version 22 or later,
and installs Ollama with its official script from `https://ollama.com/install.sh`,
which runs with sudo. Both are listed in the review before you type `yes`.
Docker Engine/Compose/Buildx, and Node.js on a distribution whose apt version is
older than 22, need manual setup. The installer pauses with ACTION items and
never changes Docker groups. After a Docker group change, log out and back in
before resuming.

**Network exposure:** an Ollama that the installer installs listens on
`0.0.0.0:11434`, so the containers can reach it. Ollama has no password, so block
port 11434 from your network with a firewall. To undo the setting, delete
`/etc/systemd/system/ollama.service.d/devassistant.conf` and restart Ollama; the
containers then cannot reach it. An Ollama that was already installed is left as
it is.

Start Ollama before the model stage: open Ollama or use
`brew services start ollama` on macOS; use `sudo systemctl start ollama` or
`ollama serve` on Linux. The container API must reach the host gateway on port
11434. For an Ollama you installed yourself, set `OLLAMA_HOST=0.0.0.0:11434`
and restart Ollama; restrict host access using your firewall. The final model
probe checks the connection from inside the API container.

The installer downloads the embedding model only (`bge-m3`). Answer `none` to its
question about the embedding model to leave it out: code is then found by
keywords, and an embedding provider can be chosen in Settings later. Ollama itself
is still installed, for local chat models. The installer downloads no
generation model. To chat with a local model, run `ollama pull gemma3:4b`
yourself, or choose an external model in **Settings**.

Python verification dependencies live in `.install/venv`, never system pip.
Docker images provide the web/API runtimes, PHP/Composer, and the Semgrep and scc analyzers. SonarQube runs only on a remote worker; there is no local analyzer stack.

## Addresses, trust and accounts

Default browser services use HTTPS on loopback port 443:

| Service | Default hostname | Authentication |
| --- | --- | --- |
| Application | app.localhost.dev | Keycloak application login, `developer-admin` |
| Keycloak administration | keycloak.localhost.dev | Separate administration account |
| Qdrant REST | qdrant.localhost.dev | `api-key` header at the HTTPS proxy |
| Neo4j Browser | neo4j.localhost.dev | Database username/password |
| MinIO console | minio.localhost.dev | MinIO root account |
| S3 | s3.localhost.dev | S3 access key and secret, SigV4 |
| Resumable uploads | uploads.localhost.dev | Application-issued upload-session JWT |
| Optional Outline | outline.localhost.dev | Application OIDC account |
| Optional draw.io | drawio.localhost.dev | No standalone account |

Neo4j also publishes encrypted Bolt on loopback port 7687; use the report's
`bolt+s://` address in Neo4j Browser. Qdrant publishes TLS gRPC on loopback
6334 with the same proxy API key. Both ports are editable. Private database
and infrastructure addresses remain private; the report labels them **Internal
only**. Runtime ingress retains its existing independent mTLS policy.

The dedicated Caddy proxy terminates browser HTTPS. mkcert installs its local
root into the host/NSS trust stores; the CA private key stays in mkcert's host
CAROOT and is never mounted into containers. On Linux, the installer also adds the
root to `~/.local/share/pki/nssdb`, which newer Chrome reads and mkcert does not;
uninstall removes that entry. Containers receive only the
certificates they need. The installer reuses valid certificates, checks their
names, issuer, key and expiry, and renews them when necessary. It maintains one
marked `/etc/hosts` block, preserving unrelated entries. Conflicting existing
hostname mappings stop installation. Firefox or another separate browser profile
may need its own `mkcert -install` trust setup.

Sign-in with GitLab or GitHub is optional and off by default. The installer does
not configure it: add the provider's values to `web/.env` as described under
"Sign in with GitLab or GitHub" in the README, then restart the web service. The
callback uses the application hostname above, for example
`https://app.localhost.dev/api/auth/git/gitlab/callback`.

Application and provider URLs, redirects/origins, secure cookies, uploads, MinIO
console, draw.io and Outline addresses follow the selected configuration. On
resume the installer reconciles persisted OIDC client addresses after checking
their existing secrets. Existing account passwords and client secrets are never
reset to repair a mismatch.

The installer prints this report when it finishes, as tables of addresses and
logins. Retrieve it again at any time:

```bash
bash install.sh info
# If Just was installed locally, add it to this terminal's PATH:
export PATH="$PWD/.install/bin:$PATH"
just install-info
```

The report is `.install/services.txt`, with file mode `0600` under `.install`
mode `0700`. It contains passwords and API keys: keep it private. Ordinary
progress logs and checkpoints contain redacted output and hashes, not the
credential report. Generated environment files and their original backups are
private too. Installer certificates/configuration stay outside Docker build
contexts; existing Docker ignore rules exclude environment files.

Failed authentication means a stored bootstrap value could differ from a
persisted database account. Update the matching `.env` value using the account's
current credentials, then resume. The installer does not delete volumes or reset
accounts to force authentication to pass. User-owned Compose overrides require
an explicit manual merge; installer-owned overrides carry a generated marker.
Environment files use single-line values; ambiguous dollar interpolation,
multiline values, duplicate keys and symlinked environment files require manual
resolution before configuration generation.

## Choosing modules

An install runs every module unless `DIA_MODULES` in `api/.env` selects some of them. The value is a list of module
names and bundles, separated by commas:

| Bundle | Modules |
| --- | --- |
| `developer` | `chat`, `frontend`, `schema`, `data-checks`, `runtime`, `check-ins`, `handoff`, `planning`, `regression`, `test-checks`, `business-rules` |
| `team` | `check-ins`, `handoff`, `planning`, `regression`, `code-quality`, `business-rules` |
| `all` | every module, `runtime` and `developer-measures` included |

A developer-only install (`developer`, without `team` or `all`) also shows roadmaps read-only, and leaves out
Planning's Inputs and the Modules section of Settings. `developer-measures` compares people, so it is added by name too: `DIA_MODULES=team,developer-measures`. A module brings the modules it requires, so `test-checks` also starts `regression`. A selection that still names the removed `release-gate` runs `regression` in its place. Projects, indexing, search,
data management and settings are the core and always run.

After a change, recreate the API container and reload the web app:

```bash
just api-up
```

Use this command after any change to `api/.env`. On macOS a plain `docker compose up` cuts the API off from your SSH
agent, and Git repositories can then no longer be read over SSH.

A name that does not exist stops the API, and its log lists the valid names. **Settings > Modules** shows every signed-in
user what each module is for, whether it runs, and which settings it lacks.

What to know before switching a module off:

- Its pages, API and background jobs stop for everyone, including IDE extensions and CI. They answer `module_disabled`
  with the module's name.
- Its data is kept, and still removed with its project or revision. The data is there again when the module is back on.
- The same containers still start. Switching modules off does not lower the memory the stack needs yet.

The installer also asks which modules to run: `all` (the default), a bundle, or a
list of names. See [Choosing modules](#choosing-modules). Run `just install` to
change the answer later, or edit `DIA_MODULES` in `api/.env`.

## Commands and passwords

When another program holds the app's HTTPS port, `just up-dev` moves the app to the first free port from 8443 and
prints the new address. The app stays there until you change it with `just install`. Run `bash install.sh` before
`just up` afterwards, so that the production web app is built with the new draw.io address.

**Get update** in `just menu`, or `just update`, downloads the latest commits of the repository's default branch,
rebuilds and restarts the services. It stops without changing anything when the folder has uncommitted changes or
commits that branch lacks, and it never moves to an older version.

The installer installs `just` and `gum` with apt or Homebrew, so that `just menu`
works. When apt has no `just` 1.40 or later, the installer copies its own to
`~/.local/bin`. When apt has no `gum`, install it yourself.

To set a new password for an app account, run `just reset-password`, or choose
**Reset app password** in `just menu`. The stack must be running. For
`developer-admin`, it also updates `web/.env` and the installation report.

## Progress and recovery

```bash
just install-check    # Dependencies and configured ports; no system changes
just install-status   # Recorded stages and invalidated inputs
just install-resume   # Same recovery entry as bash install.sh
just install          # Review/edit choices before resuming
just install-info    # Show the private report again
```

The Bash progress bar tracks eight stages alongside native download/build
output. Non-terminal output uses ordinary readable lines. Atomic checkpoints
record configuration fingerprints and completed stages. One OS file lock
prevents concurrent installers; it releases on exit, cancellation or reboot.

Each run rechecks dependencies, configuration, certificate trust, startup and
live readiness. Image/build/model checkpoints are reused only after checking
that their artifacts still exist. Changed choices, source, Dockerfiles or
configuration invalidate checkpoints. Failed network/build operations retry
three times with backoff and then print `bash install.sh` as the resume command.

Cancellation and reboot preserve `.install`, downloaded archives, Docker layers,
BuildKit package caches, volumes and Ollama models. The installer never prunes
images, removes volumes or clears caches during recovery. An interrupted
individual operation can restart; completed cached work remains reusable.
Builds retain npm, pip, Composer, apt, Go module and Go compiler caches.
The installed API uses an image-populated volume for its PHP tools so a fresh
folder's development bind mount cannot hide the Composer dependencies.

For terminal automation, create `.install/choices.json` privately before running
and supply the review answer explicitly. Obtain the current schema without
running configuration generation:

```bash
mkdir -p .install && chmod 700 .install
PYTHONPATH=scripts/installer python3 -c \
  'import config,json; print(json.dumps(config.defaults(),indent=2))' > .install/choices.json
chmod 600 .install/choices.json
```

Edit `optional` (`outline`, `drawio`), each `hosts` entry,
`bolt_port`, `grpc_port`, and the model list before starting. The first model is
the fresh embedding default and the only one downloaded from the list. An
existing `OLLAMA_EMBED_MODEL` takes precedence and is also downloaded. An empty
list (`"models": []`) installs no embedding model and sets
`EMBEDDING_PROVIDER=none` in `api/.env`.

## Uninstall

```bash
bash install.sh uninstall    # or: just uninstall [--yes]
```

Uninstall lists its steps and waits for you to type `uninstall`. It then:

1. Removes the SSH identity the app added to your SSH agent.
2. Deletes every item the app saved in the macOS Keychain or the Linux keyring:
   Runtime SSH keys, and the Bearer, Git, Outline, SonarQube, Sentry and
   working-tree tokens. If the keychain or keyring is locked, it stops here
   without deleting anything else. Unlock it and run uninstall again.
3. Runs Runtime cleanup for each set-up project, restoring its Compose files
   and its `.env` (including `INDEXER_OTEL_PROFILE_TOKEN`).
4. Removes the Git index hooks it installed (checkouts hooked before this
   release are not recorded: run `just uninstall-index-hook PATH` for those).
5. Stops the IDE gateway and tunnel services (`just ide-services`) and deletes
   their launchd or systemd files.
6. Stops the host helpers and removes containers, volumes, networks and
   locally built images for every Compose profile.
7. Removes the installer's block from `/etc/hosts`.
8. Removes the mkcert root CA from the trust store and deletes its key, but only
   if the installer created it. A CA that existed before is kept. On older
   installs, where nothing was recorded, uninstall asks first.
9. Deletes `api/.env`, `web/.env`, `.install/`, the app databases and data
   folders, certificates, `deploy/frp/frpc.env`,
   `deploy/cloudflare/tunnel.env` and `~/.local/state/devassistant`.

Deleting the app's databases revokes every token the app issued: IDE tokens,
CI upload tokens, check-in and calendar feed tokens, working-tree grants and
webhook secrets. Tokens you created at other services are deleted from this
machine but still valid there. Uninstall cannot revoke them, so it ends with a
checklist that names each repository, Sentry organization, Outline or
SonarQube server and provider key (by variable name, never its value), with
the page to revoke it on. It never prints a secret.

Failed steps are listed at the end. Fix the cause and run uninstall again: each
step can run safely a second time, and the records a failed step needs to finish
(Runtime setup records, the hook list, the mkcert record) are kept until it does.
On a Linux server without a reachable keyring (for example over SSH), the
credential-store step fails but the rest still run; if tokens were saved from a
desktop session, run uninstall there to delete them. If the application folder is not a Git
checkout, uninstall offers to delete it.

## Verification and headless operation

Success requires native HTTPS trust/routes, application OIDC login and logout,
secure session cookies, Qdrant REST authentication and public gRPC, encrypted
authenticated Bolt, MinIO authentication, an authenticated TUS upload with a
resume offset check and finish-hook byte comparison, model embedding from the
API container, and Runtime/system-monitor helpers. The unique tiny
upload probe removes its copied test object; tusd metadata and the test project's
revision metadata may remain. It never deletes existing application uploads.

On a headless machine, native approval dialogs, browser launch and desktop
credential-store integrations are unavailable. Terminal Runtime operations
remain available; browser access requires a browser on that host. LAN access,
public hosting and SSH browser forwarding/trust are separate setup work.

Controlled checks for maintainers:

```bash
bash -n install.sh scripts/installer/bootstrap.sh scripts/installer/install.sh
shellcheck install.sh scripts/installer/bootstrap.sh scripts/installer/install.sh
python3 -m unittest discover -s scripts/installer/tests -v
python3 -m unittest discover -s scripts/tests -v
python3 -m unittest discover -s tests/installer -v
```

These tests use disposable folders/stubs and do not establish fresh-host platform
acceptance. Before release, exercise a fresh and existing installation on all four
OS/architecture combinations, including headless Debian/Ubuntu; interrupt downloads,
pulls/builds and model downloads, reboot and resume; verify browser trust, complete
OIDC login/logout, Neo4j Browser/Bolt, optional Outline login, changed hostnames/ports
and preservation of existing accounts/data. Run the live verifier after each case.
Upgrades and uninstall remain separate work.
