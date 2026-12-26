# Release gate CI step

> **You may not need this step.** When the project has a Git source, Developer Assistant posts the gate outcome as a
> commit status (`release-gate/<environment>`) on every indexed commit by itself, and follows deploys from the runtime
> monitor and deployment webhooks. Make that status required in branch protection and no CI file is needed. See
> [Without a CI file](#without-a-ci-file). Use this step when you want the job itself to fail, or have no Git source.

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

## Front-end tool reports

Developer Assistant never runs ESLint, `tsc`, axe or npm for a project. Your pipeline runs them and the step uploads the reports for the commit; they then appear in the project's front-end checks, and each tool shows as measured or not measured.

```yaml
      - run: npx eslint . --format json --output-file eslint.json || true
      - run: npm audit --json > npm-audit.json || true
      - uses: aminmh/developer-intelligence-assistant/ide/ci/release-gate@release.1.3.3
        with:
          url: ${{ vars.DIA_URL }}
          token: ${{ secrets.DIA_TOKEN }}
          eslint-report: eslint.json
          npm-audit-report: npm-audit.json
```

| Input | Variable | File |
|---|---|---|
| `eslint-report` | `DIA_ESLINT_REPORT` | `eslint --format json` |
| `tsc-report` | `DIA_TSC_REPORT` | `tsc --noEmit` text output |
| `axe-report` | `DIA_AXE_REPORT` | axe-core results JSON |
| `npm-audit-report` | `DIA_AUDIT_REPORT` | `npm audit --json` |
| `npm-outdated-report` | `DIA_OUTDATED_REPORT` | `npm outdated --json` |
| `bundle-stats` | `DIA_BUNDLE_STATS` | webpack `stats.json`, or `{"assets": [{"name", "size"}]}` |
| `coverage-report` | `DIA_COVERAGE_REPORT` | `lcov.info`, Istanbul `coverage-summary.json`, or Cobertura XML |

With `mode: upload-reports` the step only uploads. A file that does not exist is skipped; a report that is not valid JSON or cannot be uploaded is reported and never fails the job. Reports are kept as normalized rows, not as the uploaded files.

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

When the Release gate module is switched off in Developer Assistant, the step reports `incomplete (module_disabled)` and
exits `1`. With `mode: record-baseline` it prints a warning that nothing was recorded and exits `0`, because the deploy
already happened. A pipeline that pins an older version of the step fails with exit code `22` in both cases.

The runner needs `bash`, `curl` and `jq`. Tests: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py`.

## Without a CI file

Developer Assistant runs the gate when a commit of a Git-sourced project is indexed, for every environment with a
recorded baseline or exactly one commit seen running by the runtime monitor, and posts the outcome as a commit status:
`success` for pass, `pending` while incomplete or until findings are accepted, `failure` for block. The status links to
the gate panel; a finding that needs acceptance is accepted there, in a browser session, never by a token.

1. **Token scope.** The Git source token posts the statuses, so it needs status access: a GitHub fine-grained token with
   *Commit statuses: Read and write* (or a classic token with `repo:status`), or a GitLab token with `api` scope.
   Without it, the panel shows `token_lacks_access` and the statuses stay queued; nothing else changes.
2. **Baselines follow deploys.** A recorded baseline moves to the one commit the runtime monitor sees running. For
   deploys the monitor cannot see, add a webhook:
   - GitHub: the existing webhook (`/api/code-quality/github/webhook`) with the **Deployment statuses** event added.
   - GitLab: the existing webhook (`/api/git/gitlab/webhook`) with **Deployment events** added.
   A successful deploy of a commit Developer Assistant knows records it as the environment's baseline.
3. **Branch protection.** Require the `release-gate/production` status (or your environment's) on the protected branch.

`RELEASE_STATUS_INTERVAL_MS` (default 60000, `0` disables) sets how often the web server posts queued statuses. The
link host is `WEB_ORIGIN`. Any host other than github.com is treated as GitLab.

