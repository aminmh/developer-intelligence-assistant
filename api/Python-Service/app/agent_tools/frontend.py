"""Model-callable tool that reads the UI map of the current front-end project.

Plan: @.archcore/frontend-assist/frontend-developer-assistance.plan.md (Phase 2).
"""

from __future__ import annotations

from typing import Any

from agent_tools.types import EFFECT_READ_ONLY, SOURCE_BUILTIN, USER_WORKFLOWS, ToolCallRejected, ToolContext, ToolDefinition

_MAX_ROUTES = 80
_MAX_COMPONENTS = 60
_MAX_REQUESTS = 12
_MAX_APPS = 12


def _requests(ui_map: dict[str, Any], component: dict[str, Any]) -> list[str]:
    from projects.frontend.handlers import request_method

    ids = [*component.get("http_calls", []), *component.get("via_imports", [])]
    calls = [ui_map["http_calls"][index] for index in dict.fromkeys(ids) if index < len(ui_map["http_calls"])]
    return [f"{request_method(call)} {call['url'] or '(dynamic: ' + call['raw'][:60] + ')'}" for call in calls[:_MAX_REQUESTS]]


def _ui_map(arguments: dict[str, Any], context: ToolContext) -> str:
    from projects.frontend.linked_code import from_repository_root
    from projects.frontend.service import UiMapUnavailable, ui_map_for_revision

    if not context.project_id:
        raise ToolCallRejected("no_project", "The UI map is available only for a selected project.")
    try:
        first = ui_map_for_revision(context.project_id, context.revision_id)
        if not first.get("framework"):
            return "This project has no Angular, React, or Vue application."
        # A repository may hold several applications; the first one alone would hide most of it.
        workspaces = {app["workspace"] for app in first["apps"] if "workspace" in app}
        roots = [app["root"] for app in first["apps"] if app["root"] not in workspaces]   # its members show all of a workspace
    except (UiMapUnavailable, ValueError) as exc:
        raise ToolCallRejected("no_ui_map", str(exc)) from exc
    maps, unread = ([first] if len(roots) < 2 else []), []
    for root in roots[:_MAX_APPS] if len(roots) > 1 else []:
        try:
            maps.append(ui_map_for_revision(context.project_id, context.revision_id, root))
        except (UiMapUnavailable, ValueError) as exc:           # the other applications are still worth showing
            unread.append(f"(application {root or '(repository root)'} could not be read: {exc})")
    if not maps:
        raise ToolCallRejected("no_ui_map", " ".join(unread))
    needle, seen, parts = str(arguments.get("search") or "").casefold(), set(), []
    for ui_map in maps:
        text, found = _one_map(from_repository_root(ui_map), needle, seen, _MAX_ROUTES // len(maps) if not needle else _MAX_ROUTES)
        if found or not needle or len(roots) < 2:
            parts.append((f"== Application {ui_map['app'] or '(repository root)'}\n" if len(roots) > 1 else "") + text)
    if len(roots) > _MAX_APPS:
        unread.append(f"(only the first {_MAX_APPS} of {len(roots)} applications were read)")
    parts = parts or [f"Nothing in the {len(maps)} application{'' if len(maps) == 1 else 's'} matches '{arguments['search']}': {', '.join(ui_map['app'] or '.' for ui_map in maps)}."]
    return "\n\n".join([*parts, *unread])


def _one_map(ui_map: dict[str, Any], needle: str, seen: set[tuple[str, str]], max_routes: int) -> tuple[str, bool]:
    """The text for one application, and whether anything matched. ``seen``: components already described, because
    applications of one workspace share libraries."""
    components = {component["id"]: component for component in ui_map["components"]}
    label = ui_map.get("meta_framework") or ui_map["framework"]
    lines = [f"{label} application ({ui_map.get('version') or 'version unknown'}): {len(ui_map['routes'])} routes, "
             f"{len(components)} components, {len(ui_map['stores'])} stores, {len(ui_map['http_calls'])} HTTP calls."]

    def describe(component: dict[str, Any]) -> list[str]:
        if (component["name"], component["file"]) in seen:
            return ["    (described above)"]
        seen.add((component["name"], component["file"]))
        details = [f"    file: {component['file']}:{component['line']}"]
        if component["uses"]:
            details.append("    uses: " + ", ".join(item.split("#")[-1] for item in component["uses"][:12]))
        if component["stores"]:
            details.append("    stores: " + ", ".join(item.split("#")[-1] for item in component["stores"][:8]))
        requests = _requests(ui_map, component)
        if requests:
            details.append("    requests: " + "; ".join(requests))
        return details

    lines.append("Routes:")
    shown = 0
    for route in ui_map["routes"]:
        text = f"{route['path']} {route['component'] or ''} {route['file'] or ''}"
        if needle and needle not in text.casefold():
            continue
        if shown >= max_routes:
            lines.append(f"  (more than {max_routes} routes; narrow with 'search')")
            break
        shown += 1
        target = f"redirect to {route['redirect']}" if route["redirect"] is not None and not route["component"] \
            else route["component"] or route["file"] or "unresolved"
        lines.append(f"  {route['path']} -> {target}{' (lazy)' if route['lazy'] else ''}")
        component = components.get(route["component_id"] or "")
        if component and needle:
            lines.extend(describe(component))
    matches: list[dict[str, Any]] = []
    if needle:
        matches = [c for c in ui_map["components"] if needle in f"{c['name']} {c['file']}".casefold()][:_MAX_COMPONENTS]
        if matches:
            lines.append("Components:")
            for component in matches:
                lines.append(f"  {component['name']}")
                lines.extend(describe(component))
    lines.extend(f"Note: {note}" for note in ui_map.get("notes", []))
    return "\n".join(lines), bool(shown or matches)


FRONTEND_TOOLS = [
    ToolDefinition(
        name="frontend_ui_map",
        description=(
            "For an Angular, React, or Vue project: list the routes of each of its applications and the component each one renders. With "
            "'search' (a route path, component name, or file), also show what each matching component uses: child "
            "components, stores or services, and the HTTP requests it makes directly or through imported modules. "
            "Use it to find where a screen is built before reading files."
        ),
        input_schema={"type": "object", "properties": {"search": {"type": "string", "maxLength": 100}},
                      "additionalProperties": False},
        effect=EFFECT_READ_ONLY, source=SOURCE_BUILTIN, workflows=USER_WORKFLOWS,
        handler=_ui_map, timeout_seconds=60,
    ),
]
