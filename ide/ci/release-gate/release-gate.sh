#!/usr/bin/env bash
# Release gate CI step (.archcore/release/release-readiness-gate.spec.md, clauses 21-23, 26, F10).
#
# Three modes (DIA_MODE):
#   gate              (default) upload any tool reports below, then read the gate for the candidate commit and fail
#                     the job unless it passes
#   record-baseline   after a deploy, record the commit now running in the environment (needs a CI token)
#   upload-reports    only upload the tool reports below for the candidate commit
#
# Front-end tool reports (.archcore/frontend-assist/frontend-tool-reports.spec.md): paths to files your CI produced.
# Developer Assistant never runs these tools. A missing file is skipped; a report that cannot be read or uploaded is
# reported and never fails the step.
#   DIA_ESLINT_REPORT    ESLint `--format json` output       DIA_TSC_REPORT       `tsc --noEmit` text output
#   DIA_AXE_REPORT       axe-core results JSON               DIA_AUDIT_REPORT     `npm audit --json`
#   DIA_OUTDATED_REPORT  `npm outdated --json`               DIA_BUNDLE_STATS     webpack stats.json or {assets:[{name,size}]}
#
# Needs only DIA_URL and DIA_TOKEN. The rest is inferred from the CI run:
#   DIA_PROJECT      project ID; else matched from the repository URL
#   CANDIDATE_SHA    commit to release; else GITHUB_SHA, CI_COMMIT_SHA or `git rev-parse HEAD`
#   DEPLOY_ENV       environment; else CI_ENVIRONMENT_NAME, else production
#   DIA_REPOSITORY   repository URL; else from GitHub or GitLab variables, else `git remote get-url origin`
#   DIA_ALLOW_CONDITIONAL=true   let a `conditional` outcome pass the job
#   DIA_WAIT_SECONDS (1800), DIA_POLL_SECONDS (30)   how long to wait while a regression check runs
#   DIA_APP_URL      address people open the app at, for the commit status link; else DIA_URL
#
# Commit status: posted when GITHUB_TOKEN (GitHub Actions) or DIA_GITLAB_TOKEN (GitLab, api scope) is set.
# A status that cannot be posted is reported and never fails the step.
#
# Exit codes: 0 pass, 1 block or incomplete, 2 conditional, 3 project not matched, 4 bad settings, 22 no usable answer.
set -euo pipefail

fail() { echo "release gate: $2" >&2; exit "$1"; }
uri() { jq -rn --arg v "$1" '$v|@uri'; }

[ -n "${DIA_URL:-}" ] || fail 4 "set DIA_URL to the Developer Assistant address (for example https://dia.example.com)."
[ -n "${DIA_TOKEN:-}" ] || fail 4 "set DIA_TOKEN to a CI or IDE token, stored as a CI secret."
command -v jq >/dev/null || fail 4 "jq is required on the runner."
command -v curl >/dev/null || fail 4 "curl is required on the runner."
base="${DIA_URL%/}"

candidate="${CANDIDATE_SHA:-${GITHUB_SHA:-${CI_COMMIT_SHA:-}}}"
[ -n "$candidate" ] || candidate="$(git rev-parse HEAD 2>/dev/null || true)"
echo "$candidate" | grep -Eq '^([0-9a-f]{40}|[0-9a-f]{64})$' \
  || fail 4 "the candidate commit must be a full lowercase SHA; got '${candidate}'."

environment="${DEPLOY_ENV:-${CI_ENVIRONMENT_NAME:-production}}"
echo "$environment" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$' \
  || fail 4 "invalid environment name '${environment}'."

get() { curl -fsS --retry 2 -H "Authorization: Bearer $DIA_TOKEN" "$base$1"; }

# call METHOD PATH [JSON]: puts the answer in $answer. $module_off gets the reason when the Release gate module is
# switched off (.archcore/modules/optional-modules.spec.md clauses 5 and 28); any other refusal ends the step.
call() {
  local body code
  body="$(mktemp)"
  code="$(curl -sS --retry 2 -o "$body" -w '%{http_code}' -X "$1" -H "Authorization: Bearer $DIA_TOKEN" \
    -H 'Content-Type: application/json' ${3:+--data "$3"} "$base$2")" || { rm -f "$body"; fail 22 "$base could not be reached."; }
  answer="$(cat "$body")"; rm -f "$body"
  module_off=""
  if [ "$code" = 404 ]; then
    module_off="$(jq -r 'select(.code == "module_disabled") | .detail // "The module Release gate is switched off."' <<<"$answer" 2>/dev/null || true)"
  fi
  [ -n "$module_off" ] || [ "$code" -lt 400 ] || fail 22 "Developer Assistant answered HTTP $code to $1 ${2%%\?*}."
}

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

upload_reports() {
  local pair kind path payload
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
}

if [ "${DIA_MODE:-gate}" = upload-reports ]; then
  upload_reports
  exit 0
fi

if [ "${DIA_MODE:-gate}" = record-baseline ]; then
  call PUT "/api/ide/projects/$(uri "$project")/release-baselines/$environment" \
    "$(jq -cn --arg c "$candidate" '{commit_sha: $c}')"
  if [ -n "$module_off" ]; then   # the deploy already happened, so the job stays green
    [ "${GITHUB_ACTIONS:-}" != true ] || printf '::warning::'
    echo "release gate: nothing was recorded for $environment. $module_off"
    exit 0
  fi
  echo "Recorded ${candidate:0:12} as the commit running in $environment for $project."
  exit 0
fi
[ "${DIA_MODE:-gate}" = gate ] || fail 4 "DIA_MODE must be gate, record-baseline or upload-reports."
upload_reports

path="/api/ide/projects/$(uri "$project")/release-gate?candidate=$candidate&environment=$environment"
deadline=$(( $(date +%s) + ${DIA_WAIT_SECONDS:-1800} ))
while :; do
  call GET "$path"
  gate="$answer"
  [ -z "$module_off" ] || gate="$(jq -cn --arg m "$module_off" '{outcome: "incomplete", reason: "module_disabled", message: $m}')"
  outcome="$(jq -r .outcome <<<"$gate")"
  reason="$(jq -r .reason <<<"$gate")"
  if [ "$outcome" = incomplete ] && [ "$reason" = check_running ] && [ "$(date +%s)" -lt "$deadline" ]; then
    echo "release gate: a regression check is running for ${candidate:0:12}; waiting."
    sleep "${DIA_POLL_SECONDS:-30}"
    continue
  fi
  break
done

echo "Release gate for $project in $environment, commit ${candidate:0:12}: $outcome ($reason)"
jq -r '.findings[]? | select(.effect != "advisory") | "  [\(.effect)] \(.summary)"' <<<"$gate"
if [ "$outcome" = incomplete ] && [ -n "$(jq -r '.message // empty' <<<"$gate")" ]; then
  echo "  $(jq -r .message <<<"$gate")"
fi
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  { echo "outcome=$outcome"; echo "reason=$reason"; echo "project=$project"; } >> "$GITHUB_OUTPUT"
fi

allowed=false
case "$outcome" in
  pass) code=0; github_state=success; gitlab_state=success ;;
  conditional)
    if [ "${DIA_ALLOW_CONDITIONAL:-false}" = true ]; then allowed=true; code=0; github_state=success; gitlab_state=success
    else code=2; github_state=pending; gitlab_state=pending; fi ;;
  block) code=1; github_state=failure; gitlab_state=failed ;;
  *) code=1; github_state=error; gitlab_state=failed ;;
esac

# Clause 26: the outcome as a commit status, linking to the release gate panel. Best effort only.
description="$outcome ($reason)"
[ "$allowed" = true ] && description="$description, allowed by the pipeline"
context="release-gate/$environment"
# The gate names its own panel link (this candidate and environment); older servers do not, so fall back to the panel.
link="${DIA_APP_URL:-$base}$(jq -r '.links.panel // "/?tab=code-quality&panel=release-gate"' <<<"$gate")"
status_failed() { echo "release gate: the commit status could not be posted; the outcome above stands." >&2; }
if [ -n "${GITHUB_TOKEN:-}" ] && [ -n "${GITHUB_REPOSITORY:-}" ]; then
  curl -fsS -o /dev/null -X POST -H "Authorization: Bearer $GITHUB_TOKEN" -H 'Accept: application/vnd.github+json' \
    "${GITHUB_API_URL:-https://api.github.com}/repos/$GITHUB_REPOSITORY/statuses/$candidate" \
    --data "$(jq -cn --arg s "$github_state" --arg c "$context" --arg d "${description:0:140}" --arg u "$link" \
      '{state: $s, context: $c, description: $d, target_url: $u}')" || status_failed
elif [ -n "${DIA_GITLAB_TOKEN:-}" ] && [ -n "${CI_API_V4_URL:-}" ] && [ -n "${CI_PROJECT_ID:-}" ]; then
  curl -fsS -o /dev/null -X POST -H "PRIVATE-TOKEN: $DIA_GITLAB_TOKEN" -H 'Content-Type: application/json' \
    "$CI_API_V4_URL/projects/$CI_PROJECT_ID/statuses/$candidate" \
    --data "$(jq -cn --arg s "$gitlab_state" --arg c "$context" --arg d "${description:0:140}" --arg u "$link" \
      '{state: $s, name: $c, description: $d, target_url: $u}')" || status_failed
fi
exit "$code"
