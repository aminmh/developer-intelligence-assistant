"""Capability model — what a language/framework plugin can actually do.

The agent workflow adapts to the capabilities a detected project advertises
(spec §9). A framework that cannot inspect its runtime simply does not list
``RUNTIME_INSPECTION``.
"""

from __future__ import annotations

from enum import Enum


class Capability(str, Enum):
    ROUTE_ANALYSIS = "route_analysis"
    DEPENDENCY_ANALYSIS = "dependency_analysis"
    AST_ANALYSIS = "ast_analysis"
    TYPE_CHECKING = "type_checking"
    RUNTIME_INSPECTION = "runtime_inspection"
    TEST_EXECUTION = "test_execution"
    CODE_FORMATTING = "code_formatting"
    LINTING = "linting"
    DATABASE_INSPECTION = "database_inspection"
    CONTAINER_INSPECTION = "container_inspection"
    # Capability providers for framework-neutral Code Quality checks
    # (decision: framework-knowledge-lives-in-plugins-over-language-facts).
    # ROUTE_ANALYSIS above provides RouteRecord rows.
    ROUTE_AUTHORIZATION = "route_authorization"
    TRANSLATIONS = "translations"
    TEMPLATES = "templates"
    TEST_CONVENTIONS = "test_conventions"
    CONFIG_RISKS = "config_risks"
    # Live checks (@.archcore/code-quality/live-target-evidence.spec.md clause 16): safe HTTP probes that
    # confirm a configuration risk in the developer's running app.
    EXPOSURE_PROBES = "exposure_probes"
    TAINT_MODEL = "taint_model"
    # Regression check (@.archcore/regression/regression-evidence-comes-from-framework-capabilities.adr.md).
    RUN_HINTS = "run_hints"
    PROBE_HINTS = "probe_hints"
    CHARACTERIZATION_TESTS = "characterization_tests"
    # Which files hold test, migration or generated code (@.archcore/regression/regression-verdicts-cover-production-code-only.adr.md).
    CODE_ROLES = "code_roles"
    # Which folders form which module and layer (@.archcore/regression/dependency-and-boundary-diff.spec.md).
    MODULE_BOUNDARIES = "module_boundaries"
    # Legacy test bootstrapper (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md): client-side pages.
    PAGE_ROUTES = "page_routes"
    # Checks for agent-written tests (@.archcore/agent-test-checks/agent-written-test-checks.spec.md):
    # each test's marker, assertions, mocks and body digest, from the language plugins.
    TEST_ASSERTIONS = "test_assertions"
    # Test readiness (@.archcore/test-bootstrapper/test-readiness.spec.md): which file loads which, and which names
    # a function or class uses from other files, from the language plugins.
    SOURCE_LINKS = "source_links"
    # Knowledge layer (@.archcore/knowledge-layer/framework-knowledge-layer.spec.md).
    INSTALLED_PACKAGES = "installed_packages"
    DOC_SOURCES = "doc_sources"
    # Language plugins (@.archcore/code-quality/language-fact-producers.spec.md): registered producers,
    # metric profiles, and the language data category checks read instead of naming a language.
    LANGUAGE_FACTS = "language_facts"
    CODE_METRICS = "code_metrics"
    DESIGN_VOCABULARY = "design_vocabulary"
    REACHABILITY_MODEL = "reachability_model"
    TOOLCHAIN = "toolchain"
