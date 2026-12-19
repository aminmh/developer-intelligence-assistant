"""Builtin plugin registration.

The core discovers plugins through the registry — never through hard-coded
framework logic. This module registers the builtins shipped with the repo;
external plugins arrive via entry points (``discover_entry_points``).
"""

from __future__ import annotations

from agent.core.di import Container
from agent.core.registry import PluginRegistry
from agent.plugins.frameworks.django import DjangoFrameworkPlugin
from agent.plugins.frameworks.express import ExpressFrameworkPlugin
from agent.plugins.frameworks.fastapi import FastApiFrameworkPlugin
from agent.plugins.frameworks.flask import FlaskFrameworkPlugin
from agent.plugins.frameworks.frontend import AngularFrameworkPlugin, ReactFrameworkPlugin, VueFrameworkPlugin
from agent.plugins.frameworks.laravel import LaravelFrameworkPlugin
from agent.plugins.frameworks.nestjs import NestFrameworkPlugin
from agent.plugins.frameworks.nextjs import NextFrameworkPlugin
from agent.plugins.frameworks.symfony import SymfonyFrameworkPlugin
from agent.plugins.languages.php import PhpLanguagePlugin
from agent.plugins.languages.go import GoLanguagePlugin
from agent.plugins.languages.python import PythonLanguagePlugin
from agent.plugins.languages.tree_sitter import tree_sitter_plugins
from agent.plugins.languages.typescript import TypeScriptLanguagePlugin
from agent.plugins.test_framework import TestFrameworkPlugin


def register_builtins(registry: PluginRegistry, container: Container | None = None) -> PluginRegistry:
    """Register the builtin plugins. With a ``container``, plugins get its live services
    (``lsp_registry`` for LSP validation); without one they stay hermetic (structural checks)."""
    from agent.migration.adapters import LaravelMigrationAdapter, DoctrineMigrationAdapter
    lsp_registry = container.get("lsp_registry") if container is not None else None
    registry.register_language(PhpLanguagePlugin(lsp_registry=lsp_registry))
    # Languages read by their registered producers (@.archcore/code-quality/language-fact-producers.spec.md).
    registry.register_language(PythonLanguagePlugin())
    registry.register_language(TypeScriptLanguagePlugin())
    registry.register_language(GoLanguagePlugin())
    for tree_sitter_plugin in tree_sitter_plugins():
        registry.register_language(tree_sitter_plugin)
    registry.register_framework(LaravelFrameworkPlugin())
    registry.register_framework(SymfonyFrameworkPlugin())
    for python_plugin in (DjangoFrameworkPlugin(), FlaskFrameworkPlugin(), FastApiFrameworkPlugin()):
        registry.register_framework(python_plugin)
    for javascript_plugin in (ExpressFrameworkPlugin(), NestFrameworkPlugin(), NextFrameworkPlugin()):
        registry.register_framework(javascript_plugin)
    registry.register_framework(TestFrameworkPlugin())
    for frontend_plugin in (AngularFrameworkPlugin(), ReactFrameworkPlugin(), VueFrameworkPlugin()):
        registry.register_framework(frontend_plugin)
    registry.register_migration_adapter("laravel", LaravelMigrationAdapter())
    registry.register_migration_adapter("symfony", DoctrineMigrationAdapter())
    registry.register_migration_adapter("doctrine", DoctrineMigrationAdapter())
    return registry
