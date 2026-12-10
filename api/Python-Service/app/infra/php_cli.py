"""Typed subprocess adapter for the pure-PHP CLI tools."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from infra.settings import settings
from producers.contract import ProducerLimits, ProducerSpec
from producers.runner import Limits, RunnerError, run_native

# Producer identity of the PHP CLI (@.archcore/code-quality/language-fact-producers.spec.md, rule 5).
# Bump PHP_CLI_VERSION whenever any output of the CLI changes, so worker and API outputs stay comparable.
PHP_CLI_PRODUCER = "php-cli"
PHP_CLI_VERSION = "php-cli-4"
PHP_FACTS_SCHEMA = "php-facts-4"
PHP_CHUNK_SCHEMA = "ast-chunk-v1"
CODE_METRICS_SCHEMA = "code-metrics-1"
PHP_METRIC_PROFILE = "php-1"
PHP_METRIC_FIELDS = ("cyclomatic", "max_nesting", "param_count", "reads_properties", "writes_properties",
                     "type_checks", "instantiates", "throws", "constructor_dependencies", "loc",
                     # The PHP CLI resolves names across files (semantic tier).
                     "resolved_types")
PHP_SUFFIXES = (".php", ".php3", ".php4", ".php5", ".phtml")
# Address space for one CLI run; the container memory limit still caps resident usage.
MEMORY_BYTES = 8_000_000_000
OUTPUT_BYTES = 1024 * 1024 * 1024


def producer_spec() -> ProducerSpec:
    return ProducerSpec(
        producer=PHP_CLI_PRODUCER, version=PHP_CLI_VERSION, kind="native-process", tier="semantic",
        language="php", schemas=(PHP_CHUNK_SCHEMA, PHP_FACTS_SCHEMA, CODE_METRICS_SCHEMA), suffixes=PHP_SUFFIXES,
        metric_profile=PHP_METRIC_PROFILE, metric_fields=PHP_METRIC_FIELDS,
        limits=ProducerLimits(timeout_seconds=900, memory_bytes=MEMORY_BYTES, output_bytes=OUTPUT_BYTES),
        entry="index.producer_entries:php_cli",
    )


@dataclass(frozen=True)
class PhpCommandResult:
    """Captured result from one PHP CLI invocation."""

    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def diagnostics(self) -> str:
        return self.stderr.strip() or self.stdout.strip()


class PhpCliError(RuntimeError):
    """A PHP CLI process could not produce the requested contract."""

    def __init__(self, message: str, result: PhpCommandResult | None = None) -> None:
        super().__init__(message)
        self.result = result


class PhpCli:
    """Run and decode the PHP command-line tools shipped with the service."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or settings.php_cli_root or "/app/php")

    def binary(self, name: str) -> str:
        return str(self.root / "bin" / name)

    def run(self, name: str, args: Sequence[str], *, timeout: float) -> PhpCommandResult:
        """Run one CLI command in the shared native-process sandbox (spec rules 10-11)."""
        command = (self.binary(name), *args)
        limits = Limits(timeout_seconds=timeout, output_bytes=OUTPUT_BYTES, memory_bytes=MEMORY_BYTES)
        try:
            process = run_native(command, limits=limits)
        except RunnerError as exc:
            if exc.kind == "timeout":
                raise PhpCliError(f"{name} timed out after {timeout:g}s") from exc
            if exc.kind == "output_limit":
                raise PhpCliError(f"{name} output exceeded {OUTPUT_BYTES} bytes") from exc
            raise PhpCliError(f"{name} could not start: {exc}") from exc
        return PhpCommandResult(
            command=command,
            returncode=process.returncode,
            stdout=process.stdout.decode("utf-8", errors="replace"),
            stderr=process.stderr.decode("utf-8", errors="replace"),
        )

    def code_parse(self, project_path: str) -> list[dict[str, Any]]:
        result = self.run(
            "code-parse", ["--path", project_path, "--output", "json"], timeout=600
        )
        if result.returncode not in (0, 2):
            raise PhpCliError(
                result.diagnostics or f"code-parse exited {result.returncode}", result
            )
        parsed = _decode_json_array(result.stdout)
        if parsed is None:
            raise PhpCliError("code-parse produced unparseable output", result)
        return parsed

    def export_structure(self, project_path: str, depth: int = 4) -> str:
        result = self.run(
            "project-export-structure",
            [project_path, f"--depth={max(1, depth)}"],
            timeout=120,
        )
        if result.returncode != 0:
            raise PhpCliError(
                result.diagnostics or f"project-export-structure exited {result.returncode}",
                result,
            )
        return result.stdout.strip()

    def inspect_index(
        self, project_path: str, exclude: Sequence[str] | None = None
    ) -> dict[str, list[dict[str, Any]]]:
        """Export project definitions and use-sites for the symbol graph."""
        args = [project_path]
        if exclude:
            args.append(",".join(item for item in exclude if item))
        result = self.run("project-inspect", ["index", *args], timeout=900)
        if result.returncode != 0:
            raise PhpCliError(
                result.diagnostics or f"project-inspect index exited {result.returncode}",
                result,
            )
        payload = _decode_json_object(result.stdout)
        if not isinstance(payload, dict):
            raise PhpCliError("project-inspect index produced unparseable output", result)
        definitions = payload.get("definitions")
        references = payload.get("references")
        from inspection.graph import stamp_origin

        return stamp_origin({
            "definitions": definitions if isinstance(definitions, list) else [],
            "references": references if isinstance(references, list) else [],
        }, "php-parser")

    def inspect_facts(
        self, project_path: str, exclude: Sequence[str] | None = None
    ) -> dict[str, Any]:
        """Export language facts for framework plugins (schema ``php-facts-4``)."""
        args = [project_path]
        if exclude:
            args.append(",".join(item for item in exclude if item))
        result = self.run("project-inspect", ["facts", *args], timeout=900)
        if result.returncode != 0:
            raise PhpCliError(
                result.diagnostics or f"project-inspect facts exited {result.returncode}",
                result,
            )
        payload = _decode_json_object(result.stdout)
        if not isinstance(payload, dict) or payload.get("schema") != PHP_FACTS_SCHEMA \
                or not isinstance(payload.get("files"), list):
            raise PhpCliError("project-inspect facts produced unparseable output", result)
        return payload


def _decode_json_array(stdout: str) -> list[dict[str, Any]] | None:
    """Decode the CLI's JSON array, tolerating a leading diagnostic line."""
    text = stdout.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
        match = re.search(r"\[\s*\n?\s*\{", text)
        if match:
            depth = 0
            start = match.start()
            for index in range(start, len(text)):
                if text[index] == "[":
                    depth += 1
                elif text[index] == "]":
                    depth -= 1
                    if depth == 0:
                        try:
                            parsed = json.loads(text[start : index + 1])
                        except json.JSONDecodeError:
                            parsed = None
                        break
    if not isinstance(parsed, list):
        return None
    return parsed


def _decode_json_object(stdout: str) -> dict[str, Any] | None:
    """Decode an object payload, tolerating a leading diagnostic line."""
    text = stdout.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    return parsed if isinstance(parsed, dict) else None
