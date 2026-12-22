"""Live Performance: the target's benchmark inside an assessment, budgets, and confirmation from spans.

Contract: @.archcore/code-quality/live-target-evidence.spec.md clauses 27-31, 33 and 40. The benchmark runs
through the existing k6 runner (@api/Python-Service/app/code_quality/performance.py ``execute_run``) with the
live part's run id, so its requests and the probes' requests are tagged alike. A static Performance finding
is confirmed when it lies in the handler of a route over budget, or in a symbol the symbol graph reaches
from that handler within ``REACH_HOPS`` calls; an N+1 finding is confirmed when tagged spans show the
route's requests averaging more database queries than ``QUERY_THRESHOLD``.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable
from urllib.error import URLError

from code_quality import performance
from code_quality import run_progress
from code_quality.live import LiveCancelled, LiveSession
from code_quality.live_checks import CONFIRMED, NOT_REPRODUCED, confirm, live_finding

DEFAULT_P95_MS = 500          # [assumption] spec clause 28
DEFAULT_ERROR_RATE = 0.01     # [assumption] spec clause 28
REACH_HOPS = 3                # [assumption] spec clause 29
QUERY_THRESHOLD = 20          # [assumption] spec clause 30
SPAN_SETTLE_SECONDS = 5       # tagged spans reach Runtime shortly after the requests
WATCH_INTERVAL = 1.0
MAX_SPAN_TRACES = 2000
_N_PLUS_ONE = re.compile(r"(?i)n\s*\+\s*1|n-plus-one|nplusone|quer(y|ies)[-_ ]in[-_ ]loop")
_STOP = {"data": {"type": "status", "id": "default", "attributes": {"stopped": True}}}


def _placeholder_free(template: str) -> str:
    return re.sub(r"\{[^}]*\}|:[A-Za-z_]\w*|<[^>]*>", "{}", template.rstrip("/") or "/")


def _norm_symbol(value: str | None) -> str:
    return (value or "").strip().lstrip("\\").lower()


# --- benchmark ------------------------------------------------------------------------------------------

def _run_k6(session: LiveSession, profile: dict[str, Any], port: int, runner: Callable[..., Any]) -> dict[str, Any]:
    """``execute_run`` with a watcher that stops k6 when the assessment is cancelled (failure clause 7)."""
    done, stopped = threading.Event(), threading.Event()

    tracker = run_progress.current()
    expected = performance.expected_seconds(profile["workload"])
    began = time.monotonic()
    tracker.step("Benchmark", f"Load testing {len(profile['routes'])} route(s)", 0)

    def watch() -> None:
        while not done.wait(WATCH_INTERVAL):
            tracker.step("Benchmark", f"Load testing {len(profile['routes'])} route(s)",
                         min(99, 100 * (time.monotonic() - began) / max(1, expected)))
            if session.cancel_requested():
                stopped.set()
                try:
                    performance._k6_api(port, "/v1/status", _STOP, "PATCH")
                except (URLError, OSError, ValueError):
                    pass
                return

    watcher = threading.Thread(target=watch, name=f"live-k6-{session.run_id[:8]}", daemon=True)
    watcher.start()
    plan = session.plan
    try:
        return performance.execute_run(
            session.run_id, port, {"origin": plan["origin"], "thresholds": plan.get("thresholds") or {}},
            profile["routes"], profile["workload"], plan["auth"], plan.get("pinned"), runner,
            cancel_requested=lambda _run_id: stopped.is_set() or session.cancel_requested())
    finally:
        done.set()
        watcher.join(timeout=5)
        tracker.done("Benchmark")


def budgets(plan: dict[str, Any]) -> dict[str, float]:
    thresholds = plan.get("thresholds") or {}
    return {"p95_ms": thresholds.get("p95_ms", DEFAULT_P95_MS), "error_rate": thresholds.get("error_rate", DEFAULT_ERROR_RATE)}


def benchmark(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    """Run the saved profile, save it as a benchmark record and report routes over budget (clauses 27, 28, 31)."""
    plan = session.plan
    profile = plan.get("benchmark")
    if plan["level"] == 0:
        result["benchmark"] = {"status": "not_run", "reason": "level_not_selected"}
        return
    if not profile:
        result["benchmark"] = {"status": "not_run", "reason": "no_benchmark_profile"}
        return
    if plan.get("k6_port") is None:
        result["benchmark"] = {"status": "not_run", "reason": "no_runner_slot"}
        return
    if (plan.get("auth") or {}).get("missing"):   # failure clause 4: no benchmark without its authentication
        result["benchmark"] = {"status": "not_run", "reason": "login_failed"}
        return
    session.check()
    workload = profile["workload"]
    session.time_limit += performance.expected_seconds(workload)   # clause 8 excludes the workload's duration
    created_at = performance._now()
    try:
        measured = _run_k6(session, profile, plan["k6_port"], context.get("k6_runner") or performance._run_k6)
    except performance.PerformanceError as exc:
        result["benchmark"] = {"status": "failed", "reason": str(exc)[:300]}
        raise
    if measured["cancelled"] and session.cancel_requested():
        raise LiveCancelled()
    record = {
        "run_id": session.run_id, "project_id": context.get("project_id"), "state": "completed",
        "created_at": created_at, "finished_at": performance._now(), "target_id": plan["target_id"],
        "target_name": plan.get("name") or plan["origin"], "target_origin": plan["origin"],
        "revision_id": context.get("revision_id"), "commit_sha": context.get("commit_sha"), "source_ref": None,
        "routes": [route["path"] for route in profile["routes"]],
        "route_templates": [route["template"] for route in profile["routes"]],
        "auth_mode": plan.get("auth_mode", "public"), "workload": workload, "thresholds": plan.get("thresholds") or {},
        "target_config": {"name": plan.get("name"), "origin": plan["origin"], "auth_mode": plan.get("auth_mode", "public"),
                          "thresholds": plan.get("thresholds") or {}},
        "baseline": False, "made_by": "assessment", **measured}
    saved = False
    store = context.get("performance_store")
    if context.get("user_id") and context.get("project_id"):
        try:
            (store or performance.PerformanceStore()).save_run(context["user_id"], context["project_id"], record)
            saved = True
        except Exception:  # noqa: BLE001 — the report still keeps the measurements
            saved = False
    limit = budgets(plan)
    over: list[dict[str, Any]] = []
    errors = context.setdefault("server_errors", {})
    for item in measured["route_results"]:
        template = item.get("template") or item.get("path")
        p95 = (item.get("latency_ms") or {}).get("p(95)")
        rate = item.get("error_rate")
        reasons = []
        if isinstance(p95, (int, float)) and p95 > limit["p95_ms"]:
            reasons.append(f"p95 {round(p95)} ms over the {limit['p95_ms']} ms budget")
        if isinstance(rate, (int, float)) and rate > limit["error_rate"]:
            reasons.append(f"error rate {rate:.1%} over the {limit['error_rate']:.1%} budget")
        five_xx = int((item.get("statuses") or {}).get("5xx") or 0)
        if five_xx:
            errors[template] = errors.get(template, 0) + five_xx
        if reasons:
            over.append({"template": template, "p95_ms": p95, "error_rate": rate})
            result["findings"].append(live_finding(
                "live-route-over-budget", "performance", "warning",
                f"GET {template} under the saved workload: " + "; ".join(reasons) + ".",
                method="GET", route=template, level=plan["level"],
                extra={"p95_ms": p95, "error_rate": rate, "budget": limit, "requests": item.get("count")}))
    context["benchmark_routes"] = [route["template"] for route in profile["routes"]]
    context["over_budget"] = over
    result["benchmark"] = {
        "status": "cancelled" if measured["cancelled"] else ("completed" if measured["complete"] else "partial"),
        "run_id": session.run_id, "saved": saved, "source_run_id": profile.get("source_run_id"),
        "routes": len(profile["routes"]), "over_budget": len(over), "budgets": limit,
        "runner_version": measured.get("runner_version"), "thresholds_failed": measured.get("thresholds_failed"),
        "partial_reasons": measured.get("partial_reasons", [])[:20]}


# --- confirmation through the symbol graph (clause 29) --------------------------------------------------

def _decisions_by_template(context: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    for decision in (context.get("planning") or {}).get("routes") or []:
        found.setdefault(_placeholder_free(decision["path"]), []).append(decision)
    return found


def reached_files(handler: str | None, handler_file: str | None, edges: list[dict[str, Any]] | None,
                  hops: int = REACH_HOPS) -> set[str]:
    """The handler's file and the files of every symbol reached from it within ``hops`` calls."""
    files = {handler_file} if handler_file else set()
    wanted = _norm_symbol(handler)
    if not wanted or not edges:
        return files
    callees: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        callees.setdefault(_norm_symbol(edge["caller"]), []).append(edge)
    frontier = {caller for caller in callees if caller == wanted or caller.endswith("\\" + wanted)}
    seen = set(frontier)
    for depth in range(hops + 1):
        next_frontier = set()
        for symbol in frontier:
            for edge in callees.get(symbol, []):
                if edge.get("file"):
                    files.add(edge["file"])   # the call sits in this symbol's body
                callee = _norm_symbol(edge["callee"])
                if depth < hops and callee not in seen:
                    seen.add(callee)
                    next_frontier.add(callee)
        frontier = next_frontier
    return files


def _call_edges(context: dict[str, Any]) -> list[dict[str, Any]] | None:
    if "call_edges" in context:
        return context["call_edges"]
    collection = context.get("collection")
    edges = None
    if collection:
        from code_quality.flow_tracing import _graph_call_edges

        edges = _graph_call_edges(collection)
    context["call_edges"] = edges
    return edges


def _route_files(context: dict[str, Any], template: str) -> set[str] | None:
    decisions = _decisions_by_template(context).get(_placeholder_free(template))
    if not decisions:
        return None
    edges = _call_edges(context)
    files: set[str] = set()
    for decision in decisions:
        files |= reached_files(decision.get("handler"), decision.get("file"), edges)
    return files


def confirm_performance(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    """Static Performance findings reached from benchmarked routes become confirmed or not_reproduced."""
    routes = context.get("benchmark_routes")
    if not routes:
        return
    over = {row["template"] for row in context.get("over_budget") or []}
    static = [row for row in context.get("findings") or []
              if row.get("category") == "performance" and row.get("evidence_id") and not row.get("live")]
    for template in routes:
        files = _route_files(context, template)
        if files is None:
            continue
        state = CONFIRMED if template in over else NOT_REPRODUCED
        for row in static:
            if row.get("file") in files:
                confirm(result, row["evidence_id"], state, method="GET", route=template, probe="benchmark")


# --- database queries per request from tagged spans (clauses 30, 40) ------------------------------------

def read_tagged_spans(project_id: str, revision_id: str, run_id: str) -> list[dict[str, Any]] | None:
    """Per route: traced requests, mean and max database queries per request, for this run's tagged traces."""
    from telemetry.runtime import ClickHouseRuntime
    from telemetry.span_schema import SPAN_SCOPE

    runtime = ClickHouseRuntime()
    if not runtime.configured:
        return None
    table = f"`{runtime.database}`.`{runtime.table}`"
    tagged = SPAN_SCOPE + " AND SpanKind = 'Server' AND SpanAttributes['indexer.benchmark_run_id'] = {run_id:String}"
    return runtime.rows(
        f"SELECT route, count() AS traced, avg(queries) AS mean_queries, max(queries) AS max_queries FROM ("
        f"SELECT TraceId, anyIf(SpanAttributes['http.route'], SpanKind = 'Server') AS route, "
        f"countIf(SpanAttributes['db.system.name'] != '') AS queries FROM {table} "
        f"WHERE {SPAN_SCOPE} AND TraceId IN (SELECT TraceId FROM {table} WHERE {tagged} LIMIT {MAX_SPAN_TRACES}) "
        f"GROUP BY TraceId) WHERE route != '' GROUP BY route ORDER BY traced DESC LIMIT 200",
        project_id, revision_id, {"param_run_id": run_id})


def runtime_spans(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    """Report query counts per route, confirm N+1 findings, and count the known routes reached."""
    known = {_placeholder_free(decision["path"]) for decision in (context.get("planning") or {}).get("routes") or []}
    reader = context.get("span_reader")
    if reader is None:
        from telemetry.runtime import ClickHouseRuntime

        if not context.get("revision_id") or not ClickHouseRuntime().configured:
            result["runtime"] = {"available": False, "reason": "runtime_unavailable", "known_routes": len(known)}
            return
        session.sleep(SPAN_SETTLE_SECONDS)
        reader = read_tagged_spans
    session.check()
    try:
        rows = reader(context.get("project_id"), context.get("revision_id"), session.run_id)
    except Exception:  # noqa: BLE001 — Runtime is optional evidence
        rows = None
    if rows is None:
        result["runtime"] = {"available": False, "reason": "runtime_unavailable", "known_routes": len(known)}
        return
    routes = []
    for row in rows:
        route = str(row.get("route") or "")
        mean = float(row.get("mean_queries") or 0)
        routes.append({"route": route, "traced": int(row.get("traced") or 0), "mean_queries": round(mean, 1),
                       "max_queries": int(row.get("max_queries") or 0)})
    reached = {_placeholder_free(row["route"]) for row in routes} & known if known else set()
    result["runtime"] = {"available": bool(routes), "reason": None if routes else "no_tagged_spans",
                         "routes": routes[:50], "known_routes": len(known), "reached_routes": len(reached)}
    static = [row for row in context.get("findings") or []
              if row.get("evidence_id") and not row.get("live") and row.get("category") == "performance"
              and _N_PLUS_ONE.search(f"{row.get('rule', '')} {row.get('message', '')}")]
    for row in routes:
        if row["mean_queries"] <= QUERY_THRESHOLD:
            continue
        result["findings"].append(live_finding(
            "live-many-queries-per-request", "performance", "warning",
            f"{row['route']} ran {row['mean_queries']} database queries per request on average "
            f"(at most {row['max_queries']}); more than {QUERY_THRESHOLD} often means a query inside a loop (N+1).",
            method="ANY", route=row["route"], level=session.plan["level"],
            extra={"mean_queries": row["mean_queries"], "max_queries": row["max_queries"], "traced": row["traced"]}))
        files = _route_files(context, row["route"]) or set()
        for finding in static:
            if finding.get("file") in files:
                confirm(result, finding["evidence_id"], CONFIRMED, route=row["route"], probe="runtime-spans",
                        mean_queries=row["mean_queries"])


def stages() -> list[Callable[[LiveSession, dict[str, Any], dict[str, Any]], None]]:
    return [benchmark, confirm_performance, runtime_spans]

