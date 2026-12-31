"""CI jobs, host agents, the PHP library and the web server call these addresses, so moving a route keeps its path."""
from __future__ import annotations

TELEMETRY_ROUTES = """
GET /telemetry/chat/revisions
GET /telemetry/chat/scope
GET /telemetry/git/credential-sources
POST /telemetry/git/inspect
GET /telemetry/git/projects/{project_id}
PUT /telemetry/git/projects/{project_id}
POST /telemetry/git/projects/{project_id}/credential
POST /telemetry/git/projects/{project_id}/sync
POST /telemetry/git/projects/{project_id}/webhook-secret
PUT /telemetry/git/projects/{project_id}/webhook-secret
GET /telemetry/git/sources
GET /telemetry/git/webhook-address
PUT /telemetry/git/webhook-address
GET /telemetry/git/webhook-target
POST /telemetry/git/webhook-verified
POST /telemetry/host/deployments
GET /telemetry/projects/{project_id}/snapshots/{commit_sha}
PUT /telemetry/projects/{project_id}/snapshots/{commit_sha}/contracts/{source_ref}
PUT /telemetry/projects/{project_id}/snapshots/{commit_sha}/source
GET /telemetry/runtime/alert-settings
PUT /telemetry/runtime/alert-settings
GET /telemetry/runtime/alerts
GET /telemetry/runtime/alerts/unclaimed
GET /telemetry/runtime/alerts/{alert_id}
POST /telemetry/runtime/alerts/{alert_id}/claim
GET /telemetry/runtime/events
GET /telemetry/runtime/host-metrics
POST /telemetry/runtime/profiles
GET /telemetry/runtime/projects
GET /telemetry/runtime/projects/{project_id}/revisions/{revision_id}
DELETE /telemetry/runtime/projects/{project_id}/revisions/{revision_id}/requests
GET /telemetry/runtime/projects/{project_id}/revisions/{revision_id}/requests
GET /telemetry/runtime/projects/{project_id}/revisions/{revision_id}/requests/{trace_id}
POST /telemetry/runtime/projects/{project_id}/revisions/{revision_id}/requests/{trace_id}/analysis
POST /telemetry/runtime/projects/{project_id}/revisions/{revision_id}/requests/{trace_id}/analysis/diff
POST /telemetry/runtime/projects/{project_id}/revisions/{revision_id}/requests/{trace_id}/analysis/indexes
GET /telemetry/runtime/projects/{project_id}/screen-comparison
GET /telemetry/runtime/projects/{project_id}/screens
GET /telemetry/runtime/projects/{project_id}/screens-setup
GET /telemetry/runtime/projects/{project_id}/screens-setup/verify
GET /telemetry/runtime/projects/{project_id}/screens/{trace_id}
GET /telemetry/runtime/projects/{project_id}/snapshots/{commit_sha}
GET /telemetry/runtime/settings
PUT /telemetry/runtime/settings
GET /telemetry/runtime/settings/storage
POST /telemetry/runtime/settings/storage/host-key
POST /telemetry/runtime/settings/storage/install
PUT /telemetry/runtime/settings/storage/mode
POST /telemetry/runtime/settings/storage/test
GET /telemetry/runtime/unindexed-revisions
GET /telemetry/sentry/connections
DELETE /telemetry/sentry/{project_id}/connection
GET /telemetry/sentry/{project_id}/connection
PUT /telemetry/sentry/{project_id}/connection
GET /telemetry/sentry/{project_id}/issues
GET /telemetry/sentry/{project_id}/issues/{issue_id}/source
POST /telemetry/sentry/{project_id}/sync
POST /telemetry/working-tree/grants/{grant_id}/upload
POST /telemetry/working-tree/grants/{grant_id}/verify
GET /telemetry/working-tree/projects/{project_id}/grants
POST /telemetry/working-tree/projects/{project_id}/grants
DELETE /telemetry/working-tree/projects/{project_id}/grants/{grant_id}
"""


CODE_QUALITY_ROUTES = """
GET /code-quality/outline/connections
GET /code-quality/preferences
PUT /code-quality/preferences
GET /code-quality/projects/{project_id}/business-rules
POST /code-quality/projects/{project_id}/business-rules
DELETE /code-quality/projects/{project_id}/business-rules/{rule_id}
PUT /code-quality/projects/{project_id}/business-rules/{rule_id}
GET /code-quality/projects/{project_id}/exclusions
PUT /code-quality/projects/{project_id}/exclusions
GET /code-quality/projects/{project_id}/external-analyzers
PUT /code-quality/projects/{project_id}/external-analyzers
POST /code-quality/projects/{project_id}/external-analyzers/sonarqube/check
POST /code-quality/projects/{project_id}/external-analyzers/sonarqube/issues
POST /code-quality/projects/{project_id}/external-analyzers/worker/check
POST /code-quality/projects/{project_id}/external-analyzers/worker/fingerprint
GET /code-quality/projects/{project_id}/false-positives
POST /code-quality/projects/{project_id}/false-positives
DELETE /code-quality/projects/{project_id}/false-positives/{mark_id}
DELETE /code-quality/projects/{project_id}/outline
GET /code-quality/projects/{project_id}/outline
PUT /code-quality/projects/{project_id}/outline
POST /code-quality/projects/{project_id}/outline/collections
POST /code-quality/projects/{project_id}/outline/documents
POST /code-quality/projects/{project_id}/outline/sync
POST /code-quality/projects/{project_id}/performance/compare
GET /code-quality/projects/{project_id}/performance/runs
POST /code-quality/projects/{project_id}/performance/runs
DELETE /code-quality/projects/{project_id}/performance/runs/{run_id}
GET /code-quality/projects/{project_id}/performance/runs/{run_id}
GET /code-quality/projects/{project_id}/performance/runs/{run_id}/script
GET /code-quality/projects/{project_id}/performance/runs/{run_id}/traces
GET /code-quality/projects/{project_id}/performance/targets
POST /code-quality/projects/{project_id}/performance/targets
DELETE /code-quality/projects/{project_id}/performance/targets/{target_id}
GET /code-quality/projects/{project_id}/performance/targets/{target_id}
GET /code-quality/projects/{project_id}/reports
DELETE /code-quality/projects/{project_id}/reports/{report_id}
GET /code-quality/projects/{project_id}/reports/{report_id}
GET /code-quality/projects/{project_id}/reports/{report_id}/suggestions
POST /code-quality/projects/{project_id}/reports/{report_id}/suggestions
DELETE /code-quality/projects/{project_id}/revisions/{revision_id}
POST /code-quality/projects/{project_id}/revisions/{revision_id}/assess
GET /code-quality/projects/{project_id}/revisions/{revision_id}/assessment-run
POST /code-quality/projects/{project_id}/revisions/{revision_id}/assessment-run/{run_id}/authenticate
POST /code-quality/projects/{project_id}/revisions/{revision_id}/assessment-run/{run_id}/cancel
POST /code-quality/projects/{project_id}/revisions/{revision_id}/cancel-index
POST /code-quality/projects/{project_id}/revisions/{revision_id}/continue-index
GET /code-quality/projects/{project_id}/revisions/{revision_id}/directories
GET /code-quality/projects/{project_id}/revisions/{revision_id}/graph-gaps
GET /code-quality/projects/{project_id}/revisions/{revision_id}/index-progress
GET /code-quality/projects/{project_id}/revisions/{revision_id}/performance/routes
GET /code-quality/projects/{project_id}/revisions/{revision_id}/precheck
POST /code-quality/projects/{project_id}/revisions/{revision_id}/reindex
POST /code-quality/projects/{project_id}/revisions/{revision_id}/rules/preview
GET /code-quality/projects/{project_id}/revisions/{revision_id}/source
GET /code-quality/projects/{project_id}/rule-knowledge
GET /code-quality/projects/{project_id}/rule-knowledge/coverage
POST /code-quality/projects/{project_id}/rule-knowledge/impact
GET /code-quality/projects/{project_id}/rule-knowledge/links
PUT /code-quality/projects/{project_id}/rule-knowledge/links
POST /code-quality/projects/{project_id}/rule-knowledge/links/suggest
GET /code-quality/projects/{project_id}/rule-knowledge/runtime
PUT /code-quality/projects/{project_id}/rule-knowledge/settings
POST /code-quality/projects/{project_id}/rule-knowledge/{doc_id}/tests
POST /code-quality/projects/{project_id}/tool-reports
GET /code-quality/rules
POST /code-quality/rules
POST /code-quality/rules/generate
POST /code-quality/rules/test
DELETE /code-quality/rules/{rule_id}
PUT /code-quality/rules/{rule_id}
PATCH /code-quality/rules/{rule_id}/enabled
POST /code-quality/rules/{rule_id}/test
"""

# Served by main.py and by the chat module.
MAIN_ROUTES = """
GET /analysis
POST /analysis
DELETE /analysis/{analysis_id}
GET /analysis/{analysis_id}
GET /analysis/{analysis_id}/schema-visualization
POST /answer
DELETE /answer/conversations/{conversation_id}
POST /answer/stream
GET /answer/threads
DELETE /answer/threads/{conversation_id}
GET /answer/threads/{conversation_id}
PUT /answer/threads/{conversation_id}
POST /answer/threads/{conversation_id}/archive
POST /api/internal/tusd/hooks
DELETE /api/rag/files
GET /api/rag/files
GET /api/rag/index-job
POST /api/rag/parse-code
POST /api/rag/upload
POST /api/workspace/prepare
DELETE /api/workspace/{workspace_id}
GET /api/workspaces
GET /callees/{class_name}/{method_name}
GET /callers/{class_name}/{method_name}
POST /classify
POST /code/index
GET /docretrieval/deps
GET /docretrieval/status
POST /docretrieval/test
POST /download-jobs
GET /download-jobs/{download_id}/status
GET /download/{token}
POST /evaluate
POST /extract
POST /feedback
GET /health
POST /orchestrate
GET /orchestrate/{job_id}/status
GET /orchestrate/{job_id}/summary
POST /rebuild
GET /retrieval-insights/{trace_id}
GET /search
POST /search-all
GET /settings
PUT /settings
POST /structure/analyze
GET /symbols/{class_name}/{method_name}
GET /templates/{name}
POST /templates/{name}/render
GET /tools
POST /tools
DELETE /tools/{tool_id}
PUT /tools/{tool_id}
POST /tools/{tool_id}/disable
POST /tools/{tool_id}/enable
POST /tools/{tool_id}/test
"""


def _served(prefix: str) -> list[str]:
    import main

    return sorted(f"{method} {route.path}" for route in main.app.routes if route.path.startswith(prefix)
                  for method in getattr(route, "methods", None) or ())


def test_telemetry_routes_keep_their_paths():
    assert _served("/telemetry/") == sorted(TELEMETRY_ROUTES.strip().splitlines())


def test_code_quality_routes_keep_their_paths():
    """Assessment and business rules share the prefix; each path is served once."""
    assert _served("/code-quality/") == sorted(CODE_QUALITY_ROUTES.strip().splitlines())


def test_routes_of_main_and_chat_keep_their_paths():
    served = _served("/")
    assert [route for route in MAIN_ROUTES.strip().splitlines() if served.count(route) != 1] == []
