"""HTTP routes a back-end project declares, read statically from a revision's source.

Plan: @.archcore/frontend-assist/frontend-developer-assistance.plan.md (Phase 4, task 21).

Used to compare a provider project with its API contract. Two frameworks are
covered: Laravel (``routes/*.php``, through the existing static parser) and
Symfony (``#[Route]`` attributes, ``@Route`` annotations, and YAML route files).
Nothing is executed, so routes registered at run time (packages, loops over
variables) are not seen; the result says which framework was read.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import yaml

MAX_ROUTES = 5000
MAX_PHP_FILES = 4000
_MAX_FILE_BYTES = 1_000_000
_SKIP_DIRS = {"vendor", "node_modules", "var", "storage", "public", "tests", "test", ".git", "migrations"}
ANY_METHOD = "ANY"


def _composer(root: Path) -> dict[str, Any]:
    try:
        data = json.loads((root / "composer.json").read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    return {**(data.get("require") or {}), **(data.get("require-dev") or {})} if isinstance(data, dict) else {}


def find_backend(root: Path) -> tuple[Path, str] | None:
    """The folder that holds a Laravel or Symfony application, and which one it is."""
    candidates = [root, *sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "__")))]
    for base in candidates:
        packages = _composer(base)
        if "laravel/framework" in packages:
            return base, "laravel"
        if any(name.startswith("symfony/") for name in packages):
            return base, "symfony"
    return None


def _join(*parts: str) -> str:
    return "/" + "/".join(part.strip("/") for part in parts if part and part.strip("/"))


# ── Laravel ──────────────────────────────────────────────────────────────────

_API_PREFIX = re.compile(r"apiPrefix\s*:\s*['\"]([^'\"]*)['\"]")


def _laravel_routes(root: Path) -> list[dict[str, Any]]:
    """Routes from the Laravel plugin's PHP facts; the regex reader only when facts are unavailable.

    Facts come from the PHP parser (decision: framework-knowledge-lives-in-plugins-over-language-facts),
    so ``use … as Alias`` imports, group files and ``withRouting`` resolve as Laravel loads them.
    """
    routes = _laravel_routes_from_facts(root)
    return routes if routes is not None else _laravel_routes_from_source(root)


def _laravel_routes_from_facts(root: Path) -> list[dict[str, Any]] | None:
    try:
        from agent.core.facts import facts_for_workspace
        from agent.core.revision import RevisionContext
        from agent.plugins.frameworks.laravel.routes_from_facts import provide_routes

        facts = facts_for_workspace(root)
        if facts is None:
            return None
        records = provide_routes(RevisionContext.from_directory(root), facts)
    except Exception:  # noqa: BLE001 — the source reader below still gives an answer
        return None
    routes = []
    for record in records:
        if record.handler is None and _is_view_or_redirect(root, record):
            continue
        owner, _, method_name = (record.handler or "").partition("::")
        action = (owner if method_name in ("", "__invoke") else f"{owner}@{method_name}") if record.handler else "closure"
        for method in record.methods:
            if method in ("OPTIONS", "HEAD"):
                continue
            routes.append({"method": ANY_METHOD if method == "ANY" else method, "path": record.path or "/",
                           "action": action, "file": record.file, "line": record.line or None,
                           "api": record.file.endswith("routes/api.php") or "api" in record.middleware})
    return routes


def _is_view_or_redirect(root: Path, record: Any) -> bool:
    """``Route::view`` / ``Route::redirect`` serve no handler code, as the source reader skips them."""
    try:
        line = (root / record.file).read_text(encoding="utf-8", errors="replace").splitlines()[record.line - 1]
    except (OSError, IndexError, TypeError):
        return False
    return bool(re.search(r"Route::(view|redirect|permanentRedirect)\s*\(", line))


def _laravel_routes_from_source(root: Path) -> list[dict[str, Any]]:
    from agent.plugins.frameworks.laravel.routes import parse_routes_from_source

    api_prefix = "api"  # Laravel's default for routes/api.php
    try:
        configured = _API_PREFIX.search((root / "bootstrap" / "app.php").read_text(encoding="utf-8", errors="replace"))
        if configured:
            api_prefix = configured.group(1)
    except OSError:
        pass
    routes = []
    directory = root / "routes"
    for path in sorted(directory.glob("*.php")) if directory.is_dir() else []:
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        prefix = api_prefix if path.name == "api.php" else ""
        for route in parse_routes_from_source(source):
            if route["action"].startswith(("view:", "redirect:")) or route["method"] in ("OPTIONS", "HEAD"):
                continue
            routes.append({"method": ANY_METHOD if route["method"] == "ANY" else route["method"],
                           "path": _join(prefix, route["uri"]), "action": route["action"],
                           "file": f"routes/{path.name}", "line": None, "api": path.name == "api.php"})
    return routes


# ── Symfony ──────────────────────────────────────────────────────────────────

_ROUTE_ATTRIBUTE = re.compile(r"#\[\s*(?:[A-Za-z_\\]+\\)?Route\s*\((?P<args>.*?)\)\s*(?:,[^\]]*)?\]", re.DOTALL)
_ROUTE_ANNOTATION = re.compile(r"@(?:[A-Za-z_\\]+\\)?Route\s*\((?P<args>[^)]*)\)")
_METHODS = re.compile(r"""\bmethods\s*[:=]\s*(?:[\[{](?P<many>[^\]}]*)[\]}]|(['"])(?P<one>[A-Za-z]+)\2)""")
_CLASS = re.compile(r"^\s*(?:final\s+|abstract\s+|readonly\s+)*class\s+(\w+)(?:\s+extends\s+\\?(?P<parent>[\w\\]+))?",
                    re.MULTILINE)
_FUNCTION = re.compile(r"function\s+(\w+)\s*\(")
# `protected const API_ID_ROUTE = '/{id<\d+>}';` (PHP 8.3 typed constants too).
_CONSTANT = re.compile(r"""\bconst\s+(?:[A-Za-z_?][\w|?]*\s+)?([A-Z_][A-Z0-9_]*)\s*=\s*(['"])(.*?)\2\s*;""")
# One piece of a path expression: a quoted string or a class constant (`self::X`, `Foo\Bar::X`).
_PATH_TOKEN = re.compile(r"""\s*(?:(['"])(?P<text>.*?)\1|(?P<owner>[\\\w]+)::(?P<const>[A-Z_][A-Z0-9_]*))\s*""", re.DOTALL)
# Symfony inline requirements and defaults inside placeholders: `{id<\d+>}`, `{page?1}`, `{slug<[a-z-]+>?home}`.
_PLACEHOLDER = re.compile(r"\{(\w+)(?:<[^>]*>)?(?:\?[^}]*)?\}")

# class short name -> (its constants, its parent's short name)
Constants = dict[str, tuple[dict[str, str], str | None]]


def _short(name: str | None) -> str | None:
    return name.rsplit("\\", 1)[-1] if name else None


def _class_constants(source: str) -> tuple[str, tuple[dict[str, str], str | None]] | None:
    declared = _CLASS.search(source)
    if not declared:
        return None
    return declared.group(1), ({name: value for name, _quote, value in _CONSTANT.findall(source)},
                               _short(declared.group("parent")))


def _constant(constants: Constants, owner: str, name: str) -> str | None:
    """A class constant's string value, looked up through the parent classes found in the project."""
    seen: set[str] = set()
    current: str | None = owner
    while current and current not in seen:
        seen.add(current)
        values, parent = constants.get(current, ({}, None))
        if name in values:
            return values[name]
        current = parent
    return None


def _path_expression(text: str, class_name: str, parent: str | None, constants: Constants) -> str | None:
    """The value of a route path argument made of strings, class constants and `.`; None when not static."""
    pieces: list[str] = []
    position = 0
    while True:
        token = _PATH_TOKEN.match(text, position)
        if not token:
            return None
        if token.group("const"):
            owner = token.group("owner")
            owner = class_name if owner in ("self", "static") else parent if owner == "parent" else _short(owner)
            value = _constant(constants, owner or "", token.group("const"))
            if value is None:
                return None
            pieces.append(value)
        else:
            pieces.append(token.group("text"))
        position = token.end()
        if position < len(text) and text[position] == ".":
            position += 1
            continue
        return "".join(pieces) if position >= len(text) or text[position] in ",)" else None


def _route_arguments(arguments: str, class_name: str = "", parent: str | None = None,
                     constants: Constants | None = None) -> tuple[str | None, list[str]]:
    """The route's path (None when it is not a static expression) and its methods."""
    constants = constants or {}
    named = re.search(r"\bpath\s*[:=]\s*", arguments)
    if named:
        path = _path_expression(arguments[named.end():], class_name, parent, constants)
    elif re.match(r"\s*(?:\w+\s*[:=])", arguments) and not re.match(r"\s*[\\\w]+::", arguments):
        path = ""          # only named arguments without a path (for example `name:` on a class)
    elif not arguments.strip():
        path = ""
    else:
        path = _path_expression(arguments, class_name, parent, constants)
    methods_match = _METHODS.search(arguments)
    methods: list[str] = []
    if methods_match:
        raw = methods_match.group("many") if methods_match.group("many") is not None else methods_match.group("one")
        methods = [name.upper() for name in re.findall(r"[A-Za-z]+", raw or "")]
    return path, methods or [ANY_METHOD]


def _normalize_placeholders(path: str) -> str:
    return _PLACEHOLDER.sub(r"{\1}", path)


def _symfony_controller_routes(source: str, relative: str, *, import_prefix: str = "",
                               constants: Constants | None = None) -> list[dict[str, Any]]:
    """Routes declared by one controller file. ``import_prefix`` comes from the routing import that loads it."""
    declared = _CLASS.search(source)
    if not declared:
        return []
    class_name, class_at, parent = declared.group(1), declared.start(), _short(declared.group("parent"))
    constants = constants if constants is not None else dict([_class_constants(source)])  # type: ignore[list-item]
    prefix, class_methods = "", None
    routes = []
    for match in sorted([*_ROUTE_ATTRIBUTE.finditer(source), *_ROUTE_ANNOTATION.finditer(source)], key=lambda m: m.start()):
        path, methods = _route_arguments(match.group("args"), class_name, parent, constants)
        if match.start() < class_at:                       # a route on the class is a prefix for its methods
            prefix, class_methods = path or "", None if methods == [ANY_METHOD] else methods
            continue
        if path is None:
            continue                                       # built at run time: its address cannot be known
        function = _FUNCTION.search(source, match.end())
        action = f"{class_name}::{function.group(1)}" if function else class_name
        if methods == [ANY_METHOD] and class_methods:
            methods = class_methods
        line = source.count("\n", 0, match.start()) + 1
        full = _normalize_placeholders(_join(import_prefix, prefix, path))
        routes.extend({"method": method, "path": full, "action": action, "file": relative,
                       "line": line, "api": False} for method in methods)
    return routes


def _import_prefix(value: Any) -> str:
    """A routing import's `prefix`: a string, or one per locale (the first is used)."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return next((item for item in value.values() if isinstance(item, str)), "")
    return ""


def _symfony_yaml_routes(root: Path) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """Routes declared in YAML, and the controller folders that YAML imports with their prefixes.

    An import such as ``resource: {path: ../src/Controller/Landlord/, namespace: …}, type: attribute,
    prefix: /api/landlord`` puts that prefix before every attribute route of the folder's controllers.
    """
    routes = []
    imports: list[tuple[str, str]] = []
    config = root / "config"
    files = [config / "routes.yaml", config / "routes.yml",
             *sorted((config / "routes").glob("*.y*ml") if (config / "routes").is_dir() else [])]
    for path in files:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, yaml.YAMLError):
            continue
        for name, entry in (data or {}).items() if isinstance(data, dict) else []:
            if not isinstance(entry, dict):
                continue
            if "resource" in entry:
                resource = entry["resource"]
                target = resource.get("path") if isinstance(resource, dict) else resource
                if not isinstance(target, str) or target.startswith("@") or "://" in target:
                    continue                               # bundle routes are not in this project's source
                folder = (path.parent / target.rstrip("*")).resolve()
                if folder.suffix == ".php":
                    folder = folder.parent                 # `resource: ../src/Kernel.php` loads src/
                try:
                    relative = folder.relative_to(root.resolve()).as_posix()
                except ValueError:
                    continue
                imports.append((relative.rstrip("/") + "/", _import_prefix(entry.get("prefix"))))
                continue
            if not isinstance(entry.get("path"), str):
                continue
            methods = entry.get("methods") or [ANY_METHOD]
            methods = [methods] if isinstance(methods, str) else methods
            routes.extend({"method": str(method).upper(), "path": _normalize_placeholders(_join(entry["path"])),
                           "action": str(entry.get("controller") or name), "file": path.relative_to(root).as_posix(),
                           "line": None, "api": False} for method in methods)
    return routes, imports


def _prefix_for(relative: str, imports: list[tuple[str, str]]) -> str:
    """The prefix of the most specific routing import whose folder holds the file."""
    matches = [(folder, prefix) for folder, prefix in imports if relative.startswith(folder)]
    return max(matches, key=lambda item: len(item[0]))[1] if matches else ""


def _symfony_routes(root: Path) -> tuple[list[dict[str, Any]], bool]:
    routes, imports = _symfony_yaml_routes(root)
    files_read, truncated = 0, False
    sources: list[tuple[str, str]] = []
    source_root = root / "src" if (root / "src").is_dir() else root
    for directory, dirs, names in os.walk(source_root):
        dirs[:] = sorted(name for name in dirs if name.lower() not in _SKIP_DIRS)
        for name in sorted(names):
            if not name.endswith(".php"):
                continue
            if files_read >= MAX_PHP_FILES:
                truncated = True
                break
            files_read += 1
            path = Path(directory) / name
            try:
                if path.stat().st_size > _MAX_FILE_BYTES:
                    continue
                sources.append((path.relative_to(root).as_posix(), path.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    # Constants and parent links first: a controller's route path may name a constant of its parent class.
    constants: Constants = dict(found for _relative, source in sources if (found := _class_constants(source)))
    for relative, source in sources:
        if "Route" in source:
            routes.extend(_symfony_controller_routes(source, relative, import_prefix=_prefix_for(relative, imports),
                                                     constants=constants))
    return routes, truncated


# ── entry points ─────────────────────────────────────────────────────────────

def backend_routes(root: str | Path) -> dict[str, Any]:
    """``{"framework", "routes", "notes", "root"}`` for the back-end application under ``root``."""
    found = find_backend(Path(root))
    if found is None:
        return {"framework": None, "routes": [],
                "notes": ["No Laravel or Symfony application was found, so the project's routes could not be read."]}
    base, framework = found
    notes: list[str] = []
    if framework == "laravel":
        routes = _laravel_routes(base)
    else:
        routes, truncated = _symfony_routes(base)
        if truncated:
            notes.append(f"Only the first {MAX_PHP_FILES} PHP files were read for routes.")
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for route in routes:
        unique.setdefault((route["method"], route["path"]), route)
    routes = sorted(unique.values(), key=lambda route: (route["path"], route["method"]))[:MAX_ROUTES]
    if not routes:
        notes.append("No routes were found in the project's route files.")
    # ``root`` is the application folder the route files are relative to; code drift reads handlers from it.
    return {"framework": framework, "routes": routes, "notes": notes, "root": str(base)}


class RoutesUnavailable(LookupError):
    """There is no revision source to read routes from; the message is safe to show."""


def routes_for_revision(project_id: str, revision_id: str | None = None, *, registry: Any = None,
                        source_resolver: Any = None) -> dict[str, Any]:
    """Routes of ``revision_id`` (default: the project's newest ready revision)."""
    from agent_tools.types import ToolCallRejected, ToolContext

    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if source_resolver is None:
        from agent_tools.source import resolve_source as source_resolver
    revision = (registry.get_by_revision_id(project_id, revision_id) if revision_id
                else registry.latest_ready(project_id))
    if not revision or revision.get("state") != "ready":
        raise RoutesUnavailable("The project has no indexed revision yet. Index the project first.")
    try:
        source = source_resolver(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
    except ToolCallRejected as exc:
        raise RoutesUnavailable(exc.message) from exc
    return {"project_id": project_id, "revision_id": revision["revision_id"], **backend_routes(source.path)}
