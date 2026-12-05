"""Symfony ``module_boundaries``: the conventional folders under ``src/`` and their layers.

Read from the file list only. Decision: @.archcore/regression/regression-evidence-comes-from-framework-capabilities.adr.md.
"""

from __future__ import annotations

from agent.core.records import ModuleRecord
from agent.core.revision import RevisionContext

LAYERS = {
    "Controller": "Controller", "Repository": "Repository", "Entity": "Entity", "Service": "Service",
    "Services": "Service", "Form": "Form", "Command": "Command", "EventSubscriber": "EventSubscriber",
    "EventListener": "EventListener", "Security": "Security", "MessageHandler": "MessageHandler",
    "Message": "Message", "Dto": "Dto", "DTO": "Dto", "Twig": "Twig", "Validator": "Validator",
}


def provide_modules(context: RevisionContext) -> list[ModuleRecord]:
    files = context.archive_files or frozenset(context.files)
    folders = sorted({path.split("/")[1] for path in files if path.startswith("src/") and path.count("/") >= 2})
    return [ModuleRecord(framework="symfony", pattern=f"src/{folder}/", module=f"src/{folder}", layer=LAYERS[folder],
                         source="Symfony directory convention") for folder in folders if folder in LAYERS]
