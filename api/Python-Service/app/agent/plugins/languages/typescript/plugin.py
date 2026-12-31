"""TypeScript and JavaScript language plugin.

Spec: @.archcore/code-quality/language-fact-producers.spec.md. Two producers read JS, TS and Vue:

- ``ts-facts`` (semantic tier, @api/Python-Service/node/ts-facts/): one TypeScript program over the
  inventoried files and Vue script blocks; chunks, ``code-metrics-1`` under profile ``typescript-1``
  and call facts. Preferred whenever Node and the package are installed.
- ``js-ts-index`` (syntax tier, Tree-sitter, @api/Python-Service/app/projects/js_ts_index.py): Vue
  templates and Angular component templates, which ts-facts does not read, and the fallback for
  every file when ts-facts is unavailable. The UI map keeps its own Tree-sitter reader
  (@.archcore/frontend-assist/tree-sitter-stays-the-js-ts-facts-parser.adr.md).

One plugin covers javascript, typescript and vue; its records are given for each of them, because
chunks and fact sites carry their file's own language.

It also lists the project's tests for the legacy test bootstrapper, from the Tree-sitter facts in
@api/Python-Service/app/agent/core/js_facts.py
(@.archcore/test-bootstrapper/javascript-facts-come-from-tree-sitter.adr.md); the Express, NestJS and
Next.js plugins share helpers under ``languages/javascript/``.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from agent.core.capability import Capability
from agent.plugins.languages.base import SourceLanguagePlugin
from infra import ts_facts
from producers.contract import ProducerLimits, ProducerSpec

if TYPE_CHECKING:
    from agent.core.revision import RevisionContext
    from agent.core.types import DetectionResult, Project

JS_TS_PRODUCER = "js-ts-index"
JS_TS_VERSION = "js-ts-index-1"
JS_TS_EXTENSIONS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".component.html")
_LANGUAGES = ("javascript", "typescript", "vue", "html")
LANGUAGES = ts_facts.LANGUAGES
FLOW = "request_input_to_sensitive_sink"


def js_ts_specs() -> list[ProducerSpec]:
    return [ProducerSpec(
        producer=JS_TS_PRODUCER, version=JS_TS_VERSION, kind="tree-sitter", tier="syntax", language=language,
        schemas=("js-ts-chunk-1",), suffixes=JS_TS_EXTENSIONS,
        limits=ProducerLimits(timeout_seconds=600, memory_bytes=None, output_bytes=512 * 1024 * 1024, max_files=4000),
        entry="index.producer_entries:js_ts_index",
    ) for language in _LANGUAGES]


# Design vocabulary (rule 29), matched against ts-facts names: `<package>.<export>` for a named
# import, the package name for a default import, a project symbol otherwise.
_INFRASTRUCTURE_PREFIXES = ("pg.", "mysql.", "mysql2.", "mysql2/", "ioredis.", "redis.", "mongodb.", "mongoose.",
                            "@prisma/client.", "@aws-sdk/", "aws-sdk.", "@google-cloud/", "@azure/", "axios.",
                            "node-fetch.", "undici.", "knex.", "typeorm.", "sequelize.", "firebase-admin.",
                            "fs.", "node:fs.", "fs/promises.", "node:fs/promises.", "net.", "node:net.",
                            "http.", "node:http.", "https.", "node:https.", "child_process.", "node:child_process.")
_INFRASTRUCTURE_NAMES = ("pg", "mysql", "mysql2", "ioredis", "redis", "mongodb", "mongoose", "axios", "knex",
                         "sequelize", "stripe", "node-fetch", "WebSocket", "XMLHttpRequest")

# Reachability models (rules 32-33) over ts-facts sites, for the browser and Node built-ins.
_BROWSER_INPUTS = ("Location.search", "Location.hash", "Location.href", "Location.pathname", "Document.cookie",
                   "Document.referrer", "Document.URL", "Document.documentURI", "Window.name", "MessageEvent.data")
_CODE_SINKS = ({"kind": "function", "name": "eval"}, {"kind": "new", "name": "Function"},
               {"kind": "function", "symbol": "vm.runInNewContext"}, {"kind": "function", "symbol": "node:vm.runInNewContext"},
               {"kind": "method", "symbol": "vm.runInNewContext"}, {"kind": "method", "symbol": "node:vm.runInNewContext"})
_HTML_SINKS = ({"kind": "property_write", "name": "innerHTML"}, {"kind": "property_write", "name": "outerHTML"},
               {"kind": "method", "name": "insertAdjacentHTML"}, {"kind": "method", "receiver_type": "Document", "name": "write"},
               {"kind": "method", "receiver_type": "Document", "name": "writeln"})
_COMMAND_FUNCTIONS = ("exec", "execSync", "spawn", "spawnSync", "execFile", "execFileSync")
# npm's own subcommands: `npm <name>` with one of these is not a package.json script.
NPM_BUILTINS = ("install", "i", "ci", "add", "remove", "uninstall", "update", "upgrade", "init", "create", "exec", "dlx",
                "audit", "outdated", "publish", "link", "login", "pack", "version", "why", "list", "ls", "cache",
                "config", "dedupe", "help", "x", "global", "set", "info", "view")


def toolchain() -> list:
    """npm, test runners, linters and Node version sources (rule 38)."""
    from agent.core.records import ToolchainRecord

    ts = "typescript"
    return [
        ToolchainRecord(ts, "build_tool", "npm", ("package-lock.json", "package.json")),
        ToolchainRecord(ts, "build_tool", "pnpm", ("pnpm-lock.yaml",)),
        ToolchainRecord(ts, "build_tool", "yarn", ("yarn.lock",)),
        ToolchainRecord(ts, "script_source", "npm", ("package.json",), key="scripts",
                        runners=("npm", "yarn", "pnpm", "bun"), builtins=NPM_BUILTINS),
        *[ToolchainRecord(ts, "test_runner", name, evidence) for name, evidence in (
            ("vitest", ("vitest.config.ts", "vitest.config.js")), ("jest", ("jest.config.js", "jest.config.ts")),
            ("mocha", (".mocharc.json", ".mocharc.js")), ("cypress", ("cypress.config.ts", "cypress.config.js")),
            ("playwright", ("playwright.config.ts", "playwright.config.js")))],
        *[ToolchainRecord(ts, "quality_tool", name, evidence) for name, evidence in (
            ("eslint", ("eslint.config.js", "eslint.config.mjs", ".eslintrc.json")),
            ("stylelint", (".stylelintrc.json", "stylelint.config.js")), ("prettier", (".prettierrc", "prettier.config.js")),
            ("tsc", ("tsconfig.json",)))],
        ToolchainRecord(ts, "version_source", "node", ("package.json",), key="engines.node", aliases=("Node", "Node.js")),
        ToolchainRecord(ts, "version_source", "node", (".nvmrc",), pinned=True, aliases=("Node", "Node.js")),
        ToolchainRecord(ts, "version_source", "node", (".node-version",), pinned=True, aliases=("Node", "Node.js")),
        ToolchainRecord(ts, "version_image", "node", ("node",)),
    ]


def design_vocabulary() -> list:
    from agent.core.records import DesignVocabularyRecord

    return [DesignVocabularyRecord(language, kind, value) for language in LANGUAGES
            for kind, values in (("infrastructure_prefix", _INFRASTRUCTURE_PREFIXES),
                                 ("infrastructure_name", _INFRASTRUCTURE_NAMES),
                                 # Fixed decimal separator; the localization check reads this.
                                 ("locale_blind_call", ("method:toFixed",))) for value in values]


def reachability_models() -> list:
    from agent.core.records import ReachabilityModelRecord

    of = ReachabilityModelRecord.of
    models = []
    for language in LANGUAGES:
        models += [of(language, FLOW, "source", language_input={"kind": "platform_property", "name": name})
                   for name in _BROWSER_INPUTS]
        models += [of(language, FLOW, "sink", cwe="CWE-95", call=dict(match)) for match in _CODE_SINKS]
        models += [of(language, FLOW, "sink", cwe="CWE-79", call=dict(match)) for match in _HTML_SINKS]
        models += [of(language, FLOW, "sink", cwe="CWE-78", call={"kind": kind, "symbol": f"{module}.{name}"})
                   for module in ("child_process", "node:child_process") for name in _COMMAND_FUNCTIONS
                   for kind in ("function", "method")]
    return models


class TypeScriptLanguagePlugin(SourceLanguagePlugin):
    capabilities = (Capability.LANGUAGE_FACTS, Capability.CODE_METRICS, Capability.DESIGN_VOCABULARY,
                    Capability.REACHABILITY_MODEL, Capability.TOOLCHAIN, Capability.INSTALLED_PACKAGES,
                    Capability.TEST_CONVENTIONS, Capability.TEST_ASSERTIONS, Capability.SOURCE_LINKS)

    def __init__(self) -> None:
        super().__init__("typescript", (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue"),
                         [*ts_facts.producer_specs(), *js_ts_specs()])

    def detect(self, project: "Project") -> "DetectionResult":
        """0.8 with a ``package.json`` at the application root, else by share of JS/TS files (at most 0.5).

        PHP and Python projects that ship a front end keep their own runtime: their framework plugins rank higher.
        """
        import json

        from agent.core.types import DetectionResult

        manifest = project.root / "package.json"
        if not manifest.is_file():
            return super().detect(project)
        try:
            data = json.loads(manifest.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            data = {}
        engines = data.get("engines") if isinstance(data, dict) else None
        version = engines.get("node") if isinstance(engines, dict) else None
        return DetectionResult(name=self.name, confidence=0.8, version=version)

    def provide(self, capability: Capability, context: "RevisionContext") -> list:
        from agent.core.records import MetricProfileRecord

        if capability == Capability.CODE_METRICS:
            return [MetricProfileRecord(
                language=language, profile=ts_facts.TS_METRIC_PROFILE, producer=ts_facts.TS_FACTS_PRODUCER,
                unit_kinds=("class",),
                decision_points=("if", "for", "for-in", "for-of", "while", "do", "case", "catch", "?:",
                                 "&&", "||", "??", "&&=", "||=", "??="),
                nesting=("if", "for", "for-in", "for-of", "while", "do", "switch", "try"),
                type_checks=("instanceof", "typeof comparison"), fields=ts_facts.TS_METRIC_FIELDS)
                for language in LANGUAGES]
        if capability == Capability.DESIGN_VOCABULARY:
            return design_vocabulary()
        if capability == Capability.REACHABILITY_MODEL:
            return reachability_models()
        if capability == Capability.TOOLCHAIN:
            return toolchain()
        if capability == Capability.INSTALLED_PACKAGES:  # npm, pnpm and Yarn lockfiles, read as data
            from agent.plugins.languages.typescript.packages import provide_installed_packages

            return provide_installed_packages(context)
        if capability == Capability.TEST_CONVENTIONS:  # Jest, Vitest, Mocha, node:test and Playwright files
            from agent.interfaces.capabilities import CapabilityUnavailable
            from agent.plugins.languages.javascript.testing import provide_tests

            facts = context.facts("javascript")  # Tree-sitter facts of the legacy test bootstrapper
            if facts is None:
                raise CapabilityUnavailable("No JavaScript or TypeScript file of this revision could be read, so "
                                            "tests cannot be listed.")
            return provide_tests(context, facts)
        if capability == Capability.TEST_ASSERTIONS:  # markers, assertions, mocks and body digests per test
            from agent.interfaces.capabilities import CapabilityUnavailable
            from agent.plugins.languages.javascript.assertions import provide_assertions

            facts = context.facts("javascript")
            if facts is None:
                raise CapabilityUnavailable("No JavaScript or TypeScript file of this revision could be read, so "
                                            "test assertions cannot be read.")
            return provide_assertions(facts, read=lambda path: context.read_text(path, 1_000_000))
        if capability == Capability.SOURCE_LINKS:  # what each file loads and what its names use
            from agent.interfaces.capabilities import CapabilityUnavailable
            from agent.plugins.languages.javascript.links import provide_links

            facts = context.facts("javascript")
            if facts is None:
                raise CapabilityUnavailable("No JavaScript or TypeScript file of this revision could be read, so its "
                                            "imports cannot be followed.")
            return provide_links(context, facts)
        return super().provide(capability, context)
