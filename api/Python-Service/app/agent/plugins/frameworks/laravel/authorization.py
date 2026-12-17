"""Laravel authorization guards (capability ``route_authorization``).

Decision: framework-knowledge-lives-in-plugins-over-language-facts. Everything is read
from PHP facts; no PHP is parsed here.

Guards:

* **Route middleware** (``kind="middleware"``, keyed ``"METHOD /path"``): a middleware
  name resolves through project aliases (``bootstrap/app.php`` ``$middleware->alias()``
  or ``app/Http/Kernel.php`` ``$middlewareAliases`` / ``$routeMiddleware``), Laravel's
  default aliases and middleware groups to a class. A class protects when it is (or
  extends) a known authentication or authorization middleware (``auth``, ``can``,
  ``auth.basic``, ``verified``, ``signed``, ``password.confirm``, Sanctum abilities,
  spatie/laravel-permission), or when its ``handle()`` denies with 401/403
  (``abort(403)``, ``response()->json(..., 401)``, an authorization exception) or
  calls the ``Gate``. ``guest`` explicitly allows anonymous access.
* **Controller middleware** (``kind="middleware"``, on the handler): ``$this->middleware(...)``
  in a constructor (with ``->only()`` / ``->except()``) and ``new Middleware(...)`` in a
  ``HasMiddleware::middleware()`` method.
* **Calls in the action** (``kind="call"``): ``$this->authorize*()``, ``Gate::authorize()``,
  ``Gate::allows/denies/check()`` paired with a denial, ``abort(401|403)`` or
  ``abort_if/abort_unless(..., 401|403)``, and ``$this->authorizeResource()`` in a
  constructor for the resource actions.

Laravel has no path-pattern access rules, so no ``AccessRuleRecord`` is produced.
Not seen: Form Request ``authorize()`` methods, policies applied only through model
binding, and middleware returned as plain strings from ``HasMiddleware::middleware()``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from agent.core.facts import PhpFacts, argument, literal_items, literal_str, literal_strings
from agent.core.knowledge_data import KnowledgeView
from agent.core.records import GuardRecord, RouteRecord
from agent.plugins.frameworks.laravel.knowledge import lists
from agent.plugins.frameworks.laravel.routes_from_facts import FRAMEWORK

@dataclass(frozen=True)
class _Names:
    """The knowledge.yml lists this module reads, at the revision's installed Laravel version."""

    aliases: dict[str, str]
    protecting: frozenset[str]
    public: frozenset[str]
    groups: tuple[str, ...]
    bootstrap_files: tuple[str, ...]
    kernel_classes: tuple[str, ...]
    kernel_alias_properties: tuple[str, ...]
    kernel_group_properties: tuple[str, ...]
    denial_statuses: frozenset[int]
    denial_exceptions: tuple[str, ...]
    denial_functions: tuple[str, ...]
    authorize_methods: tuple[str, ...]
    gate_classes: frozenset[str]
    gate_authorize_methods: tuple[str, ...]
    gate_check_methods: tuple[str, ...]
    resource_actions: tuple[str, ...]
    controller_middleware: frozenset[str]

    @classmethod
    def of(cls, knowledge: KnowledgeView) -> "_Names":
        values = knowledge.values
        return cls(
            aliases=knowledge.mapping("middleware_aliases", "class"), protecting=frozenset(values("protecting_middleware")),
            public=frozenset(values("public_middleware")), groups=values("default_middleware_groups"),
            bootstrap_files=values("bootstrap_files"), kernel_classes=values("kernel_classes"),
            kernel_alias_properties=values("kernel_alias_properties"),
            kernel_group_properties=values("kernel_group_properties"),
            denial_statuses=frozenset(int(v) for v in values("denial_statuses")),
            denial_exceptions=values("denial_exceptions"), denial_functions=values("denial_functions"),
            authorize_methods=values("authorize_methods"), gate_classes=frozenset(values("gate_classes")),
            gate_authorize_methods=values("gate_authorize_methods"), gate_check_methods=values("gate_check_methods"),
            resource_actions=values("resource_routes"),
            controller_middleware=frozenset(values("controller_middleware_classes")))


def _steps(call: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"name": call.get("name"), "args": call.get("args") or []}, *(call.get("chain") or [])]


def _status(value: Any, names: _Names) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value in names.denial_statuses


def _denies(call: dict[str, Any], names: _Names) -> bool:
    """``abort(403)``, ``abort_if(..., 401)``, ``response()->json(..., 403)`` or ``new AuthorizationException``."""
    if call.get("kind") == "new":
        return str(call.get("class") or "").endswith(names.denial_exceptions)
    name = call.get("name")
    if call.get("kind") == "function" and name in names.denial_functions:
        return any(_status(arg.get("value"), names) for step in _steps(call) for arg in step["args"])
    return False


def _authorizes(call: dict[str, Any], names: _Names) -> str | None:
    """The requirement of an authorization call that stops the request by itself, else None."""
    name = call.get("name") or ""
    first = literal_str(argument(call.get("args") or [], 0)) or ""
    if call.get("kind") == "method" and call.get("receiver") == "this" and name in names.authorize_methods:
        return f"authorize('{first}')" if first else "authorize()"
    if call.get("kind") == "static" and call.get("class") in names.gate_classes and name in names.gate_authorize_methods:
        return f"Gate::authorize('{first}')" if first else "Gate::authorize()"
    return None


def _gate_check(call: dict[str, Any], names: _Names) -> str | None:
    if call.get("kind") == "static" and call.get("class") in names.gate_classes and call.get("name") in names.gate_check_methods:
        return f"Gate::{call['name']}('{literal_str(argument(call.get('args') or [], 0)) or ''}')"
    return None


class MiddlewareResolver:
    """Resolve middleware names to classes and decide whether each protects a route."""

    def __init__(self, facts: PhpFacts, names: _Names | None = None) -> None:
        self.facts = facts
        self.names = names or _Names.of(lists())
        self.aliases = dict(self.names.aliases)
        self.groups: dict[str, list[str]] = {group: [] for group in self.names.groups}
        self._read_bootstrap()
        self._read_kernel()
        self._verdicts: dict[str, bool | None] = {}

    def _read_bootstrap(self) -> None:
        for path in self.names.bootstrap_files:
            self._read_bootstrap_file(path)

    def _read_bootstrap_file(self, path: str) -> None:
        for call, _file in self.facts.calls(path):
            if call.get("kind") != "method" or call.get("receiver") != "var:middleware":
                continue
            args, name = call.get("args") or [], call.get("name")
            if name == "alias":
                for key, value in literal_items(argument(args, 0, "aliases")):
                    alias, target = literal_str(key), literal_str(value, self.facts)
                    if alias and target:
                        self.aliases[alias] = target.lstrip("\\")
            elif name in self.names.groups:
                for key in ("append", "prepend"):
                    self.groups[name] += [m.lstrip("\\") for m in literal_strings(argument(args, 99, key), self.facts)]
            elif name in ("group", "appendToGroup", "prependToGroup"):
                group = literal_str(argument(args, 0, "group"))
                if group:
                    self.groups.setdefault(group, []).extend(
                        m.lstrip("\\") for m in literal_strings(argument(args, 1, "middleware"), self.facts))

    def _read_kernel(self) -> None:
        for kernel_class in self.names.kernel_classes:
            self._read_kernel_class(kernel_class)

    def _read_kernel_class(self, kernel_class: str) -> None:
        kernel = self.facts.class_(kernel_class)
        for prop in (kernel or {}).get("properties") or []:
            if prop.get("name") in self.names.kernel_alias_properties:
                for key, value in literal_items(prop.get("default")):
                    alias, target = literal_str(key), literal_str(value, self.facts)
                    if alias and target:
                        self.aliases.setdefault(alias, target.lstrip("\\"))
            elif prop.get("name") in self.names.kernel_group_properties:
                for key, value in literal_items(prop.get("default")):
                    if literal_str(key):
                        self.groups[literal_str(key)] = [m.lstrip("\\") for m in literal_strings(value, self.facts)]

    def verdict(self, middleware: str, seen: frozenset[str] = frozenset()) -> bool | None:
        """True when it protects, False when it explicitly allows anonymous access, None when neither."""
        base = middleware.split(":", 1)[0].lstrip("\\")
        if base in seen:
            return None
        if base in self.groups:
            verdicts = [self.verdict(member, seen | {base}) for member in self.groups[base]]
            return True if True in verdicts else (False if False in verdicts else None)
        cls = self.aliases.get(base, base)
        if cls not in self._verdicts:
            self._verdicts[cls] = self._class_verdict(cls)
        return self._verdicts[cls]

    def _class_verdict(self, cls: str) -> bool | None:
        lineage = {cls, *self.facts.ancestors(cls)}
        if lineage & self.names.public:
            return False
        if lineage & self.names.protecting:
            return True
        names = self.names
        for owner in lineage:
            for call, _file in self._calls_in(f"{owner}::handle"):
                if _denies(call, names) or _authorizes(call, names) or _gate_check(call, names):
                    return True
        return None

    def _calls_in(self, scope: str) -> Iterable[tuple[dict[str, Any], dict[str, Any]]]:
        file = self.facts.file_of(scope.partition("::")[0])
        if file is None:
            return []
        return [(call, file) for call, file in self.facts.calls(str(file.get("path"))) if call.get("scope") == scope]


def _route_guards(routes: list[RouteRecord], resolver: MiddlewareResolver) -> list[GuardRecord]:
    guards = []
    for route in routes:
        for middleware in route.middleware:
            verdict = resolver.verdict(middleware)
            if verdict is None:
                continue
            for method in route.methods:
                guards.append(GuardRecord(framework=FRAMEWORK, handler=None, route=f"{method} {route.path}",
                                          kind="middleware", requirement=middleware, public=verdict is False,
                                          file=route.file, line=route.line))
    return guards


def _controller_guards(facts: PhpFacts, resolver: MiddlewareResolver) -> list[GuardRecord]:
    names = resolver.names
    guards: list[GuardRecord] = []
    by_scope: dict[str, list[dict[str, Any]]] = {}
    paths: dict[str, str] = {}
    for call, file in facts.calls():
        scope = call.get("scope")
        if scope and "::" in scope:
            by_scope.setdefault(scope, []).append(call)
            paths[scope] = str(file.get("path", ""))

    def actions(owner: str) -> list[str]:
        cls = facts.class_(owner) or {}
        return [m["name"] for m in cls.get("methods") or []
                if m.get("visibility", "public") == "public" and not str(m.get("name", "")).startswith("__")]

    def add(owner: str, names: list[str] | None, kind: str, requirement: str, public: bool, scope: str, line: int) -> None:
        for name in (names if names is not None else ["*"]):
            guards.append(GuardRecord(framework=FRAMEWORK, handler=f"{owner}::{name}", route=None, kind=kind,
                                      requirement=requirement, public=public, file=paths[scope], line=line))

    for scope, calls in sorted(by_scope.items()):
        owner, _, method = scope.partition("::")
        denial = any(_denies(call, names) for call in calls)
        for call in calls:
            line = int(call.get("line") or 1)
            steps = _steps(call)
            limits = {step["name"]: list(literal_strings(argument(step["args"], 0), facts)) for step in steps[1:]
                      if step.get("name") in ("only", "except")}
            if method == "__construct" and call.get("kind") == "method" and call.get("receiver") == "this":
                if call.get("name") == "middleware":
                    for middleware in literal_strings(argument(call.get("args") or [], 0), facts):
                        verdict = resolver.verdict(middleware)
                        if verdict is None:
                            continue
                        selected = limits.get("only")
                        if "except" in limits:
                            selected = [a for a in actions(owner) if a not in limits["except"]]
                        add(owner, selected, "middleware", middleware, verdict is False, scope, line)
                    continue
                if call.get("name") == "authorizeResource":
                    model = literal_str(argument(call.get("args") or [], 0), facts) or ""
                    covered = [a for a in actions(owner) if a in names.resource_actions]
                    add(owner, covered, "call", f"authorizeResource({model.rsplit(chr(92), 1)[-1]})", False, scope, line)
                    continue
            if method == "middleware" and call.get("kind") == "new" and call.get("class") in names.controller_middleware:
                args = call.get("args") or []
                only = literal_strings(argument(args, 1, "only"), facts) or None
                excluded = literal_strings(argument(args, 2, "except"), facts)
                selected = [a for a in actions(owner) if a not in excluded] if excluded else only
                for middleware in literal_strings(argument(args, 0, "middleware"), facts):
                    verdict = resolver.verdict(middleware)
                    if verdict is not None:
                        add(owner, selected, "middleware", middleware, verdict is False, scope, line)
                continue
            requirement = _authorizes(call, names) or (_gate_check(call, names) if denial else None)
            if requirement is None and _denies(call, names) and call.get("kind") == "function" and call.get("name") != "response":
                status = next((a.get("value") for a in call.get("args") or [] if _status(a.get("value"), names)), "")
                requirement = f"{call['name']}({status})"
            if requirement:
                add(owner, [method], "call", requirement, False, scope, line)
    return guards


def provide_guards(facts: PhpFacts, routes: list[RouteRecord], knowledge: KnowledgeView | None = None) -> list[GuardRecord]:
    resolver = MiddlewareResolver(facts, _Names.of(knowledge or lists()))
    return [*_route_guards(routes, resolver), *_controller_guards(facts, resolver)]
