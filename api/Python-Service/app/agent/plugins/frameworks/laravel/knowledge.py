"""The Laravel plugin's ``knowledge.yml`` lists at a revision's installed Laravel version.

Spec: @.archcore/framework-version-up-to-date/framework-version-support.spec.md (rule 12).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent.core.knowledge_data import KnowledgeView, lists_for

if TYPE_CHECKING:
    from agent.core.revision import RevisionContext


def lists(context: "RevisionContext | None" = None) -> KnowledgeView:
    """Every entry when ``context`` is None; otherwise the entries that apply to its installed version."""
    from agent.plugins.frameworks.laravel.plugin import LaravelFrameworkPlugin

    return lists_for(LaravelFrameworkPlugin, context)
