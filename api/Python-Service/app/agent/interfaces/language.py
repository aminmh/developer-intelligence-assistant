"""Language plugin interface (spec §4).

A language plugin also registers the producers that read its source
(@.archcore/code-quality/language-fact-producers.spec.md, rule 5).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agent.core.types import (
    AnalysisResult,
    DetectionResult,
    Project,
    Tool,
    Workspace,
)
from agent.interfaces.validator import Validator
from producers.contract import ProducerSpec


@runtime_checkable
class LanguagePlugin(Protocol):
    """Language-level capabilities: parsing, LSP, toolchain integration."""

    @property
    def name(self) -> str: ...

    @property
    def extensions(self) -> list[str]: ...

    def detect(self, project: Project) -> DetectionResult: ...

    def analyze(self, workspace: Workspace) -> AnalysisResult: ...

    def get_tools(self) -> list[Tool]: ...

    def get_validators(self) -> list[Validator]: ...

    def producers(self) -> list[ProducerSpec]:
        """The producers that read this language's source; ``[]`` when it has none."""
        ...
