"""The analyzer worker image holds every app file its code imports.

``analyzer-worker/Dockerfile`` copies app files one by one, so a helper moved to a new file passes every API
test and still stops the worker from starting, or fails one of its jobs.
"""
from __future__ import annotations

import ast
from pathlib import Path
import re

from tests.test_module_boundaries import imported_names
from tests.test_modules_registry import APP, app_files

# Next to Python-Service in the repository; mounted at /analyzer-worker when only app/ is in the container.
WORKER = next((root / "analyzer-worker" for root in APP.parents if (root / "analyzer-worker").is_dir()), None)
_COPY = re.compile(r"^COPY Python-Service/app/(\S+) /app/(\S+)$", re.M)

# Imports inside functions that only the API process calls.
API_ONLY = {
    "analyzer_worker.settings": {"data_admin.paths"},
    "code_quality.external_analyzers": {"analyzer_worker.client"},
    "code_quality.history_secrets": {"index.storage", "telemetry.registry"},
    "infra.php_cli": {"index.producer_entries", "inspection.graph"},
    "infra.ts_facts": {"agent.core.facts", "index.producer_entries"},
    "lsp.adapters.php": {"index"},
    "lsp.base": {"runtime.llm"},
    "lsp.jobs": {"analyzer_worker.index_jobs", "projects.structure_profile"},
    "producers.provenance": {"agent.core.registry", "agent.plugins"},
}


def _names(path: Path, package: list[str], files: dict[str, Path]) -> set[str]:
    return set(imported_names(ast.parse(path.read_text(encoding="utf-8")), package, files))


def test_image_copies_every_imported_file():
    assert WORKER, "analyzer-worker/ is not visible to this test"
    files = app_files()
    names = {path: name for name, path in files.items()}
    copies = _COPY.findall((WORKER / "Dockerfile").read_text(encoding="utf-8"))
    assert copies and [pair for pair in copies if pair[0] != pair[1]] == []

    image = {names[path] for source, _ in copies
             for path in ([APP / source] if (APP / source).is_file() else (APP / source).rglob("*.py")) if path in names}
    missing = {"worker.py": _names(WORKER / "worker.py", [], files) - image}
    for name in image:
        package = name.split(".") if files[name].name == "__init__.py" else name.split(".")[:-1]
        imported = _names(files[name], package, files)
        missing[name] = imported - image - API_ONLY.get(name, set())
    assert {name: sorted(targets) for name, targets in missing.items() if targets} == {}, \
        "copy these files in analyzer-worker/Dockerfile"
