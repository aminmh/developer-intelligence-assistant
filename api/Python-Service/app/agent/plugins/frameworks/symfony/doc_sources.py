"""Symfony ``doc_sources``: the guides live in ``symfony/symfony-docs``, one branch per minor line (``7.4``).

Upgrade notes come from each component's own CHANGELOG at the target tag, so no upgrade guide is named.
"""

from __future__ import annotations

from agent.core.knowledge_data import KnowledgeView
from agent.core.records import DocSourceRecord
from agent.core.revision import RevisionContext
from agent.plugins.frameworks.symfony.knowledge import lists


def provide_doc_sources(context: RevisionContext, knowledge: KnowledgeView | None = None) -> list[DocSourceRecord]:
    """One record per ``doc_sources`` entry of knowledge.yml (repository, package, ref, topics)."""
    knowledge = knowledge or lists(context)
    return [DocSourceRecord(framework="symfony", package=entry["package"], repository=entry["value"], ref=entry["ref"],
                            topics=tuple(tuple(pair) for pair in entry.get("topics") or ()))
            for entry in knowledge.entries("doc_sources")]
