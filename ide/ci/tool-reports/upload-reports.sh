#!/usr/bin/env bash
# Uploads front-end tool reports your CI produced, for the commit it ran on
# (.archcore/frontend-assist/frontend-tool-reports.spec.md).
#
# Developer Assistant never runs these tools. A missing file is skipped; a report that cannot be read or uploaded is
# reported and never fails the step.
#   DIA_ESLINT_REPORT    ESLint `--format json` output       DIA_TSC_REPORT       `tsc --noEmit` text output
#   DIA_AXE_REPORT       axe-core results JSON               DIA_AUDIT_REPORT     `npm audit --json`
#   DIA_OUTDATED_REPORT  `npm outdated --json`               DIA_BUNDLE_STATS     webpack stats.json or {assets:[{name,size}]}
#   DIA_COVERAGE_REPORT  lcov.info, Istanbul coverage-summary.json or Cobertura XML
#
# Needs only DIA_URL and DIA_TOKEN. The rest is inferred from the CI run:
#   DIA_PROJECT      project ID; else matched from the repository URL
#   CANDIDATE_SHA    the commit; else GITHUB_SHA, CI_COMMIT_SHA or `git rev-parse HEAD`
#   DIA_REPOSITORY   repository URL; else from GitHub or GitLab variables, else `git remote get-url origin`
#
# Exit codes: 0 done, 3 project not matched, 4 bad settings, 22 Developer Assistant did not answer.
set -euo pipefail

fail() { echo "tool reports: $2" >&2; exit "$1"; }
uri() { jq -rn --arg v "$1" '$v|@uri'; }

[ -n "${DIA_URL:-}" ] || fail 4 "set DIA_URL to the Developer Assistant address (for example https://dia.example.com)."
[ -n "${DIA_TOKEN:-}" ] || fail 4 "set DIA_TOKEN to a project CI token, stored as a CI secret."
command -v jq >/dev/null || fail 4 "jq is required on the runner."
command -v curl >/dev/null || fail 4 "curl is required on the runner."
base="${DIA_URL%/}"

candidate="${CANDIDATE_SHA:-${GITHUB_SHA:-${CI_COMMIT_SHA:-}}}"
[ -n "$candidate" ] || candidate="$(git rev-parse HEAD 2>/dev/null || true)"
echo "$candidate" | grep -Eq '^([0-9a-f]{40}|[0-9a-f]{64})$' \
  || fail 4 "the commit must be a full lowercase SHA; got '${candidate}'."

get() { curl -fsS --retry 2 -H "Authorization: Bearer $DIA_TOKEN" "$base$1"; }

project="${DIA_PROJECT:-}"
if [ -z "$project" ]; then
  repository="${DIA_REPOSITORY:-}"
  if [ -z "$repository" ] && [ -n "${GITHUB_REPOSITORY:-}" ]; then
    repository="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY}"
  fi
  [ -n "$repository" ] || repository="${CI_PROJECT_URL:-}"
  [ -n "$repository" ] || repository="$(git remote get-url origin 2>/dev/null || true)"
  [ -n "$repository" ] || fail 3 "no project: set DIA_PROJECT, or run inside a Git checkout with a remote."
  matched="$(get "/api/ide/projects/match?remote=$(uri "$repository")")"
  count="$(jq '.projects | length' <<<"$matched")"
  if [ "$count" = 0 ]; then
    fail 3 "no project in Developer Assistant matches $repository. Add it as a Git source, or set DIA_PROJECT."
  elif [ "$count" != 1 ]; then
    fail 3 "several projects match $repository: $(jq -r '.projects | join(", ")' <<<"$matched"). Set DIA_PROJECT."
  fi
  project="$(jq -r '.projects[0]' <<<"$matched")"
fi

for pair in "eslint:${DIA_ESLINT_REPORT:-}" "tsc:${DIA_TSC_REPORT:-}" "axe:${DIA_AXE_REPORT:-}" \
            "npm-audit:${DIA_AUDIT_REPORT:-}" "npm-outdated:${DIA_OUTDATED_REPORT:-}" "bundle:${DIA_BUNDLE_STATS:-}" \
            "coverage:${DIA_COVERAGE_REPORT:-}"; do
  kind="${pair%%:*}"; path="${pair#*:}"
  [ -n "$path" ] || continue
  if [ ! -f "$path" ]; then
    echo "tool reports: no $kind report at $path; skipped."
    continue
  fi
  payload="$(mktemp)"
  # tsc prints text; coverage is Istanbul JSON, or lcov / Cobertura text sent as one string.
  if [ "$kind" = tsc ] || { [ "$kind" = coverage ] && ! jq -e . "$path" >/dev/null 2>&1; }; then
    jq -Rsc --arg c "$candidate" --arg k "$kind" '{commit: $c, kind: $k, report: .}' "$path" > "$payload"
  elif ! jq -c --arg c "$candidate" --arg k "$kind" '{commit: $c, kind: $k, report: .}' "$path" > "$payload" 2>/dev/null; then
    echo "tool reports: $path is not valid JSON for the $kind report; skipped." >&2
    rm -f "$payload"
    continue
  fi
  if curl -fsS --retry 2 -o /dev/null -X POST -H "Authorization: Bearer $DIA_TOKEN" -H 'Content-Type: application/json' \
      --data-binary @"$payload" "$base/api/ide/projects/$(uri "$project")/tool-reports"; then
    echo "tool reports: uploaded the $kind report for ${candidate:0:12}."
  else
    echo "tool reports: the $kind report could not be uploaded; continuing." >&2
  fi
  rm -f "$payload"
done
