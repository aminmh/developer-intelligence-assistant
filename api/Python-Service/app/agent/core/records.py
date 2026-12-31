"""Normalized, framework-neutral records that framework plugins provide.

Decision: @.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md.
A framework plugin turns language facts and configuration into these records
(one record type per capability); Code Quality checks read only these records
and never name a framework. Paths are relative to the revision root; lines are 1-based.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class RouteRecord:
    """Capability ``route_analysis``: one HTTP route and the code that handles it."""

    framework: str
    methods: tuple[str, ...]          # ("GET",); ("ANY",) when unrestricted
    path: str                          # template, e.g. "/api/users/{id}"
    handler: str | None                # "App\\Controller\\UserController::show" when known
    file: str
    line: int
    name: str | None = None
    middleware: tuple[str, ...] = ()   # framework middleware names applied to the route
    symbol: str | None = None          # the handler's name in the code graph, when it differs from ``handler``
    # "assumed": nothing DIA can follow loads the route's file, so a prefix or middleware set there is missing here
    load: str = "traced"


@dataclass(frozen=True)
class GuardRecord:
    """Capability ``route_authorization``: an authorization check on a route handler."""

    framework: str
    handler: str | None                # handler symbol, or None for a route-level guard
    route: str | None                  # "/path" or "METHOD /path" when the guard is attached to a route, not a handler
    kind: str                          # "attribute" | "annotation" | "call" | "middleware"
    requirement: str                   # role, permission, ability or expression as written
    public: bool                       # True when the guard explicitly allows anonymous access
    file: str
    line: int


@dataclass(frozen=True)
class AccessRuleRecord:
    """Capability ``route_authorization``: an ordered path-based access rule.

    Rules are evaluated layer by layer (lowest ``layer`` first); within a layer the
    first matching rule wins. A matching rule with requirements protects the route,
    a ``public`` one makes it explicitly public, and one with neither leaves it
    unprotected, unless it is a ``passthrough`` rule, which hands the decision to
    the next layer (for example a firewall that only enables authentication).
    """

    framework: str
    order: int
    path_pattern: str                  # regular expression as configured; "" matches every path
    methods: tuple[str, ...]           # empty means any method
    requirements: tuple[str, ...]      # roles or abilities; empty means none required
    public: bool
    conditional: bool                  # depends on host, IP, port or other request properties
    file: str
    line: int
    layer: int = 0
    passthrough: bool = False
    label: str = ""                    # how the report names the rule, e.g. "access_control rule 2"


@dataclass(frozen=True)
class TranslationRecord:
    """Capability ``translations``: one catalog of one locale."""

    framework: str
    domain: str
    locale: str
    file: str
    messages: tuple[tuple[str, str], ...]   # (key, message)


@dataclass(frozen=True)
class TemplateRecord:
    """Capability ``templates``: one view or e-mail template."""

    framework: str
    engine: str                        # "twig" | "blade" | "html" | ...
    file: str
    kind: str = "view"                 # "view" | "email" | "pdf"


@dataclass(frozen=True)
class TestRecord:
    """Capability ``test_conventions``: one test class and what it exercises."""

    framework: str
    file: str
    test_class: str
    methods: tuple[str, ...]
    references: tuple[str, ...] = ()   # symbols or route paths the tests call
    notes: tuple[str, ...] = ()        # e.g. "disables tenant filter"
    references_cut: bool = False       # it refers to more than ``references`` holds


@dataclass(frozen=True)
class SourceLinkRecord:
    """Capability ``source_links``: what one source file loads, and what each of its parts uses.

    ``loads`` errs on the side of too many files, ``uses`` on the side of too few names. So a file that no test
    loads has no test, a part that a test's code leads to has one, and anything between the two is not known.
    A part is a top-level name (``total``, ``Cart``), a method (``Cart.checkout``), or ``""`` for the other code.
    """

    language: str
    file: str
    names: tuple[str, ...]                              # top-level functions, classes and values
    loads: tuple[str, ...] = ()                         # project files that reading this one may load
    uses: tuple[tuple[str, str, str], ...] = ()         # (part here, file, top-level name there)
    members: tuple[tuple[str, str], ...] = ()           # (part here, member it calls or reads)
    methods: tuple[tuple[str, str], ...] = ()           # (class, method); constructors run with the class
    replaces: tuple[tuple[str, str], ...] = ()          # (file, name) a mock takes the place of; "" for the file
    called: tuple[tuple[int, int], ...] = ()            # lines that run only when a function is called
    unfollowed: str | None = None                       # why ``loads`` may miss a file


@dataclass(frozen=True)
class ConfigRiskRecord:
    """Capability ``config_risks``: a risky framework setting."""

    framework: str
    rule: str
    category: str                      # assessment category, e.g. "security", "performance"
    severity: str                      # "error" | "warning" | "info"
    message: str
    file: str
    line: int
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExposureProbeRecord:
    """Capability ``exposure_probes``: one safe request whose answer shows a framework tool exposed.

    ``risk_rules`` names the ``ConfigRiskRecord`` rules the probe confirms; ``statuses``, ``body_contains``
    (every string must appear) and ``location_contains`` form its signature. ``source`` is the framework
    guidance the probe follows. Live spec clause 16; checks read only these fields, never a framework name.
    """

    framework: str
    probe: str
    method: str                        # "GET" or "HEAD"
    path: str
    statuses: tuple[int, ...]
    rule: str
    severity: str
    message: str
    category: str = "security"
    risk_rules: tuple[str, ...] = ()
    body_contains: tuple[str, ...] = ()
    location_contains: str | None = None
    source: str | None = None


def exposure_probe_records(framework: str, entries: list[dict[str, Any]]) -> list[ExposureProbeRecord]:
    """``exposure_probes`` entries of a plugin's ``knowledge.yml`` as records; malformed entries are skipped."""
    records = []
    for entry in entries:
        method = str(entry.get("method") or "GET").upper()
        path = entry.get("path")
        if method not in {"GET", "HEAD"} or not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            continue
        records.append(ExposureProbeRecord(
            framework=framework, probe=str(entry["value"]), method=method, path=path,
            statuses=tuple(int(code) for code in entry.get("statuses") or (200,)),
            rule=str(entry.get("rule") or "live-framework-tool-exposed"), severity=str(entry.get("severity") or "error"),
            message=str(entry.get("message") or ""), category=str(entry.get("category") or "security"),
            risk_rules=tuple(str(rule) for rule in entry.get("risk_rules") or ()),
            body_contains=tuple(str(text) for text in entry.get("body_contains") or ()),
            location_contains=entry.get("location_contains"), source=entry.get("source")))
    return records


@dataclass(frozen=True)
class TaintStubRecord:
    """Capability ``taint_model``: a framework's taint sources and sinks for a taint analyzer.

    ``content`` is analyzer input (for ``psalm``, a ``.phpstub`` of declarations with
    ``@psalm-taint-source`` / ``@psalm-taint-sink`` annotations); it is parsed, never executed.
    """

    framework: str
    analyzer: str                      # "psalm"
    name: str                          # file name, e.g. "laravel.phpstub"
    content: str


@dataclass(frozen=True)
class RunHintRecord:
    """Capability ``run_hints``: one thing a developer needs to start the application.

    Hints are shown to the developer as a checklist; the app never runs a ``command``.
    """

    framework: str
    kind: str                          # "env" | "service" | "command" | "port" | "note"
    name: str                          # variable, service or step name
    detail: str                        # what to do or why it is needed
    file: str = ""                     # where the hint comes from, relative to the revision root
    line: int | None = None

@dataclass(frozen=True)
class CodeRoleRecord:
    """Capability ``code_roles``: files under ``pattern`` hold code that is not production code.

    Production is the default role and is never recorded, so a missing record can only make the
    regression check stricter (@.archcore/regression/regression-verdicts-cover-production-code-only.adr.md).
    """

    framework: str
    role: str                          # "test" | "migration" | "generated"
    pattern: str                       # a directory ending in "/", or an fnmatch glob, relative to the revision root
    source: str = ""                   # the file the record was read from
    line: int | None = None

@dataclass(frozen=True)
class ModuleRecord:
    """Capability ``module_boundaries``: files under ``pattern`` form one module in one architectural layer.

    Boundary rules name modules or layers; the regression check diffs dependencies between modules
    (@.archcore/regression/dependency-and-boundary-diff.spec.md).
    """

    framework: str
    pattern: str                       # a directory ending in "/", relative to the revision root
    module: str                        # the module key, e.g. "src/Controller"
    layer: str                         # e.g. "Controller", "Repository", "Entity"
    source: str = ""


@dataclass(frozen=True)
class ParamHintRecord:
    """Capability ``probe_hints``: a file that tells where request parameter values come from.

    The regression check reads a bounded excerpt of ``file`` and lets the model propose route
    parameters, query strings and bodies from it; the record itself carries no values.
    """

    framework: str
    kind: str                          # "seeder" | "factory" | "fixture" | "validation" | "binding"
    name: str                          # class or fixture name
    file: str                          # relative to the revision root
    line: int | None = None
    handler: str | None = None         # handler symbol the hint applies to, when known


@dataclass(frozen=True)
class TestTemplateRecord:
    """Capability ``characterization_tests``: how this project's test runner expresses a recorded HTTP exchange.

    Templates are plain text with placeholders the regression check fills; nothing here is executed.
    ``file`` and ``file_template`` take ``{name}`` and ``{tests}``; ``route_test`` takes ``{test_name}``,
    ``{title}``, ``{note}``, ``{method}``, ``{path}``, ``{body}``, ``{status}`` and ``{assertions}``;
    ``json_assertion`` takes ``{dot_path}``, ``{bracket_path}`` and ``{value}``; ``text_assertion`` takes
    ``{text}``. String placeholders arrive as single-quoted literals with backslash escapes.
    """

    framework: str
    runner: str                        # "phpunit" | "pest" | "pytest" | ...
    language: str                      # language of the generated file, for prompts and display
    file: str                          # path of the generated file, with {name}
    file_template: str
    route_test: str
    json_assertion: str
    text_assertion: str
    json_value: str                    # wraps a JSON literal into a value, with {json}
    no_body: str                       # value for a request without a body
    true_literal: str = "true"
    false_literal: str = "false"
    null_literal: str = "null"
    uses_dot_path: bool = True         # dot paths cannot address keys that contain dots
    run_command: str = ""
    setup_note: str = ""               # how to point the tests at the data the baseline was recorded on
    package: str = ""                  # the framework package the template is written against
    verified_range: tuple[str, str] = ()  # (lowest, below) versions of ``package`` a real run passed on; () when never run


@dataclass(frozen=True)
class PageRecord:
    """Capability ``page_routes``: one client-side page of a front end (a router entry or a file-based page).

    Pages are tested in a browser, not over plain HTTP: a single-page app answers every path with the same
    HTML, so only a rendered page shows what changed.
    """

    framework: str
    path: str                          # "/orders/{id}"; parameters in braces
    component: str | None              # the component that renders it, when known
    file: str                          # where the route is declared (or the page file itself)
    line: int
    params: tuple[str, ...] = ()       # parameter names a test needs a real value for
    origin: str = ""                   # where the app's dev server listens by default, "" when the plugin cannot tell


@dataclass(frozen=True)
class AssertionRecord:
    """One assertion inside a test (capability ``test_assertions``).

    ``strength`` is on the scale of @api/Python-Service/app/agent/core/assertion_strength.py (4 exact, 3 equal,
    2 partial, 1 presence, 0 a project helper of unknown strength); the language plugin places each
    runner's assertions on it. ``subject_digest`` and ``expected_digest`` hash the checked value and the
    expected value without positions, so an assertion can be followed across revisions.
    """

    kind: str                          # as written: "assertSame", "toEqual", "assert ==", "assertEqual"
    strength: int
    line: int
    subject_digest: str = ""
    expected_digest: str = ""
    expected_text: str = ""            # the expected value as written, cut to 200 characters
    negated: bool = False


@dataclass(frozen=True)
class ApiMockRecord:
    """One faked API response in a front-end test (capability ``test_assertions``).

    ``shape`` holds field names and JSON types only, never values: ``(("id", "number"), ("items[].price", "number"))``.
    """

    method: str                        # "GET", or "*" when any method matches
    address: str                       # the path as written, or "" when it is built at run time
    status: int | None
    shape: tuple[tuple[str, str], ...]
    line: int
    source: str                        # "msw" | "module_mock" | "page_route" | "cy_intercept" | "axios_mock" | "fixture_file"
    resolved: bool = True              # False when the address or body is built at run time
    client: str = ""                   # module mocks: the mocked function, "src/api.ts#getOrders"
    file: str = ""                     # set when the mock sits in another file than the test (an MSW handlers module)


@dataclass(frozen=True)
class TestCaseRecord:
    """Capability ``test_assertions``: one test and what is inside it.

    Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md (Surface). ``test_id`` is the
    class and method (``OrderTest::test_total``) or the describe path and title (``orders > totals``);
    ``marker`` is ``skip``, ``xfail``, ``todo`` or ``focus`` when one applies. ``body_digest`` hashes the
    test body without positions, so a moved test keeps its match.
    """

    language: str
    runner: str
    file: str
    test_id: str
    line: int
    end_line: int = 0
    marker: str | None = None
    marker_text: str = ""
    assertions: tuple[AssertionRecord, ...] = ()
    mocks: tuple[str, ...] = ()        # patched or mocked targets, dotted or Class::method
    body_digest: str = ""
    api_mocks: tuple[ApiMockRecord, ...] = ()


@dataclass(frozen=True)
class TestFileGapRecord:
    """Capability ``test_assertions``: a test file the provider could not read, and why."""

    language: str
    file: str
    reason: str


@dataclass(frozen=True)
class CoverageIgnoreRecord:
    """Capability ``test_assertions``: a comment that leaves code out of coverage (``pragma: no cover``)."""

    language: str
    file: str
    line: int
    text: str


@dataclass(frozen=True)
class PackageRecord:
    """Capability ``installed_packages``: one package a lockfile pins, as the project runs it.

    ``version`` is normalized (``7.4.18``); ``tag`` is the version as the lockfile writes it (``v7.4.18``);
    ``reference`` is the source commit when the lockfile records one. ``path`` is where the installed copy
    lives inside the revision (``vendor/symfony/http-foundation``), whether or not the upload contains it.
    """

    ecosystem: str                     # "composer" | "npm" | "pypi" | ...
    name: str
    version: str
    tag: str
    lockfile: str
    path: str
    repository: str | None = None      # "owner/repo" on GitHub when known
    reference: str | None = None       # source commit
    dev: bool = False


@dataclass(frozen=True)
class DocSourceRecord:
    """Capability ``doc_sources``: where a framework keeps documentation outside its package.

    ``package`` is the framework's own package as lockfiles name it. ``repository`` holds the guides, read
    at ``ref`` filled with the version line (``{major}.x`` gives ``13.x``). ``topics`` maps a topic word
    prefix to a file (``("test", "http-tests.md")``); ``upgrade_path`` is the guide for upgrading to a major line.
    File paths may hold ``{major}`` and ``{minor}`` too (``en/{major}x/guide/routing.mdx``). ``versions``, a range
    such as ``">=14.1 <15.0"``, limits the record to the installed lines whose guides have that layout.
    """

    framework: str
    package: str
    repository: str                    # "owner/repo" on GitHub
    ref: str                           # branch or tag with {major} and {minor}
    upgrade_path: str = ""             # one guide per major line; empty when there is none
    topics: tuple[tuple[str, str], ...] = ()
    versions: str = ""                 # installed versions this layout applies to; empty: every version


# -- Language plugin records (@.archcore/code-quality/language-fact-producers.spec.md) ---------------


@dataclass(frozen=True)
class ProducerRecord:
    """Capability ``language_facts``: one registered producer of a language plugin (spec rule 5).

    ``spec`` is a ``producers.contract.ProducerSpec``; kept as ``Any`` so this module stays free of
    producer imports.
    """

    language: str
    spec: Any


@dataclass(frozen=True)
class MetricProfileRecord:
    """Capability ``code_metrics``: how one producer maps ``code-metrics-1`` onto a language (rule 26)."""

    language: str
    profile: str                       # "php-1", "python-1"
    producer: str
    unit_kinds: tuple[str, ...]        # declaration kinds that form design units
    decision_points: tuple[str, ...]   # constructs counted for ``cyclomatic``
    nesting: tuple[str, ...]           # constructs counted for ``max_nesting``
    type_checks: tuple[str, ...]       # expressions counted as ``type_checks``
    fields: tuple[str, ...]            # ``code-metrics-1`` fields the producer supplies


@dataclass(frozen=True)
class DesignVocabularyRecord:
    """Capability ``design_vocabulary``: one language or framework term the design rules use (rule 29).

    ``kind`` is ``infrastructure_prefix`` (a lower-case namespace or module prefix such as
    ``illuminate\\database\\``), ``infrastructure_name`` (a lower-case type name such as ``pdo``) or
    ``unsupported_exception`` (an exception type that signals an unsupported override).
    ``locale_blind_call`` (``<call kind>:<name>``, e.g. ``function:number_format``) names a call that
    formats numbers with fixed separators; the localization check matches it against call facts.
    """

    language: str
    kind: str
    value: str
    framework: str | None = None


@dataclass(frozen=True)
class ReachabilityModelRecord:
    """Capability ``reachability_model``: one source or sink for call-reachability traces (rules 32-33).

    ``match`` is a tagged mapping over producer facts, never a regex over source text:
    ``{"callee_symbol": "Fqn::method"}``; ``{"call": {"name": ..., "static_class": ...}}`` (or
    ``receiver_kind`` / ``receiver_type`` instead of ``static_class``); or
    ``{"language_input": {"kind": "superglobal" | "stream" | "builtin", "name": ...}}``.
    Stored as a tuple of pairs so the record stays hashable.
    """

    language: str
    flow_type: str
    role: str                          # "source" | "sink"
    match: tuple[tuple[str, Any], ...]
    cwe: str | None = None
    framework: str | None = None

    def match_dict(self) -> dict[str, Any]:
        return {key: dict(value) if isinstance(value, tuple) else value for key, value in self.match}

    @classmethod
    def of(cls, language: str, flow_type: str, role: str, *, cwe: str | None = None,
           framework: str | None = None, **match: Any) -> "ReachabilityModelRecord":
        """``ReachabilityModelRecord.of("php", flow, "sink", call={"kind": "function", "name": "exec"})``."""
        if len(match) != 1 or next(iter(match)) not in ("callee_symbol", "call", "language_input"):
            raise ValueError("a reachability model names exactly one of callee_symbol, call or language_input")
        key, value = next(iter(match.items()))
        frozen = tuple(sorted(value.items())) if isinstance(value, dict) else value
        return cls(language=language, flow_type=flow_type, role=role, match=((key, frozen),), cwe=cwe,
                   framework=framework)


@dataclass(frozen=True)
class ToolchainRecord:
    """Capability ``toolchain``: one piece of a language's tooling that checks read as data (rule 38).

    ``kind`` and what the optional fields mean for it:

    - ``build_tool``, ``test_runner``, ``quality_tool``: ``name`` is the command (``phpunit``,
      ``eslint``); ``evidence`` names files that show it is used.
    - ``script_source``: project scripts. ``evidence`` is the manifest (``composer.json``), ``key``
      the JSON path of the scripts (``scripts``), ``runners`` the commands that run them
      (``npm``, ``yarn``), ``builtins`` the runner's own subcommands, which are not scripts.
    - ``version_source``: where the toolchain ``name`` (``php``, ``node``) version is declared.
      ``evidence`` is the file; ``key`` a JSON path in it (``require.php``), or None when the whole
      file is the version (``.nvmrc``); ``pinned`` an exact runtime choice rather than a range;
      ``aliases`` how documentation names the toolchain (``Node.js``).
    - ``version_image``: container or CI images that run the toolchain ``name``; ``evidence`` holds
      glob patterns for the image's last path segment (``php*``, ``*-php*``), whose tag is the version.
    - ``tool_dir``: a folder of installed tool commands (``vendor/bin``); ``evidence`` is the lock
      file listing them and ``key`` the comma-separated JSON paths of their names
      (``packages[].bin,packages-dev[].bin``).
    """

    language: str
    kind: str
    name: str
    evidence: tuple[str, ...] = ()
    framework: str | None = None
    key: str | None = None
    pinned: bool = False
    runners: tuple[str, ...] = ()
    builtins: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()


def record_dict(record: Any) -> dict[str, Any]:
    return asdict(record)
