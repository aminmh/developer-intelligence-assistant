"""What a repository shows about its stack. It collects and does not judge.

The digest covers everything the model sees, and only things that rarely change (folders, manifests, imports of entry
files), so most commits keep the digest of the one before and need no new decision.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

MAX_DEPTH = 4
LISTED_DEPTH = 2
MAX_FILES_LISTED = 40
MAX_MANIFESTS = 40
MAX_ENTRY_FILES = 12
MAX_FILE_CHARS = 4_000
MAX_TEXT_CHARS = 60_000
_MANIFESTS = {"package.json", "composer.json", "pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "pipfile", "go.mod",
              "gemfile", "pom.xml", "build.gradle", "build.gradle.kts", "cargo.toml", "mix.exs", "pubspec.yaml", "deno.json",
              "build.sbt", "project.clj", "shard.yml", "rebar.config"}
_MANIFEST_SUFFIXES = (".csproj", ".fsproj", ".vbproj", ".cabal", ".gemspec")
_MANIFEST_KEYS = ("name", "type", "scripts", "workspaces", "dependencies", "devDependencies", "peerDependencies", "require", "require-dev",
                  "autoload", "imports")
_ENTRY_STEMS = {"main", "index", "app", "server", "program", "startup", "application", "manage", "routes", "urls", "router", "bootstrap", "wsgi", "asgi"}
_NOT_CODE = {"", ".md", ".txt", ".json", ".yml", ".yaml", ".toml", ".xml", ".lock", ".html", ".css", ".svg", ".map", ".ini", ".cfg"}
_IMPORT = re.compile(r"^\s*(?:import|from|use|using|require|require_once|include|package|#include|const .*require\(|var .*require\(|let .*require\().*")


@dataclass(frozen=True)
class Evidence:
    text: str
    digest: str
    folders: frozenset[str]         # every folder, "" for the root
    files: frozenset[str]
    truncated: bool = False


def walk(source: Any) -> list[str]:
    """Every file of the source that may be shown, relative to its root, sorted."""
    found: list[str] = []
    root = Path(source.path)
    for directory, names, files in os.walk(root):
        base = Path(directory).relative_to(root).as_posix()
        prefix = "" if base == "." else f"{base}/"
        names[:] = sorted(name for name in names if not name.startswith(".") and not Path(directory, name).is_symlink()
                          and not source.is_excluded(f"{prefix}{name}/x"))
        found += [f"{prefix}{name}" for name in files if not Path(directory, name).is_symlink() and not source.is_excluded(f"{prefix}{name}")]
    return sorted(found)


def folders_of(files: list[str]) -> frozenset[str]:
    return frozenset({""} | {parent.as_posix() for file in files for parent in PurePosixPath(file).parents if parent.as_posix() != "."})


def read_clean(source: Any, file: str, limit: int | None = None) -> str:
    """The file's text without secrets; "" when it cannot be read or checked."""
    from guardrails.secrets import GuardrailError, redact_or_block

    try:
        text = (Path(source.path) / file).read_text(encoding="utf-8", errors="replace")
        text = redact_or_block(text).text              # before the cut: a key may cross it
    except (OSError, GuardrailError):
        return ""
    return text if limit is None else text[:limit]


def _depth(file: str) -> int:
    return file.count("/")


def _manifest(source: Any, file: str) -> str:
    text = read_clean(source, file)
    if file.endswith(".json"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                text = json.dumps({key: data[key] for key in _MANIFEST_KEYS if key in data}, indent=1, sort_keys=True)
        except ValueError:
            pass
    return text[:MAX_FILE_CHARS]


def _is_manifest(file: str) -> bool:
    name = file.rsplit("/", 1)[-1].lower()
    return name in _MANIFESTS or name.endswith(_MANIFEST_SUFFIXES)


def manifest_folder(root: Path, folder: str) -> str:
    """The nearest folder at or above ``folder`` that holds a manifest, else ``folder``. Import paths and settings only
    resolve from there, while a decision may name the source folder inside it."""
    parts = folder.split("/") if folder else []
    for length in range(len(parts), -1, -1):
        base = Path(root, *parts[:length])
        if base.is_dir() and any(_is_manifest(item.name) for item in base.iterdir() if item.is_file()):
            return "/".join(parts[:length])
    return folder


def _tree(files: list[str]) -> str:
    """The upper folders with the file types under them, and the files that lie directly in them."""
    kinds: dict[str, Counter[str]] = {}
    direct: dict[str, list[str]] = {}
    for file in files:
        parts = file.split("/")
        for depth in range(min(len(parts), LISTED_DEPTH + 2)):
            kinds.setdefault("/".join(parts[:depth]), Counter())[PurePosixPath(file).suffix.lower()] += 1
        if len(parts) <= LISTED_DEPTH + 1:
            direct.setdefault("/".join(parts[:-1]), []).append(parts[-1])
    lines = []
    for folder in sorted(kinds):
        # Names only, in alphabetical order: counts would change the digest with nearly every commit.
        common = sorted(kind for kind, _count in sorted(kinds[folder].items(), key=lambda item: (-item[1], item[0]))[:3] if kind)
        names = [name for name in direct.get(folder, []) if _is_manifest(name) or PurePosixPath(name).stem.lower() in _ENTRY_STEMS
                 or "config" in name.lower()][:MAX_FILES_LISTED]
        lines.append(f"{folder or '.'}/ [{' '.join(common)}]" + (f": {', '.join(names)}" if names else ""))
    return "\n".join(lines[:400])


def collect(source: Any) -> Evidence:
    """``source`` is an ``agent_tools.source.SourceRoot``: secret files and the project's exclusions are left out."""
    from guardrails.injection import quote_data

    files = walk(source)
    near = sorted((file for file in files if _depth(file) <= MAX_DEPTH), key=lambda file: (_depth(file), file))
    manifests = [file for file in near if _is_manifest(file)]
    entries = [file for file in near if PurePosixPath(file).stem.lower() in _ENTRY_STEMS and PurePosixPath(file).suffix.lower() not in _NOT_CODE]
    blocks = [quote_data(_tree(files), "folders")]
    blocks += [quote_data(_manifest(source, file), file) for file in manifests[:MAX_MANIFESTS]]
    for file in entries[:MAX_ENTRY_FILES]:
        lines = [line.strip()[:200] for line in read_clean(source, file).splitlines()[:200] if _IMPORT.match(line)]
        if lines:
            blocks.append(quote_data("\n".join(lines[:40]), f"{file} (imports)"))
    kept, size = [], 0
    for block in blocks:
        if size + len(block) > MAX_TEXT_CHARS:
            break
        kept.append(block)
        size += len(block)
    text = "\n\n".join(kept)
    return Evidence(text=text, digest=hashlib.sha256(text.encode()).hexdigest(), folders=folders_of(files), files=frozenset(files),
                    truncated=len(kept) < len(blocks) or len(manifests) > MAX_MANIFESTS)
