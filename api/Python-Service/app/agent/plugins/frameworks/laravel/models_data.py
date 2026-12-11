"""Laravel data for language-neutral checks: design vocabulary and reachability models.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 29 and 32-33. Matched against
PHP CLI facts (``php-facts-4``), never against source text.
"""
from __future__ import annotations

from agent.core.records import DesignVocabularyRecord, ReachabilityModelRecord

FLOW = "request_input_to_sensitive_sink"
_REQUEST_TYPES = ("Illuminate\\Http\\Request", "Illuminate\\Foundation\\Http\\FormRequest")
_REQUEST_READERS = ("input", "get", "post", "query", "only", "all", "except", "cookie", "header", "file", "json",
                    "string", "integer", "float", "boolean", "date", "enum", "collect", "validated", "safe", "route",
                    "getContent")
# Untyped controller parameters conventionally named $request / $req.
_REQUEST_VARIABLES = ("var:request", "var:req", "prop:request")
_DB = ("Illuminate\\Support\\Facades\\DB", "DB")
_DB_RAW = ("select", "selectOne", "selectResultSets", "cursor", "insert", "update", "delete", "statement",
           "unprepared", "affectingStatement", "raw")
_BUILDER_RAW = ("whereRaw", "orWhereRaw", "havingRaw", "orHavingRaw", "orderByRaw", "groupByRaw", "selectRaw",
                "fromRaw", "joinRaw")


def design_vocabulary() -> list[DesignVocabularyRecord]:
    return [DesignVocabularyRecord("php", "infrastructure_prefix", "illuminate\\database\\", framework="laravel")]


def reachability_models() -> list[ReachabilityModelRecord]:
    of = ReachabilityModelRecord.of
    out = [of("php", FLOW, "source", framework="laravel", call={"kind": "method", "receiver_type": kind, "name": name})
           for kind in _REQUEST_TYPES for name in _REQUEST_READERS]
    out += [of("php", FLOW, "source", framework="laravel", call={"kind": "method", "receiver": receiver, "name": name})
            for receiver in _REQUEST_VARIABLES for name in _REQUEST_READERS]
    out += [of("php", FLOW, "source", framework="laravel", call={"kind": "function", "name": "request"})]
    out += [of("php", FLOW, "source", framework="laravel",
               call={"kind": "static", "class": cls, "name": name})
            for cls in ("Illuminate\\Support\\Facades\\Request", "Request") for name in _REQUEST_READERS]
    out += [of("php", FLOW, "sink", cwe="CWE-89", framework="laravel", call={"kind": "static", "class": cls, "name": name})
            for cls in _DB for name in _DB_RAW]
    out += [of("php", FLOW, "sink", cwe="CWE-89", framework="laravel",
               call={"kind": "method", "chain_root": f"{cls}::connection", "name": name})
            for cls in _DB for name in _DB_RAW]
    out += [of("php", FLOW, "sink", cwe="CWE-89", framework="laravel", call={"kind": "method", "name": name})
            for name in _BUILDER_RAW]
    return out
