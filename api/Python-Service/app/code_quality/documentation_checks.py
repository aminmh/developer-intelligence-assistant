"""Documentation evidence: do the docs match the revision? (gap-closing plan, task 17).

Framework-neutral and read-only (evidence spec clause 6). Reads README, agent instructions
(CLAUDE.md, AGENTS.md, ...), ADRs and other docs, and checks what they name against the revision:

* ``make <target>``, ``composer <script>``, ``npm|yarn|pnpm run <script>`` → the target or script exists;
* file paths in inline code (``config/app.yaml``) → the file or folder exists;
* toolchain versions (``PHP 8.3``, ``Node 20``) → they match what manifests, version files and images declare.

Reports each documentation file (info), a missing README (warning), and each stale reference (warning).
Commands are only read, never run. Script runners, their manifests and built-in subcommands, and
toolchain names come from the language plugins' ``toolchain`` records (spec
@.archcore/code-quality/language-fact-producers.spec.md, rule 38); ``make`` is language-neutral.
"""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any

from agent.core.capability import Capability
from code_quality.evidence_checks import capped, declared_versions, files_of_kind, finding, json_values, plural, toolchain_records

NAME = "documentation-evidence"
VERSION = "documentation-evidence-1"
CATEGORY = "documentation"
_MARKDOWN = (".md", ".mdx", ".markdown", ".rst", ".adoc", ".txt")
_INLINE = re.compile(r"`([^`\n]{3,200})`")
_PATH = re.compile(r"^\.?/?[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+/?$")
# A bare file name (`CONTEXT.md`); present when any file in the revision has that name.
_BARE_FILE = re.compile(r"^[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)*\.(md|mdx|rst|txt|ya?ml|json|xml|toml|ini|neon|dist|sh|php|py|js|ts)$")


def _command_pattern(runners: list[str]) -> re.Pattern[str]:
    names = "|".join(re.escape(name) for name in sorted({"make", *runners}, key=lambda n: (-len(n), n)))
    return re.compile(r"(?:^|[\s`$>;&|(])(" + names + r")\s+(?:(?:run|run-script)\s+)?([A-Za-z0-9:_\-.]+)")


def _version_mention(aliases: dict[str, str]) -> re.Pattern[str]:
    names = "|".join(re.escape(alias) for alias in sorted(aliases, key=lambda a: (-len(a), a)))
    return re.compile(r"(?i)\b(" + names + r")\s*(?:version\s*)?(?:>=|≥|v)?\s*(\d+(?:\.\d+)?)(?!\.\d)")


def _scripts(context: Any, path: str, key: str) -> set[str] | None:
    text = context.read_text(path, 512_000)
    if text is None:
        return None
    try:
        data = json.loads(text) or {}
    except ValueError:
        return None
    return {name for scripts in json_values(data, key) if isinstance(scripts, dict) for name in scripts}


def _make_targets(context: Any) -> set[str] | None:
    text = next((context.read_text(name, 256_000) for name in ("Makefile", "makefile", "GNUmakefile") if context.exists(name)), None)
    if text is None:
        return None
    return {m.group(1) for m in re.finditer(r"(?m)^([A-Za-z0-9_.\-/]+)\s*:(?!=)", text)}


def _checkable(token: str) -> bool:
    """Only files the revision tree can hold: source or evidence files outside excluded folders."""
    from code_quality.evidence_files import SECRET, classify, is_excluded_path
    from code_quality.service import LANGUAGE_BY_SUFFIX

    name = PurePosixPath(token).name
    if token.endswith("/") or "." not in name or is_excluded_path(token):
        return False
    kind = classify(token)
    return kind not in (None, SECRET) or PurePosixPath(name).suffix.lower() in LANGUAGE_BY_SUFFIX


def _exists(context: Any, files: set[str], folders: set[str], doc: str, reference: str) -> bool:
    reference = reference.strip().removeprefix("./").rstrip("/")
    candidates = {reference, str(PurePosixPath(doc).parent / reference)}
    if any(c in files or c in folders for c in candidates):
        return True
    # Docs often cite the tail of a path (`Admin/Settings.page` for resources/pages/Admin/Settings.page).
    suffix = "/" + reference
    return any(path.endswith(suffix) for path in files) or any(folder.endswith(suffix) for folder in folders)


def _doc_files(context: Any) -> list[str]:
    return sorted(p for p in files_of_kind(context, "docs") if p.lower().endswith(_MARKDOWN) or "." not in p.rsplit("/", 1)[-1])


def run(collections: dict[Capability, Any], context: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from agent.core.revision import is_secret_path

    docs = _doc_files(context)
    # Existence is checked against every file in the revision, not only the files extracted for checks.
    files = set(getattr(context, "archive_files", None) or context.files)
    folders = {str(parent) for path in files for parent in PurePosixPath(path).parents if str(parent) != "."}
    basenames = {PurePosixPath(path).name for path in files}
    records = toolchain_records()
    # runner -> (scripts it can run or None when its manifest is missing, its built-ins, manifest name)
    runners: dict[str, tuple[set[str] | None, set[str], str]] = {"make": (_make_targets(context), set(), "Makefile")}
    for record in (r for r in records if r.kind == "script_source"):
        manifest = record.evidence[0] if record.evidence else ""
        scripts = _scripts(context, manifest, record.key or "scripts") if manifest else None
        for runner in record.runners:
            runners.setdefault(runner, (scripts, set(record.builtins), manifest))
    command = _command_pattern([name for name in runners if name != "make"])
    aliases = {alias.lower(): r.name for r in records if r.kind == "version_source" for alias in (*r.aliases, r.name)}
    mention = _version_mention(aliases)
    declared: dict[str, set[str]] = {}
    for row in declared_versions(context, records):
        declared.setdefault(row.toolchain, set()).add(row.version)
    rows, checked, stale = [], 0, 0
    for doc in docs:
        text = context.read_text(doc, 512_000)
        if text is None:
            continue
        lines = text.splitlines()
        rows.append(finding(doc, 1, "documentation-file", CATEGORY, "info",
                            f"{doc}: {plural(len(lines), 'line')}, {plural(sum(1 for row in lines if row.startswith('#')), 'heading')}."))
        in_fence = False
        for number, row in enumerate(lines, 1):
            if row.lstrip().startswith(("```", "~~~")):
                in_fence = not in_fence
            # In code blocks, shell comments are prose ("# run composer inside the container").
            code = re.sub(r"(^|\s)#.*$", "", row) if in_fence else " ".join(_INLINE.findall(row))
            for tool, name in command.findall(code):
                known, builtin, where = runners[tool]
                if known is None or name in builtin or name.startswith("-"):
                    continue
                checked += 1
                if name not in known:
                    stale += 1
                    rows.append(finding(doc, number, "documentation-stale-command", CATEGORY, "warning",
                                        f"{doc} tells readers to run '{tool} {name}', but {where} defines no '{name}'."))
            for token in ([] if in_fence else _INLINE.findall(row)):
                token = token.strip()
                if _BARE_FILE.match(token) and not is_secret_path(token) and "." in token:
                    checked += 1
                    if token not in basenames:
                        stale += 1
                        rows.append(finding(doc, number, "documentation-missing-path", CATEGORY, "warning",
                                            f"{doc} refers to {token}, which is not in this revision."))
                    continue
                if (not _PATH.match(token) or "://" in token or token.startswith(("vendor/", "node_modules/", "/"))
                        or is_secret_path(token) or re.search(r"[<>{}*$]", token) or not _checkable(token)):
                    continue
                checked += 1
                if not _exists(context, files, folders, doc, token):
                    stale += 1
                    rows.append(finding(doc, number, "documentation-missing-path", CATEGORY, "warning",
                                        f"{doc} refers to {token}, which is not in this revision."))
            for tool, version in mention.findall(row):
                toolchain = aliases.get(tool.lower())
                versions = declared.get(toolchain or "")
                if not versions or "." not in version:
                    continue
                checked += 1
                if not any(v == version or v.startswith(version + ".") or version.startswith(v + ".") for v in versions):
                    stale += 1
                    rows.append(finding(doc, number, "documentation-version-mismatch", CATEGORY, "warning",
                                        f"{doc} says {tool} {version}, but the revision declares {tool} {', '.join(sorted(versions))}."))
    has_readme = any(PurePosixPath(p).name.lower().startswith("readme") and "/" not in p for p in docs)
    manifests = sorted(files_of_kind(context, "manifest"))
    if not has_readme and manifests:
        rows.append(finding(manifests[0], 1, "documentation-no-readme", CATEGORY, "warning",
                            "There is no README at the project root, so setup and run instructions are not documented."))
    summary = {"documentation_files": len(docs), "references_checked": checked, "stale_references": stale}
    if not rows:
        summary["reason"] = "No documentation files were found in this revision."
    return capped(rows, summary)


def check():
    from code_quality.framework_evidence import FrameworkCheck

    return FrameworkCheck(NAME, VERSION, (), run, accepts_context=True, runs_without_providers=True, category=CATEGORY)
