"""Tree-sitter baseline: the current UI map of a sample, in the spike's shared facts shape.

``build_ui_map`` (projects/frontend/ui_map.py) runs unchanged. Its result lists only resolved
import targets, so imports are collected again per specifier with the same parser, scan and
``_Resolver``, to record the unresolved ones too.

    python -m spike_oxc.treesitter_facts tests/fixtures/oxc_spike/vue > out.json
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from projects.frontend import ui_map
from projects.frontend.parsing import parse_file, walk


def _error_count(blocks: list[Any]) -> int:
    """ERROR nodes per file; a tree whose only fault is an anonymous MISSING token still counts once."""
    total = 0
    for parsed in blocks:
        found = sum(1 for node in walk(parsed.root) if node.type == "ERROR" or node.is_missing)
        total += found or (1 if parsed.root.has_error else 0)
    return total


def facts(root: str | Path, sample: str | None = None) -> dict[str, Any]:
    root = Path(root)
    started = time.perf_counter()
    result = ui_map.build_ui_map(root)
    seconds = time.perf_counter() - started

    apps = ui_map.find_apps(root)
    app_root = root / apps[0]["root"] if apps and apps[0]["root"] else root
    paths, _truncated = ui_map._list_files(app_root)
    resolver = ui_map._Resolver(app_root, set(paths))
    framework = apps[0]["framework"] if apps else ""
    imports: list[dict[str, Any]] = []
    parse_errors: list[dict[str, Any]] = []
    for path in paths:
        if path.endswith(".html"):
            continue
        try:
            blocks, _template = parse_file(Path(path).suffix.lower(), (app_root / path).read_bytes())
        except (OSError, ValueError, RuntimeError):
            continue
        errors = _error_count(blocks)
        if errors:
            parse_errors.append({"file": path, "count": errors})
        entry = ui_map._File(path)
        for parsed in blocks:
            ui_map._scan(parsed, entry, framework)
        for specifier in [*entry.imports, *entry.lazy_imports]:
            imports.append({"file": path, "specifier": specifier, "resolved": resolver.resolve(specifier, path)})

    return {
        "producer": "tree-sitter", "sample": sample or root.name, "seconds": round(seconds, 4),
        "http_calls": [{"method": c["method"], "url": c["url"], "file": c["file"], "line": c["line"]}
                       for c in result["http_calls"]],
        "components": [{"name": c["name"], "file": c["file"], "line": c["line"]} for c in result["components"]],
        "routes": [{"path": r["path"], "file": r["file"]} for r in result["routes"] if not r.get("redirect")],
        "stores": [{"name": s["name"], "file": s["file"], "line": s["line"]} for s in result["stores"]],
        "imports": imports,
        "parse_errors": parse_errors,
    }


if __name__ == "__main__":
    json.dump(facts(sys.argv[1]), sys.stdout, indent=1)
