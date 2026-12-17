"""Symfony authorization guards and access rules (capability ``route_authorization``).

Guards come from PHP facts: ``#[IsGranted]`` / ``#[Security]`` attributes and
``@IsGranted`` / ``@Security`` annotations on an action or its class (a class
guard covers every action, emitted with handler ``Class::*``), a
``$this->denyAccessUnlessGranted(...)`` call in the action, or an
``isGranted(...)`` check paired with an access-denied exception.

Access rules come from ``config/packages/security.yaml`` as two layers:
firewalls (layer 0; ``security: false`` is public, any other firewall only
enables authentication and passes the decision on) and ``access_control``
(layer 1; first match wins). ``PUBLIC_ACCESS`` and ``IS_AUTHENTICATED_ANONYMOUSLY``
are public; ``allow_if`` and other roles protect. Rules that also depend on host,
IP, port or a request matcher are marked conditional.
"""

from __future__ import annotations

from typing import Any

from agent.core.facts import PhpFacts, argument, literal_str
from agent.core.knowledge_data import KnowledgeView
from agent.core.records import AccessRuleRecord, GuardRecord
from agent.core.revision import RevisionContext
from agent.plugins.frameworks.symfony.knowledge import lists
from agent.plugins.frameworks.symfony.routes import FRAMEWORK, load_yaml


def _attribute_guards(node: dict[str, Any], facts: PhpFacts, knowledge: KnowledgeView) -> list[tuple[str, int, str]]:
    """``(requirement, line, kind)`` for each guard attribute or annotation on a class or method."""
    attributes = knowledge.mapping("guard_attributes", "label")
    annotation_names = set(attributes.values())
    found = []
    for attribute in node.get("attributes") or []:
        if attribute.get("name") in attributes:
            args = attribute.get("args") or []
            value = argument(args, 0, "attribute") or argument(args, 0, "expression")
            found.append((literal_str(value, facts) or "", int(attribute.get("line") or node["line"]), "attribute"))
    for annotation in node.get("annotations") or []:
        name = str(annotation.get("name", "")).rsplit("\\", 1)[-1]
        if name in annotation_names:
            raw = (annotation.get("args") or "").strip()
            requirement = raw.split('"')[1] if raw.count('"') >= 2 else raw
            found.append((requirement, int(annotation.get("line") or node["line"]), "annotation"))
    return found


def provide_guards(facts: PhpFacts, knowledge: KnowledgeView | None = None) -> list[GuardRecord]:
    knowledge = knowledge or lists()
    public_roles = frozenset(knowledge.values("public_roles"))
    denying_calls, checked_calls = knowledge.values("guard_calls"), knowledge.values("checked_calls")
    denied_calls, denied_exceptions = knowledge.values("access_denied_calls"), knowledge.values("access_denied_exceptions")
    guards: list[GuardRecord] = []
    for cls, file in facts.classes():
        path = str(file.get("path", ""))
        for requirement, line, kind in _attribute_guards(cls, facts, knowledge):
            guards.append(GuardRecord(framework=FRAMEWORK, handler=f"{cls['fqn']}::*", route=None, kind=kind,
                                      requirement=requirement, public=requirement in public_roles,
                                      file=path, line=line))
        for method in cls.get("methods") or []:
            for requirement, line, kind in _attribute_guards(method, facts, knowledge):
                guards.append(GuardRecord(framework=FRAMEWORK, handler=f"{cls['fqn']}::{method['name']}", route=None,
                                          kind=kind, requirement=requirement, public=requirement in public_roles,
                                          file=path, line=line))
    # Calls inside actions: denyAccessUnlessGranted, or isGranted with an access-denied exception.
    by_scope: dict[str, list[dict[str, Any]]] = {}
    paths: dict[str, str] = {}
    for call, file in facts.calls():
        scope = call.get("scope")
        if scope:
            by_scope.setdefault(scope, []).append(call)
            paths[scope] = str(file.get("path", ""))
    for scope, calls in sorted(by_scope.items()):
        denied = any(c.get("name") in denied_calls or str(c.get("class") or "").endswith(denied_exceptions)
                     for c in calls)
        for call in calls:
            name = call.get("name")
            if call.get("kind") != "method" or call.get("receiver") != "this":
                continue
            if name in denying_calls or (name in checked_calls and denied):
                requirement = literal_str(argument(call.get("args") or [], 0), facts) or ""
                guards.append(GuardRecord(framework=FRAMEWORK, handler=scope, route=None, kind="call",
                                          requirement=requirement, public=requirement in public_roles,
                                          file=paths[scope], line=int(call.get("line") or 1)))
    return guards


def _roles(rule: dict[str, Any]) -> tuple[str, ...]:
    roles = rule.get("roles") or rule.get("role") or []
    if isinstance(roles, str):
        roles = [part.strip() for part in roles.split(",")]
    return tuple(str(role) for role in roles if str(role).strip())


def _methods(value: Any) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(str(item).upper() for item in ([value] if isinstance(value, str) else value))


def security_file(context: RevisionContext, knowledge: KnowledgeView | None = None) -> str | None:
    knowledge = knowledge or lists(context)
    return next((name for name in knowledge.values("security_files") if context.exists(name)), None)


def provide_access_rules(context: RevisionContext, knowledge: KnowledgeView | None = None) -> list[AccessRuleRecord]:
    knowledge = knowledge or lists(context)
    public_roles = frozenset(knowledge.values("public_roles"))
    rule_conditions, firewall_conditions = knowledge.values("access_rule_condition_keys"), knowledge.values("firewall_condition_keys")
    name = security_file(context, knowledge)
    data = load_yaml(context.read_text(name, 512_000)) if name else None
    security = data.get("security") if isinstance(data, dict) else None
    if not isinstance(security, dict):
        return []
    text = context.read_text(name, 512_000) or ""
    lines = text.splitlines()

    def line_of(needle: str) -> int:
        return next((index + 1 for index, row in enumerate(lines) if needle in row), 1)

    rules: list[AccessRuleRecord] = []
    firewalls = security.get("firewalls") if isinstance(security.get("firewalls"), dict) else {}
    for order, (firewall, entry) in enumerate(firewalls.items()):
        if not isinstance(entry, dict):
            continue
        public = entry.get("security") is False
        rules.append(AccessRuleRecord(
            framework=FRAMEWORK, order=order, path_pattern=str(entry.get("pattern") or ""),
            methods=_methods(entry.get("methods")), requirements=(), public=public,
            conditional=any(key in entry for key in firewall_conditions), file=name or "",
            line=line_of(f"{firewall}:"), layer=0, passthrough=not public,
            label=f"firewall '{firewall}'" + (" (security: false)" if public else "")))
    for order, rule in enumerate(r for r in security.get("access_control") or [] if isinstance(r, dict)):
        roles = _roles(rule)
        requirements = roles + ((f"allow_if: {rule['allow_if']}",) if rule.get("allow_if") else ())
        public = bool(roles) and set(roles) <= public_roles and not rule.get("allow_if")
        rules.append(AccessRuleRecord(
            framework=FRAMEWORK, order=order, path_pattern=str(rule.get("path") or ""),
            methods=_methods(rule.get("methods")),
            requirements=tuple(r for r in requirements if r not in public_roles), public=public,
            conditional=any(key in rule for key in rule_conditions), file=name or "",
            line=line_of(str(rule.get("path") or "access_control")), layer=1,
            label=f"access_control rule {order + 1}"))
    return rules
