"""Plugin knowledge data, ``knowledge.yml`` (spec: framework-version-support, rule 1, F1-F2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.core.capability import Capability
from agent.core.knowledge_data import KnowledgeDataError, load_plugin_knowledge
from agent.core.registry import PluginRegistry
from agent.core.revision import RevisionContext
from agent.core.types import DetectionResult, RuntimeInspection
from agent.plugins import register_builtins

VALID = """
schema: plugin-knowledge-1
framework: symfony
packages:
  - name: symfony/framework-bundle
    supported: ">=6.4 <8.0"
  - name: symfony/http-kernel
    supported: null
  - name: symfony/symfony
    supported: ">=six"
"""


class _Plugin:
    language = "php"

    def __init__(self, name, knowledge_file=None, capabilities=(Capability.ROUTE_AUTHORIZATION,)):
        self.name = name
        self.capabilities = tuple(capabilities)
        if knowledge_file is not None:
            self.knowledge_file = knowledge_file

    def detect(self, project):
        return DetectionResult(name=self.name, confidence=0.9)

    def analyze(self, workspace):
        raise NotImplementedError

    def inspect_runtime(self, runtime):
        return RuntimeInspection(name=self.name, version=None, capabilities=self.capabilities, detail="")

    def get_tools(self):
        return []

    def get_validators(self):
        return []

    def provide(self, capability, context):
        return []


def test_load_validate_and_failed_gap_reads_packages_and_ranges(tmp_path):
    (tmp_path / "knowledge.yml").write_text(VALID)
    knowledge = load_plugin_knowledge(tmp_path)
    assert knowledge.subject == "symfony"
    assert knowledge.package_names == ("symfony/framework-bundle", "symfony/http-kernel", "symfony/symfony")
    assert knowledge.supported("symfony/framework-bundle").contains("7.2.0")
    assert knowledge.supported("symfony/http-kernel") is None                     # no line verified yet
    bad = knowledge.package("symfony/symfony")
    assert bad.supported is None and "unparsable supported range" in bad.error  # F2: kept and named
    assert knowledge.supported("doctrine/orm") is None


@pytest.mark.parametrize("text, reason", [
    ("- a list", "not a mapping"),
    ("schema: plugin-knowledge-0\nframework: x\npackages: [{name: a, supported: '>=1.0'}]", "expected 'plugin-knowledge-1'"),
    ("schema: plugin-knowledge-1\npackages: [{name: a, supported: '>=1.0'}]", "names no framework"),
    ("schema: plugin-knowledge-1\nframework: x\npackages: []", "lists no packages"),
    ("schema: plugin-knowledge-1\nframework: x\npackages: [{name: a}]", "needs a name and a supported range"),
    ("schema: plugin-knowledge-1\nframework: x\npackages: [{name: a, supported: '1', extra: 1}]", "unknown keys"),
    ("schema: plugin-knowledge-1\nframework: x\nextra: 1\npackages: [{name: a, supported: '1'}]", "unknown keys: extra"),
    ("schema: [unclosed", "unreadable"),
])
def test_load_validate_and_failed_gap_rejects_invalid_files(tmp_path, text, reason):
    (tmp_path / "knowledge.yml").write_text(text)
    with pytest.raises(KnowledgeDataError, match=reason):
        load_plugin_knowledge(tmp_path)


def test_load_validate_and_failed_gap_missing_file(tmp_path):
    with pytest.raises(KnowledgeDataError, match="missing"):
        load_plugin_knowledge(tmp_path)


def test_load_validate_and_failed_gap_every_builtin_file_is_valid():
    registry = PluginRegistry()
    register_builtins(registry)
    declared = {name: plugin for name, plugin in registry.frameworks.items() if getattr(plugin, "knowledge_file", None)}
    assert {"laravel", "symfony", "vue", "react", "angular"} <= set(declared)
    for name in declared:
        knowledge = registry.knowledge(name)
        assert knowledge is not None, name
        assert knowledge.subject == name
        assert all(package.error is None for package in knowledge.packages), name
    assert registry.knowledge("symfony").package_names[0] == "symfony/framework-bundle"
    assert "doctrine/orm" not in registry.knowledge("symfony").package_names


def test_load_validate_and_failed_gap_invalid_file_keeps_plugin_and_fails_capabilities(tmp_path):
    (tmp_path / "broken.yml").write_text("schema: nope")
    registry = PluginRegistry()
    registry.register_framework(_Plugin("broken", knowledge_file=str(tmp_path / "broken.yml")))
    registry.register_framework(_Plugin("plain"))                  # declares no knowledge: unchanged behavior
    assert "broken" in registry.frameworks                          # startup does not fail
    assert registry.knowledge("broken") is None and registry.knowledge("plain") is None

    collection = registry.collect(Capability.ROUTE_AUTHORIZATION, RevisionContext(root=tmp_path, files=()))
    assert collection.detected == ["broken", "plain"]
    assert collection.providers == ["plain"]
    [gap] = collection.gaps
    assert gap["framework"] == "broken" and gap["kind"] == "failed"
    assert "knowledge data could not be loaded" in gap["reason"] and "plugin-knowledge-1" in gap["reason"]
    assert collection.status == "partial"


def test_load_validate_and_failed_gap_missing_file_is_a_failed_gap(tmp_path):
    registry = PluginRegistry()
    registry.register_framework(_Plugin("gone", knowledge_file=str(Path(tmp_path) / "absent.yml")))
    collection = registry.collect(Capability.ROUTE_AUTHORIZATION, RevisionContext(root=tmp_path, files=()))
    assert [gap["kind"] for gap in collection.gaps] == ["failed"]
    assert "missing" in collection.gaps[0]["reason"]
    assert collection.status == "unavailable"


# -- rules 13-14: list entries by version --------------------------------------------------------------

LISTS = VALID + """
lists:
  guard_attributes:
    - value: Symfony\\Component\\Security\\Http\\Attribute\\IsGranted
      label: IsGranted
    - value: Sensio\\Bundle\\FrameworkExtraBundle\\Configuration\\IsGranted
      label: IsGranted
      versions: "<7.0"
  security_files:
    - value: config/packages/security.yaml
  topics:
    - value: test
      paths: [testing.rst, testing/index.rst]
"""


def test_entries_by_version(tmp_path):
    (tmp_path / "knowledge.yml").write_text(LISTS)
    knowledge = load_plugin_knowledge(tmp_path)
    sensio = "Sensio\\Bundle\\FrameworkExtraBundle\\Configuration\\IsGranted"
    assert sensio in knowledge.values("guard_attributes", "6.4.3")
    assert sensio not in knowledge.values("guard_attributes", "7.1.0")                 # rule 13
    assert sensio in knowledge.values("guard_attributes", None)                         # rule 14: unknown → every entry
    assert sensio in knowledge.values("guard_attributes", "dev-main")
    assert knowledge.values("security_files", "7.1.0") == ("config/packages/security.yaml",)   # no range: always
    assert knowledge.entries("guard_attributes", "7.1.0") == [
        {"value": "Symfony\\Component\\Security\\Http\\Attribute\\IsGranted", "label": "IsGranted"}]
    assert knowledge.entries("topics")[0]["paths"] == ("testing.rst", "testing/index.rst")
    view = knowledge.at("7.1.0")
    assert view.mapping("guard_attributes", "label") == {"Symfony\\Component\\Security\\Http\\Attribute\\IsGranted": "IsGranted"}
    with pytest.raises(KeyError, match="defines no list 'route_files'"):
        view.values("route_files")


@pytest.mark.parametrize("lists, reason", [
    ("lists: [a]", "lists is not a mapping"),
    ("lists:\n  a: b", "list a is not a list"),
    ("lists:\n  a: [b]", "every entry of a needs a value"),
    ("lists:\n  a: [{value: b, versions: '>=seven'}]", "invalid range"),
])
def test_entries_by_version_rejects_invalid_lists(tmp_path, lists, reason):
    (tmp_path / "knowledge.yml").write_text(VALID + lists)
    with pytest.raises(KnowledgeDataError, match=reason):
        load_plugin_knowledge(tmp_path)


# -- rule 12: no plugin holds a list its knowledge.yml defines -------------------------------------------

import ast

from agent.core.knowledge_data import load_plugin_knowledge as _load

PLUGINS = Path(__file__).resolve().parents[1] / "agent" / "plugins" / "frameworks"


def _module_constants(path: Path) -> list[tuple[str, set[str]]]:
    """``(name, string literals)`` of every module-level assignment in a plugin module."""
    found = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        value = getattr(node, "value", None)
        if value is None:
            continue
        strings = {n.value for n in ast.walk(value) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        for target in targets:
            if isinstance(target, ast.Name) and strings:
                found.append((target.id, strings))
    return found


@pytest.mark.parametrize("framework", ["symfony", "laravel"])
def test_no_list_constants_in_plugins(framework):
    """A module constant repeating a list (all of a list's values, or a single-value list exactly) fails."""
    folder = PLUGINS / framework
    knowledge = _load(folder)
    lists = {name: {str(v) for v in knowledge.values(name) if isinstance(v, str)} for name in knowledge.lists}
    lists = {name: values for name, values in lists.items() if values}
    assert lists, f"{framework} knowledge.yml defines no lists"
    offenders = []
    for module in sorted(folder.glob("*.py")):
        for constant, strings in _module_constants(module):
            for name, values in lists.items():
                if values == strings or (len(values) > 1 and values <= strings):
                    offenders.append(f"{module.name}:{constant} repeats list {name}")
    assert offenders == []


# -- T12: version-scoped entries of the built-in files, each on both sides of its range ------------------

SENSIO = "Sensio\\Bundle\\FrameworkExtraBundle\\Configuration\\"


@pytest.mark.parametrize("list_name, value, inside, outside", [
    ("route_attributes", SENSIO + "Route", "6.4.3", "7.0.0"),
    ("guard_attributes", SENSIO + "IsGranted", "6.4.3", "7.0.0"),
    ("guard_attributes", SENSIO + "Security", "6.4.3", "7.0.0"),
    ("route_attributes", "Symfony\\Component\\Routing\\Annotation\\Route", "7.4.0", "8.0.0"),
    ("public_roles", "IS_AUTHENTICATED_ANONYMOUSLY", "5.4.40", "6.0.0"),
    ("password_hasher_sections", "encoders", "5.4.40", "6.0.0"),
    ("route_resource_aliases", "routing.controllers", "7.4.0", "7.3.9"),
])
def test_entries_by_version_symfony_scoped_entries(list_name, value, inside, outside):
    knowledge = load_plugin_knowledge(PLUGINS / "symfony")
    assert value in knowledge.values(list_name, inside)
    assert value not in knowledge.values(list_name, outside)
    assert value in knowledge.values(list_name, None)          # unknown version: every entry


def test_entries_by_version_symfony_unscoped_entries_stay():
    knowledge = load_plugin_knowledge(PLUGINS / "symfony")
    for version in ("5.4.0", "6.4.0", "7.2.0", "8.0.0"):
        assert "Symfony\\Component\\Security\\Http\\Attribute\\IsGranted" in knowledge.values("guard_attributes", version)
        assert "PUBLIC_ACCESS" in knowledge.values("public_roles", version)
        assert "password_hashers" in knowledge.values("password_hasher_sections", version)


def test_entries_by_version_anonymous_role_is_public_only_before_symfony_6(tmp_path):
    from agent.plugins.frameworks.symfony.authorization import provide_access_rules

    security = tmp_path / "config" / "packages" / "security.yaml"
    security.parent.mkdir(parents=True)
    security.write_text("security:\n  access_control:\n    - { path: ^/login, roles: IS_AUTHENTICATED_ANONYMOUSLY }\n")
    context = RevisionContext(root=tmp_path, files=("config/packages/security.yaml",))
    knowledge = load_plugin_knowledge(PLUGINS / "symfony")
    [old] = provide_access_rules(context, knowledge.at("5.4.40"))
    [new] = provide_access_rules(context, knowledge.at("6.3.5"))
    assert old.public is True and old.requirements == ()
    assert new.public is False and new.requirements == ("IS_AUTHENTICATED_ANONYMOUSLY",)
