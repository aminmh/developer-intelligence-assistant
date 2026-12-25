"""Coverage and mutation thresholds, and snapshot files, of one revision; read as data, never run.

Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 10 and 13. Thresholds come from
pytest-cov and coverage.py settings (``fail_under``, ``--cov-fail-under``), Jest's ``coverageThreshold``,
Vitest's ``coverage.thresholds``, Pest's ``--min`` in Composer scripts, Infection's ``minMsi`` and
``minCoveredMsi``, and Stryker's ``thresholds.break``. JavaScript configuration files are read with
Tree-sitter; the rest with ``tomllib``, ``configparser`` and ``json``. Snapshot files are found by path and
mapped to the test file that writes them.
"""

from __future__ import annotations

import configparser
import json
import posixpath
import re
import tomllib
from dataclasses import dataclass
from typing import Any, Iterable

MAX_CONFIG_BYTES = 512 * 1024

_JEST_CONFIGS = ("jest.config.js", "jest.config.ts", "jest.config.mjs", "jest.config.cjs", "jest.config.json")
_VITEST_CONFIGS = ("vitest.config.ts", "vitest.config.js", "vitest.config.mts", "vitest.config.mjs",
                   "vite.config.ts", "vite.config.js", "vite.config.mts", "vite.config.mjs")
_STRYKER_CONFIGS = ("stryker.conf.json", "stryker.config.json", ".stryker.conf.json", "stryker.conf.js",
                    "stryker.config.js", "stryker.conf.mjs", "stryker.config.mjs", "stryker.conf.cjs",
                    "stryker.config.cjs")
_INFECTION_CONFIGS = ("infection.json5", "infection.json", "infection.json.dist", "infection.json5.dist")
_INI_CONFIGS = ((".coveragerc", ("report", "coverage:report")), ("setup.cfg", ("coverage:report",)),
                ("tox.ini", ("coverage:report",)))
_PYTEST_INI = (("pytest.ini", "pytest"), ("setup.cfg", "tool:pytest"), ("tox.ini", "pytest"))
_COVERAGE_KEYS = ("lines", "functions", "branches", "statements", "perFile")
# Option values inside a command line or addopts string (configuration data, not source code).
_COV_FAIL_UNDER = re.compile(r"--cov-fail-under[= ](\d+(?:\.\d+)?)")
_PEST_MIN = re.compile(r"--min[= ](\d+(?:\.\d+)?)")
_INFECTION_MIN = re.compile(r"--(min-msi|min-covered-msi)[= ](\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class Threshold:
    file: str
    key: str              # "coverage.fail_under", "jest.global.lines", "infection.minMsi", "stryker.break"
    value: float
    line: int = 1


def _line_of(text: str, needle: str) -> int:
    for number, row in enumerate(text.splitlines(), 1):
        if needle in row:
            return number
    return 1


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().rstrip("%"))
        except ValueError:
            return None
    return None


def _flatten(prefix: str, value: Any) -> Iterable[tuple[str, float]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _flatten(f"{prefix}.{key}", item)
    elif (number := _number(value)) is not None:
        yield prefix, number


# ── JavaScript configuration through Tree-sitter ──────────────────────────────

def _js_objects(path: str, text_value: str) -> list[tuple[Any, bytes, int]]:
    """Every ``key: value`` pair of a JavaScript or TypeScript config file, as (pair node, source, line offset)."""
    from projects.ui_source.parsing import parse_file, walk

    try:
        blocks, _template = parse_file(posixpath.splitext(path)[1].lower(), text_value.encode("utf-8"))
    except Exception:  # noqa: BLE001 — an unreadable config has no thresholds to compare
        return []
    return [(node, block.source, block.line_offset) for block in blocks for node in walk(block.root)
            if node.type == "pair"]


def _js_value(node: Any, source: bytes) -> Any:
    """A literal object, array, number or string as Python data; None for anything computed."""
    from projects.ui_source.parsing import field, string_value, text, unwrap

    node = unwrap(node)
    if node is None:
        return None
    if node.type == "number":
        return _number(text(node, source))
    if node.type == "unary_expression" and text(node, source).startswith("-"):
        inner = _number(text(node, source)[1:])
        return -inner if inner is not None else None
    if node.type in ("string", "template_string"):
        return string_value(node, source)
    if node.type == "object":
        found = {}
        for child in node.named_children:
            if child.type == "pair":
                key = field(child, "key")
                name = string_value(key, source) if key is not None and key.type == "string" else text(key, source)
                found[name] = _js_value(field(child, "value"), source)
        return found
    return None


def _js_thresholds(path: str, text_value: str, owner: str) -> list[Threshold]:
    from projects.ui_source.parsing import field, string_value, text

    found = []
    for pair, source, offset in _js_objects(path, text_value):
        key_node = field(pair, "key")
        key = string_value(key_node, source) if key_node is not None and key_node.type == "string" else text(key_node, source)
        line = int(pair.start_point.row) + 1 + offset
        value = _js_value(field(pair, "value"), source)
        if owner == "jest" and key == "coverageThreshold" and isinstance(value, dict):
            found += [Threshold(path, f"jest{name}", number, line) for name, number in _flatten("", value)]
        elif owner == "vitest" and key == "thresholds" and isinstance(value, dict):
            found += [Threshold(path, f"vitest.thresholds{name}", number, line) for name, number in _flatten("", value)]
        elif owner == "vitest" and key == "coverage" and isinstance(value, dict):  # Vitest 0.x: coverage.lines
            found += [Threshold(path, f"vitest.coverage.{name}", number, line) for name in _COVERAGE_KEYS
                      if (number := _number(value.get(name))) is not None]
        elif owner == "stryker" and key == "thresholds" and isinstance(value, dict):
            if (number := _number(value.get("break"))) is not None:
                found.append(Threshold(path, "stryker.break", number, line))
    return found


# ── readers ────────────────────────────────────────────────────────────────────

def thresholds(read: Any, files: Iterable[str]) -> list[Threshold]:
    """Every threshold of a revision; ``read(path)`` returns a file's text or None."""
    present = set(files)
    found: list[Threshold] = []

    def text_of(path: str) -> str | None:
        return read(path) if path in present else None

    if (text_value := text_of("pyproject.toml")) is not None:
        try:
            data = tomllib.loads(text_value)
        except tomllib.TOMLDecodeError:
            data = {}
        tool = data.get("tool") or {}
        report = ((tool.get("coverage") or {}).get("report") or {})
        if (number := _number(report.get("fail_under"))) is not None:
            found.append(Threshold("pyproject.toml", "coverage.fail_under", number, _line_of(text_value, "fail_under")))
        addopts = ((tool.get("pytest") or {}).get("ini_options") or {}).get("addopts")
        addopts = " ".join(addopts) if isinstance(addopts, list) else str(addopts or "")
        if match := _COV_FAIL_UNDER.search(addopts):
            found.append(Threshold("pyproject.toml", "pytest.cov_fail_under", float(match.group(1)),
                                   _line_of(text_value, "--cov-fail-under")))
    for path, sections in _INI_CONFIGS:
        if (text_value := text_of(path)) is None:
            continue
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read_string(text_value)
        except configparser.Error:
            continue
        for section in sections:
            if parser.has_option(section, "fail_under") and (number := _number(parser.get(section, "fail_under"))) is not None:
                found.append(Threshold(path, "coverage.fail_under", number, _line_of(text_value, "fail_under")))
    for path, section in _PYTEST_INI:
        if (text_value := text_of(path)) is None:
            continue
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read_string(text_value)
        except configparser.Error:
            continue
        if parser.has_option(section, "addopts") and (match := _COV_FAIL_UNDER.search(parser.get(section, "addopts"))):
            found.append(Threshold(path, "pytest.cov_fail_under", float(match.group(1)),
                                   _line_of(text_value, "--cov-fail-under")))
    if (text_value := text_of("package.json")) is not None:
        try:
            manifest = json.loads(text_value)
        except ValueError:
            manifest = {}
        jest = manifest.get("jest") if isinstance(manifest, dict) else None
        if isinstance(jest, dict) and isinstance(jest.get("coverageThreshold"), dict):
            found += [Threshold("package.json", f"jest{name}", number, _line_of(text_value, "coverageThreshold"))
                      for name, number in _flatten("", jest["coverageThreshold"])]
    for path in _JEST_CONFIGS:
        if (text_value := text_of(path)) is not None:
            if path.endswith(".json"):
                try:
                    data = json.loads(text_value)
                except ValueError:
                    data = {}
                found += [Threshold(path, f"jest{name}", number, _line_of(text_value, "coverageThreshold"))
                          for name, number in _flatten("", (data or {}).get("coverageThreshold") or {})]
            else:
                found += _js_thresholds(path, text_value, "jest")
    for path in _VITEST_CONFIGS:
        if (text_value := text_of(path)) is not None:
            found += _js_thresholds(path, text_value, "vitest")
    for path in _STRYKER_CONFIGS:
        if (text_value := text_of(path)) is None:
            continue
        if path.endswith(".json"):
            try:
                data = json.loads(text_value)
            except ValueError:
                data = {}
            if (number := _number(((data or {}).get("thresholds") or {}).get("break"))) is not None:
                found.append(Threshold(path, "stryker.break", number, _line_of(text_value, "break")))
        else:
            found += _js_thresholds(path, text_value, "stryker")
    for path in _INFECTION_CONFIGS:
        if (text_value := text_of(path)) is None:
            continue
        from projects.ui_source.ui_map import strip_jsonc

        try:
            data = json.loads(strip_jsonc(text_value))
        except ValueError:
            data = {}
        for key in ("minMsi", "minCoveredMsi"):
            if (number := _number((data or {}).get(key))) is not None:
                found.append(Threshold(path, f"infection.{key}", number, _line_of(text_value, key)))
    if (text_value := text_of("composer.json")) is not None:
        try:
            scripts = (json.loads(text_value) or {}).get("scripts") or {}
        except (ValueError, AttributeError):
            scripts = {}
        for name, command in (scripts.items() if isinstance(scripts, dict) else ()):
            commands = command if isinstance(command, list) else [command]
            for line_text in (str(item) for item in commands):
                if "pest" in line_text and (match := _PEST_MIN.search(line_text)):
                    found.append(Threshold("composer.json", f"pest.min.{name}", float(match.group(1)),
                                           _line_of(text_value, "--min")))
                if "infection" in line_text:
                    for option, value in _INFECTION_MIN.findall(line_text):
                        found.append(Threshold("composer.json", f"infection.{option}.{name}", float(value),
                                               _line_of(text_value, option)))
    return found


# ── snapshots ──────────────────────────────────────────────────────────────────

def snapshot_owner(path: str) -> str | None:
    """The test file a snapshot file belongs to, or None when ``path`` is not a snapshot.

    Jest and Vitest ``__snapshots__/x.test.ts.snap``, syrupy ``__snapshots__/test_x.ambr`` (or a folder per
    module), snapshottest ``snapshots/snap_test_x.py``, Playwright ``x.spec.ts-snapshots/*``, Pest
    ``tests/.pest/snapshots/Feature/XTest/*``, spatie ``__snapshots__/XTest__test_name__1.json``.
    """
    directory, name = posixpath.split(path)
    parts = path.split("/")
    if "__snapshots__" in parts:
        index = parts.index("__snapshots__")
        base = "/".join(parts[:index])
        rest = parts[index + 1:]
        if name.endswith(".snap") and len(rest) == 1:  # Jest, Vitest
            return posixpath.join(base, name.removesuffix(".snap"))
        if rest and rest[0].endswith(".ambr"):  # syrupy, one file per module
            return posixpath.join(base, rest[0].removesuffix(".ambr") + ".py")
        if len(rest) >= 2 and rest[0].startswith("test_"):  # syrupy, a folder per module
            return posixpath.join(base, rest[0] + ".py")
        if "__" in name:  # spatie/phpunit-snapshot-assertions: XTest__test_name__1.json
            return posixpath.join(base, name.split("__", 1)[0] + ".php")
        return None
    if "/.pest/snapshots/" in f"/{path}":
        before, after = f"/{path}".split("/.pest/snapshots/", 1)
        segments = after.split("/")
        if len(segments) >= 2:
            return posixpath.join(before.lstrip("/"), *segments[:-1]) + ".php"
        return None
    for index, part in enumerate(parts[:-1]):  # Playwright: tests/cart.spec.ts-snapshots/total-1.png
        test_file = part.removesuffix("-snapshots")
        if part.endswith("-snapshots") and test_file.endswith((".ts", ".js", ".tsx", ".jsx", ".mjs")):
            return "/".join([*parts[:index], test_file])
    if directory.endswith("snapshots") and name.startswith("snap_") and name.endswith(".py"):
        return posixpath.join(posixpath.dirname(directory), name.removeprefix("snap_"))
    return None
