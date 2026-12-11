"""A language plugin that registers chunk producers and nothing else yet.

Language plugins are the unit of extension for languages
(@.archcore/code-quality/language-fact-producers.spec.md, Constraints & Invariants): adding a
language means adding a plugin with a producer. This base gives such a plugin detection by file
share, the ``language_facts`` capability, and no tools or validators.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

from agent.core.capability import Capability
from agent.core.types import AnalysisResult, AnalysisScope, DetectionResult, Project, Tool, Workspace
from agent.interfaces.validator import Validator
from producers.contract import ProducerSpec

if TYPE_CHECKING:
    from agent.core.revision import RevisionContext

_IGNORED_DIRS = frozenset({".git", "node_modules", "vendor", "dist", "build", "__pycache__", ".venv", "venv"})


class SourceLanguagePlugin:
    capabilities: tuple[Capability, ...] = (Capability.LANGUAGE_FACTS,)

    def __init__(self, name: str, extensions: Iterable[str], producers: Iterable[ProducerSpec],
                 toolchain: Iterable[object] = ()) -> None:
        self._name = name
        self._extensions = tuple(sorted({ext.lower() for ext in extensions}))
        self._producers = tuple(producers)
        self._toolchain = tuple(toolchain)
        if self._toolchain and Capability.TOOLCHAIN not in self.capabilities:
            self.capabilities = (*self.capabilities, Capability.TOOLCHAIN)

    @property
    def name(self) -> str:
        return self._name

    @property
    def extensions(self) -> list[str]:
        return list(self._extensions)

    def detect(self, project: Project) -> DetectionResult:
        """Confidence grows with the share of source files in this language, at most 0.5.

        Kept below a marker-based detection (``composer.json`` gives PHP 0.95), so a project's
        runtime stays its framework's language.
        """
        files = [path for path in project.files
                 if not _IGNORED_DIRS.intersection(path.relative_to(project.root).parts[:-1])]
        if not files:
            return DetectionResult(name=self._name, confidence=0.0)
        mine = sum(1 for path in files if path.suffix.lower() in self._extensions)
        return DetectionResult(name=self._name, confidence=round(0.5 * mine / len(files), 3) if mine else 0.0)

    def analyze(self, workspace: Workspace) -> AnalysisResult:
        return AnalysisResult(scope=AnalysisScope(kind="ast", detail=self._name),
                              summary=f"{self._name} source is read by its registered producers at indexing time.")

    def get_tools(self) -> list[Tool]:
        return []

    def get_validators(self) -> list[Validator]:
        return []

    def producers(self) -> list[ProducerSpec]:
        return list(self._producers)

    def provide(self, capability: Capability, context: "RevisionContext") -> list:
        from agent.core.records import ProducerRecord

        if capability == Capability.LANGUAGE_FACTS:
            return [ProducerRecord(language=spec.language, spec=spec) for spec in self._producers]
        if capability == Capability.TOOLCHAIN:
            return list(self._toolchain)
        return []
