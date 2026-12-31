"""Model-callable tools that follow an API call from one linked repository into the other.

Spec: @.archcore/linked-repositories/linked-repositories.spec.md
"""

from __future__ import annotations

from typing import Any

from agent_tools.linked import linked_context
from agent_tools.types import EFFECT_READ_ONLY, SOURCE_BUILTIN, USER_WORKFLOWS, ToolCallRejected, ToolContext, ToolDefinition

_MAX_CALLERS = 20


def _cite(context: ToolContext, project_id: str, file: str | None, line: int | None) -> dict[str, str]:
    """The citation to copy into the answer, which the chat turns into a link."""
    return {"cite": f"{'' if project_id == context.project_id else f'{project_id}:'}{file}:{line}"} if file and line else {}


def _with_role(context: ToolContext, role: str) -> list[str]:
    return [item.project_id for item in context.linked_projects if role in item.roles]


def _handler(args: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    from projects.frontend.handlers import assumed_prefix, handler_source, match_handlers, ui_map_requests
    from projects.frontend.linked_code import FOUND_BY_AI, LinkedCode, LinkedCodeUnavailable

    # From a front end the answer is in the linked back ends; from a back end it is in this project.
    targets = _with_role(context, "provider") or ([context.project_id] if _with_role(context, "consumer") else [])
    if not targets:
        raise ToolCallRejected("not_linked", "No back end is linked to this project.")
    code, rows = LinkedCode(), []
    for project_id in targets:
        try:
            read = linked_context(context, project_id)
            routes = code.routes(project_id, read.revision_id)
            root = code.source(project_id, code.revision(project_id, read.revision_id)).path
        except (LinkedCodeUnavailable, ToolCallRejected) as exc:
            rows.append({"project": project_id, "could_not_check": str(exc)})
            continue
        found = match_handlers(str(args["method"]), str(args["path"]), routes["routes"], with_span=True)
        if not found and project_id != context.project_id:              # this project is the front end: its other requests tell the prefix
            try:
                prefix = assumed_prefix(ui_map_requests(code.ui_maps(context.project_id, context.revision_id)["maps"]), routes["routes"])
                found = match_handlers(str(args["method"]), str(args["path"]), routes["routes"], with_span=True, prefix=prefix)
            except LinkedCodeUnavailable:
                pass                                                    # without them the answer stays "no route"
        by_ai = {(route["file"], route["line"]) for route in routes["routes"] if route["found_by"] == FOUND_BY_AI}
        rows.append({"project": project_id, "handlers": [
            {**{key: item[key] for key in ("route", "handler", "file", "line", "declared", "possible", "reason") if item.get(key)},
             **_cite(context, project_id, item["file"], item["line"]),
             **({"found_by": "AI, not a parser"} if (item["file"], item["line"]) in by_ai else {}),
             **handler_source(root, item["file"], item["span"])} for item in found],
            **({} if found else {"note": f"None of its {len(routes['routes'])} routes answers this request."})})
    return {"request": f"{args['method']} {args['path']}", "back_ends": rows}


def _unmatched(end: dict[str, Any]) -> str:
    """How sure "no caller" is, in words: a bare number reads like evidence that the route is used."""
    count = end.get("unresolved_requests") or 0
    return (f" {count} requests of this front end build their address at run time and match no route at all, so nobody knows whether "
            "one of them calls this route. They are not evidence that it is used.") if count else ""


def _callers(args: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    from projects.frontend.callers import callers_of_routes

    front_ends, back_ends = _with_role(context, "consumer"), _with_role(context, "provider")
    pairs = ([(context.project_id, front_ends)] if front_ends else []) + [(back_end, [context.project_id]) for back_end in back_ends]
    if not pairs:
        raise ToolCallRejected("not_linked", "No front end is linked to this project.")
    route, results = {"method": str(args["method"]), "path": str(args["path"])}, []
    for back_end, only in pairs:
        for project_id in (back_end, *only):
            linked_context(context, project_id)                          # consent, before anything of it is read
        found = callers_of_routes(back_end, [route], only=set(only))
        for end in found["front_ends"]:
            results.append({"project": end["project_id"], "back_end": back_end, "callers": [
                {**caller, "files": [_cite(context, end["project_id"], place["file"], place["line"]) or place for place in caller["files"]]}
                for caller in end["callers"][:_MAX_CALLERS]],
                            **({"callers_total": end["callers_total"]} if end.get("callers_total", 0) > _MAX_CALLERS else {}),
                            **({} if end["checked"] and not end.get("incomplete") else {"could_not_check": end["reason"] or end["incomplete"]}),
                            **({"live_version": "unknown: " + end["live_unknown"]} if end.get("live_unknown") else {}),
                            **({"note": ("The newest code does not call it, but the live version is unknown, so users may still depend on it."
                                          if end.get("live_unknown") else "No caller was found.") + _unmatched(end)} if end["checked"] and not end.get("incomplete") and not end["callers"] else {})})
    return {"route": f"{route['method']} {route['path']}", "front_ends": results,
            "meaning": "when=now: the live front end calls it. when=next_release: only the newest front end does. when=live_unknown: the live version is not known."}


_REQUEST = {"type": "object", "required": ["method", "path"], "additionalProperties": False, "properties": {
    "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "ANY"]},
    "path": {"type": "string", "minLength": 1, "maxLength": 500, "description": "The address, such as /api/orders/{id}."}}}


def _definition(name: str, description: str, handler: Any) -> ToolDefinition:
    # Reading a repository of a new revision for the first time takes longer than a search.
    return ToolDefinition(name=name, description=description, input_schema=_REQUEST, effect=EFFECT_READ_ONLY, source=SOURCE_BUILTIN,
                          workflows=USER_WORKFLOWS, handler=handler, slow=True, needs_links=True)


LINKED_API_TOOLS = [
    _definition("api_handler", "Find the back-end code that answers an HTTP request, with the handler's source. Use it to follow a request "
                               "from a front-end screen into the linked back end.", _handler),
    _definition("api_callers", "Find which components and screens of the linked front ends call a back-end route, in their live and in their "
                               "newest code. Use it before saying that a route is unused or safe to change.", _callers),
]
