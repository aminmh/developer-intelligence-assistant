"""Score one producer's facts file against a hand-labelled gold file.

Facts file (written by a producer)::

    {"producer": "tree-sitter" | "oxc", "sample": "react",
     "http_calls": [{"method", "url", "file", "line"}],
     "components": [{"name", "file", "line"}],
     "routes":     [{"path", "file"}],          # file: the component file, or null
     "stores":     [{"name", "file", "line"}],
     "imports":    [{"file", "specifier", "resolved"}],   # resolved: a sample file, or null
     "parse_errors": [{"file", "count"}],
     "seconds": float}

Gold file (labelled by hand from the sample source)::

    {"sample", "repo", "commit", "local_prefixes": ["@/"],
     "http_calls": [...], "components": [...], "routes": [...], "stores": [...]}

Matching, one-to-one and greedy in gold order:

  http_calls  same method, same normalized URL template, same file, line within ±2
  components  same name and file
  stores      same name and file
  routes      same normalized path; also the same file when the gold entry names one

Imports are not labelled: the score is the share of project-local imports (relative
specifiers and the gold file's ``local_prefixes``) that resolve to a file.
"""

from __future__ import annotations

import re
from typing import Any, Callable

LINE_TOLERANCE = 2
KINDS = ("http_calls", "components", "routes", "stores")

_PLACEHOLDER = re.compile(r"\$\{[^}]*\}|\{[^}/]*\}|:[A-Za-z_]\w*|\*\*?")
_ORIGIN = re.compile(r"^[a-z][a-z0-9+.-]*://[^/]+", re.IGNORECASE)


def normalize_url(url: str | None) -> str | None:
    """A URL or route template with every parameter as ``{}``, no origin, query, or trailing slash.

    A leading placeholder followed by ``/`` is a base-URL variable (``${environment.api}/x``) and is dropped.
    """
    if url is None:
        return None
    value = url.strip().strip("`'\"")
    value = value.split("?", 1)[0].split("#", 1)[0]
    value = _ORIGIN.sub("", value)
    value = _PLACEHOLDER.sub("{}", value)
    while value.startswith("{}/"):
        value = value[2:]
    if value.startswith("{}") and len(value) > 2 and not value.startswith("{}/"):
        value = value[2:]
    if not value.startswith("/") and value != "{}":
        value = "/" + value
    return value.rstrip("/") or "/"


def _norm_path(path: str | None) -> str | None:
    return path.replace("\\", "/").lstrip("./") if path else path


def _http_match(gold: dict[str, Any], found: dict[str, Any]) -> bool:
    return (str(gold.get("method", "")).upper() == str(found.get("method", "")).upper()
            and normalize_url(gold.get("url")) == normalize_url(found.get("url"))
            and _norm_path(gold.get("file")) == _norm_path(found.get("file"))
            and abs(int(gold.get("line", 0)) - int(found.get("line", 0))) <= LINE_TOLERANCE)


def _named_match(gold: dict[str, Any], found: dict[str, Any]) -> bool:
    return gold.get("name") == found.get("name") and _norm_path(gold.get("file")) == _norm_path(found.get("file"))


def _route_match(gold: dict[str, Any], found: dict[str, Any]) -> bool:
    if normalize_url(gold.get("path")) != normalize_url(found.get("path")):
        return False
    return not gold.get("file") or _norm_path(gold.get("file")) == _norm_path(found.get("file"))


MATCHERS: dict[str, Callable[[dict[str, Any], dict[str, Any]], bool]] = {
    "http_calls": _http_match, "components": _named_match, "stores": _named_match, "routes": _route_match,
}


def score_kind(kind: str, gold: list[dict[str, Any]], found: list[dict[str, Any]]) -> dict[str, Any]:
    """True positives, false positives and false negatives of one kind, with recall and precision in percent."""
    matcher = MATCHERS[kind]
    unused = list(range(len(found)))
    tp = 0
    missed: list[dict[str, Any]] = []
    for expected in gold:
        hit = next((i for i in unused if matcher(expected, found[i])), None)
        if hit is None:
            missed.append(expected)
        else:
            unused.remove(hit)
            tp += 1
    fp, fn = len(unused), len(missed)
    recall = 100.0 * tp / (tp + fn) if tp + fn else None
    precision = 100.0 * tp / (tp + fp) if tp + fp else None
    return {"tp": tp, "fp": fp, "fn": fn, "recall": recall, "precision": precision,
            "missed": missed, "extra": [found[i] for i in unused]}


def is_local(specifier: str, local_prefixes: list[str]) -> bool:
    return specifier.startswith((".", "/")) or any(specifier.startswith(prefix) for prefix in local_prefixes)


def import_resolution(imports: list[dict[str, Any]], local_prefixes: list[str]) -> dict[str, Any]:
    """Share of project-local import specifiers that resolve to a file."""
    local = [i for i in imports if is_local(str(i.get("specifier", "")), local_prefixes)]
    resolved = [i for i in local if i.get("resolved")]
    share = 100.0 * len(resolved) / len(local) if local else None
    return {"local": len(local), "resolved": len(resolved), "share": share,
            "unresolved": sorted({i["specifier"] for i in local if not i.get("resolved")})}


def score(gold: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    """Every kind's score plus import resolution for one producer on one sample."""
    result: dict[str, Any] = {"producer": facts.get("producer"), "sample": gold.get("sample")}
    for kind in KINDS:
        result[kind] = score_kind(kind, gold.get(kind, []), facts.get(kind, []))
    result["imports"] = import_resolution(facts.get("imports", []), gold.get("local_prefixes", []))
    result["parse_errors"] = sum(int(e.get("count", 0)) for e in facts.get("parse_errors", []))
    result["seconds"] = facts.get("seconds")
    return result
