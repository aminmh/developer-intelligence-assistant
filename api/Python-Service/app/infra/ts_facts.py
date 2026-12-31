"""The ``ts-facts`` Node producer: JS, TS and Vue script chunks, ``code-metrics-1`` and call facts.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 5, 10-13 and 22-24. The package
lives in @api/Python-Service/node/ts-facts/ and builds one TypeScript program from the inventoried
files; this module runs it in the shared sandbox (@api/Python-Service/app/producers/runner.py)
under Node's permission model: file reads limited to the revision root and the package, no child
processes, no workers, no network. Python only reads its JSON.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from producers.contract import ProducerLimits, ProducerSpec, ProducerUnavailable
from producers.runner import Limits, RunnerError, run_native

# Bump TS_FACTS_VERSION (and the package's VERSION) whenever any output changes.
TS_FACTS_PRODUCER = "ts-facts"
TS_FACTS_VERSION = "ts-facts-2"
TS_FACTS_SCHEMA = "ts-facts-1"
TS_FACTS_FACTS_SCHEMA = "ts-facts-facts-1"
CODE_METRICS_SCHEMA = "code-metrics-1"
TS_METRIC_PROFILE = "typescript-1"
TS_METRIC_FIELDS = ("cyclomatic", "max_nesting", "param_count", "reads_properties", "writes_properties",
                    "type_checks", "instantiates", "throws", "constructor_dependencies", "loc",
                    # The TypeScript checker resolves names and types across files (semantic tier).
                    "resolved_types")
TS_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".vue")
LANGUAGES = ("javascript", "typescript", "vue")
OUTPUT_BYTES = 512 * 1024 * 1024
# V8's heap; RLIMIT_AS cannot cap Node (V8 reserves far more address space than it uses).
HEAP_MEGABYTES = 3072
TIMEOUT_SECONDS = 900
_PERMISSION_FLAG_FROM = 23  # Node 23.5+ and 24 take --permission; 20-22 took --experimental-permission


def package_root() -> Path:
    return Path(os.getenv("TS_FACTS_ROOT", "/opt/ts-facts"))


def node_binary() -> str | None:
    return os.getenv("NODE_BINARY") or shutil.which("node")


def installed() -> bool:
    return node_binary() is not None and (package_root() / "src" / "cli.mjs").is_file() \
        and (package_root() / "node_modules" / "typescript").is_dir()


def producer_specs() -> list[ProducerSpec]:
    """One spec per language ts-facts reads; the indexer runs the producer once for all of them."""
    return [ProducerSpec(
        producer=TS_FACTS_PRODUCER, version=TS_FACTS_VERSION, kind="native-process", tier="semantic",
        language=language, schemas=(TS_FACTS_SCHEMA, TS_FACTS_FACTS_SCHEMA, CODE_METRICS_SCHEMA),
        suffixes=TS_SUFFIXES, metric_profile=TS_METRIC_PROFILE, metric_fields=TS_METRIC_FIELDS,
        limits=ProducerLimits(timeout_seconds=TIMEOUT_SECONDS, memory_bytes=None, output_bytes=OUTPUT_BYTES,
                              max_files=4000),
        entry="index.producer_entries:ts_facts",
    ) for language in LANGUAGES]


class TsFactsError(RuntimeError):
    pass


class TsFactsUnavailable(TsFactsError, ProducerUnavailable):
    pass


def _node_major(binary: str) -> int:
    version = os.getenv("NODE_VERSION") or ""
    if not version:
        result = run_native([binary, "--version"], limits=Limits(timeout_seconds=10, output_bytes=1024))
        version = result.stdout.decode("ascii", "replace").strip()
    try:
        return int(version.lstrip("v").split(".", 1)[0])
    except ValueError:
        return 0


def command(root: Path, binary: str, package: Path, major: int, *, eslint: bool = False) -> list[str]:
    """Fixed, application-owned arguments (rule 10) with the permission model where supported (rule 13).

    ``eslint`` runs the frontend rules (rule 35) instead of chunks and facts. ESLint compiles rule
    option schemas with Ajv, which generates code from strings, so only that mode allows it.
    """
    flags: list[str] = []
    if major >= _PERMISSION_FLAG_FROM:
        flags = ["--permission"]
    elif major >= 20:
        flags = ["--experimental-permission"]
    if flags:
        # No --allow-child-process, --allow-worker, --allow-addons or --allow-fs-write: all denied.
        flags += [f"--allow-fs-read={root}", f"--allow-fs-read={package}"]
    hardening = [] if eslint else ["--disallow-code-generation-from-strings"]
    return [binary, *flags, f"--max-old-space-size={HEAP_MEGABYTES}", *hardening,
            str(package / "src" / "cli.mjs"), "--root", str(root), *(["--eslint"] if eslint else [])]


def _invoke(root: str | Path, *, eslint: bool, schema: str, version: str) -> dict[str, Any]:
    binary = node_binary()
    package = package_root()
    if binary is None or not installed():
        raise TsFactsUnavailable("ts-facts is not installed (no Node runtime or package).")
    resolved = Path(root).resolve()
    limits = Limits(timeout_seconds=TIMEOUT_SECONDS, output_bytes=OUTPUT_BYTES, open_files=1024)
    try:
        result = run_native(command(resolved, binary, package.resolve(), _node_major(binary), eslint=eslint),
                            limits=limits, cwd=package)
    except RunnerError as exc:
        raise TsFactsError(f"ts-facts {exc.kind}: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()[-600:]
        raise TsFactsError(f"ts-facts exited with {result.returncode}: {detail}")
    try:
        payload = json.loads(result.stdout)
    except ValueError as exc:
        raise TsFactsError("ts-facts returned invalid JSON") from exc
    if not isinstance(payload, dict) or payload.get("schema") != schema or payload.get("version") != version:
        raise TsFactsError(f"ts-facts returned schema {payload.get('schema') if isinstance(payload, dict) else None!r}")
    return payload


def run(root: str | Path) -> dict[str, Any]:
    """The producer's JSON for one extracted revision root."""
    return _invoke(root, eslint=False, schema=TS_FACTS_SCHEMA, version=TS_FACTS_VERSION)


ESLINT_SCHEMA = "ts-facts-eslint-1"
ESLINT_VERSION = "ts-facts-eslint-1"


def lint(root: str | Path) -> dict[str, Any]:
    """ESLint findings for the frontend rules over a root holding only the files to check (rule 35)."""
    return _invoke(root, eslint=True, schema=ESLINT_SCHEMA, version=ESLINT_VERSION)


_LANGUAGE_BY_SUFFIX = {".ts": "typescript", ".tsx": "typescript", ".vue": "vue"}


def site_language(path: str) -> str:
    return _LANGUAGE_BY_SUFFIX.get(Path(path).suffix.lower(), "javascript")


class TsFacts:
    """Read-only view over the ``facts`` block of one ts-facts run, as tracer sites."""

    language = "typescript"

    def __init__(self, payload: dict[str, Any]) -> None:
        if payload.get("schema") != TS_FACTS_FACTS_SCHEMA:
            raise ValueError(f"unsupported facts schema {payload.get('schema')!r}")
        self.payload = payload

    def files(self) -> list[dict[str, Any]]:
        return [item for item in self.payload.get("files") or [] if isinstance(item, dict)]

    def sites(self) -> list[dict[str, Any]]:
        """``{language, file, line, scope, call | input}``, the shape ``PhpFacts.sites`` returns.

        The language is the file's own (javascript, typescript or vue), as on its chunks.
        """
        out: list[dict[str, Any]] = []
        for file in self.files():
            path = str(file.get("path") or "")
            language = site_language(path)
            for call in file.get("calls") or []:
                step = {key: call.get(key) for key in ("kind", "name", "class", "receiver", "receiver_type", "symbol")}
                out.append({"language": language, "file": path, "line": call.get("line"),
                            "scope": call.get("scope"), "call": step})
            for item in file.get("inputs") or []:
                out.append({"language": language, "file": path, "line": item.get("line"), "scope": item.get("scope"),
                            "input": {"kind": item.get("kind"), "name": item.get("name")}})
        return out


def facts_for_workspace(root: str | Path, archive_sha256: str | None = None,
                        within: frozenset[str] | None = None) -> TsFacts | None:
    """ts-facts call facts for an extracted revision: stored ones when present, else produced (and stored)."""
    from agent.core.facts import has_language_files, load_facts, store_facts

    stored = load_facts(archive_sha256, "typescript", within) if archive_sha256 else None
    if stored is not None and stored.get("version") != TS_FACTS_VERSION:
        stored = None
    if stored is None:
        if not has_language_files(root, TS_SUFFIXES) or not installed():
            return None
        stored = {**run(root)["facts"], "version": TS_FACTS_VERSION}
        if archive_sha256:
            store_facts(archive_sha256, "typescript", stored)
    try:
        return TsFacts(stored)
    except ValueError:
        return None


MAX_SITES_PER_FILE = 3000


def run_on_archive(archive_data: bytes, files: list[str]) -> dict[str, Any]:
    """Worker analyzer result: ts-facts call facts for a validated job bundle (spec rule 14).

    Only the facts block is returned; chunks stay with the indexer. Output equals an API run on
    the same files, because both run the same package from the same lock file and Node version.
    """
    import io
    import tempfile
    import zipfile

    name = TS_FACTS_PRODUCER
    if not installed():
        return {"name": name, "version": TS_FACTS_VERSION, "status": "unavailable", "findings": [],
                "reason": "Node or ts-facts is not installed on this worker."}
    selected = set(files)
    with tempfile.TemporaryDirectory(prefix="ts-facts-") as scratch:
        root = Path(scratch)
        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            for member in archive.infolist():
                if member.is_dir() or member.filename not in selected:
                    continue
                target = (root / member.filename).resolve()
                if not target.is_relative_to(root.resolve()):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(member))
        try:
            output = run(root)
        except TsFactsError as exc:
            return {"name": name, "version": TS_FACTS_VERSION, "status": "failed", "findings": [],
                    "reason": str(exc)[:300]}
    facts = output.get("facts") or {}
    status = "complete" if output.get("coverage") == "complete" else "partial"
    return {"name": name, "version": TS_FACTS_VERSION, "status": status, "findings": [],
            "scanned_files": int(output.get("files") or 0), "facts": facts, "reason": None}


def config_files(paths: list[str]) -> list[str]:
    """The project's tsconfig/jsconfig files: ts-facts reads them (rule 12), so a worker job carries
    them as well, and both locations see the same input."""
    out = []
    for path in paths:
        name = path.rsplit("/", 1)[-1]
        parts = path.split("/")
        if ("node_modules" in parts or "vendor" in parts or not name.endswith(".json")
                or not name.startswith(("tsconfig", "jsconfig"))):
            continue
        out.append(path)
    return sorted(out)
