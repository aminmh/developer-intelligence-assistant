"""Go language plugin: the Tree-sitter Go producer with metric profile ``go-1`` (syntax tier).

Spec: @.archcore/code-quality/language-fact-producers.spec.md. Go is read by the generic
Tree-sitter producer (@api/Python-Service/app/projects/ts_index.py), which also emits Go design
metrics and call facts (@api/Python-Service/app/projects/go_facts.py). This plugin adds what checks
need to read them: design vocabulary, reachability models for the standard library's HTTP
inputs and SQL, command and HTML sinks, and toolchain records. Web frameworks (Gin, Echo, Chi)
are not modelled.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from agent.core.capability import Capability
from agent.plugins.languages.base import SourceLanguagePlugin
from agent.plugins.languages.tree_sitter import tree_sitter_spec
from projects.go_facts import METRIC_FIELDS, METRIC_PROFILE

if TYPE_CHECKING:
    from agent.core.revision import RevisionContext

GO_EXTENSIONS = (".go",)
GO_VERSION = "tree-sitter-go-2"   # 2: code-metrics-1 under profile go-1, and go-facts-1
FLOW = "request_input_to_sensitive_sink"

# Design vocabulary (rule 29), matched against `go-1` instantiation names: `<import path>.<Name>`.
_INFRASTRUCTURE_PREFIXES = ("database/sql.", "net/http.", "net/smtp.", "os/exec.", "github.com/aws/aws-sdk-go",
                            "cloud.google.com/go/", "github.com/redis/go-redis/", "github.com/go-redis/redis/",
                            "go.mongodb.org/mongo-driver/", "gorm.io/gorm.", "github.com/jackc/pgx/",
                            "github.com/lib/pq.", "github.com/jmoiron/sqlx.", "github.com/go-sql-driver/mysql.",
                            "google.golang.org/grpc.", "github.com/segmentio/kafka-go.", "github.com/rabbitmq/amqp091-go.")

# Reachability models (rules 32-33) over Go call facts.
_REQUEST = "net/http.Request"
_REQUEST_FIELDS = ("Body", "URL", "Form", "PostForm", "Header", "MultipartForm", "RequestURI")
_REQUEST_METHODS = ("FormValue", "PostFormValue", "FormFile", "Cookie", "Cookies", "UserAgent", "Referer")
_SQL_HANDLES = ("database/sql.DB", "database/sql.Tx", "database/sql.Conn")
_SQL_METHODS = ("Query", "QueryRow", "Exec", "QueryContext", "QueryRowContext", "ExecContext", "Prepare",
                "PrepareContext")
_COMMANDS = ("os/exec.Command", "os/exec.CommandContext", "syscall.Exec")
_HTML = ("html/template.HTML", "html/template.JS", "html/template.URL", "html/template.HTMLAttr")
_TOOLCHAIN = (("build_tool", "go", ("go.mod", "go.sum")), ("quality_tool", "golangci-lint", (".golangci.yml", ".golangci.yaml")),
              ("quality_tool", "staticcheck", ("staticcheck.conf",)), ("test_runner", "gotestsum", ()))


def go_spec():
    from dataclasses import replace

    return replace(tree_sitter_spec("go", GO_EXTENSIONS), version=GO_VERSION, metric_profile=METRIC_PROFILE,
                   metric_fields=METRIC_FIELDS)


def design_vocabulary() -> list:
    from agent.core.records import DesignVocabularyRecord

    return [DesignVocabularyRecord("go", "infrastructure_prefix", value) for value in _INFRASTRUCTURE_PREFIXES]


def reachability_models() -> list:
    from agent.core.records import ReachabilityModelRecord

    of = ReachabilityModelRecord.of
    models = [of("go", FLOW, "source", language_input={"kind": "field_read", "name": f"{_REQUEST}.{name}"})
              for name in _REQUEST_FIELDS]
    models += [of("go", FLOW, "source", call={"kind": "method", "receiver_type": _REQUEST, "name": name})
               for name in _REQUEST_METHODS]
    models += [of("go", FLOW, "sink", cwe="CWE-89", call={"kind": "method", "receiver_type": handle, "name": name})
               for handle in _SQL_HANDLES for name in _SQL_METHODS]
    models += [of("go", FLOW, "sink", cwe="CWE-78", call={"kind": "function", "symbol": symbol}) for symbol in _COMMANDS]
    models += [of("go", FLOW, "sink", cwe="CWE-79", call={"kind": "function", "symbol": symbol}) for symbol in _HTML]
    return models


def toolchain() -> list:
    from agent.core.records import ToolchainRecord

    return [*(ToolchainRecord("go", kind, name, evidence) for kind, name, evidence in _TOOLCHAIN),
            ToolchainRecord("go", "version_image", "go", ("golang",))]


class GoLanguagePlugin(SourceLanguagePlugin):
    capabilities = (Capability.LANGUAGE_FACTS, Capability.CODE_METRICS, Capability.DESIGN_VOCABULARY,
                    Capability.REACHABILITY_MODEL)

    def __init__(self) -> None:
        super().__init__("go", GO_EXTENSIONS, [go_spec()], toolchain())

    def provide(self, capability: Capability, context: "RevisionContext") -> list:
        from agent.core.records import MetricProfileRecord

        if capability == Capability.CODE_METRICS:
            return [MetricProfileRecord(
                language="go", profile=METRIC_PROFILE, producer="tree-sitter-go", unit_kinds=("class",),
                decision_points=("if", "for", "case", "type case", "select case", "&&", "||"),
                nesting=("if", "for", "switch", "type switch", "select"),
                type_checks=("type switch", "type assertion"), fields=METRIC_FIELDS)]
        if capability == Capability.DESIGN_VOCABULARY:
            return design_vocabulary()
        if capability == Capability.REACHABILITY_MODEL:
            return reachability_models()
        return super().provide(capability, context)
