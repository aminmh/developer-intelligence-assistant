"""Laravel ``doc_sources``: Laravel's guides live in ``laravel/docs``, one branch per major line.

Found live (2026-11-23): ``laravel/framework``'s CHANGELOG at ``v13.0.0`` still holds 12.x notes, and the
upgrade guide for 13.0 is ``upgrade.md`` on the ``13.x`` branch of ``laravel/docs``.
"""

from __future__ import annotations

from agent.core.knowledge_data import KnowledgeView
from agent.core.records import DocSourceRecord
from agent.core.revision import RevisionContext
from agent.plugins.frameworks.laravel.knowledge import lists


def provide_doc_sources(context: RevisionContext | None, knowledge: KnowledgeView | None = None) -> list[DocSourceRecord]:
    """One record per ``doc_sources`` entry of knowledge.yml (repository, package, ref, upgrade guide, topics)."""
    knowledge = knowledge or lists(context)
    return [DocSourceRecord(framework="laravel", package=entry["package"], repository=entry["value"], ref=entry["ref"],
                            upgrade_path=entry.get("upgrade_path") or "",
                            topics=tuple(tuple(pair) for pair in entry.get("topics") or ()))
            for entry in knowledge.entries("doc_sources")]
