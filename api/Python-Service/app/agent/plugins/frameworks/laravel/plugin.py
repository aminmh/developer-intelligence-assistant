"""Laravel framework plugin — the first implementation of the generic
framework adapter (spec §1, §5, §25).

Contains Laravel-specific knowledge ONLY: marker detection, version parsing,
route/module structure analysis, artisan-aware validators. The core agent
never references Laravel directly.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

from agent.core.capability import Capability
from agent.core.types import (
    AnalysisFinding,
    AnalysisResult,
    AnalysisScope,
    DetectionResult,
    Project,
    RuntimeInspection,
    Tool,
    Workspace,
)
from agent.interfaces.framework import FrameworkPlugin
from agent.interfaces.validator import Validator
from agent.plugins.validators import ArtisanValidator, PhpUnitValidator

if TYPE_CHECKING:
    from agent.core.facts import PhpFacts
    from agent.core.revision import RevisionContext
    from agent.core.versions import InstalledVersion

_LARAVEL_REQUIRE = "laravel/framework"


def _composer_path(project: Project) -> Path | None:
    """Locate composer.json declaring laravel/framework, up to 2 dirs deep.

    Uploaded zips often wrap the app in a top-level folder (Archive/…), so the
    manifest is not always at the workspace root.
    """
    for rel in ("composer.json",):
        candidate = project.root / rel
        if candidate.is_file():
            return candidate
    for child in sorted(project.root.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "__MACOSX")):
            continue
        candidate = child / "composer.json"
        if candidate.is_file():
            return candidate
    return None


def _laravel_root(workspace: Workspace) -> Path | None:
    """Return the directory holding composer.json w/ laravel/framework."""
    root = workspace.root
    candidates = [root, *sorted(p for p in root.iterdir() if p.is_dir())]
    for base in candidates:
        if base.name.startswith((".", "__MACOSX")):
            continue
        manifest = base / "composer.json"
        if not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8", errors="replace"))
        except (json.JSONDecodeError, OSError):
            continue
        if _LARAVEL_REQUIRE in (data.get("require") or {}):
            return base
    return None


def _php_fqn_from_rel(rel: str) -> str | None:
    """PSR-4 style ``App\\`` guess from an ``app/.../File.php`` path.

    Laravel's default autoload maps ``App\\`` to ``app/``, so the file's
    relative path already encodes the class FQN: ``app/Models/Payment.php``
    -> ``App\\Models\\Payment``. This is a documented heuristic (confidence is
    set by the caller), not a read of the file's own ``namespace`` statement.
    Returns None when no FQN can be derived.
    """
    if not isinstance(rel, str) or not rel.endswith(".php"):
        return None
    raw = rel[:-4].replace("\\", "/").split("/")
    segments: list[str] = []
    for part in raw:
        segment = part.strip()
        if not segment:
            return None
        segments.append(segment[:1].upper() + segment[1:])
    if not segments:
        return None
    return "\\".join(segments)


def _evidence_hash(method: str, file: str | None, label: str) -> str:
    """Stable location hash for one evidence/source record."""
    raw = "|".join(str(part) for part in (method, file, label))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


class LaravelFrameworkPlugin(FrameworkPlugin):
    name = "laravel"
    language = "php"
    knowledge_file = "knowledge.yml"   # verified version ranges (spec: framework-version-support)

    capabilities = (
        Capability.AST_ANALYSIS,
        Capability.DEPENDENCY_ANALYSIS,
        Capability.ROUTE_ANALYSIS,
        Capability.ROUTE_AUTHORIZATION,
        Capability.TAINT_MODEL,
        Capability.CONFIG_RISKS,
        Capability.TRANSLATIONS,
        Capability.TEMPLATES,
        Capability.RUN_HINTS,
        Capability.CODE_ROLES,
        Capability.MODULE_BOUNDARIES,
        Capability.PROBE_HINTS,
        Capability.EXPOSURE_PROBES,
        Capability.CHARACTERIZATION_TESTS,
        Capability.DOC_SOURCES,
        Capability.RUNTIME_INSPECTION,
        Capability.TEST_EXECUTION,
        Capability.DESIGN_VOCABULARY,
        Capability.REACHABILITY_MODEL,
    )

    def detect(self, project: Project) -> DetectionResult:
        manifest = _composer_path(project)
        if manifest is None:
            return DetectionResult(name="laravel", confidence=0.0)
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return DetectionResult(name="laravel", confidence=0.0)

        requires = data.get("require", {})
        if _LARAVEL_REQUIRE not in requires:
            return DetectionResult(name="laravel", confidence=0.0)

        version = self.installed_version(manifest.parent).version

        confidence = 0.95
        if project.has_any(("artisan",)):
            confidence = 0.99
        return DetectionResult(name="laravel", confidence=confidence, version=version)

    def installed_version(self, root: Path) -> "InstalledVersion":
        """Installed version of the framework's own packages under ``root`` (spec: framework-version-support)."""
        from agent.plugins.languages.php.packages import installed_framework_version

        return installed_framework_version(self, root)

    def analyze(
        self, workspace: Workspace, *, runtime_routes: bool = True
    ) -> AnalysisResult:
        """Structural Laravel analysis from PHP facts: routes, models, schema, wiring, …

        Every PHP-derived slice reads the ``php-facts-4`` export of the Laravel
        root (the app's own sandboxed PHP CLI, exported once per analysis); no
        PHP is parsed here (spec: language-fact-producers, rule 1). When facts
        are unavailable the slices are empty and a warning says why. Runtime
        ``php artisan route:list`` (= Router::getRoutes()) replaces the facts
        route table only when ``runtime_routes`` is True and the project is
        runnable (vendor/ installed); offline callers (structure census) pass
        ``runtime_routes=False``.
        """
        from agent.core.facts import PHP_FACTS_SCHEMA, PhpFacts, facts_for_workspace
        from agent.plugins.frameworks.laravel.behaviors import extract_behaviors
        from agent.plugins.frameworks.laravel.config import parse_config_directory
        from agent.plugins.frameworks.laravel.errors import extract_errors
        from agent.plugins.frameworks.laravel.frontend import extract_frontend
        from agent.plugins.frameworks.laravel.models import parse_models
        from agent.plugins.frameworks.laravel.schema import collapse_migrations, parse_migrations
        from agent.plugins.frameworks.laravel.wiring import extract_wiring

        scope = AnalysisScope(kind="routes", detail="Laravel route/module structure")
        findings: list[AnalysisFinding] = []
        data: dict = {}

        root = _laravel_root(workspace) or workspace.root
        facts = facts_for_workspace(root, None)
        if facts is None:
            findings.append(
                AnalysisFinding(
                    message="PHP facts are unavailable for this project, so routes, models, schema, "
                    "wiring, behaviors, errors, config and controllers could not be read.",
                    kind="warning",
                )
            )
            facts = PhpFacts({"schema": PHP_FACTS_SCHEMA, "files": []})

        routes_dir = root / "routes"
        route_files = sorted(routes_dir.glob("*.php")) if routes_dir.is_dir() else []

        route_table: list[dict] = []
        if route_files:
            route_table = _facts_route_table(root, facts)
            findings.append(
                AnalysisFinding(
                    message=f"{len(route_files)} route file(s): "
                    + ", ".join(p.name for p in route_files),
                    kind="info",
                )
            )
            verbs = {}
            for r in route_table:
                verbs[r["method"]] = verbs.get(r["method"], 0) + 1
            verb_summary = ", ".join(f"{k} {v}" for k, v in sorted(verbs.items()))
            findings.append(
                AnalysisFinding(
                    message=f"{len(route_table)} route(s): {verb_summary}",
                    kind="info",
                )
            )

            # Runtime truth when the project is runnable AND the caller wants
            # it (vendor + artisan + php): ``php artisan route:list`` ==
            # Router::getRoutes(). The facts table stays when execution is
            # unavailable or disabled (runtime_routes=False).
            live_routes = _runtime_routes(root) if runtime_routes else None
            if live_routes is not None:
                route_table = live_routes
                findings.append(
                    AnalysisFinding(
                        message=f"{len(route_table)} route(s) from artisan route:list (runtime)",
                        kind="info",
                    )
                )
        else:
            findings.append(
                AnalysisFinding(message="No routes/ directory found", kind="warning")
            )

        data["routes"] = route_table

        models = parse_models(facts)
        if models or (root / "app" / "Models").is_dir():
            findings.append(
                AnalysisFinding(message=f"{len(models)} Eloquent model(s)", kind="info")
            )
        data["models"] = models

        # Canonical schema slice (flat merged table list) is what profile
        # consumers render — raw migration records never leave the plugin.
        schema: list[dict] = []
        if (root / "database" / "migrations").is_dir():
            migrations = parse_migrations(facts)
            schema = collapse_migrations(migrations)
            findings.append(
                AnalysisFinding(
                    message=(
                        f"{len(migrations)} migration(s) → {len(schema)} table(s)"
                    ),
                    kind="info",
                )
            )
        data["schema"] = schema

        data["controllers"] = _controllers(facts)
        data["config"] = parse_config_directory(facts)

        wiring = extract_wiring(facts)
        data["wiring"] = wiring
        findings.append(
            AnalysisFinding(
                message=(
                    f"{wiring['provider_count']} provider(s) via "
                    f"{wiring['registration_site'] or 'n/a'}; "
                    f"{len(wiring['bindings'])} service binding(s); "
                    f"middleware: {len(wiring['middleware'].get('aliases', {}))} alias(es)"
                ),
                kind="info",
            )
        )

        behaviors = extract_behaviors(facts)
        data["behaviors"] = behaviors
        findings.append(
            AnalysisFinding(
                message=(
                    f"{len(behaviors['jobs'])} job(s), {len(behaviors['events'])} event(s), "
                    f"{len(behaviors['listeners'])} listener(s), "
                    f"{len(behaviors['notifications'])} notification(s), "
                    f"{len(behaviors['schedule'])} scheduled task(s)"
                ),
                kind="info",
            )
        )

        # Blade templates are listed by file name; their PHP references come from facts.
        views_dir = root / "resources" / "views"
        template_paths = (
            [str(p.relative_to(root).as_posix()) for p in sorted(views_dir.rglob("*.blade.php")) if p.is_file()]
            if views_dir.is_dir()
            else []
        )
        frontend = extract_frontend(facts, template_paths)
        data["frontend"] = frontend
        if frontend["views"]:
            findings.append(
                AnalysisFinding(
                    message=(
                        f"{len(frontend['views'])} blade view(s), "
                        f"{len(frontend['components'])} component(s), "
                        f"{len(frontend['route_view_links'])} route→view link(s)"
                    ),
                    kind="info",
                )
            )

        errors = extract_errors(facts)
        data["errors"] = errors
        if errors["custom_exceptions"] or errors["throw_hotspots"]:
            findings.append(
                AnalysisFinding(
                    message=(
                        f"{len(errors['custom_exceptions'])} custom exception(s); "
                        f"top throw file: "
                        f"{(errors['throw_hotspots'][0]['file'] if errors['throw_hotspots'] else 'n/a')}"
                    ),
                    kind="info",
                )
            )

        composer_json_src = ""
        composer_lock_src = ""
        composer_file = root / "composer.json"
        lock_file = root / "composer.lock"
        if composer_file.is_file():
            composer_json_src = composer_file.read_text(
                encoding="utf-8", errors="replace"
            )
        if lock_file.is_file():
            composer_lock_src = lock_file.read_text(encoding="utf-8", errors="replace")

        from agent.plugins.frameworks.laravel.packages import extract_packages

        packages = extract_packages(composer_json_src, composer_lock_src)
        data["packages"] = packages
        if packages["payment_gateways"]:
            findings.append(
                AnalysisFinding(
                    message=(
                        "Payment SDK(s): "
                        + ", ".join(
                            f"{p['gateway']} {p['version'] or p['required']}"
                            for p in packages["payment_gateways"]
                        )
                    ),
                    kind="info",
                )
            )
        elif packages["payment_absent"]:
            findings.append(
                AnalysisFinding(
                    message=(
                        "No payment SDK installed (searched: "
                        + ", ".join(packages["payment_absent"])
                        + ")"
                    ),
                    kind="info",
                )
            )

        summary = "; ".join(f.message for f in findings)
        return AnalysisResult(scope=scope, findings=findings, summary=summary, data=data)

    def inspect_runtime(self, runtime: object) -> RuntimeInspection:
        # TODO(scope-B): run `php artisan --version` against the injected
        # Runtime (never direct subprocess/docker here).
        return RuntimeInspection(
            name="artisan",
            version=None,
            capabilities=self.capabilities,
            detail="artisan CLI runtime (version probe deferred to scope-B)",
        )

    def get_tools(self) -> list[Tool]:
        return []

    def get_validators(self) -> list[Validator]:
        return [ArtisanValidator(), PhpUnitValidator()]

    def provide(self, capability: Capability, context: "RevisionContext") -> list:
        """Routes and authorization guards from PHP facts; the Psalm taint model.

        Decision: framework-knowledge-lives-in-plugins-over-language-facts. No PHP is parsed here.
        """
        from agent.interfaces.capabilities import CapabilityUnavailable
        from agent.plugins.frameworks.laravel.authorization import provide_guards
        from agent.plugins.frameworks.laravel.routes_from_facts import provide_routes

        # Language-neutral check data (@.archcore/code-quality/language-fact-producers.spec.md, rules 29, 32).
        if capability in (Capability.DESIGN_VOCABULARY, Capability.REACHABILITY_MODEL):
            from agent.plugins.frameworks.laravel import models_data

            return (models_data.design_vocabulary() if capability == Capability.DESIGN_VOCABULARY
                    else models_data.reachability_models())

        if capability == Capability.TAINT_MODEL:
            from pathlib import Path as _Path

            from agent.core.records import TaintStubRecord

            stub = _Path(__file__).with_name("psalm") / "taint.phpstub"
            return [TaintStubRecord(framework="laravel", analyzer="psalm", name="laravel.phpstub",
                                    content=stub.read_text(encoding="utf-8"))]
        if capability == Capability.DOC_SOURCES:  # a fixed documentation repository, no PHP facts
            from agent.plugins.frameworks.laravel.doc_sources import provide_doc_sources

            return provide_doc_sources(context)
        if capability == Capability.CHARACTERIZATION_TESTS:  # composer.json, no PHP facts
            from agent.plugins.frameworks.laravel.test_templates import provide_test_templates

            return provide_test_templates(context)
        if capability == Capability.EXPOSURE_PROBES:  # knowledge.yml, no PHP facts
            from agent.core.records import exposure_probe_records
            from agent.plugins.frameworks.laravel.knowledge import lists

            return exposure_probe_records("laravel", lists(context).entries("exposure_probes"))
        if capability == Capability.PROBE_HINTS:  # file layout, no PHP facts
            from agent.plugins.frameworks.laravel.probe_hints import provide_probe_hints

            return provide_probe_hints(context)
        if capability == Capability.MODULE_BOUNDARIES:  # the file list only, no PHP facts
            from agent.plugins.frameworks.laravel.modules import provide_modules

            return provide_modules(context)
        if capability == Capability.CODE_ROLES:  # composer.json, PHPUnit and migration configuration, no PHP facts
            from agent.plugins.frameworks.laravel.code_roles import provide_code_roles

            return provide_code_roles(context)
        if capability == Capability.RUN_HINTS:  # configuration files, no PHP facts
            from agent.plugins.frameworks.laravel.run_hints import provide_run_hints

            return provide_run_hints(context)
        if capability == Capability.TEMPLATES:
            from agent.plugins.frameworks.laravel.localization import provide_templates

            return provide_templates(context)
        if capability == Capability.TRANSLATIONS:  # JSON catalogues need no facts; PHP-array catalogues do
            from agent.plugins.frameworks.laravel.localization import provide_translations

            return provide_translations(context, context.facts("php"))
        from agent.plugins.frameworks.laravel.knowledge import lists

        facts = context.facts("php")
        if facts is None:
            raise CapabilityUnavailable("PHP facts are unavailable for this revision, so Laravel routes cannot be read.")
        if capability == Capability.ROUTE_ANALYSIS:
            return provide_routes(context, facts)
        if capability == Capability.ROUTE_AUTHORIZATION:
            return provide_guards(facts, provide_routes(context, facts), lists(context))
        if capability == Capability.CONFIG_RISKS:
            from agent.plugins.frameworks.laravel.config_risks import provide_config_risks

            return provide_config_risks(context, facts, lists(context))
        return []


def _facts_route_table(laravel_root: Path, facts: "PhpFacts") -> list[dict]:
    """``route:list`` shaped rows from PHP facts."""
    from agent.core.revision import RevisionContext
    from agent.plugins.frameworks.laravel.routes_from_facts import provide_routes, route_table

    return route_table(provide_routes(RevisionContext.from_directory(laravel_root), facts))


_CONTROLLERS_DIR = "app/Http/Controllers/"


def _controllers(facts: "PhpFacts") -> list[dict]:
    """Classes under ``app/Http/Controllers`` and their public method names, from PHP facts."""
    controllers: list[dict] = []
    for cls, file in sorted(facts.classes(), key=lambda item: (str(item[1].get("path") or ""), item[0].get("line") or 0)):
        path = str(file.get("path") or "")
        if not path.startswith(_CONTROLLERS_DIR) or cls.get("kind") != "class" or cls.get("anonymous"):
            continue
        methods = [m["name"] for m in cls.get("methods") or [] if m.get("visibility", "public") == "public"]
        # Laravel's abstract base Controller carries no routes; drop the
        # boilerplate so inventories list real endpoints only.
        if cls.get("name") == "Controller" and not methods:
            continue
        controllers.append({"name": cls.get("name"), "file": path, "methods": methods})
    return controllers


def _runtime_routes(laravel_root: Path) -> list[dict] | None:
    """Best-effort ``php artisan route:list --json``.

    Returns the live route table, or None when the project is not runnable
    (missing vendor / php binary) or the command fails. Never raises.
    """
    import shutil
    import subprocess

    try:
        if not (laravel_root / "vendor" / "autoload.php").is_file():
            return None
        if not (laravel_root / "artisan").is_file():
            return None
        php = shutil.which("php")
        if not php:
            return None
        proc = subprocess.run(
            [php, "artisan", "route:list", "--json"],
            cwd=str(laravel_root),
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
            env={
                **__import__("os").environ,
                "APP_ENV": "testing",
                "APP_KEY": "base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                "APP_DEBUG": "false",
                "DB_CONNECTION": "sqlite",
                "DB_DATABASE": ":memory:",
                "CACHE_DRIVER": "array",
                "SESSION_DRIVER": "array",
                "QUEUE_CONNECTION": "sync",
                "MAIL_MAILER": "array",
            },
        )
        if proc.returncode != 0:
            return None
        data = json.loads(proc.stdout or "[]")
        out = []
        for r in data if isinstance(data, list) else []:
            out.append(
                {
                    "method": str(r.get("method") or "GET"),
                    "uri": str(r.get("uri") or "/"),
                    "action": str(r.get("action") or r.get("controller") or "?"),
                    "name": r.get("name") or None,
                    "middleware": r.get("middleware") or [],
                    "source": "runtime",
                }
            )
        return out or None
    except Exception:  # noqa: BLE001 — runtime path is best-effort
        return None

