"""Symfony routes from PHP facts and route configuration (capability ``route_analysis``).

Reads ``#[Route]`` attributes and ``@Route`` docblock annotations on controller
classes and actions through the PHP facts export (no PHP is parsed here), joins
them with the ``prefix`` of the YAML ``resource`` entry that loads the
controller's directory, and adds explicit YAML routes. Constants such as
``self::ID_ROUTE`` resolve through parent classes. Each route points at the
handler method's line.
"""

from __future__ import annotations

import posixpath
from typing import Any

import yaml

from agent.core.facts import PhpFacts, argument, literal_str, literal_strings, short_name
from agent.core.knowledge_data import KnowledgeView
from agent.core.records import RouteRecord
from agent.core.revision import RevisionContext
from agent.plugins.frameworks.symfony.knowledge import lists

FRAMEWORK = "symfony"
ANY_METHOD = "ANY"


def join(*parts: str) -> str:
    return "/" + "/".join(part.strip("/") for part in parts if part and part.strip("/"))


def load_yaml(text: str | None) -> Any:
    if not text:
        return None
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return None


def route_documents(context: RevisionContext, knowledge: KnowledgeView | None = None) -> dict[str, Any]:
    """Parsed ``config/routes.yaml`` and ``config/routes/*.yaml`` (top level of that folder)."""
    knowledge = knowledge or lists(context)
    names = [*knowledge.values("route_files"), *sorted(f for f in context.files if f.startswith("config/routes/")
                                   and f.endswith((".yaml", ".yml")) and f.count("/") == 2)]
    return {name: load_yaml(context.read_text(name, 512_000)) for name in names if context.exists(name)}


def _route_config(documents: dict[str, Any], aliases: dict[str, str] | None = None
                  ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(attribute resources, explicit routes)``; ``aliases`` maps a loader resource to its controller folder."""
    aliases = aliases or {}
    resources, routes = [], []
    for relative, data in documents.items():
        if not isinstance(data, dict):
            continue
        directory = posixpath.dirname(relative)
        for name, entry in data.items():
            if str(name).startswith("when@") or not isinstance(entry, dict):
                continue
            if "resource" in entry:
                resource = entry["resource"]
                path = resource.get("path") if isinstance(resource, dict) else resource
                prefix = _prefix(entry.get("prefix"))
                if isinstance(path, str) and path in aliases:
                    resources.append({"path": posixpath.normpath(aliases[path]), "prefix": prefix})
                elif isinstance(path, str) and not path.startswith("@") and "*" not in path:
                    resources.append({"path": posixpath.normpath(posixpath.join(directory, path)), "prefix": prefix})
                continue
            if isinstance(entry.get("path"), str):
                methods = entry.get("methods") or [ANY_METHOD]
                methods = [methods] if isinstance(methods, str) else methods
                routes.append({"methods": tuple(str(m).upper() for m in methods), "path": join(entry["path"]),
                               "controller": str(entry.get("controller") or ""), "name": str(name), "file": relative})
    return resources, routes


def _prefix(value: Any) -> str:
    """A routing import's ``prefix``: a string, or one per locale (the first is used)."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return next((item for item in value.values() if isinstance(item, str)), "")
    return ""


def annotation_arguments(text: str) -> tuple[list[str], dict[str, str | list[str]]]:
    """Doctrine-style annotation arguments (docblock text, not PHP): ``"first", key="value", key={"a", "b"}``.

    Returns ``(positional strings, {key: string or list of strings})``; anything else is skipped.
    """
    positional: list[str] = []
    named: dict[str, str | list[str]] = {}
    i, n = 0, len(text)

    def skip_space(at: int) -> int:
        while at < n and text[at] in " \t\r\n*":
            at += 1
        return at

    def quoted(at: int) -> tuple[str, int]:
        quote, at, out = text[at], at + 1, []
        while at < n and text[at] != quote:
            if text[at] == "\\" and at + 1 < n:
                at += 1
            out.append(text[at])
            at += 1
        return "".join(out), at + 1

    def value(at: int) -> tuple[str | list[str] | None, int]:
        at = skip_space(at)
        if at < n and text[at] in "\"'":
            return quoted(at)
        if at < n and text[at] == "{":
            items: list[str] = []
            at += 1
            while at < n and text[at] != "}":
                if text[at] in "\"'":
                    item, at = quoted(at)
                    items.append(item)
                else:
                    at += 1
            return items, at + 1
        while at < n and text[at] not in ",)":
            at += 1
        return None, at

    while i < n:
        i = skip_space(i)
        if i >= n:
            break
        start = i
        while i < n and (text[i].isalnum() or text[i] == "_"):
            i += 1
        key = text[start:i]
        after = skip_space(i)
        if key and after < n and text[after] in "=:":
            found, i = value(after + 1)
            if found is not None:
                named[key] = found
        else:
            found, i = value(start)
            if isinstance(found, str):
                positional.append(found)
        while i < n and text[i] != ",":
            i += 1
        i += 1
    return positional, named


def _resource_for(relative: str, resources: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The most specific resource whose directory (or file) loads ``relative``."""
    best = None
    for resource in resources:
        target = resource["path"].rstrip("/")
        if relative == target or relative.startswith(target + "/") or target in ("", "."):
            if best is None or len(target) > len(best["path"].rstrip("/")):
                best = resource
    return best


def _route_annotations(items: list[dict[str, Any]], facts: PhpFacts) -> list[dict[str, Any]]:
    """``{path, methods, name}`` for every Route attribute and @Route annotation."""
    found = []
    for attribute in [a for a in items if a.get("kind") == "attribute"]:
        args = attribute.get("args") or []
        raw_path = argument(args, 0, "path")
        path = literal_str(raw_path, facts)
        if path is None and raw_path is not None:
            path = "{unresolved}"  # an expression the facts cannot evaluate; keep the route visible
        found.append({"path": path or "",
                      "methods": tuple(m.upper() for m in literal_strings(argument(args, 99, "methods"), facts)),
                      "name": literal_str(argument(args, 99, "name"), facts)})
    for annotation in [a for a in items if a.get("kind") == "annotation"]:
        positional, named = annotation_arguments(str(annotation.get("args") or ""))
        path = named.get("path")
        methods = named.get("methods") or []
        name = named.get("name")
        found.append({"path": path if isinstance(path, str) else (positional[0] if positional else ""),
                      "methods": tuple(m.upper() for m in ([methods] if isinstance(methods, str) else methods) if m),
                      "name": name if isinstance(name, str) else None})
    return found


def _route_markers(node: dict[str, Any], knowledge: KnowledgeView) -> list[dict[str, Any]]:
    attributes = set(knowledge.values("route_attributes"))
    annotations = knowledge.values("route_annotations")
    marks = [{"kind": "attribute", **a} for a in node.get("attributes") or [] if a.get("name") in attributes]
    marks += [{"kind": "annotation", **a} for a in node.get("annotations") or []
              if a.get("name") in annotations or str(a.get("name", "")).endswith(tuple(f"\\{n}" for n in annotations))]
    return marks


def provide_routes(context: RevisionContext, facts: PhpFacts, knowledge: KnowledgeView | None = None) -> list[RouteRecord]:
    knowledge = knowledge or lists(context)
    resources, yaml_routes = _route_config(route_documents(context, knowledge),
                                           knowledge.mapping("route_resource_aliases", "path"))
    records: dict[tuple, RouteRecord] = {}
    for cls, file in facts.classes():
        path = str(file.get("path", ""))
        if cls.get("kind") != "class" or not path.startswith("src/"):
            continue
        class_routes = _route_annotations(_route_markers(cls, knowledge), facts)
        prefix = class_routes[0]["path"] if class_routes else ""
        class_methods = class_routes[0]["methods"] if class_routes else ()
        group = _resource_for(path, resources)
        if resources and group is None:
            continue  # no route resource loads this file, so Symfony never registers its routes
        for method in cls.get("methods") or []:
            for route in _route_annotations(_route_markers(method, knowledge), facts):
                methods = route["methods"] or class_methods or (ANY_METHOD,)
                record = RouteRecord(framework=FRAMEWORK, methods=tuple(methods),
                                     path=join(group["prefix"] if group else "", prefix, route["path"]),
                                     handler=f"{cls['fqn']}::{method['name']}", file=path,
                                     line=int(method.get("name_line") or method["line"]),
                                     name=route["name"])
                records.setdefault((record.methods, record.path, record.handler), record)
    for route in yaml_routes:
        class_name, _, action = route["controller"].partition("::")
        cls = facts.class_(class_name.lstrip("\\"))
        method = next((m for m in (cls or {}).get("methods") or [] if m.get("name") == action), None)
        file = facts.file_of(class_name.lstrip("\\"))
        record = RouteRecord(framework=FRAMEWORK, methods=route["methods"], path=route["path"],
                             handler=f"{cls['fqn']}::{action}" if cls and action else (route["controller"] or None),
                             file=str(file["path"]) if file and method else route["file"],
                             line=int(method.get("name_line") or method["line"]) if method else 1, name=route["name"])
        records.setdefault((record.methods, record.path, record.handler), record)
    return sorted(records.values(), key=lambda r: (r.path, r.methods, r.handler or ""))


def describe(handler: str | None) -> str:
    owner, _, action = (handler or "").partition("::")
    return f"{short_name(owner)}::{action}" if action else short_name(owner)
