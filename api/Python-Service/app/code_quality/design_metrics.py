"""Revision-scoped, deterministic Clean Code design measurements."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import yaml

from telemetry.snapshot import Snapshot, validate_project_id, validate_revision_id

RUBRIC_PATH = Path(__file__).parent / "rubrics" / "clean-code-rubric-3.yml"
RUBRIC_VERSIONS = ("clean-code-rubric-2", "clean-code-rubric-3")

# The ``code-metrics-1`` fields each design metric needs (@.archcore/code-quality/language-fact-producers.spec.md,
# rule 28). ``resolved_types`` stands for cross-file type resolution, which only semantic producers supply.
METRIC_FIELDS: dict[str, tuple[str, ...]] = {
    "lcom4": ("reads_properties", "writes_properties"),
    "fan_out": ("constructor_dependencies", "instantiates"),
    "method_count": (),
    "public_interface_size": (),
    "type_switch": ("type_checks",),
    "concrete_dependencies": ("constructor_dependencies", "resolved_types"),
    "unsupported_overrides": ("throws", "resolved_types"),
    "infrastructure_instantiations": ("instantiates",),
    "max_cyclomatic": ("cyclomatic",),
    "max_nesting": ("max_nesting",),
    "max_params": ("param_count",),
    "max_method_loc": ("loc",),
    "loc": ("loc",),
}
# Chunks indexed before producers stamped ``metric_fields`` came from the PHP CLI (metric profile php-1).
LEGACY_PHP_FIELDS = ("cyclomatic", "max_nesting", "param_count", "reads_properties", "writes_properties",
                     "type_checks", "instantiates", "throws", "constructor_dependencies", "loc", "resolved_types")
VOCABULARY_KINDS = ("infrastructure_prefix", "infrastructure_name", "unsupported_exception")


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def load_rubric(path: Path = RUBRIC_PATH) -> tuple[dict, str]:
    try:
        data = path.read_bytes()
        rubric = yaml.safe_load(data)
        if not isinstance(rubric, dict) or rubric.get("version") not in RUBRIC_VERSIONS or rubric.get("metric_schema") != "code-metrics-1" or rubric.get("score_method") != "design-metrics-2":
            raise ValueError("invalid rubric identity")
        limits = rubric["limits"]
        for key in ("min_candidates_per_principle", "max_candidates", "judge_input_tokens", "body_chars", "reason_chars",
                    "max_chunks", "completion_tokens", "request_token_limit_fallback"):
            if type(limits[key]) is not int or limits[key] <= 0:
                raise ValueError("invalid rubric limit")
        rate = rubric.get("unjudged_default_rate")
        if type(rate) not in (int, float) or not 0 <= rate <= 1:
            raise ValueError("invalid unjudged default rate")
        if not isinstance(rubric["rules"], list) or not rubric["rules"]:
            raise ValueError("missing rules")
        ids = set()
        metrics = {"lcom4", "fan_out", "method_count", "public_interface_size", "type_switch",
                   "concrete_dependencies", "unsupported_overrides", "infrastructure_instantiations",
                   "max_cyclomatic", "max_nesting", "max_params", "max_method_loc", "loc"}
        for rule in rubric["rules"]:
            if (not isinstance(rule, dict) or not isinstance(rule.get("id"), str) or not rule["id"] or rule["id"] in ids
                    or not isinstance(rule.get("principle"), str) or not rule["principle"] or rule.get("metric") not in metrics
                    or type(rule.get("threshold")) not in (int, float) or not math.isfinite(rule["threshold"]) or rule["threshold"] < 0
                    or type(rule.get("penalty")) not in (int, float) or not math.isfinite(rule["penalty"]) or not 0 <= rule["penalty"] <= 100
                    or rule.get("judge") not in ("model", "none") or not isinstance(rule.get("applies_to"), list)
                    or not rule["applies_to"] or not set(rule["applies_to"]) <= {"class", "trait", "enum", "interface"}
                    or type(rule.get("min_method_count", 0)) is not int or rule.get("min_method_count", 0) < 0
                    or (rule["judge"] == "model" and (not isinstance(rule.get("question"), str) or not rule["question"].strip()))):
                raise ValueError("invalid rule")
            ids.add(rule["id"])
        if rubric["version"] == "clean-code-rubric-2":
            # Rubric 2 carried PHP vocabulary; kept only to read and re-score earlier reports.
            if (not isinstance(rubric["unsupported_exceptions"], list) or not all(isinstance(x, str) for x in rubric["unsupported_exceptions"])
                    or not isinstance(rubric["infrastructure"], dict)
                    or any(not isinstance(rubric["infrastructure"].get(k), list)
                           or not all(isinstance(x, str) for x in rubric["infrastructure"][k]) for k in ("names", "prefixes"))):
                raise ValueError("invalid rubric configuration")
        else:
            # Rubric 3 names no language: vocabulary comes from plugins (rule 29); thresholds may be
            # overridden per metric profile (rule 30), and the overrides are part of the file's hash.
            if "unsupported_exceptions" in rubric or "infrastructure" in rubric:
                raise ValueError("rubric 3 must not carry language vocabulary")
            profiles = rubric.get("profiles") or {}
            if not isinstance(profiles, dict):
                raise ValueError("invalid rubric profiles")
            for overrides in profiles.values():
                if not isinstance(overrides, dict) or any(
                        rule_id not in ids or not isinstance(value, dict) or set(value) - {"threshold"}
                        or type(value.get("threshold")) not in (int, float) or value["threshold"] < 0
                        for rule_id, value in overrides.items()):
                    raise ValueError("invalid rubric profile override")
        return rubric, hashlib.sha256(data).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as exc:
        raise ValueError("The Clean Code rubric is missing or invalid; restore it and retry the assessment.") from exc


def _name(value: Any) -> str:
    return value.strip().lstrip("\\").casefold() if isinstance(value, str) else ""


def read_revision_chunks(project_id: str, revision_id: str, snapshot: dict, files: list[str], limit: int) -> tuple[list[dict], bool, str | None]:
    validate_project_id(project_id)
    validate_revision_id(revision_id)
    try:
        from qdrant_client.models import FieldCondition, Filter, MatchValue
        from index.llamaindex_layer import CodePropertyGraph
        collection = Snapshot.from_row(project_id, snapshot).collection
        if (snapshot.get("state") != "ready" or snapshot.get("project_id") != project_id
                or snapshot.get("revision_id") != revision_id or snapshot.get("collection_name") != collection):
            return [], False, "The selected revision does not have a ready matching index."
        from telemetry.snapshot import source_filter
        from index.embedding_rebuild import active_vector_collection
        vector_collection = active_vector_collection(collection)
        if vector_collection is None:
            return [], False, "Rebuild Cohere embeddings for this revision in Knowledge Base before assessment."
        identity = {"project_id": project_id, "revision_id": revision_id, **source_filter(snapshot),
                    "source_archive_sha256": snapshot["source_archive_sha256"], "dirty": False, "collection": vector_collection}
        conditions = Filter(must=[FieldCondition(key=k, match=MatchValue(value=v)) for k, v in identity.items()])
        qdrant = CodePropertyGraph()._get_qdrant()
        rows, offset = [], None
        while True:
            records, offset = qdrant.scroll(collection_name=vector_collection, scroll_filter=conditions,
                                            limit=min(256, limit + 1 - len(rows)), offset=offset,
                                            with_payload=True, with_vectors=False)
            rows.extend(dict(record.payload or {}) for record in records)
            if len(rows) > limit or offset is None:
                break
        partial = len(rows) > limit
        allowed = set(files)
        rows = [row for row in rows[:limit] if all(row.get(k) == v for k, v in identity.items())
                and (row.get("file_path") or row.get("file")) in allowed]
        return rows, partial, None
    except Exception:
        return [], False, "The selected revision's indexed chunks could not be read."


def _components(methods: list[dict], owner: str) -> int:
    return len(_component_groups(methods, owner))


def _component_groups(methods: list[dict], owner: str) -> list[list[dict]]:
    """LCOM4's connected method groups (shared properties or calls on $this), largest first."""
    methods = [m for m in methods if _name(m.get("method_name") or m.get("name")) != "__construct"]
    parent = list(range(len(methods)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    names = {_name(m.get("method_name") or m.get("name")): i for i, m in enumerate(methods)}
    properties = [set(m.get("reads_properties") or []) | set(m.get("writes_properties") or []) for m in methods]
    for i, method in enumerate(methods):
        for j in range(i):
            if properties[i] & properties[j]:
                parent[find(i)] = find(j)
        for call in method.get("called_symbols") or []:
            receiver, sep, name = str(call).rpartition("::")
            if sep and _name(receiver) in {"$this", "this", "self", "static", _name(owner)} and _name(name) in names:
                parent[find(i)] = find(names[_name(name)])
    groups: dict[int, list[dict]] = {}
    for i, method in enumerate(methods):
        groups.setdefault(find(i), []).append(method)
    return sorted(groups.values(), key=lambda group: (-len(group), group[0].get("start_line", 0)))


def vocabulary_from_records(records: list[Any]) -> dict[str, dict[str, set[str]]]:
    """``{language: {kind: {lower-case values}}}`` from ``design_vocabulary`` records (rule 29)."""
    out: dict[str, dict[str, set[str]]] = {}
    for record in records:
        kind = getattr(record, "kind", None)
        if kind in VOCABULARY_KINDS:
            out.setdefault(str(record.language), {k: set() for k in VOCABULARY_KINDS})[kind].add(_name(record.value))
    return out


def _unit_vocabulary(rubric: dict, vocabulary: dict | None, language: str) -> dict[str, set[str]]:
    if rubric["version"] == "clean-code-rubric-2":
        return {"infrastructure_prefix": {_name(p) for p in rubric["infrastructure"]["prefixes"]},
                "infrastructure_name": {_name(n) for n in rubric["infrastructure"]["names"]},
                "unsupported_exception": {_name(x) for x in rubric["unsupported_exceptions"]}}
    return (vocabulary or {}).get(language) or {kind: set() for kind in VOCABULARY_KINDS}


def _metric_fields(chunk: dict) -> tuple[str, ...]:
    fields = chunk.get("metric_fields")
    if isinstance(fields, (list, tuple)):
        return tuple(str(field) for field in fields)
    return LEGACY_PHP_FIELDS if str(chunk.get("language") or "php") == "php" else ()


def missing_field(unit: dict, rule: dict) -> str | None:
    """The first field ``rule`` needs that the unit's producer does not supply (rule 28)."""
    if "metric_fields" not in unit:
        return None   # units built without producer provenance: every field is assumed present
    supplied = set(unit.get("metric_fields") or ())
    return next((field for field in METRIC_FIELDS.get(rule["metric"], ()) if field not in supplied), None)


def threshold(unit: dict, rule: dict) -> float:
    """The rule's threshold, overridden for the unit's metric profile when the rubric says so (rule 30)."""
    override = (unit.get("overrides") or {}).get(rule["id"]) or {}
    return override.get("threshold", rule["threshold"])


def unavailable_rules(units: list[dict], rubric: dict) -> list[dict]:
    """Rules skipped per language because the producer lacks a field: ``{language, rule, missing_field}``."""
    seen: dict[tuple[str, str], str] = {}
    for unit in units:
        for rule in rubric["rules"]:
            field = missing_field(unit, rule)
            if field and unit["declaration"].get("node_type") in rule["applies_to"]:
                seen.setdefault((unit.get("language", "php"), rule["id"]), field)
    return [{"language": language, "rule": rule_id, "missing_field": field}
            for (language, rule_id), field in sorted(seen.items())]


def build_units(chunks: list[dict], rubric: dict, vocabulary: dict | None = None) -> list[dict]:
    """Design units with metrics. ``vocabulary`` comes from :func:`vocabulary_from_records` (rubric 3)."""
    schema = rubric["metric_schema"]
    profiles = rubric.get("profiles") or {}
    declarations = { _name(c.get("fq_symbol_name")): c for c in chunks
                    if c.get("metric_schema") == schema and c.get("node_type") in {"class", "trait", "enum", "interface"} and _name(c.get("fq_symbol_name")) }
    methods: dict[str, list[dict]] = {}
    properties: dict[str, list[str]] = {}
    for c in chunks:
        if c.get("metric_schema") == schema and c.get("node_type") == "method":
            methods.setdefault(_name(c.get("parent_symbol")), []).append(c)
        if c.get("node_type") == "property_group" and c.get("parent_symbol"):
            properties.setdefault(_name(c["parent_symbol"]), []).append(str(c.get("signature") or c.get("symbol_name") or ""))
    units = []
    for owner, declaration in declarations.items():
        ms = sorted(methods.get(owner, []), key=lambda m: (m.get("start_line", 0), _name(m.get("method_name"))))
        dependencies = declaration.get("constructor_dependencies") or []
        related_names = list(declaration.get("implements") or []) + list(declaration.get("extends") or []) + [d.get("type") for d in dependencies if isinstance(d, dict)]
        def resolve(name):
            key = _name(name)
            if key in declarations:
                return key
            imports = declaration.get("imports") or []
            imported = next((_name(item) for item in imports if _name(item).rsplit("\\", 1)[-1] == key), None)
            namespaced = _name(str(declaration.get("namespace") or "") + "\\" + str(name or ""))
            return imported if imported in declarations else namespaced
        related = [declarations[resolved] for name in related_names if (resolved := resolve(name)) in declarations]
        concrete = [d for d in dependencies if isinstance(d, dict) and (target := declarations.get(resolve(d.get("type"))))
                    and target.get("node_type") == "class" and "abstract" not in (target.get("modifiers") or [])]
        contracts = {_name(m.get("method_name")) for item in related for m in methods.get(_name(item.get("fq_symbol_name")), [])}
        language = str(declaration.get("language") or "php")
        vocab = _unit_vocabulary(rubric, vocabulary, language)
        unsupported = {x.rsplit("\\", 1)[-1] for x in vocab["unsupported_exception"]}
        override = [m for m in ms if _name(m.get("method_name")) in contracts and any(_name(x).rsplit("\\", 1)[-1] in unsupported for x in m.get("throws") or [])]
        infra = [m for m in ms if any(_name(x) in vocab["infrastructure_name"] or any(_name(x).startswith(p) for p in vocab["infrastructure_prefix"]) for x in m.get("instantiates") or [])]
        classes = {_name(d.get("type")) for d in dependencies if isinstance(d, dict)}
        for m in ms:
            classes.update(_name(x) for x in m.get("instantiates") or [])
            classes.update(_name(str(x).rpartition("::")[0]) for x in m.get("called_symbols") or [] if "::" in str(x))
        classes -= {"", owner, "self", "static", "$this", "this", "__unknown", "__function", "__global__"}
        maximum = lambda key: max((int(m.get(key) or 0) for m in ms), default=0)
        groups = _component_groups(ms, owner)
        metrics = {"lcom4": len(groups), "fan_out": len(classes), "method_count": len(ms),
                   "public_interface_size": sum(m.get("visibility") in (None, "public") for m in ms),
                   "type_switch": maximum("type_checks"), "concrete_dependencies": len(concrete),
                   "unsupported_overrides": len(override), "infrastructure_instantiations": len(infra),
                   "max_cyclomatic": maximum("cyclomatic"), "max_nesting": maximum("max_nesting"),
                   "max_params": maximum("param_count"), "max_method_loc": maximum("loc"), "loc": int(declaration.get("loc") or 1)}
        profile = declaration.get("metric_profile") or ("php-1" if language == "php" else None)
        units.append({"declaration": declaration, "methods": ms, "related": related, "metrics": metrics, "groups": groups,
                      "language": language, "metric_profile": profile, "metric_fields": _metric_fields(declaration),
                      "overrides": profiles.get(profile) or {},
                      "properties": sorted(properties.get(owner, [])),
                      "flagged": {"type_switch": max(ms, key=lambda m: m.get("type_checks") or 0, default=None),
                                  "unsupported_overrides": override[0] if override else None,
                                  "infrastructure_instantiations": infra[0] if infra else None}})
    return sorted(units, key=lambda u: (u["declaration"].get("file_path", ""), u["declaration"].get("start_line", 0), u["declaration"].get("fq_symbol_name", "")))


def severity(unit: dict, rule: dict) -> float:
    """How far a unit exceeds a rule's threshold, weighted by the rule's penalty (the ranking key)."""
    value = unit["metrics"].get(rule["metric"], 0)
    limit = threshold(unit, rule)
    ratio = value / limit if limit else value + 1
    return ratio * rule["penalty"]


def exceeds(unit: dict, rule: dict) -> bool:
    return (unit["declaration"]["node_type"] in rule["applies_to"] and missing_field(unit, rule) is None
            and unit["metrics"].get(rule["metric"], 0) > threshold(unit, rule)
            and unit["metrics"]["method_count"] >= rule.get("min_method_count", 0))


def _candidate(project_id: str, revision_id: str, units: list[dict], rule: dict, unit: dict, rubric: dict) -> dict:
    dec = unit["declaration"]
    symbol = dec["fq_symbol_name"]
    flagged = unit["flagged"].get(rule["metric"])
    body = (flagged or {}).get("code", "")
    declaration_line = str(dec.get("code") or dec.get("signature") or "").splitlines()
    card = {"symbol": symbol, "declaration": declaration_line[0] if declaration_line else "",
            "methods": [m.get("signature", "") for m in unit["methods"]],
            "properties": unit["properties"],
            "constructor_dependencies": dec.get("constructor_dependencies") or [],
            "metric": rule["metric"], "value": unit["metrics"][rule["metric"]], "threshold": threshold(unit, rule),
            "flagged_method": (flagged or {}).get("signature"), "body": body[:rubric["limits"]["body_chars"]],
            "body_truncated": len(body) > rubric["limits"]["body_chars"],
            "related": [{"symbol": item.get("fq_symbol_name"), "signature": item.get("signature"),
                         "content_hash": item.get("content_hash"),
                         "methods": [m.get("signature", "") for m in units_by_name(units, item).get("methods", [])]} for item in unit["related"]],
            "content_hash": dec.get("content_hash"), "method_hashes": [m.get("content_hash") for m in unit["methods"]]}
    if rule["principle"] == "SRP":
        # Signatures alone left the judge "uncertain" on most SRP cards: show how the class splits.
        card["method_groups"] = _method_groups(unit, rubric)
    evidence_id = "ev_" + digest([project_id, revision_id, rubric["version"], rule["id"], symbol])[:24]
    return {"evidence_id": evidence_id, "principle": rule["principle"], "rule_id": rule["id"], "symbol": symbol,
            "file": dec.get("file_path"), "line": (flagged or dec).get("start_line"),
            "severity": round(severity(unit, rule), 2), "card": card, "card_hash": digest(card), "question": rule["question"]}


MAX_CARD_GROUPS = 6


def _method_groups(unit: dict, rubric: dict) -> list[dict]:
    """LCOM4's disconnected method groups: signatures, properties used, and a code excerpt of each group's
    largest method, sharing twice the rubric's body budget."""
    groups = (unit.get("groups") or [])[:MAX_CARD_GROUPS]
    share = max(200, (rubric["limits"]["body_chars"] * 2) // max(1, len(groups)))
    rows = []
    for group in groups:
        largest = max(group, key=lambda m: int(m.get("loc") or 0))
        code = str(largest.get("code") or "")
        used = sorted({p for m in group for p in [*(m.get("reads_properties") or []), *(m.get("writes_properties") or [])]})
        rows.append({"methods": [m.get("signature", "") for m in group][:12], "properties": used[:12],
                     "excerpt_of": largest.get("signature", ""), "excerpt": code[:share], "excerpt_truncated": len(code) > share})
    return rows


def select_candidates(project_id: str, revision_id: str, units: list[dict], rubric: dict) -> tuple[list[dict], dict]:
    """Threshold-exceeding units ranked by severity across all model-judged rules (rubric 2).

    Each principle first gets up to ``min_candidates_per_principle`` of its most severe units, then
    the rest follow in severity order while the judge's estimated input stays within
    ``judge_input_tokens`` (and ``max_candidates``). The others are counted as unjudged."""
    limits = rubric["limits"]
    counts: dict[str, dict] = {}
    pool = []
    for rule in rubric["rules"]:
        if rule["judge"] != "model":
            continue
        counts.setdefault(rule["principle"], {"exceeding": 0, "judged": 0, "violations": 0, "acceptable": 0,
                                              "uncertain": 0, "unjudged": 0, "estimated": 0})
        for unit in units:
            if exceeds(unit, rule):
                counts[rule["principle"]]["exceeding"] += 1
                dec = unit["declaration"]
                pool.append((severity(unit, rule), dec.get("file_path", ""), dec.get("start_line", 0),
                             dec.get("fq_symbol_name", ""), rule["id"], rule, unit))
    pool.sort(key=lambda item: (-item[0], item[1], item[2], item[3], item[4]))
    chosen: dict[int, dict] = {}
    per_principle: dict[str, int] = {}
    used = 0

    def take(index: int) -> None:
        nonlocal used
        _, _, _, _, _, rule, unit = pool[index]
        candidate = _candidate(project_id, revision_id, units, rule, unit, rubric)
        cost = (len(canonical(candidate["card"])) + len(candidate["question"])) // 4 + 40
        if len(chosen) < limits["max_candidates"] and used + cost <= limits["judge_input_tokens"]:
            chosen[index] = candidate
            used += cost
            per_principle[rule["principle"]] = per_principle.get(rule["principle"], 0) + 1

    for index, item in enumerate(pool):   # every principle's most severe units first
        if per_principle.get(item[5]["principle"], 0) < limits["min_candidates_per_principle"]:
            take(index)
    for index in range(len(pool)):        # then by severity, within the judge budget
        if index not in chosen:
            take(index)
    candidates = [chosen[index] for index in sorted(chosen)]
    for principle, row in counts.items():
        row["unjudged"] = row["exceeding"] - per_principle.get(principle, 0)
    return candidates, counts


def units_by_name(units: list[dict], item: dict) -> dict:
    return next((u for u in units if u["declaration"] is item), {})


def _violation_rates(candidates: list[dict], verdicts: dict, rubric: dict) -> dict[str, float]:
    """Per rule: the share of decisive verdicts that were violations (rule, else principle, else the rubric default)."""
    def rate(rows: list[dict]) -> float | None:
        decisive = [verdicts[c["evidence_id"]]["verdict"] for c in rows if verdicts[c["evidence_id"]]["verdict"] != "uncertain"]
        return round(sum(v == "violation" for v in decisive) / len(decisive), 3) if decisive else None

    rates = {}
    for rule in rubric["rules"]:
        if rule["judge"] == "model":
            by_rule = rate([c for c in candidates if c["rule_id"] == rule["id"]])
            by_principle = rate([c for c in candidates if c["principle"] == rule["principle"]])
            rates[rule["id"]] = next(r for r in (by_rule, by_principle, float(rubric["unjudged_default_rate"])) if r is not None)
    return rates


def score_design(units: list[dict], candidates: list[dict], verdicts: dict, counts: dict, rubric: dict, rubric_hash: str, partial: bool) -> tuple[dict, dict, list[dict]]:
    by_unit_rule = {(c["symbol"], c["rule_id"]): verdicts[c["evidence_id"]] for c in candidates}
    rates = _violation_rates(candidates, verdicts, rubric)
    unit_scores = []
    for unit in units:
        declaration, metrics = unit["declaration"], unit["metrics"]
        score, estimated = 100.0, []
        for rule in rubric["rules"]:
            if not exceeds(unit, rule):
                continue
            verdict = by_unit_rule.get((declaration["fq_symbol_name"], rule["id"]))
            if rule["judge"] == "none" or (verdict and verdict["verdict"] == "violation"):
                score -= rule["penalty"]
            elif rule["judge"] == "model" and verdict is None:
                # Unjudged: the rule's penalty scaled by the violation rate the judge found (rubric 2).
                score -= rule["penalty"] * rates[rule["id"]]
                estimated.append(rule["id"])
                counts[rule["principle"]]["estimated"] = counts[rule["principle"]].get("estimated", 0) + 1
        unit_scores.append({"symbol": declaration["fq_symbol_name"], "file": declaration.get("file_path"),
                            "language": unit.get("language", "php"),
                            "line": declaration.get("start_line"), "loc": max(1, metrics["loc"]),
                            "score": round(max(0.0, score), 2), "metrics": metrics,
                            **({"estimated_rules": estimated} if estimated else {})})
    total_loc = sum(u["loc"] for u in unit_scores)
    score = int(sum(u["score"] * u["loc"] for u in unit_scores) / total_loc + 0.5)
    # Per language as well as combined (@.archcore/code-quality/language-fact-producers.spec.md, rule 31).
    languages: dict[str, dict] = {}
    for row in unit_scores:
        entry = languages.setdefault(row["language"], {"unit_count": 0, "total_loc": 0, "weighted": 0.0})
        entry["unit_count"] += 1
        entry["total_loc"] += row["loc"]
        entry["weighted"] += row["score"] * row["loc"]
    by_language = {language: {"unit_count": entry["unit_count"], "total_loc": entry["total_loc"],
                              "score": int(entry["weighted"] / entry["total_loc"] + 0.5)}
                   for language, entry in sorted(languages.items())}
    observations = []
    persisted_candidates = []
    for candidate in candidates:
        verdict = verdicts[candidate["evidence_id"]]
        principle = counts[candidate["principle"]]
        principle["judged"] += 1
        principle[{"violation": "violations", "acceptable": "acceptable", "uncertain": "uncertain"}[verdict["verdict"]]] += 1
        persisted = {k: v for k, v in candidate.items() if k not in {"card", "question"}}
        persisted_candidates.append(persisted | verdict)
        if verdict["verdict"] == "violation":
            observations.append({"evidence_id": candidate["evidence_id"], "kind": "finding", "category": "clean_code",
                                 "rule": candidate["rule_id"], "file": candidate["file"], "line": candidate["line"],
                                 "message": verdict["reason"], "severity": "INFO", "tool": "design-metrics-1",
                                 "tool_version": rubric["version"], "design_principle": candidate["principle"]})
    uncertain = partial or any(c["uncertain"] or c["unjudged"] for c in counts.values())
    clean_hash = digest({"metric_schema": rubric["metric_schema"], "rubric_version": rubric["version"],
                         "rubric_hash": rubric_hash, "candidates": [{k: v for k, v in c.items() if k != "cache_hit"} for c in persisted_candidates],
                         "unit_scores": unit_scores, "score": score})
    provenance = {"status": "partial" if partial else "complete", "metric_schema": rubric["metric_schema"],
                  "rubric_version": rubric["version"], "rubric_hash": rubric_hash,
                  "rules": [{k: r[k] for k in ("id", "principle", "metric", "threshold", "penalty", "judge")} for r in rubric["rules"]],
                  "limits": rubric["limits"], "candidates": persisted_candidates, "principles": counts,
                  "unit_count": len(unit_scores), "total_loc": total_loc, "unit_scores": unit_scores,
                  "languages": by_language, "unavailable_rules": unavailable_rules(units, rubric),
                  "unjudged_estimate": {"method": "judged-violation-rate", "rates": rates,
                                        "units": sum(1 for u in unit_scores if u.get("estimated_rules")),
                                        "default_rate": rubric["unjudged_default_rate"]},
                  "clean_code_hash": clean_hash}
    category = {"assessed": True, "score": score, "score_method": rubric["score_method"],
                "reason": ("Calculated from revision-scoped design metrics and bounded candidate verdicts"
                           + (f"; {sum(1 for u in unit_scores if u.get('estimated_rules'))} units over a judged threshold "
                              "were not judged and carry an estimated penalty from the judged violation rate."
                              if any(u.get("estimated_rules") for u in unit_scores) else ".")),
                "evidence_ids": [row["evidence_id"] for row in observations],
                "confidence": "low" if uncertain else "high", "assessment_status": "provisional" if uncertain else "scored",
                "confidence_reasons": ["Some candidates or indexed chunks could not be fully assessed."] if uncertain else [],
                "metric_schema": rubric["metric_schema"], "rubric_version": rubric["version"]}
    return category, provenance, observations
