"""Laravel wiring from PHP facts (DI / providers / middleware).

Builds the "how is the app wired" facts:
  * providers         — classes in ``app/Providers`` + registration site
                       (``bootstrap/providers.php`` return array, or
                       config/app.php ``'providers'`` in older apps)
  * provider activity — whether register()/boot() bodies contain real code
  * bindings          — ``$this->app->bind/singleton/scoped(...)`` calls
                       anywhere under app/ (abstract => concrete pairs)
  * middleware        — aliases/groups/global registered in bootstrap/app.php
                       (withMiddleware) or app/Http/Kernel.php (legacy)

Reads the ``php-facts-4`` export only (spec: language-fact-producers, rule 1).
Absence is first-class: an empty provider body is reported as such.

``extract_wiring(facts)`` returns ``{"providers": [{name, file, registered,
register_has_code, boot_has_code}], "provider_count", "registration_site",
"bindings": [{type, abstract, concrete, file}], "middleware": {aliases, groups,
global, source}}``.
"""

from __future__ import annotations

from typing import Any

from agent.core.facts import PhpFacts, argument, literal_items, literal_str, short_name

PROVIDERS_DIR = "app/Providers/"
BOOTSTRAP_PROVIDERS = "bootstrap/providers.php"
LEGACY_CONFIG = "config/app.php"
KERNEL = "app/Http/Kernel.php"
_BIND_METHODS = {"bind", "singleton", "scoped", "instance", "bindIf"}
_MIDDLEWARE_METHODS = {"alias", "group", "use", "append", "prepend"}


def _class_values(value: Any) -> list[str]:
    return [item["class"] for _key, item in literal_items(value) if isinstance(item, dict) and isinstance(item.get("class"), str)]


def _method_has_code(facts: PhpFacts, file: dict[str, Any], cls: dict[str, Any], name: str) -> bool:
    """True when ``name()`` holds statements beyond comments.

    The export counts a comment-only body as one statement (the parser's no-op
    node), so a single statement counts as code only when the method calls,
    creates or throws something.
    """
    method = next((m for m in cls.get("methods") or [] if m.get("name") == name), None)
    if method is None:
        return False
    statements = int(method.get("statements") or 0)
    if statements >= 2:
        return True
    if statements == 0:
        return False
    scope = f"{cls.get('fqn')}::{name}"
    return any(c.get("scope") == scope for c in file.get("calls") or []) or any(
        t.get("scope") == scope for t in file.get("throws") or [])


def _registered_providers(facts: PhpFacts) -> tuple[list[str], str | None]:
    """Provider classes and where they are registered (Laravel 11+ first, then legacy config)."""
    bootstrap = facts.file(BOOTSTRAP_PROVIDERS)
    if bootstrap is not None:
        classes = _class_values(bootstrap.get("returns"))
        if classes:
            return classes, BOOTSTRAP_PROVIDERS
    legacy = facts.file(LEGACY_CONFIG)
    if bootstrap is None and legacy is not None:
        listed = next((value for key, value in literal_items(legacy.get("returns")) if key == "providers"), None)
        classes = _class_values(listed)
        # ServiceProvider::defaultProviders()->merge([...])->toArray()
        for call in legacy.get("calls") or []:
            for step in call.get("chain") or []:
                if step.get("name") == "merge":
                    classes += _class_values(argument(step.get("args") or [], 0))
        if classes:
            return classes, LEGACY_CONFIG
    return [], None


def parse_providers(facts: PhpFacts) -> dict[str, Any]:
    """Providers under ``app/Providers`` and which register/boot bodies carry real code."""
    registered, site = _registered_providers(facts)
    registered_names = {short_name(p) for p in registered}
    providers: list[dict[str, Any]] = []
    for file in sorted(facts.files(), key=lambda f: str(f.get("path") or "")):
        path = str(file.get("path") or "")
        if not path.startswith(PROVIDERS_DIR) or not path.endswith(".php"):
            continue
        cls = next((c for c in file.get("classes") or [] if c.get("kind") == "class" and not c.get("anonymous")), None)
        name = cls["name"] if cls else path.rsplit("/", 1)[-1][:-4]
        providers.append({
            "name": name,
            "file": path,
            "registered": name in registered_names,
            "register_has_code": bool(cls) and _method_has_code(facts, file, cls, "register"),
            "boot_has_code": bool(cls) and _method_has_code(facts, file, cls, "boot"),
        })
    return {"providers": providers, "provider_count": len(providers), "registration_site": site}


def _abstract_name(value: Any) -> str | None:
    if isinstance(value, dict) and isinstance(value.get("class"), str):
        return value["class"]
    text = literal_str(value)
    if text is not None:
        return text
    return value.get("expr") if isinstance(value, dict) and isinstance(value.get("expr"), str) else None


def parse_bindings(facts: PhpFacts, directory: str = "app/") -> list[dict[str, Any]]:
    """``$this->app->bind/singleton/scoped/instance/bindIf(...)`` calls under ``app/``."""
    out: list[dict[str, Any]] = []
    for file in sorted(facts.files(), key=lambda f: str(f.get("path") or "")):
        path = str(file.get("path") or "")
        if not path.startswith(directory):
            continue
        calls = file.get("calls") or []
        for call in calls:
            if call.get("kind") != "method" or call.get("receiver") != "prop:app" or call.get("name") not in _BIND_METHODS:
                continue
            args = call.get("args") or []
            abstract = _abstract_name(argument(args, 0))
            concrete_value = argument(args, 1)
            if abstract is None or concrete_value is None:
                continue
            if isinstance(concrete_value, dict) and concrete_value.get("closure"):
                # closure — surface the class it creates when there is one
                created = next((c.get("class") for c in calls if c.get("parent") == call.get("id")
                                and c.get("kind") == "new" and isinstance(c.get("class"), str)), None)
                concrete = created or "closure"
            else:
                concrete = _abstract_name(concrete_value)
            if not concrete:
                continue
            out.append({"type": call["name"], "abstract": abstract, "concrete": concrete, "file": path})
    return out


def _mw_entries(value: Any) -> dict[str, str]:
    """``['name' => Class::class, ...]``, a list of classes or names, or one class or name."""
    entries: dict[str, str] = {}
    items = literal_items(value)
    for key, item in items:
        target = _abstract_name(item)
        if isinstance(key, str) and target:
            entries[key] = target.lstrip("\\")
    if entries:
        return entries
    for _key, item in items or [(None, value)]:
        target = _abstract_name(item)
        if target:
            entries[target.lstrip("\\")] = target.lstrip("\\")
    return entries


def parse_middleware(facts: PhpFacts) -> dict[str, Any]:
    """Middleware registration from bootstrap/app.php (L11) or app/Http/Kernel.php (legacy)."""
    result: dict[str, Any] = {"aliases": {}, "groups": {}, "global": [], "source": None}
    aliases: dict[str, str] = {}
    groups: dict[str, dict[str, str]] = {}
    globals_: list[str] = []
    from agent.plugins.frameworks.laravel.knowledge import lists

    bootstrap_path = next((path for path in lists().values("bootstrap_files") if facts.file(path)), None)
    bootstrap = facts.file(bootstrap_path) or {} if bootstrap_path else {}
    for call in sorted(bootstrap.get("calls") or [], key=lambda c: c.get("id") or 0):
        name = call.get("name")
        if call.get("kind") != "method" or name not in _MIDDLEWARE_METHODS:
            continue
        args = call.get("args") or []
        if name == "alias":
            aliases.update(_mw_entries(argument(args, 0)))
        elif name == "group":
            group = literal_str(argument(args, 0))
            if group:
                groups[group] = _mw_entries(argument(args, 1))
        else:
            for arg in args:
                globals_.extend(_mw_entries(arg.get("value")).keys())
    if aliases or groups or globals_:
        result.update({"aliases": aliases, "groups": groups, "global": globals_, "source": bootstrap_path})
        return result
    kernel = next((c for c in (facts.file(KERNEL) or {}).get("classes") or [] if c.get("kind") == "class"), None)
    properties = {str(p.get("name")): p.get("default") for p in (kernel or {}).get("properties") or []}
    if "$middlewareAliases" in properties or "$middlewareGroups" in properties:
        result["source"] = KERNEL
        if "$middlewareAliases" in properties:
            result["aliases"] = _mw_entries(properties["$middlewareAliases"])
        if "$middlewareGroups" in properties:
            result["groups"] = {key: _mw_entries(value) for key, value in literal_items(properties["$middlewareGroups"])
                                if isinstance(key, str)}
    return result


def extract_wiring(facts: PhpFacts) -> dict[str, Any]:
    """Aggregate wiring facts for one framework root (facts paths are relative to it)."""
    providers = parse_providers(facts)
    return {
        "providers": providers["providers"],
        "provider_count": providers["provider_count"],
        "registration_site": providers["registration_site"],
        "bindings": parse_bindings(facts),
        "middleware": parse_middleware(facts),
    }
