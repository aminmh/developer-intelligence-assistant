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
