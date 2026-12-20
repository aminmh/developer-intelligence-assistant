"""Shared static-rule engine: one sandboxed, offline Semgrep CE runner for every caller.

Code quality assessments, rule tests, autofix previews, chat agent searches and regression
diff scans all go through :class:`RuleEngine`. The only implementation is :class:`SemgrepCE`;
the protocol exists so an engine that reads the same rule format (for example Opengrep) can
replace it without changing rules, storage or UI.

Every run is offline: metrics, version checks and the Semgrep App are disabled, rules come
only from a local file, and the process runs under CPU, memory, file-size and open-file limits
with a wall-clock kill of its whole process group.
"""
from __future__ import annotations

from dataclasses import replace
import difflib
from hashlib import sha256
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
from typing import Any, Callable, Protocol
import zipfile

from producers.runner import Limits, RunnerError, clean_env, run_to_file

SEMGREP_VERSION = "1.181.0"
TIMEOUT_SECONDS = 90
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_FIX_LINES = 40
MAX_TEST_FILES = 10
MAX_TEST_FILE_BYTES = 64_000
TEST_FILE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}(\.fixed)?\.[A-Za-z0-9]{1,10}$")
NOSEMGREP = re.compile(r"nosem(?:grep)?(?::\s*(?P<ids>[A-Za-z0-9_.,\s-]+))?", re.IGNORECASE)
PROJECT_IGNORE_FILE = ".semgrepignore"
COMMENT_STARTS = ("#", "//", "/*", "*", "--", "<!--", ";", "%", "{{!--", "{#")


class EngineUnavailable(RuntimeError):
    """The engine could not run or finish; callers record it as an analyzer failure."""


class RuleRejected(ValueError):
    """The engine refused the rule document (syntax, unknown language, invalid pattern)."""


class RuleEngine(Protocol):
    name: str
    version: str

    def validate(self, rules_yaml: str) -> None: ...

    def scan(self, archive_data: bytes, source_files: list[str], rules_yaml: str, *,
             autofix: bool = False, sarif: bool = False, max_results: int = 500) -> dict[str, Any]: ...

    def test(self, rules_yaml: str, test_files: dict[str, str]) -> dict[str, Any]: ...


# CPU, memory, file-size and open-file limits for every Semgrep run, applied by the shared
# native-process runner (@api/Python-Service/app/producers/runner.py). Semgrep needs more than
# 1.5 GB of virtual address space; the container memory limit still caps resident usage.
SCAN_LIMITS = Limits(timeout_seconds=TIMEOUT_SECONDS, output_bytes=MAX_OUTPUT_BYTES, cpu_seconds=45,
                     memory_bytes=4_000_000_000, open_files=64)
# ``semgrep --test`` opens one handle per fixture and expectation file.
TEST_LIMITS = replace(SCAN_LIMITS, open_files=256)
_limits = SCAN_LIMITS.preexec()


def _env(home: Path) -> dict[str, str]:
    """A from-scratch environment: nothing from the host but PATH, plus Semgrep's offline switches."""
    return clean_env(home, {"SEMGREP_SEND_METRICS": "off", "SEMGREP_ENABLE_VERSION_CHECK": "0",
                            "SEMGREP_APP_TOKEN": ""})


def _base_command(executable: str) -> list[str]:
    return [executable, "scan", "--metrics=off", "--quiet", "--jobs=1", "--timeout=10"]


def safe_relative(relative: str) -> PurePosixPath:
    path = PurePosixPath(relative)
    if not relative or path.is_absolute() or ".." in path.parts or "\\" in relative:
        raise EngineUnavailable("The source inventory contains an unsafe path.")
    return path


def materialize(archive_data: bytes, source_files: list[str], target: Path) -> None:
    """Extract only the inventoried files (and a project .semgrepignore) into ``target``."""
    with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
        names = set(archive.namelist())
        for relative in source_files:
            path = safe_relative(relative)
            destination = target.joinpath(*path.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(archive.read(relative))
        if PROJECT_IGNORE_FILE in names:
            ignore = archive.read(PROJECT_IGNORE_FILE)[:64_000]
            (target / PROJECT_IGNORE_FILE).write_bytes(ignore)


def _run(command: list[str], cwd: Path, home: Path, output_file: Path, timeout: int = TIMEOUT_SECONDS,
         limits: Limits | None = None) -> int:
    try:
        return run_to_file(command, cwd=cwd, env=_env(home), stdout_path=output_file,
                           limits=replace(limits or SCAN_LIMITS, timeout_seconds=timeout))
    except RunnerError as exc:
        if exc.kind == "timeout":
            raise EngineUnavailable(f"Semgrep exceeded its {timeout} second time limit.") from exc
        raise EngineUnavailable("Semgrep could not start the configured offline scan.") from exc


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.stat().st_size > MAX_OUTPUT_BYTES:
        raise EngineUnavailable("Semgrep output was missing or exceeded its size limit.")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise EngineUnavailable("Semgrep returned malformed or unreadable structured output.") from exc
    if not isinstance(payload, dict):
        raise EngineUnavailable("Semgrep returned malformed structured output.")
    return payload


def _relative_output_path(raw: str) -> str:
    path = PurePosixPath(raw).as_posix()
    if "/source/" in path:
        path = path.split("/source/", 1)[1]
    elif path.startswith("source/"):
        path = path[len("source/"):]
    while path.startswith("./"):
        path = path[2:]
    return path


def normalize_matched_text(text: str) -> str:
    return " ".join(text.split())


def match_fingerprint(rule_id: str, matched_text: str) -> str:
    """Location-independent identity: the same rule over the same code, wherever it moved."""
    return sha256(f"{rule_id}\0{normalize_matched_text(matched_text)}".encode("utf-8")).hexdigest()[:24]


def _suppressed(lines: list[str], line: int, rule_id: str) -> bool:
    for candidate in (line - 1, line - 2):
        if 0 <= candidate < len(lines):
            text = lines[candidate]
            # A comment on the line above counts only when that line holds nothing else.
            if candidate == line - 2 and not text.lstrip().startswith(COMMENT_STARTS):
                continue
            found = NOSEMGREP.search(text)
            if not found:
                continue
            ids = found.group("ids")
            if not ids:
                return True
            wanted = {item.strip() for item in ids.split(",") if item.strip()}
            if any(rule_id == item or rule_id.endswith("." + item) for item in wanted):
                return True
    return False


def _fix_diff(path: str, lines: list[str], start: int, end: int, fixed: list[str]) -> str | None:
    if not fixed or start < 1 or end < start or end - start >= MAX_FIX_LINES:
        return None
    original = [item + "\n" for item in lines[start - 1:end]]
    replacement = [item + "\n" for item in fixed[:MAX_FIX_LINES]]
    diff = difflib.unified_diff(original, replacement, fromfile=f"a/{path}", tofile=f"b/{path}",
                                n=0, lineterm="\n")
    rendered = "".join(diff)
    if not rendered:
        return None
    # unified_diff numbers hunks from 1 for the slice; restore real line numbers.
    return re.sub(r"^@@ -1(,\d+)? \+1(,\d+)? @@", lambda m: f"@@ -{start}{m.group(1) or ''} +{start}{m.group(2) or ''} @@",
                  rendered, count=1, flags=re.MULTILINE)[:8_000]


class SemgrepCE:
    """Semgrep Community Edition through its pinned local CLI."""

    name = "semgrep"
    version = SEMGREP_VERSION

    @staticmethod
    def _executable() -> str:
        executable = shutil.which("semgrep")
        if not executable:
            raise EngineUnavailable("Pinned Semgrep is not installed in the API runtime.")
        return executable

    def validate(self, rules_yaml: str) -> None:
        """Run the rules over a one-line file; Semgrep reports parse and pattern errors.

        ``semgrep --validate`` is deliberately not used: it downloads lint rules from the
        Semgrep Registry, which breaks the offline guarantee.
        """
        executable = self._executable()
        try:
            with tempfile.TemporaryDirectory(prefix="static-rules-validate-") as temp_root:
                root = Path(temp_root)
                config = root / "rules.yml"
                config.write_text(rules_yaml, encoding="utf-8")
                source_root = root / "source"
                source_root.mkdir()
                (source_root / "validation.py").write_text("value = None\n", encoding="utf-8")
                output = subprocess.run(
                    _base_command(executable) + ["--json", "--config", str(config), "--no-git-ignore", str(source_root)],
                    cwd=root, env=_env(root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, timeout=15, check=False,
                    preexec_fn=_limits if os.name == "posix" else None,
                )
        except subprocess.TimeoutExpired as exc:
            raise EngineUnavailable("Semgrep could not validate this rule set in time.") from exc
        except OSError as exc:
            raise EngineUnavailable("Semgrep could not validate this rule set.") from exc
        if len(output.stdout) + len(output.stderr) > 256_000:
            raise RuleRejected("Semgrep rule validation returned oversized output.")
        if output.returncode not in (0, 1):
            raise RuleRejected("Semgrep rejected the rule syntax. Check pattern and language names.")
        try:
            payload = json.loads(output.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise RuleRejected("Semgrep returned malformed validation output.") from exc
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if errors:
            detail = ""
            if isinstance(errors, list) and isinstance(errors[0], dict):
                detail = str(errors[0].get("message") or errors[0].get("type") or "")[:300]
            raise RuleRejected("Semgrep rejected the rule syntax. Check pattern and language names."
                               + (f" Semgrep said: {detail}" if detail else ""))

    def scan(self, archive_data: bytes, source_files: list[str], rules_yaml: str, *,
             autofix: bool = False, sarif: bool = False, max_results: int = 500) -> dict[str, Any]:
        """Scan the inventoried files and return normalized matches.

        Each match has ``path``, ``line``, ``end_line``, ``rule``, ``message``, ``severity``,
        ``metadata``, ``fingerprint`` (location-independent), ``suppressed`` (a ``nosemgrep``
        comment covers it) and, when the rule has ``fix``/``fix-regex``, ``fix`` and ``fix_diff``.
        """
        executable = self._executable()
        allowed = set(source_files)
        base = {"engine": self.name, "version": self.version, "findings": [], "suppressed": 0,
                "scanned_files": 0, "truncated": False, "sarif": None}
        if not allowed:
            return base
        try:
            with tempfile.TemporaryDirectory(prefix="static-rules-") as temp_root:
                root = Path(temp_root)
                source_root = root / "source"
                source_root.mkdir()
                materialize(archive_data, source_files, source_root)
                config = root / "rules.yml"
                config.write_text(rules_yaml, encoding="utf-8")
                json_file, sarif_file, stdout_file = root / "out.json", root / "out.sarif", root / "stdout.txt"
                command = _base_command(executable) + [
                    "--config", str(config), "--no-git-ignore", "--disable-nosem",
                    f"--json-output={json_file}"]
                if sarif:
                    command.append(f"--sarif-output={sarif_file}")
                if autofix:
                    command += ["--autofix", "--dryrun"]
                command.append(".")
                return_code = _run(command, source_root, root, stdout_file)
                if return_code not in (0, 1):
                    raise EngineUnavailable("Semgrep could not complete the configured offline scan.")
                payload = _read_json(json_file)
                if payload.get("errors"):
                    raise EngineUnavailable("Semgrep reported one or more incomplete or invalid analyzer passes.")
                # Semgrep prefixes rule ids with the config directory, dotted, when the config
                # lies outside the working directory; strip it so ids match the rule document.
                prefix = ".".join(part for part in root.parts if part not in ("/", "\\")) + "."
                findings, suppressed, truncated = self._normalize(payload, source_root, allowed.__contains__, max_results, prefix)
                scanned = (payload.get("paths") or {}).get("scanned") or []
                result = {**base, "findings": findings, "suppressed": suppressed, "truncated": truncated,
                          "scanned_files": len(scanned) if isinstance(scanned, list) else 0}
                if sarif and sarif_file.is_file() and sarif_file.stat().st_size <= MAX_OUTPUT_BYTES:
                    result["sarif"] = sarif_file.read_text(encoding="utf-8")
                return result
        except (OSError, zipfile.BadZipFile) as exc:
            raise EngineUnavailable("The source archive could not be prepared for static analysis.") from exc

    @staticmethod
    def _normalize(payload: dict[str, Any], source_root: Path, accept: Callable[[str], bool],
                   max_results: int, rule_prefix: str = "") -> tuple[list[dict[str, Any]], int, bool]:
        findings: list[dict[str, Any]] = []
        suppressed = 0
        cache: dict[str, tuple[str, list[str]]] = {}
        results = payload.get("results") if isinstance(payload.get("results"), list) else []
        for item in results:
            if not isinstance(item, dict) or not isinstance(item.get("extra"), dict):
                continue
            extra = item["extra"]
            raw_path = item.get("path")
            if not isinstance(raw_path, str):
                continue
            path = _relative_output_path(raw_path)
            if not accept(path):
                continue
            if path not in cache:
                try:
                    text = source_root.joinpath(*PurePosixPath(path).parts).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""
                cache[path] = (text, text.splitlines())
            text, lines = cache[path]
            start, end = item.get("start") or {}, item.get("end") or {}
            line = start.get("line") if isinstance(start.get("line"), int) and start.get("line") > 0 else 1
            end_line = end.get("line") if isinstance(end.get("line"), int) and end.get("line") >= line else line
            rule_id = str(item.get("check_id", "semgrep-rule"))
            if rule_prefix and rule_id.startswith(rule_prefix):
                rule_id = rule_id[len(rule_prefix):]
            rule_id = rule_id[-120:]
            if _suppressed(lines, line, rule_id):
                suppressed += 1
                continue
            begin, finish = start.get("offset"), end.get("offset")
            matched = text[begin:finish] if isinstance(begin, int) and isinstance(finish, int) and 0 <= begin <= finish else ""
            if not matched:
                matched = "\n".join(lines[line - 1:end_line])
            metadata = extra.get("metadata") if isinstance(extra.get("metadata"), dict) else {}
            finding = {
                "path": path, "line": line, "end_line": end_line, "rule": rule_id,
                "message": str(extra.get("message", "Static analyzer finding"))[:500],
                "severity": str(extra.get("severity", "WARNING"))[:20], "metadata": metadata,
                "snippet": matched[:400], "fingerprint": match_fingerprint(rule_id, matched),
                # The whole matched lines: tells apart identical short matches (e.g. a regex hit on
                # "system(") on different lines when pairing findings across revisions.
                "context_fingerprint": match_fingerprint(rule_id, "\n".join(lines[line - 1:end_line])),
            }
            fixed = extra.get("fixed_lines")
            if isinstance(extra.get("fix"), str) and isinstance(fixed, list):
                finding["fix"] = extra["fix"][:2_000]
                diff = _fix_diff(path, lines, line, end_line, [str(row) for row in fixed])
                if diff:
                    finding["fix_diff"] = diff
            findings.append(finding)
            if len(findings) >= max_results:
                return findings, suppressed, True
        return findings, suppressed, False

    def scan_directory(self, directory: Path, rules_yaml: str, accept: Callable[[str], bool], *,
                       include: str | None = None, exclude_dirs: list[str] | None = None,
                       autofix: bool = False, max_results: int = 200, timeout: int = 60) -> dict[str, Any]:
        """Scan an already-extracted, read-only source tree (the chat agent's source root).

        ``accept`` filters result paths (secret files, excluded directories). With ``autofix``
        Semgrep runs ``--dryrun``, so the tree is never written.
        """
        executable = self._executable()
        try:
            with tempfile.TemporaryDirectory(prefix="static-rules-dir-") as temp_root:
                root = Path(temp_root)
                config = root / "rules.yml"
                config.write_text(rules_yaml, encoding="utf-8")
                json_file = root / "out.json"
                command = _base_command(executable) + ["--config", str(config), "--no-git-ignore",
                                                       "--disable-nosem", f"--json-output={json_file}"]
                for name in exclude_dirs or []:
                    command += ["--exclude", name]
                if include:
                    command += ["--include", include]
                if autofix:
                    command += ["--autofix", "--dryrun"]
                command.append(".")
                return_code = _run(command, directory, root, root / "stdout.txt", timeout=timeout)
                if return_code not in (0, 1):
                    self._reject_unparsable_rule(json_file)
                    raise EngineUnavailable("Semgrep could not complete the search.")
                payload = _read_json(json_file)
                self._reject_unparsable_rule(json_file, payload)
                prefix = ".".join(part for part in root.parts if part not in ("/", "\\")) + "."
                findings, suppressed, truncated = self._normalize(payload, directory, accept, max_results, prefix)
                errors = payload.get("errors") or []
                return {"engine": self.name, "version": self.version, "findings": findings,
                        "suppressed": suppressed, "truncated": truncated,
                        "errors": [str((item or {}).get("message", item))[:300] for item in errors[:3]]}
        except OSError as exc:
            raise EngineUnavailable("Semgrep could not prepare the search.") from exc

    @staticmethod
    def _reject_unparsable_rule(json_file: Path, payload: dict[str, Any] | None = None) -> None:
        """Turn a Semgrep rule or pattern parse error into a rejection the caller can act on.

        A pattern that is not valid in its language (``validate`` only parses against a Python file, so it
        cannot catch that) makes Semgrep exit with code 2 and no findings. That is the caller's mistake, not
        an engine outage, and the message tells the model what to correct.
        """
        if payload is None:
            try:
                payload = _read_json(json_file)
            except EngineUnavailable:
                return
        for item in payload.get("errors") or []:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type") or "")
            if "parse error" in kind.lower() or "invalid rule schema" in kind.lower():
                detail = " ".join(str(item.get("message") or kind).split())[:300]
                raise RuleRejected(f"Semgrep could not parse this pattern or rule. Fix the pattern syntax for its "
                                   f"language and retry. Semgrep said: {detail}")

    def dump(self, kind: str, language: str, text: str, max_chars: int = 6_000) -> str:
        """How Semgrep parses a pattern or a code snippet (``semgrep show dump-pattern/-ast``).

        Comparing the two explains why a pattern does not match code that looks the same.
        """
        if kind not in {"pattern", "ast"}:
            raise RuleRejected("Dump kind must be pattern or ast.")
        executable = self._executable()
        try:
            with tempfile.TemporaryDirectory(prefix="static-rules-dump-") as temp_root:
                root = Path(temp_root)
                if kind == "pattern":
                    command = [executable, "show", "dump-pattern", language, text]
                else:
                    snippet = root / "snippet"
                    snippet.write_text(text, encoding="utf-8")
                    command = [executable, "show", "dump-ast", language, str(snippet)]
                output_file = root / "dump.txt"
                return_code = _run(command, root, root, output_file, timeout=20)
                rendered = output_file.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise EngineUnavailable("Semgrep could not parse the input.") from exc
        if return_code != 0 or not rendered.strip():
            raise RuleRejected(f"Semgrep could not parse this {kind} as {language}.")
        return rendered[:max_chars] + ("\n… (cut)" if len(rendered) > max_chars else "")

    def test(self, rules_yaml: str, test_files: dict[str, str]) -> dict[str, Any]:
        """Run ``semgrep --test`` over annotated fixtures (``# ruleid:`` / ``# ok:`` lines).

        ``test_files`` maps a file name to its content. Only the extension matters to Semgrep:
        each file is written as ``rules.<ext>`` (or ``rules.fixed.<ext>`` for autofix
        expectations) next to ``rules.yml``.
        """
        executable = self._executable()
        if not test_files:
            return {"passed": False, "rules": {}, "missing_tests": True,
                    "message": "Add at least one test file with # ruleid: and # ok: annotations."}
        if len(test_files) > MAX_TEST_FILES:
            raise RuleRejected(f"A rule set can have at most {MAX_TEST_FILES} test files.")
        try:
            with tempfile.TemporaryDirectory(prefix="static-rules-test-") as temp_root:
                root = Path(temp_root)
                suite = root / "suite"
                suite.mkdir()
                (suite / "rules.yml").write_text(rules_yaml, encoding="utf-8")
                written: dict[str, str] = {}
                for name, content in test_files.items():
                    if not isinstance(name, str) or not TEST_FILE_NAME.fullmatch(name):
                        raise RuleRejected("Test file names may use letters, numbers, - and _, then an extension.")
                    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_TEST_FILE_BYTES:
                        raise RuleRejected("Each test file must be text under 64 KB.")
                    fixed = name.split(".")[-2] == "fixed" if name.count(".") >= 2 else False
                    target = f"rules.fixed.{name.rsplit('.', 1)[1]}" if fixed else f"rules.{name.rsplit('.', 1)[1]}"
                    if target in written:
                        raise RuleRejected(f"Test files {written[target]} and {name} use the same extension.")
                    written[target] = name
                    (suite / target).write_text(content, encoding="utf-8")
                output_file = root / "out.json"
                command = [executable, "scan", "--metrics=off", "--quiet", "--test", "--json", str(suite)]
                return_code = _run(command, root, root, output_file, timeout=60, limits=TEST_LIMITS)
                payload = _read_json(output_file)
        except OSError as exc:
            raise EngineUnavailable("Semgrep could not prepare the rule tests.") from exc
        if return_code not in (0, 1):
            raise EngineUnavailable("Semgrep could not run the rule tests.")
        if payload.get("config_with_errors"):
            raise RuleRejected("Semgrep rejected the rule syntax while running tests.")
        return self._test_summary(payload, written)

    @staticmethod
    def _test_summary(payload: dict[str, Any], written: dict[str, str]) -> dict[str, Any]:
        rules: dict[str, Any] = {}
        for config in (payload.get("results") or {}).values():
            for rule_id, check in ((config or {}).get("checks") or {}).items():
                files = []
                for path, match in (check.get("matches") or {}).items():
                    expected = sorted(match.get("expected_lines") or [])
                    reported = sorted(match.get("reported_lines") or [])
                    files.append({"file": written.get(PurePosixPath(path).name, PurePosixPath(path).name),
                                  "expected_lines": expected, "reported_lines": reported,
                                  "missed_lines": sorted(set(expected) - set(reported)),
                                  "unexpected_lines": sorted(set(reported) - set(expected))})
                rules[rule_id] = {"passed": bool(check.get("passed")), "files": files,
                                  "errors": [str(item)[:300] for item in (check.get("errors") or [])][:5]}
        fixtests = []
        for path, result in (payload.get("fixtest_results") or {}).items():
            fixtests.append({"file": written.get(PurePosixPath(path).name, PurePosixPath(path).name),
                             "passed": bool((result or {}).get("passed"))})
        has_fixed = any(".fixed." in name for name in written)
        passed = bool(rules) and all(item["passed"] for item in rules.values()) and all(item["passed"] for item in fixtests)
        return {"passed": passed, "rules": rules, "fixtests": fixtests,
                "missing_tests": bool(payload.get("config_missing_tests")),
                "missing_fixtests": bool(payload.get("config_missing_fixtests")) and has_fixed}


_ENGINE: RuleEngine = SemgrepCE()


def default_engine() -> RuleEngine:
    return _ENGINE
