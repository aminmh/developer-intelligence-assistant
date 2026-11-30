# Release gate CI step

One step that asks Developer Assistant whether a commit may replace what runs in an environment, and fails the job unless the answer is `pass`. You set two things: the Developer Assistant address and a token. The project, commit and environment come from the CI run.

Use a **project CI token**: an administrator creates it under **Settings → IDE tokens → Tokens for CI**. It reads the gate, may start a missing regression check and records deployed commits, but never accepts findings.

## GitHub Actions

```yaml
release-gate:
  runs-on: ubuntu-latest
  permissions: { contents: read, statuses: write }   # statuses: the outcome on the commit
  steps:
    - uses: actions/checkout@v4
    - uses: aminmh/developer-intelligence-assistant/ide/ci/release-gate@release.1.0
      with:
        url: ${{ vars.DIA_URL }}
        token: ${{ secrets.DIA_TOKEN }}
        environment: production

# After your deploy job, so the next gate compares with what now runs:
record-deploy:
  needs: deploy
  runs-on: ubuntu-latest
  steps:
    - uses: aminmh/developer-intelligence-assistant/ide/ci/release-gate@release.1.0
      with:
        url: ${{ vars.DIA_URL }}
        token: ${{ secrets.DIA_TOKEN }}
        environment: production
        mode: record-baseline
```

## GitLab CI

```yaml
include:
  - remote: https://raw.githubusercontent.com/aminmh/developer-intelligence-assistant/release.1.0/ide/ci/release-gate/gitlab-ci.yml

release-gate:
  extends: .dia-release-gate
  stage: test

record-deploy:
  extends: .dia-record-baseline
  stage: deploy
  needs: [deploy]
  environment: production
```

Set `DIA_URL` and `DIA_TOKEN` as masked CI/CD variables. Add `DIA_GITLAB_TOKEN` (a token with `api` scope) to show the outcome as a commit status.

## Any other CI

```bash
DIA_URL=https://dia.example.com DIA_TOKEN=... bash ide/ci/release-gate/release-gate.sh
```

## What it infers

| Setting | Taken from, in order |
| --- | --- |
| Project | `DIA_PROJECT`; else the repository URL matched against the project's Git sources |
| Commit | `CANDIDATE_SHA`, `GITHUB_SHA`, `CI_COMMIT_SHA`, `git rev-parse HEAD` |
| Environment | `DEPLOY_ENV`, `CI_ENVIRONMENT_NAME`, `production` |

The outcome is also posted as a commit status (`release-gate/<environment>`) linking to the release gate panel; set `app-url` (`DIA_APP_URL`) when people open the app at another address than the CI uses. A status that cannot be posted never fails the step.

The step waits while a regression check runs (up to 30 minutes), prints what blocks or needs acceptance, and exits `0` on `pass`, `1` on `block` or `incomplete`, `2` on `conditional` (or `0` with `allow-conditional`), `3` when the repository matches no project or several.

The runner needs `bash`, `curl` and `jq`. Tests: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py`.
