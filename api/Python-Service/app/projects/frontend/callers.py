"""Who calls a back end's routes, in the live and in the newest code of its linked front ends.

Each front end is either checked or says why it is not: "could not check" is never "not used". The web server drops the
front ends the caller cannot read. Spec: @.archcore/linked-repositories/linked-repositories.spec.md
"""

from __future__ import annotations

from typing import Any

from projects.api_paths import path_key
from projects.frontend.handlers import assumed_prefix, match_handlers, request_method, ui_map_requests
from projects.frontend.linked import linked_projects
from projects.frontend.linked_code import LinkedCode, LinkedCodeUnavailable
from projects.linked_versions import versions

MAX_ROUTES = 50
MAX_CALLERS = 100                # per front end
MAX_PLACES = 10                  # components, screens and files of one caller
NOW, NEXT_RELEASE, LIVE_UNKNOWN = "now", "next_release", "live_unknown"


def _requested(routes: Any) -> list[dict[str, str]]:
    if not isinstance(routes, list) or not routes or len(routes) > MAX_ROUTES:
        raise ValueError(f"Give 1 to {MAX_ROUTES} routes.")
    found = {}
    for route in routes:
        method, path = (route.get("method") or "ANY", route.get("path")) if isinstance(route, dict) else (None, None)
        if not isinstance(method, str) or not isinstance(path, str) or not path.strip() or len(path) > 500 or len(method) > 40:
            raise ValueError("Each route needs a method and a path.")
        found[f"{method.upper()} {path}"] = {"method": method.upper(), "path": path}
    return list(found.values())


def _candidates(asked: list[dict[str, str]], known: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The asked routes first, then every other route: `/orders/export` must not count as a call of `/orders/{id}`.
    An asked route is there even when the newest back end no longer declares it, which is when it matters most."""
    def same(one: dict[str, Any], other: dict[str, Any]) -> bool:
        return path_key(one["path"]) == path_key(other["path"]) and ("ANY" in (one["method"], other["method"]) or one["method"] == other["method"])

    names = [{"method": route["method"], "path": route["path"], "handler": f"asked:{number}", "file": None, "line": None, "declared": "",
              "asked": number} for number, route in enumerate(asked)]
    return names + [route for route in known if not any(same(route, wanted) for wanted in asked)]


def _callers(ui_maps: list[dict[str, Any]], asked: list[dict[str, str]], routes: list[dict[str, Any]]) -> tuple[dict[tuple[int, str], dict[str, Any]], int]:
    """(asked route, request) -> where it is called from; and the number of requests whose address is unknown."""
    from api_contracts.conformance import Reach

    found: dict[tuple[int, str], dict[str, Any]] = {}
    unresolved = 0
    prefix = assumed_prefix(ui_map_requests(ui_maps), routes)
    for ui_map in ui_maps:
        reach, by_key = Reach(ui_map), {}
        apart = ui_map.get("unreached_calls") or []                # in a workspace: no component or route makes these
        for number, call in enumerate([*ui_map["http_calls"], *apart]):
            if not call.get("url"):
                unresolved += 1
                continue
            method = request_method(call)
            for match in match_handlers(method, call["url"], routes, limit=None, prefix=prefix):       # a cut would hide a caller of an asked route
                if match["handler"].startswith("asked:") and match["file"] is None:
                    key = (int(match["handler"].split(":")[1]), f"{method} {call['url']}")
                    calls, alone, _ = by_key.setdefault(key, ([], [], bool(match.get("possible"))))
                    (calls if number < len(ui_map["http_calls"]) else alone).append(call)
        for key, (calls, alone, possible) in by_key.items():
            reached = reach.of(calls)
            entry = found.setdefault(key, {"possible": possible, "found_by": ui_map.get("found_by"), "files": [], "components": [], "screens": []})
            entry["files"] += [{"file": call["file"], "line": call["line"]} for call in [*reached["calls"], *alone]]
            entry["components"] += [{"name": item["name"], "file": item["file"], **({"through_imports": True} if item.get("through_imports") else {})}
                                    for item in reached["components"]]
            entry["screens"] += [{"path": path, "app": ui_map.get("app") or None} for path in sorted(reached["routes"])]
    return found, unresolved


def _short(entry: dict[str, Any]) -> dict[str, Any]:
    cut = {}
    for part in ("files", "components", "screens"):
        different = list({tuple(sorted(item.items(), key=str)): item for item in entry[part]}.values())     # applications share libraries
        cut[part] = different[:MAX_PLACES]
        if len(different) > MAX_PLACES:
            cut[f"{part}_total"] = len(different)
    return {**entry, **cut}


def _front_end(project_id: str, asked: list[dict[str, str]], routes: list[dict[str, Any]], code: LinkedCode) -> dict[str, Any]:
    chosen = versions(project_id, registry=code.registry, store=code.stack_store)
    result: dict[str, Any] = {"project_id": project_id, "checked": False, "reason": None, "live": chosen["live"], "newest": chosen["newest"],
                              "live_unknown": chosen["live_unknown"], "incomplete": None, "unresolved_requests": 0, "callers": [], "callers_total": 0}
    if not chosen["newest"]:
        return {**result, "reason": "It has no indexed revision yet."}
    read: dict[str, dict[tuple[int, str], dict[str, Any]]] = {}
    unread: dict[str, list[str]] = {}                   # version -> which part of its code was not read
    for version in ("newest", "live"):
        if not chosen[version]:
            continue
        if version == "live" and "newest" in read and chosen["live"]["revision_id"] == chosen["newest"]["revision_id"]:
            read["live"], unread["live"] = read["newest"], unread["newest"]
            continue
        try:
            maps = code.ui_maps(project_id, chosen[version]["revision_id"])["maps"]
            read[version], unresolved = _callers(maps, asked, routes)
            unread[version] = list(dict.fromkeys(reason for ui_map in maps for reason in ui_map.get("incomplete") or []))
            result["unresolved_requests"] = max(result["unresolved_requests"], unresolved)
        except LinkedCodeUnavailable as exc:
            if version == "newest":
                result["reason"] = f"Its newest code could not be read: {exc}"
            else:
                result |= {"live": None, "live_unknown": f"Its live code could not be read: {exc}"}
    live, newest = read.get("live"), read.get("newest", {})
    result["checked"] = "newest" in read
    parts = list(dict.fromkeys(reason for reasons in unread.values() for reason in reasons))
    result["incomplete"] = f"Its code was read only in part: {' '.join(parts)}" if parts else None
    still_called = {route for route, _request in newest}
    callers = []
    for key in sorted({*(live or {}), *newest}):
        # Code that was not read may hold the call: its absence is then no evidence.
        when = LIVE_UNKNOWN if live is None or (key not in live and unread["live"]) else NOW if key in live else NEXT_RELEASE
        callers.append({"route": f"{asked[key[0]]['method']} {asked[key[0]]['path']}", "request": key[1], "when": when,
                        # The live code calls it and the newest does not: releasing the front end first is enough.
                        "gone_in_newest": "newest" in read and not unread["newest"] and when == NOW and key[0] not in still_called,
                        **_short((live or {}).get(key) or newest[key])})
    return {**result, "callers": callers[:MAX_CALLERS], "callers_total": len(callers)}


def callers_of_routes(project_id: str, routes: Any, *, store: Any = None, code: LinkedCode | None = None,
                      only: set[str] | None = None) -> dict[str, Any]:
    """``front_ends``: each linked front end with its callers of ``routes`` (``[{"method", "path"}]``). With ``only``, the
    other front ends are not read at all."""
    asked = _requested(routes)
    if store is None:
        from api_contracts.store import default_store
        store = default_store()
    front_ends = sorted({row["project_id"] for row in linked_projects(project_id, store) if row["role"] == "consumer" and (only is None or row["project_id"] in only)})
    result: dict[str, Any] = {"project_id": project_id, "routes": [f"{route['method']} {route['path']}" for route in asked], "reason": None, "front_ends": []}
    if not front_ends:
        return result
    code = code or LinkedCode()
    try:
        candidates = _candidates(asked, code.routes(project_id)["routes"])
    except LinkedCodeUnavailable as exc:
        reason = f"The routes of {project_id} could not be read: {exc}"
        return {**result, "reason": reason, "front_ends": [{"project_id": name, "checked": False, "reason": reason, "callers": []} for name in front_ends]}
    result["front_ends"] = [_front_end(name, asked, candidates, code) for name in front_ends]
    return result
