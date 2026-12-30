"""What DIA's AI is told about the component a developer selected on their running page: its place in the UI map and its
source, read from the indexed revision. The page only names the component; everything else comes from the project.
Spec: @.archcore/frontend-assist/ask-about-a-component.spec.md
"""

from __future__ import annotations

import logging
import posixpath
import re
from typing import Any

logger = logging.getLogger(__name__)

MAX_SOURCE_CHARS = 9_000
MAX_TEMPLATE_CHARS = 6_000
MAX_STYLE_CHARS = 2_500
MAX_HANDLER_CHARS = 5_000
MAX_THROWN_CHARS = 3_000
MAX_NAMES = 15
MAX_REQUESTS = 12
_TAG = re.compile(r"^[a-z][a-z0-9-]{0,60}$")
_CLASS = re.compile(r"^[\w:/.\[\]%#()!-]{1,60}$")
_TEMPLATE_URL = re.compile(r"templateUrl\s*:\s*['\"]([^'\"\n]+)['\"]")
_STYLE_URLS = re.compile(r"styleUrls?\s*:\s*(\[[^\]]*\]|['\"][^'\"\n]+['\"])")


class ComponentNotFound(ValueError):
    """The selected component is not in the revision's UI map."""


def _around(text: str, line: int, limit: int) -> str:
    """At most ``limit`` characters in whole lines, starting a little above ``line`` when the file is longer."""
    if len(text) <= limit:
        return text
    lines = text.splitlines()
    start = max(0, line - 20)
    kept, used = [], 0
    for row in lines[start:]:
        used += len(row) + 1
        if used > limit:
            break
        kept.append(row)
    before = f"… ({start} lines above)\n" if start else ""
    left = len(lines) - start - len(kept)
    return before + "\n".join(kept) + (f"\n… ({left} more lines)" if left else "")


def _beside(source: str, file: str) -> tuple[str | None, list[str]]:
    """The template and style files an Angular component names, as paths next to ``file``."""
    here = lambda url: posixpath.normpath(posixpath.join(posixpath.dirname(file), url))  # noqa: E731
    template = _TEMPLATE_URL.search(source)
    styles = _STYLE_URLS.search(source)
    urls = re.findall(r"['\"]([^'\"\n]+)['\"]", styles.group(1)) if styles else []
    return here(template.group(1)) if template else None, [here(url) for url in urls[:2]]


def _reader(root: Any) -> Any:
    """Reads one file of a source tree as text without secrets; None for a credential file or one outside the tree."""
    from agent_tools.source import is_secret_path
    from agent_tools.types import ToolCallRejected
    from guardrails.secrets import redact

    def read(file: str) -> str | None:
        if is_secret_path(file):
            return None
        try:
            return redact(root.resolve_file(file).read_text(encoding="utf-8", errors="replace")).text
        except (ToolCallRejected, OSError):
            return None
    return read


def _latest_source(project_id: str) -> Any:
    """The newest indexed source of a back end, when that project lets its source go to the model; else the reason as text."""
    from agent_tools.source import resolve_source
    from agent_tools.types import ToolContext
    from infra.remote_consent import remote_source_allowed
    from telemetry.registry import default_registry

    if not remote_source_allowed(project_id):
        return "that project does not allow sending its source to the model"
    revision = default_registry().latest_ready(project_id)
    if not revision:
        return "that project has no indexed revision"
    return resolve_source(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))


def _evidence(project_id: str, back_end: str, request: dict[str, Any], exception: str) -> list[str]:
    """What the back end recorded for the failed request, when that project lets its data go to the model."""
    from infra.remote_consent import remote_source_allowed
    from projects.frontend.request_evidence import as_lines, request_evidence

    if not remote_source_allowed(back_end):
        return []
    found = request_evidence(project_id, method=str(request.get("method")), url=str(request.get("url")), status=int(request.get("status") or 0),
                             at=int(request.get("at") or 0), ms=int(request.get("ms") or 0), exception=exception, only=back_end,
                             trace=str(request.get("trace") or ""))
    return [line for row in found["back_ends"] for line in as_lines(row)]


def _problem(project_id: str, problem: dict[str, Any], latest_source: Any, evidence: Any) -> list[str]:
    """What went wrong on the page, and the back-end code behind it: the method that answers, where it threw, and what
    the back end recorded."""
    from agent_tools.types import ToolCallRejected

    text = lambda value: " ".join(str(value or "").split())  # noqa: E731
    lines = ["", "--- What went wrong, as the page reported it ---", text(problem.get("title"))]
    place, server, handler = (problem.get(key) if isinstance(problem.get(key), dict) else {} for key in ("place", "server", "handler"))
    findings = [text(line)[:500] for line in problem.get("findings") or []][:8] if isinstance(problem.get("findings"), list) else []
    if findings:
        lines += ["The request succeeded. Its answer was compared, by field names and types only, with the fields the code reads and the API contract:",
                  *(f"- {line}" for line in findings), "The code, the back end or the contract can be the wrong side: say which one it is."]
    if place:
        lines.append(f"First place in the project's own code: {text(place.get('file'))} {text(place.get('fn'))}".rstrip())
    if server:
        lines.append(f"The back end reported {text(server.get('exception'))}: {text(server.get('message'))} at {text(server.get('file'))}:{server.get('line') or '?'}")
    if not handler:
        return lines
    lines.append(f"The request is answered by {text(handler.get('handler'))} in project {text(handler.get('project'))}, {text(handler.get('file'))}:{handler.get('line') or 1}")
    request = problem.get("request") if isinstance(problem.get("request"), dict) else None
    if request:
        try:
            recorded = evidence(project_id, str(handler.get("project")), request, str(server.get("exception") or ""))
        except Exception:  # noqa: BLE001 — the question can be answered without it
            logger.warning("The back-end evidence of a problem could not be read", exc_info=True)
            recorded = []
        if recorded:
            lines += ["What the back end recorded for it:", *(f"- {text(line)}" for line in recorded)]
    try:
        root = latest_source(str(handler.get("project")))
    except (ToolCallRejected, OSError, ValueError):
        root = "its source could not be read"
    if isinstance(root, str):
        return [*lines, f"Its source is not shown: {root}."]
    read = _reader(root)
    parts = [(str(handler.get("file")), int(handler.get("line") or 1), MAX_HANDLER_CHARS)]
    # The server names its own absolute path: the longest end of it that is a file of the project is meant.
    names = [name for name in str(server.get("file") or "").replace("\\", "/").split("/") if name]
    ends = ("/".join(names[index:]) for index in range(len(names)))
    thrown = next((end for end in ends if "vendor/" not in end and ".." not in end and read(end) is not None), None) if "/vendor/" not in f"/{'/'.join(names)}" else None
    if thrown:
        parts.append((thrown, int(server.get("line") or 1), MAX_THROWN_CHARS))
    for file, line, limit in parts:
        source = read(file)
        if source:
            lines.append(f"\n--- {handler['project']}: {file} ---\n{_around(source, line, limit)}")
    return lines


def selected_component(project_id: str, revision_id: str | None, selection: dict[str, Any], *,
                       ui_map_loader: Any = None, source_resolver: Any = None, latest_source: Any = None,
                       evidence: Any = None) -> dict[str, str]:
    """``{"name", "file", "text"}`` for the model. ``selection`` holds ``id`` and optionally ``app``, ``element`` and ``problem``."""
    from agent_tools.types import ToolCallRejected, ToolContext

    if ui_map_loader is None:
        from projects.frontend.service import ui_map_for_revision as ui_map_loader
    if source_resolver is None:
        from agent_tools.source import resolve_source as source_resolver
    ui_map = ui_map_loader(project_id, revision_id, str(selection.get("app") or "") or None)
    components = {item["id"]: item for item in ui_map.get("components") or []}
    component = components.get(selection.get("id"))
    if component is None:
        raise ComponentNotFound("The selected component is not in the indexed revision. Select it again.")

    base = str(ui_map.get("app_root") or "")
    place = lambda file: posixpath.join(base, file) if base else file  # noqa: E731
    calls = ui_map.get("http_calls") or []

    def names(ids: Any) -> str:
        found = [f"{components[item]['name']} ({place(components[item]['file'])})" for item in ids if item in components]
        return ", ".join(found[:MAX_NAMES]) + (f" and {len(found) - MAX_NAMES} more" if len(found) > MAX_NAMES else "") or "none"

    routes = [str(route.get("path")) for route in ui_map.get("routes") or [] if route.get("component_id") == component["id"]]
    wanted = list(dict.fromkeys([*(component.get("http_calls") or []), *(component.get("via_imports") or [])]))
    requests = [f"{calls[i]['method']} {calls[i].get('url') or '(address built at run time)'} at {place(calls[i]['file'])}:{calls[i]['line']}"
                for i in wanted if 0 <= i < len(calls)]
    lines = [f"Component: {component['name']}", f"File: {place(component['file'])}:{component.get('line') or 1}",
             f"Framework: {ui_map.get('meta_framework') or ui_map.get('framework')} {ui_map.get('version') or ''}".rstrip()]
    if component.get("selector"):
        lines.append(f"Selector: {component['selector']}")
    element = selection.get("element") if isinstance(selection.get("element"), dict) else {}
    if isinstance(element.get("tag"), str) and _TAG.match(element["tag"]):
        classes = [name for name in element.get("classes") or [] if isinstance(name, str) and _CLASS.match(name)][:12]
        lines.append(f"The user pressed: <{element['tag']}{' class=' + chr(34) + ' '.join(classes) + chr(34) if classes else ''}>")
    lines += [f"Routes that render it: {', '.join(routes[:MAX_NAMES]) or 'none directly'}",
              f"Uses: {names(component.get('uses') or [])}",
              f"Used by: {names(key for key, item in components.items() if component['id'] in (item.get('uses') or []))}",
              f"Requests: {'; '.join(requests[:MAX_REQUESTS]) or 'none'}"
              + (f" and {len(requests) - MAX_REQUESTS} more" if len(requests) > MAX_REQUESTS else "")]

    if isinstance(selection.get("problem"), dict):
        lines += _problem(project_id, selection["problem"], latest_source or _latest_source, evidence or _evidence)

    try:
        root = source_resolver(ToolContext(workflow="chat", project_id=project_id, revision_id=ui_map["revision_id"]))
    except ToolCallRejected:
        return {"name": component["name"], "file": place(component["file"]), "text": "\n".join(lines)}

    read_file = _reader(root)
    read = lambda file: read_file(place(file))  # noqa: E731
    source = read(component["file"])
    parts = [(component["file"], source, int(component.get("line") or 1), MAX_SOURCE_CHARS)]
    if source and ui_map.get("framework") == "angular":
        template, styles = _beside(source, component["file"])
        parts += [(template, read(template), 1, MAX_TEMPLATE_CHARS)] if template else []
        parts += [(style, read(style), 1, MAX_STYLE_CHARS) for style in styles]
    for file, text, line, limit in parts:
        if text:
            lines.append(f"\n--- {place(file)} ---\n{_around(text, line, limit)}")
    return {"name": component["name"], "file": place(component["file"]), "text": "\n".join(lines)}
