"""Laravel behaviors from PHP facts (jobs / events / listeners / schedule).

Answers "what happens after X?", "are there scheduled jobs?":
  * jobs           — app/Jobs/*.php classes (ShouldQueue => queueable)
  * events         — app/Events/*.php
  * listeners      — app/Listeners/*.php (+ the event type handle() takes)
  * notifications  — app/Notifications/*.php
  * schedule       — entries declared in routes/console.php via Schedule facade
                     (->command(...)->daily(), ->call(...)->everyMinute(), …)
  * dispatch sites — dispatch(new SomeJob) / event(new SomeEvent) — count per target

Reads the ``php-facts-4`` export only (spec: language-fact-producers, rule 1).
Missing directories are reported as absent lists, not errors.

``extract_behaviors(facts)`` returns ``{"jobs": [{name, file, queueable}],
"events": [{name, file}], "listeners": [{name, file, handles}],
"notifications": [{name, file}], "schedule": [{task, kind, frequency}],
"dispatch_sites": {short class: count}, "event_sites": {short class: count}}``.
"""

from __future__ import annotations

from typing import Any

from agent.core.facts import PhpFacts, argument, short_name

CONSOLE_ROUTES = "routes/console.php"
_ARTIFACT_DIRS = {
    "jobs": "app/Jobs",
    "events": "app/Events",
    "listeners": "app/Listeners",
    "notifications": "app/Notifications",
}
_SCHEDULE_KINDS = {"command", "call", "job", "exec"}


def _first_class(file: dict[str, Any]) -> dict[str, Any] | None:
    return next((c for c in file.get("classes") or [] if not c.get("anonymous")), None)


def _classes_in(facts: PhpFacts, prefix: str) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """``(entry, class facts)`` for each file directly under one app/ dir."""
    out = []
    for file in sorted(facts.files(), key=lambda f: str(f.get("path") or "")):
        rel = str(file.get("path") or "")
        if not rel.startswith(prefix + "/") or "/" in rel[len(prefix) + 1:] or not rel.endswith(".php"):
            continue
        cls = _first_class(file)
        out.append(({"name": cls["name"] if cls else rel.rsplit("/", 1)[-1][:-4], "file": rel}, cls))
    return out


def _schedule(facts: PhpFacts) -> list[dict[str, Any]]:
    schedule = []
    for call, _file in facts.calls(CONSOLE_ROUTES):
        if call.get("kind") != "static" or short_name(call.get("class")) != "Schedule":
            continue
        kind = call.get("name")
        chain = call.get("chain") or []
        if kind not in _SCHEDULE_KINDS or not chain:
            continue
        task = next((text for arg in call.get("args") or [] if isinstance(text := arg.get("value"), str)), None)
        schedule.append({"task": task or f"{kind}(...)", "kind": kind, "frequency": chain[0].get("name")})
    return schedule


def _created(value: Any) -> str | None:
    return short_name(value["new"]) if isinstance(value, dict) and isinstance(value.get("new"), str) else None


def extract_behaviors(facts: PhpFacts) -> dict[str, Any]:
    """Aggregate behaviors of one framework root (facts paths are relative to it)."""
    jobs = []
    for entry, cls in _classes_in(facts, _ARTIFACT_DIRS["jobs"]):
        interfaces = [short_name(i) for i in (cls or {}).get("implements") or []]
        jobs.append({**entry, "queueable": "ShouldQueue" in interfaces})
    listeners = []
    for entry, cls in _classes_in(facts, _ARTIFACT_DIRS["listeners"]):
        handle = next((m for m in (cls or {}).get("methods") or [] if m.get("name") == "handle"), None)
        params = (handle or {}).get("params") or []
        event_type = params[0].get("type") if params else None
        listeners.append({**entry, "handles": short_name(event_type.lstrip("?")) if event_type else None})

    dispatch_targets: dict[str, int] = {}
    event_targets: dict[str, int] = {}
    for call, file in facts.calls():
        rel = str(file.get("path") or "")
        if not rel.startswith("app/") or rel.endswith(".blade.php"):
            continue
        target = _created(argument(call.get("args") or [], 0))
        if target is None:
            continue
        if call.get("name") == "dispatch":
            dispatch_targets[target] = dispatch_targets.get(target, 0) + 1
        elif call.get("name") == "event":
            event_targets[target] = event_targets.get(target, 0) + 1

    return {
        "jobs": jobs,
        "events": [entry for entry, _cls in _classes_in(facts, _ARTIFACT_DIRS["events"])],
        "listeners": listeners,
        "notifications": [entry for entry, _cls in _classes_in(facts, _ARTIFACT_DIRS["notifications"])],
        "schedule": _schedule(facts),
        "dispatch_sites": dispatch_targets,
        "event_sites": event_targets,
    }
