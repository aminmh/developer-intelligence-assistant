"""Symfony data for language-neutral checks: design vocabulary and reachability models.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 29 and 32-33. Matched against
PHP CLI facts (``php-facts-4``), never against source text.
"""
from __future__ import annotations

from agent.core.records import DesignVocabularyRecord, ReachabilityModelRecord

FLOW = "request_input_to_sensitive_sink"
_REQUEST = "Symfony\\Component\\HttpFoundation\\Request"
_BAGS = ("query", "request", "attributes", "cookies", "files", "headers")
_BAG_READERS = ("get", "all", "getInt", "getString", "getBoolean", "getAlnum", "getDigits", "filter", "keys")
_DBAL = ("executeQuery", "executeStatement", "executeUpdate", "createNativeQuery", "createQuery")


def design_vocabulary() -> list[DesignVocabularyRecord]:
    return [DesignVocabularyRecord("php", "infrastructure_prefix", value, framework="symfony")
            for value in ("doctrine\\dbal\\", "symfony\\component\\httpclient\\", "symfony\\contracts\\httpclient\\")]


def reachability_models() -> list[ReachabilityModelRecord]:
    of = ReachabilityModelRecord.of
    # $request->query->get('x'): the facts name the receiver var:request->query.
    out = [of("php", FLOW, "source", framework="symfony",
              call={"kind": "method", "receiver": f"var:{variable}->{bag}", "name": name})
           for variable in ("request", "req") for bag in _BAGS for name in _BAG_READERS]
    out += [of("php", FLOW, "source", framework="symfony",
               call={"kind": "method", "receiver_type": _REQUEST, "name": name})
            for name in ("get", "getContent", "toArray", "getPayload")]
    out += [of("php", FLOW, "sink", cwe="CWE-89", framework="symfony", call={"kind": "method", "name": name})
            for name in _DBAL]
    return out
