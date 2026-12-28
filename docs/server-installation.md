# DIA on a public server

Server mode runs DIA on one public server for one organization. People sign in with a browser from anywhere.
For your own computer, use the [local installation](installation.md).

## What you need

- Ubuntu or Debian with Docker 24+, Compose 2.24.4+ and Buildx, at least 4 CPUs, 8 GB of memory and 40 GB of free disk.
- Three DNS names that point to the server, for the app, sign-in and uploads. For example `dia.example.com`,
  `login.dia.example.com` and `uploads.dia.example.com`.
- Ports 80 and 443 open in the server's and the provider's firewall. Leave everything else closed, except SSH.
- Hosted models. A server runs no Ollama itself; you choose the models in Settings after the installation.

## Install

```bash
bash install.sh
```

Answer `server` to the first question, then enter the three names and an e-mail address. The certificate authority
gets that address and lists the names in its public log. Check the review, then type `yes`.

The installer creates strong secrets, builds the containers, requests the certificates and tests the result. If it
stops, fix what it names and run it again.

It refuses to continue when an existing secret is weak. Changing `NEO4J_PASSWORD` or `MINIO_ROOT_PASSWORD` in
`api/.env` alone does not change the password inside an existing database, so change it there first.

## After the installation

1. Run `just install-info` on the server for the first administrator's password.
2. Sign in as `developer-admin` and choose the models in Settings.
3. Create accounts. From your computer, run `ssh -L 8180:localhost:8180 your-server`, open
   <http://localhost:8180/admin/developer-assistant/console/> and sign in as `developer-admin`. Keycloak's admin pages
   are not reachable from the internet.
4. Give people access to their projects in DIA.
5. Scan the server from **another network**, for example with `nmap -Pn -p- dia.example.com`. Only 22, 80 and 443 may be
   open. The installer checks this from the server itself, which can't see the provider's firewall.

## What is different from a local install

| | Local | Server |
|---|---|---|
| Published ports | On this computer only | 80 and 443. Keycloak's administration on the server itself only |
| Git source token | Your computer's credential store | Encrypted in DIA's database with `APP_SECRETS_KEY` |
| Settings of the whole server | Admins of any project | Global administrators only |
| Weak or default secrets | Accepted | DIA does not start |
| Desktop helper, system monitor, Runtime | Available | Not started |

Features that keep their token in the desktop helper don't sync on a server: Sentry, Outline, SonarQube and
signed-in live checks.

Modules: a new server starts with `DIA_MODULES=team,chat,frontend,schema,data-checks,test-checks`. See [Choosing modules](installation.md#choosing-modules).

## Back up and restore

Back up these two things **separately**. Whoever has both can read the saved tokens.

- **The secrets:** `api/.env`, `web/.env` and `.install/`. Keep them in a password manager.
- **The data:** stop DIA first, so the databases are complete.

```bash
just stop
docker volume ls --format '{{.Name}}' | grep -E '^(api|web)_'      # the volumes to back up
sudo tar -czf dia-data.tar.gz api/minio-data api/Python-Service/app/data api/Python-Service/app/snapshots web/data
for volume in $(docker volume ls --format '{{.Name}}' | grep -E '^(api|web)_'); do
  docker run --rm -v "$volume:/from:ro" -v "$PWD:/to" alpine tar -czf "/to/$volume.tar.gz" -C /from .
done
just up
```

To restore, put the files back in the same places on a server with the same DIA version, fill each volume from its
archive, and run `bash install.sh`. If `APP_SECRETS_KEY` is lost, everything else still works, but each saved token
has to be entered again.
