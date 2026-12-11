"""PHP language data for language-neutral checks: design vocabulary and reachability models.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 29 and 32-33. These are PHP's
own built-ins and widely used packages; framework plugins add their framework's parts.
Values are matched against PHP CLI facts (``php-facts-4``), never against source text.
"""
from __future__ import annotations

from agent.core.records import DesignVocabularyRecord, ReachabilityModelRecord

FLOW = "request_input_to_sensitive_sink"

_INFRASTRUCTURE_PREFIXES = ("aws\\", "guzzlehttp\\", "stripe\\", "predis\\",
                            # Project conventions for an infrastructure layer.
                            "app\\infrastructure\\", "app\\infra\\")
_INFRASTRUCTURE_NAMES = ("pdo", "redis", "mysqli")
_UNSUPPORTED_EXCEPTIONS = ("BadMethodCallException", "UnsupportedOperationException", "NotImplementedException",
                           "LogicException")


def design_vocabulary() -> list[DesignVocabularyRecord]:
    return ([DesignVocabularyRecord("php", "infrastructure_prefix", value) for value in _INFRASTRUCTURE_PREFIXES]
            + [DesignVocabularyRecord("php", "infrastructure_name", value) for value in _INFRASTRUCTURE_NAMES]
            + [DesignVocabularyRecord("php", "unsupported_exception", value) for value in _UNSUPPORTED_EXCEPTIONS]
            # Formats with fixed separators; the localization check reads this (not a design rule).
            + [DesignVocabularyRecord("php", "locale_blind_call", "function:number_format")])


_SUPERGLOBALS = ("$_GET", "$_POST", "$_REQUEST", "$_COOKIE", "$_FILES", "$_SERVER")
# Global functions that run code, commands or deserialization (CWE-94, CWE-78, CWE-502).
_DANGEROUS = {"eval": "CWE-94", "assert": "CWE-94", "create_function": "CWE-94", "exec": "CWE-78",
              "shell_exec": "CWE-78", "system": "CWE-78", "passthru": "CWE-78", "proc_open": "CWE-78",
              "popen": "CWE-78", "pcntl_exec": "CWE-78", "unserialize": "CWE-502"}
_RAW_SQL_FUNCTIONS = ("mysqli_query", "mysqli_multi_query", "mysqli_real_query", "pg_query", "pg_send_query")
_RAW_SQL_HANDLES = {"PDO": ("query", "exec", "prepare"), "mysqli": ("query", "multi_query", "real_query", "prepare")}


def reachability_models() -> list[ReachabilityModelRecord]:
    of = ReachabilityModelRecord.of
    models = [of("php", FLOW, "source", language_input={"kind": "superglobal", "name": name}) for name in _SUPERGLOBALS]
    models.append(of("php", FLOW, "source", language_input={"kind": "stream", "name": "php://input"}))
    models += [of("php", FLOW, "sink", cwe=cwe, call={"kind": "function", "name": name})
               for name, cwe in sorted(_DANGEROUS.items())]
    models += [of("php", FLOW, "sink", cwe="CWE-89", call={"kind": "function", "name": name})
               for name in _RAW_SQL_FUNCTIONS]
    models += [of("php", FLOW, "sink", cwe="CWE-89", call={"kind": "method", "receiver_type": handle, "name": name})
               for handle, names in sorted(_RAW_SQL_HANDLES.items()) for name in names]
    return models
