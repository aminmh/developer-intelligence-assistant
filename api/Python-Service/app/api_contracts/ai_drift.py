"""Back-end code changes that may change an API operation, found through the symbol graph and judged by AI.

Spec: @.archcore/frontend-assist/contract-change-notifications.spec.md (code drift, AI review).

Nothing here knows a framework or a project. Between two provider revisions:

1. the change impact engine (@api/Python-Service/app/inspection/impact_service.py, base-revision input)
   finds the symbols whose bodies changed and walks callers and references up to route handlers;
2. handlers that share a rare identifier with the changed lines are added (a serialization group, a DTO,
   a config key: links the call graph does not record), by plain token matching on the handler's body;
3. each candidate route is matched to the contract operations it serves;
4. the AI model reads the changed code, the call path to the handler, and each operation's contract
   (parameters, request body, responses) and says whether the request or response changes, which
   fields, and how sure it is.

AI findings are capped at ``risky``: they warn, they never mark consumer code as an error. Operations the
model did not review (no model, source sharing off, over the per-change budget) are still reported, as
``code_behind_operation_changed``, so a code change is never silent.

Finding the candidates and asking the model are two steps, because the second one is slow: the change is
recorded after the first, and @api/Python-Service/app/api_contracts/review.py does the second in the background
(@.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md clauses 18-29).
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from api_contracts.conformance import ContractIndex, infer_prefix

log = logging.getLogger(__name__)

MAX_REVIEWED_OPERATIONS = 12     # operations sent to the model per change (nearest to the changed code first)
MAX_CHANGED_FILES = 8
DIFF_CONTEXT_LINES = 8
MAX_DIFF_CHARS_PER_FILE = 4000
MAX_PROMPT_DIFF_CHARS = 16000
MAX_CONTRACT_CHARS = 3000
IMPACT_DEPTH = 4
IMPACT_MAX_NODES = 600
MODEL_TIMEOUT_SECONDS = 120.0

RUNNING = "AI review is running."
CONSENT_OFF = "not reviewed by AI: sending source to the AI model is turned off for this project."
NO_MODEL = "not reviewed by AI: no AI model is configured."

SYSTEM_PROMPT = """You review back-end code changes for their effect on an HTTP API's consumers.
You get unified diffs of the changed code and, for each API operation whose handler can reach that code,
the call path from the handler to the changed code and the operation's documented contract.
For each operation decide whether the change alters what a consumer sends or receives: fields added,
removed, renamed or retyped, a value now null or omitted, status codes, validation, pagination, or
serialization. Judge only from the code shown; if the diff cannot affect the operation, say "none".
Answer with JSON only:
{"operations": [{"operation": "<as given>", "affects": "none|request|response|both",
  "severity": "breaking|risky|safe", "fields": ["<field or path>", ...],
  "explanation": "<one or two sentences a front-end developer understands>", "confidence": <0..1>}]}"""


PATCH_SYSTEM_PROMPT = """You keep an OpenAPI contract in step with the back-end code that serves it.
You get unified diffs of a code change, what was found about it, and the current contract of each affected operation.
Write the updated OpenAPI for those operations only, as a YAML fragment starting at `paths:` (and `components:` for
schemas you change), in the same OpenAPI version, so a developer can merge it into their document. Change only what
the diff shows; keep everything else as it is. Answer with JSON only:
{"patch_yaml": "<YAML fragment>", "explanation": "<two or three sentences on what changed and why>"}"""


class Reviewer:
    """Calls the configured model, sending source only where the project allows it."""

    RETRY_DELAYS = (3.0, 10.0)   # remote models fail transiently (rate limits, cold starts); consent is never retried

    def __init__(self, model_call: Callable[..., Any] | None = None, sleep: Callable[[float], None] | None = None,
                 system: str = SYSTEM_PROMPT, time_left: Callable[[], float] | None = None):
        """``time_left`` gives the seconds until an answer is no longer useful; without it there is no limit."""
        self.model_call = model_call
        self.sleep = sleep
        self.system = system
        self.time_left = time_left or (lambda: float("inf"))

    def __call__(self, project_id: str, prompt: dict[str, Any]) -> dict[str, Any]:
        import time

        from runtime import llm
        from telemetry.analysis import _parse_model_json

        provider = "remote" if llm.remote_configured() else "local"
        if provider == "remote":
            from infra.remote_consent import require_remote_source_allowed
            require_remote_source_allowed(project_id)       # raises when source may not leave
        call = self.model_call or llm.complete_with_model
        for attempt, delay in enumerate((*self.RETRY_DELAYS, None)):
            left = self.time_left()
            if left <= 0:
                raise TimeoutError("There was no time left to ask the model.")
            try:
                content, _model, used = call(json.dumps(prompt, ensure_ascii=False), system=self.system,
                                             temperature=0.1, max_tokens=1800, provider=provider,
                                             timeout=min(MODEL_TIMEOUT_SECONDS, left),
                                             fallback_to_local=False)
                if provider == "remote" and used != "remote":
                    raise RuntimeError("The remote model did not answer.")
                return _parse_model_json(content)
            except Exception as exc:  # noqa: BLE001 — retried, then reported by the caller
                if delay is None or delay >= self.time_left():
                    raise
                log.info("contract_ai_drift_retry attempt=%s error_type=%s", attempt + 1, type(exc).__name__)
                (self.sleep or time.sleep)(delay)
        raise RuntimeError("unreachable")


def _locate(root: Path, relative: str) -> Path | None:
    """A report path (relative to the revision's source root) under an application folder."""
    if not relative:
        return None
    parts = Path(relative).parts
    for skip in range(len(parts)):
        candidate = root.joinpath(*parts[skip:])
        if candidate.is_file():
            return candidate
    return None


def _diff(old_root: Path, new_root: Path, relative: str) -> str:
    new, old = _locate(new_root, relative), _locate(old_root, relative)
    read = lambda path: path.read_text(encoding="utf-8", errors="replace").splitlines() if path else []  # noqa: E731
    # Eight lines of context: enough to show the declaration an edited attribute or annotation belongs to, so the
    # model never has to guess which field a change affects.
    text = "\n".join(difflib.unified_diff(read(old), read(new), f"a/{relative}", f"b/{relative}", n=DIFF_CONTEXT_LINES,
                                         lineterm=""))
    return text[:MAX_DIFF_CHARS_PER_FILE] + ("\n… (diff cut)" if len(text) > MAX_DIFF_CHARS_PER_FILE else "")


def _contract(operation: dict[str, Any]) -> str:
    text = json.dumps({key: operation.get(key) for key in ("parameters", "request_body", "responses")},
                      ensure_ascii=False, sort_keys=True)
    return text[:MAX_CONTRACT_CHARS] + ("…" if len(text) > MAX_CONTRACT_CHARS else "")


_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
# Words every language and framework repeats; they say nothing about which handler a change concerns.
_COMMON = {"this", "self", "static", "parent", "return", "function", "public", "private", "protected", "const",
           "class", "null", "true", "false", "string", "array", "void", "bool", "float", "self", "new", "use",
           "import", "from", "export", "default", "async", "await", "type", "interface", "extends", "implements",
           "final", "abstract", "readonly", "nullable", "mixed", "object", "list", "dict", "none", "elif",
           "else", "foreach", "while", "throw", "catch", "finally", "case", "break", "continue", "yield",
           "name", "value", "data", "result", "request", "response", "json", "http", "Route", "Column", "Groups"}


def _tokens(text: str) -> set[str]:
    return {token for token in _IDENTIFIER.findall(text) if token not in _COMMON and not token.isdigit()}


def _changed_tokens(diffs: list[dict[str, str]]) -> set[str]:
    """Identifiers on the added and removed lines of the diffs (not their context)."""
    lines = [line[1:] for diff in diffs for line in diff["diff"].splitlines()
             if line[:1] in "+-" and not line.startswith(("+++", "---"))]
    return _tokens("\n".join(lines))


def _handler_fqn(action: str) -> str | None:
    value = (action or "").strip().lstrip("\\").replace("@", "::")
    if not value or value == "closure" or value.startswith(("view:", "redirect:")):
        return None
    return value if "::" in value else value + "::__invoke"


def identifier_routes(routes: list[dict[str, Any]], definitions: dict[str, dict], new_root: Path,
                      changed: set[str]) -> list[dict[str, Any]]:
    """Routes whose handler body names a rare identifier that the change added or removed.

    "Rare" is measured across all handlers: a token used by more than 5% of them (at least 3) links nothing.
    """
    if not changed:
        return []
    by_suffix = {key.lstrip("\\"): (key, value) for key, value in definitions.items()}
    files: dict[str, list[str]] = {}
    bodies: list[tuple[dict[str, Any], str, set[str]]] = []
    for route in routes:
        fqn = _handler_fqn(str(route.get("action") or ""))
        found = fqn and (by_suffix.get(fqn) or next(
            (item for key, item in by_suffix.items() if key.endswith("\\" + fqn)), None))
        if not found:
            continue
        key, definition = found
        path = _locate(new_root, definition["file"])
        if path is None:
            continue
        lines = files.setdefault(definition["file"], path.read_text(encoding="utf-8", errors="replace").splitlines())
        body = "\n".join(lines[definition["line"] - 1:max(definition["line"], definition["end_line"])])
        bodies.append((route, key, _tokens(body)))
    if not bodies:
        return []
    frequency: dict[str, int] = {}
    for _route, _key, tokens in bodies:
        for token in tokens & changed:
            frequency[token] = frequency.get(token, 0) + 1
    limit = max(3, len(bodies) // 20)
    found_routes = []
    for route, key, tokens in bodies:
        shared = sorted(token for token in tokens & changed if frequency.get(token, 0) <= limit)
        if shared:
            found_routes.append({"method": route["method"], "path": route["path"], "fqn": key, "shared": shared})
    return found_routes


def affected_operations(report: dict[str, Any], model: dict[str, Any],
                        linked: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Contract operations served by candidate routes, strongest evidence first.

    Handlers sharing a rare identifier with the change come first (fewest shared tokens last), then
    routes the impact walk reached, nearest first. Each carries why it is a candidate.
    """
    index = ContractIndex(model)
    walked = report.get("routes") or []
    linked = linked or []
    every = [*linked, *walked]
    prefix = infer_prefix(index, [{"id": i, "url": r["path"], "method": r["method"]} for i, r in enumerate(every)])
    via = {row["fqn"]: row.get("via") or [] for row in report.get("impacted") or []}
    candidates = ([(route, f"its handler names {', '.join(route['shared'][:5])}, which the change touches")
                   for route in sorted(linked, key=lambda r: (-len(r["shared"]), r["path"], r["method"]))]
                  + [(route, f"its handler reaches the changed code (depth {route.get('depth') or 0})")
                     for route in sorted(walked, key=lambda r: (r.get("depth") or 0, r["path"], r["method"]))])
    found: dict[str, dict[str, Any]] = {}
    for route, reason in candidates:
        path = index.match(route["path"], prefix)
        if path is None:
            continue
        methods = index.paths[path]
        keys = sorted(methods.values()) if route["method"] == "ANY" else [methods[route["method"]]] if route["method"] in methods else []
        for key in keys:
            found.setdefault(key, {"operation": key, "handler": route.get("fqn"), "depth": route.get("depth") or 0,
                                   "reason": reason,
                                   "call_path": via.get(route.get("fqn")) or [route.get("fqn")]})
    return list(found.values())


def _unreviewed(entry: dict[str, Any], reason: str) -> dict[str, Any]:
    path = " → ".join(name for name in entry["call_path"] if name)
    return {"severity": "risky", "code": "code_behind_operation_changed", "operation": entry["operation"],
            "pointer": "", "location": {"file": None, "line": None}, "inferred": False,
            "message": f"Code that {entry['operation']} runs changed ({path or entry['handler']}); {reason}"}


@dataclass(frozen=True)
class Candidates:
    """Operations a code change may affect, and what to ask the model about them."""

    project_id: str
    to_review: list[dict[str, Any]] = field(default_factory=list)   # operations the model judges
    settled: list[dict[str, Any]] = field(default_factory=list)     # items for operations it is not asked about
    prompt: dict[str, Any] = field(default_factory=dict)

    def running(self) -> list[dict[str, Any]]:
        """The items to show while the model works."""
        return [*self.settled, *({**_unreviewed(entry, RUNNING), "review": "pending"} for entry in self.to_review)]

    def unreviewed(self, reason: str) -> list[dict[str, Any]]:
        return [*self.settled, *(_unreviewed(entry, reason) for entry in self.to_review)]


def end_unreviewed(items: list[dict[str, Any]], reason: str) -> list[dict[str, Any]]:
    """The items of an event whose review ended without an answer: the running ones now say why."""
    return [{**{key: value for key, value in item.items() if key != "review"},
             "message": item["message"].replace(RUNNING, reason)} if item.get("review") == "pending" else item
            for item in items]


def why_not_reviewable(project_id: str) -> str | None:
    """Why no model can be asked about this project's code; None when one can."""
    from infra.remote_consent import RemoteSourceNotAllowed, require_remote_source_allowed
    from infra.settings import settings
    from runtime import llm

    if not llm.remote_configured():
        return None if (settings.ollama_llm_model or "").strip() else NO_MODEL
    try:
        require_remote_source_allowed(project_id)
    except RemoteSourceNotAllowed:
        return CONSENT_OFF
    return None


def _changed_paths(old_root: Path, new_root: Path) -> list[str]:
    """Source files that differ between the two application folders (vendor and build folders skipped)."""
    import hashlib
    import os

    skip = {"vendor", "node_modules", "var", ".git", "dist", "build", "storage", "__pycache__"}
    digests: dict[str, dict[str, str]] = {}
    for label, root in (("old", old_root), ("new", new_root)):
        found: dict[str, str] = {}
        for directory, dirs, names in os.walk(root):
            dirs[:] = [name for name in dirs if name not in skip and not name.startswith(".")]
            for name in names:
                path = Path(directory) / name
                try:
                    if path.stat().st_size <= 1_000_000:
                        found[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    continue
        digests[label] = found
    return sorted(path for path in set(digests["old"]) | set(digests["new"])
                  if digests["old"].get(path) != digests["new"].get(path))


def find_candidates(project_id: str, previous_revision_id: str, revision_id: str, model: dict[str, Any],
                    old_root: Path, new_root: Path, *, routes: list[dict[str, Any]] | None = None,
                    impact: Callable[..., dict[str, Any]] | None = None,
                    definitions: Callable[[str, str], dict[str, dict]] | None = None) -> Candidates:
    """The operations whose code changed between two revisions. No model is asked."""
    if impact is None:
        from inspection.impact_service import run_impact as impact
    if definitions is None:
        def definitions(project: str, revision: str) -> dict[str, dict]:
            from inspection.revisions import load_revision
            return load_revision(project, revision).definitions
    report = impact(project_id, revision_id, {"base_revision_id": previous_revision_id,
                                              "depth": IMPACT_DEPTH, "max_nodes": IMPACT_MAX_NODES})
    reported = [row["path"] for row in report.get("changed") or [] if row.get("path")]
    changed_files = sorted(set(reported) | set(_changed_paths(old_root, new_root)))[:MAX_CHANGED_FILES]
    diffs, budget = [], MAX_PROMPT_DIFF_CHARS
    for relative in changed_files:
        text = _diff(old_root, new_root, relative)
        if text and budget > 0:
            diffs.append({"file": relative, "diff": text[:budget]})
            budget -= len(text)
    linked: list[dict[str, Any]] = []
    if routes:
        try:
            linked = identifier_routes(routes, definitions(project_id, revision_id), new_root, _changed_tokens(diffs))
        except Exception as exc:  # noqa: BLE001 — graph candidates still stand
            log.info("contract_ai_drift_identifiers_unavailable project=%s error_type=%s", project_id, type(exc).__name__)
    entries = affected_operations(report, model, linked)
    reviewed, rest = entries[:MAX_REVIEWED_OPERATIONS], entries[MAX_REVIEWED_OPERATIONS:]
    items = [_unreviewed(entry, f"not reviewed by AI: more than {MAX_REVIEWED_OPERATIONS} operations are affected.")
             for entry in rest]
    if not diffs:
        return Candidates(project_id, settled=items + [
            _unreviewed(entry, "the changed code could not be read for review.") for entry in reviewed])
    return Candidates(project_id, to_review=reviewed, settled=items, prompt={"changes": diffs, "operations": [
        {"operation": entry["operation"], "handler": entry["handler"], "why_candidate": entry["reason"],
         "call_path": entry["call_path"],
         "contract": _contract(model["operations"].get(entry["operation"]) or {})} for entry in reviewed]})


def review(candidates: Candidates,
           reviewer: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Ask the model about the candidates. Without an answer, each one is reported as not reviewed."""
    if not candidates.to_review:
        return candidates.settled
    try:
        answer = (reviewer or Reviewer())(candidates.project_id, candidates.prompt)
        verdicts = {row.get("operation"): row for row in answer.get("operations") or [] if isinstance(row, dict)}
    except Exception as exc:  # noqa: BLE001 — without the model the change is still reported
        from infra.remote_consent import RemoteSourceNotAllowed
        log.info("contract_ai_drift_unreviewed project=%s error_type=%s", candidates.project_id, type(exc).__name__)
        return candidates.unreviewed(CONSENT_OFF if isinstance(exc, RemoteSourceNotAllowed)
                                     else "not reviewed by AI: the model is unavailable.")
    items = list(candidates.settled)
    for entry in candidates.to_review:
        verdict = verdicts.get(entry["operation"])
        if verdict is None:
            items.append(_unreviewed(entry, "the AI review did not cover it."))
            continue
        if verdict.get("affects") not in ("request", "response", "both"):
            continue                                      # the model found no effect on this operation
        severity = "safe" if verdict.get("severity") == "safe" else "risky"   # AI findings never mark errors
        fields = [str(field)[:120] for field in verdict.get("fields") or []][:10]
        try:
            confidence = max(0.0, min(1.0, float(verdict.get("confidence"))))
        except (TypeError, ValueError):
            confidence = None
        explanation = " ".join(str(verdict.get("explanation") or "The code behind it changed.").split())[:400]
        items.append({"severity": severity, "code": "ai_inferred_change", "operation": entry["operation"],
                      "pointer": ", ".join(fields), "location": {"file": None, "line": None},
                      "inferred": True, "confidence": confidence, "affects": verdict["affects"],
                      "ai_severity": verdict.get("severity"), "fields": fields,
                      "message": f"AI review ({verdict['affects']}): {explanation}"})
    return items
