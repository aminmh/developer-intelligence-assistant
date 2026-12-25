"""CI jobs, host agents, the PHP library and the web server call these addresses, so moving a route keeps its path."""
from __future__ import annotations

TELEMETRY_ROUTES = """
GET /telemetry/chat/revisions
GET /telemetry/chat/scope
GET /telemetry/git/credential-sources
POST /telemetry/git/inspect
GET /telemetry/git/projects/{project_id}
PUT /telemetry/git/projects/{project_id}
POST /telemetry/git/projects/{project_id}/branch-head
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


def test_telemetry_routes_keep_their_paths():
    import main

    served = {f"{method} {route.path}" for route in main.app.routes for method in getattr(route, "methods", None) or ()}
    expected = set(TELEMETRY_ROUTES.strip().splitlines())
    assert {route for route in served if route.split()[1].startswith("/telemetry/")} == expected
