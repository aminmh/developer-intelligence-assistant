"""Python language plugin: the ``ast`` producer (syntax tier).

Spec: @.archcore/code-quality/language-fact-producers.spec.md. Python's own ``ast`` module reads
Python source in process (``native-in-process``); it sees one file at a time, so it is a syntax-tier
producer. SCIP edges, when a worker provides them, add cross-file resolution.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from agent.core.capability import Capability
from agent.plugins.languages.base import SourceLanguagePlugin
from producers.contract import ProducerLimits, ProducerSpec
from projects.python_metrics import METRIC_FIELDS, METRIC_PROFILE

if TYPE_CHECKING:
    from agent.core.revision import RevisionContext
    from agent.core.types import DetectionResult, Project

PYTHON_AST_PRODUCER = "python-ast"
PYTHON_AST_VERSION = "python-ast-3"   # 3: calls follow imports, base classes and simple types
PYTHON_EXTENSIONS = (".py", ".pyw")


def python_ast_spec() -> ProducerSpec:
    return ProducerSpec(
        producer=PYTHON_AST_PRODUCER, version=PYTHON_AST_VERSION, kind="native-in-process", tier="syntax",
        language="python", schemas=("python-chunk-1",), suffixes=PYTHON_EXTENSIONS,
        metric_profile=METRIC_PROFILE, metric_fields=METRIC_FIELDS,
        limits=ProducerLimits(timeout_seconds=600, memory_bytes=None, output_bytes=512 * 1024 * 1024, max_files=400),
        entry="index.producer_entries:python_ast",
    )


# Design vocabulary (rule 29): infrastructure clients and the unsupported-operation exception.
_INFRASTRUCTURE_PREFIXES = ("boto3.", "botocore.", "requests.", "httpx.", "aiohttp.", "psycopg2.", "psycopg.",
                            "pymysql.", "sqlalchemy.engine.", "redis.", "pymongo.", "elasticsearch.")
_UNSUPPORTED_EXCEPTIONS = ("NotImplementedError",)
# Toolchain (rule 38): build tools, script sources, test runners and quality tools, with their evidence files.
_TOOLCHAIN = (("build_tool", "pip", ("requirements.txt",)), ("build_tool", "poetry", ("poetry.lock", "pyproject.toml")),
              ("build_tool", "uv", ("uv.lock", "pyproject.toml")), ("test_runner", "pytest", ("pytest.ini", "pyproject.toml")),
              ("quality_tool", "ruff", ("ruff.toml", ".ruff.toml", "pyproject.toml")),
              ("quality_tool", "mypy", ("mypy.ini", "pyproject.toml")), ("quality_tool", "flake8", (".flake8", "setup.cfg")),
              ("quality_tool", "pylint", (".pylintrc", "pyproject.toml")))


# Root manifests that mark a Python application (the legacy test bootstrapper's detection).
MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "manage.py", "uv.lock",
           "poetry.lock")


class PythonLanguagePlugin(SourceLanguagePlugin):
    capabilities = (Capability.LANGUAGE_FACTS, Capability.CODE_METRICS, Capability.DESIGN_VOCABULARY,
                    Capability.TOOLCHAIN, Capability.TEST_CONVENTIONS, Capability.INSTALLED_PACKAGES,
                    Capability.TEST_ASSERTIONS, Capability.SOURCE_LINKS)

    def __init__(self) -> None:
        super().__init__("python", PYTHON_EXTENSIONS, [python_ast_spec()])

    def detect(self, project: "Project") -> "DetectionResult":
        """0.9 with a manifest at the application root, else by share of Python files (at most 0.5).

        Markers count only at the root: a PHP project with docs/requirements.txt is not Python.
        """
        from agent.core.types import DetectionResult

        if any((project.root / marker).is_file() for marker in MARKERS):
            return DetectionResult(name=self.name, confidence=0.9)
        return super().detect(project)

    def provide(self, capability: Capability, context: "RevisionContext") -> list:
        from agent.core.records import DesignVocabularyRecord, MetricProfileRecord, ToolchainRecord
        from agent.interfaces.capabilities import CapabilityUnavailable

        if capability == Capability.INSTALLED_PACKAGES:  # lockfiles, read as data
            from agent.plugins.languages.python.packages import provide_installed_packages

            return provide_installed_packages(context)
        if capability == Capability.TEST_CONVENTIONS:
            from agent.plugins.languages.python.testing import provide_tests

            facts = context.facts("python")
            if facts is None:
                raise CapabilityUnavailable("No Python file of this revision could be parsed, so tests cannot be listed.")
            return provide_tests(context, facts)
        if capability == Capability.TEST_ASSERTIONS:  # markers, assertions, mocks and body digests per test
            from agent.plugins.languages.python.assertions import provide_assertions

            facts = context.facts("python")
            if facts is None:
                raise CapabilityUnavailable("No Python file of this revision could be parsed, so test assertions "
                                            "cannot be read.")
            return provide_assertions(context, facts)
        if capability == Capability.SOURCE_LINKS:  # what each file loads and what its names use
            from agent.plugins.languages.python.links import provide_links

            facts = context.facts("python")
            if facts is None:
                raise CapabilityUnavailable("No Python file of this revision could be parsed, so its imports cannot be followed.")
            return provide_links(context, facts)

        if capability == Capability.CODE_METRICS:
            return [MetricProfileRecord(
                language="python", profile=METRIC_PROFILE, producer=PYTHON_AST_PRODUCER, unit_kinds=("class",),
                decision_points=("if", "elif", "for", "while", "except", "conditional expression",
                                 "comprehension if", "match case guard", "and/or operand"),
                nesting=("if", "for", "while", "with", "try", "match"),
                type_checks=("isinstance", "issubclass"), fields=METRIC_FIELDS)]
        if capability == Capability.DESIGN_VOCABULARY:
            return ([DesignVocabularyRecord("python", "infrastructure_prefix", value) for value in _INFRASTRUCTURE_PREFIXES]
                    + [DesignVocabularyRecord("python", "unsupported_exception", value) for value in _UNSUPPORTED_EXCEPTIONS])
        if capability == Capability.TOOLCHAIN:
            return [*(ToolchainRecord("python", kind, name, evidence) for kind, name, evidence in _TOOLCHAIN),
                    ToolchainRecord("python", "version_source", "python", (".python-version",), pinned=True,
                                    aliases=("Python",)),
                    ToolchainRecord("python", "version_image", "python", ("python",))]
        return super().provide(capability, context)
