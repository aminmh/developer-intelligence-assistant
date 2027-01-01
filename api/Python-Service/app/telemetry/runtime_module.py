"""Starts Runtime: traces, profiles and host metrics of the running application."""
from __future__ import annotations


def start(host) -> None:
    from index import revision_hooks
    from telemetry.alerts import start_alert_worker
    from telemetry.events import publish_runtime_update
    from telemetry.http import report_revision_activity
    from telemetry.revision_activity import with_activity
    from telemetry.runtime_http import runtime_router
    from telemetry.runtime_storage import initialize_runtime_storage

    host.app.include_router(runtime_router)
    report_revision_activity(with_activity)
    revision_hooks.on_deployments_changed("runtime", publish_runtime_update)
    host.on_startup("Runtime Collector target configuration", initialize_runtime_storage, show_error=True)
    work = _StorageWork()
    host.check_health("runtime", _why_unhealthy)
    host.every(30, "Runtime span schema check", work.check_schema, retry_seconds=60, show_error=True)
    host.every(60, "Runtime sampling policy refresh", work.refresh_policy, show_error=True)
    host.every(300, "Runtime aggregation cycle", work.aggregate, show_error=True)
    # Its own thread: timed work waits while a revision is indexed, and alerts must not.
    host.on_startup("Runtime alerts", lambda: start_alert_worker(lambda: work.schema_ready), show_error=True)


def _why_unhealthy() -> str | None:
    """Without storage and the Collector Runtime shows no new trace (optional-modules spec F4)."""
    import socket

    from telemetry.registry import default_registry
    from telemetry.runtime_storage import storage_status

    try:
        storage = storage_status(default_registry())
    except ValueError as exc:   # the credentials are missing or malformed; the text names the variables only
        return str(exc)
    if storage["mode"] == "disabled":
        return "Runtime storage is switched off in the Runtime settings."
    if storage["health"] != "verified":
        return ("The container telemetry-clickhouse-router, or the remote ClickHouse behind it, does not answer."
                if storage["mode"] == "remote" else "The container telemetry-clickhouse does not answer.")
    try:
        socket.create_connection(("telemetry-collector-runtime", 4318), timeout=2).close()
    except OSError:
        return "The container telemetry-collector-runtime does not answer."
    return None


class _StorageWork:
    """Policy and aggregation query the span table's own columns, so they wait until its schema is ready."""

    schema_ready = False

    def check_schema(self) -> None:
        from telemetry.span_schema import ensure_active_span_schema

        self.schema_ready = False
        # Cached per storage target, so this does nothing once the active target is ready.
        self.schema_ready = ensure_active_span_schema()

    def refresh_policy(self) -> float:
        from telemetry.policy import refresh_sampling_policy
        from telemetry.registry import default_registry
        from telemetry.runtime import runtime_sampling_policy

        if not self.schema_ready:
            return 0
        policy = runtime_sampling_policy(default_registry())
        refresh_sampling_policy(default_registry())
        return max(60, policy["refresh_minutes"] * 60)

    def aggregate(self) -> float | None:
        from telemetry.aggregation import aggregate_runtime
        from telemetry.events import publish_runtime_update

        if not self.schema_ready:
            return 0
        if aggregate_runtime().get("processed", 0) > 0:
            publish_runtime_update()
        return None
