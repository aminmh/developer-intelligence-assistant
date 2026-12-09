"""Automated Live screens setup (spec frontend-assist/live-screens-setup-patch)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from projects.frontend.live_setup import SetupNeedsBackend, find_backend, setup_changes


class Store:
    """Contract attachments: (source_id, project_id, role)."""

    def __init__(self, *rows):
        self.rows = [{"source_id": s, "project_id": p, "role": r} for s, p, r in rows]

    def list_attachments(self, *, project_id=None, source_id=None):
        return [row for row in self.rows if (project_id is None or row["project_id"] == project_id)
                and (source_id is None or row["source_id"] == source_id)]


def write(root: Path, files: dict[str, str]) -> Path:
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content)
    return root


def sources(tmp_path: Path, projects: dict[str, dict[str, str]]):
    """source_for(project_id) over folders written from ``projects``."""
    roots = {name: write(tmp_path / name, files) for name, files in projects.items()}

    def source_for(project_id: str):
        if project_id not in roots:
            raise LookupError(project_id)
        return {"revision_id": "rev_" + "a" * 32, "commit_sha": (project_id[0] * 40)[:40]}, roots[project_id]
    return source_for, roots


def applies(root: Path, diff: str) -> None:
    """The diff applies with ``git apply`` to the folder it was built from."""
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    patch = root.parent / f"{root.name}.patch"
    patch.write_text(diff)
    done = subprocess.run(["git", "apply", "--check", str(patch)], cwd=root, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


ANGULAR_MAIN = """import { platformBrowserDynamic } from '@angular/platform-browser-dynamic';
import { AppModule } from './app/app.module';

platformBrowserDynamic()
  .bootstrapModule(AppModule)
  .catch(err => console.error(err));
"""


def test_serving_backend(tmp_path):
    store = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"), ("cs_2", "web", "consumer"))
    assert find_backend("web", store=store) == ("api", "contracts")
    assert find_backend("web", "other-api", store=store) == ("other-api", "named")
    with pytest.raises(ValueError):
        find_backend("web", "x'; rm", store=store)
    two = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"), ("cs_2", "web", "consumer"), ("cs_2", "api2", "provider"))
    with pytest.raises(SetupNeedsBackend) as raised:
        find_backend("web", store=two)
    assert raised.value.candidates == ["api", "api2"]
    with pytest.raises(SetupNeedsBackend) as raised:
        find_backend("web", store=Store(("cs_1", "web", "consumer")))
    assert raised.value.candidates == []

    # Each project's changes name the revision and commit they were built against.
    source_for, _roots = sources(tmp_path, {
        "web": {"package.json": json.dumps({"dependencies": {"@angular/core": "15.0.4"}}), "src/main.ts": ANGULAR_MAIN,
                "src/index.html": "<html>\n  <head>\n  </head>\n</html>\n", "src/app/app.module.ts": ""},
        "node-api": {"package.json": "{}", "server.js": "listen(8000);\n"},
    })
    result = setup_changes("web", "node-api", store=store, source_for=source_for)
    frontend = result["projects"][0]
    assert (frontend["role"], frontend["project_id"], frontend["commit_sha"]) == ("frontend", "web", "w" * 40)
    # A back end that is not PHP: the front end only, and why.
    assert [project["role"] for project in result["projects"]] == ["frontend"]
    assert any("PHP" in note for note in result["notes"])
    assert result["backend"] == {"project_id": "node-api", "how_found": "named", "kind": None}
