# Tool reports CI step

Developer Assistant never runs ESLint, `tsc`, axe or npm for a project. Your pipeline runs them, and this step uploads the reports for the commit. They then appear in the project's front-end checks, and each tool shows as measured or not measured.

You set the Developer Assistant address and a **project CI token**, which an administrator creates under **Settings → IDE extension → Tokens for CI**. The project and commit come from the CI run.

## GitHub Actions

```yaml
      - run: npx eslint . --format json --output-file eslint.json || true
      - run: npm audit --json > npm-audit.json || true
      - uses: aminmh/developer-intelligence-assistant/ide/ci/tool-reports@release.1.11.0
        with:
          url: ${{ vars.DIA_URL }}
          token: ${{ secrets.DIA_TOKEN }}
          eslint-report: eslint.json
          npm-audit-report: npm-audit.json
```

## GitLab CI

```yaml
include:
  - remote: https://raw.githubusercontent.com/aminmh/developer-intelligence-assistant/release.1.11.0/ide/ci/tool-reports/gitlab-ci.yml

upload-reports:
  extends: .dia-upload-reports
  stage: test
  needs: [lint]
  variables:
    DIA_ESLINT_REPORT: eslint.json
    DIA_AUDIT_REPORT: npm-audit.json
```

Set `DIA_URL` and `DIA_TOKEN` as masked CI/CD variables.

## Any other CI

```bash
DIA_URL=https://dia.example.com DIA_TOKEN=... DIA_ESLINT_REPORT=eslint.json bash ide/ci/tool-reports/upload-reports.sh
```

## Reports

| Input | Variable | File |
|---|---|---|
| `eslint-report` | `DIA_ESLINT_REPORT` | `eslint --format json` |
| `tsc-report` | `DIA_TSC_REPORT` | `tsc --noEmit` text output |
| `axe-report` | `DIA_AXE_REPORT` | axe-core results JSON |
| `npm-audit-report` | `DIA_AUDIT_REPORT` | `npm audit --json` |
| `npm-outdated-report` | `DIA_OUTDATED_REPORT` | `npm outdated --json` |
| `bundle-stats` | `DIA_BUNDLE_STATS` | webpack `stats.json`, or `{"assets": [{"name", "size"}]}` |
| `coverage-report` | `DIA_COVERAGE_REPORT` | `lcov.info`, Istanbul `coverage-summary.json`, or Cobertura XML |

A file that does not exist is skipped. A report that is not valid JSON or cannot be uploaded is reported and never fails the job. Reports are kept as normalized rows, not as the uploaded files.

## What it infers

| Setting | Taken from, in order |
| --- | --- |
| Project | `DIA_PROJECT`; else the repository URL matched against the project's Git sources |
| Commit | `CANDIDATE_SHA`, `GITHUB_SHA`, `CI_COMMIT_SHA`, `git rev-parse HEAD` |

It exits `3` when the repository matches no project or several, and `4` when a setting is missing.

The runner needs `bash`, `curl` and `jq`. Tests: `python3 -m unittest ide/ci/tool-reports/test_upload_reports.py`.

## Moving from the release gate step

The release gate was removed, and with it the step `ide/ci/release-gate`. A pipeline that still runs it fails: delete the job, and its `release-gate/<environment>` status from branch protection. If the step also uploaded reports, use this one; the report inputs have the same names.
