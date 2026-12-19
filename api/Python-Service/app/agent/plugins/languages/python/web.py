"""What the Django, Flask and FastAPI plugins share: detection, path templates, run hints and pytest templates.

Everything is read from files as data or from Python facts (``ast``); no project code is imported or run
(@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path
from typing import Any

from agent.core.python_facts import (MAX_FILE_BYTES, SKIP_PARTS, PythonFacts, PythonModule, call_name, dotted, keyword,
                                     parse_module, symbol_path, top_level_imports)
from agent.core.records import ParamHintRecord, RunHintRecord, TestTemplateRecord
from agent.core.revision import RevisionContext
from agent.core.types import DetectionResult, Project
from agent.plugins.languages.python.packages import normalize_name, provide_installed_packages, requirement_files

PYTHON_CONFIDENCE = 0.9
_REQUIREMENT_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_ENV_EXAMPLES = (".env.example", ".env.sample", ".env.template", ".env.dist", "env.example")
MAX_HINTS = 60


# --- detection ------------------------------------------------------------------------------------------

def _names_from_specs(specs: Any) -> set[str]:
    names = set()
    for spec in specs if isinstance(specs, list) else []:
        match = _REQUIREMENT_NAME.match(str(spec))
        if match:
            names.add(normalize_name(match.group(1)))
    return names


_MANIFEST_NAMES = ("pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "Pipfile.lock", "uv.lock", "poetry.lock")
_CACHE: dict[tuple, dict[str, str | None]] = {}


def declared_requirements(project: Project) -> dict[str, str | None]:
    """Normalized package name → version pinned by a lockfile, or None when only declared (manifests at the root).

    Detection runs once per plugin and capability, so results are cached by the manifests' size and mtime."""
    files = tuple(f.relative_to(project.root).as_posix() for f in project.files)
    manifests = [name for name in files if name in _MANIFEST_NAMES or re.fullmatch(r"requirements[\w./-]*\.txt", name)]
    key: list = [str(project.root)]
    for name in sorted(manifests):
        try:
            stat = (project.root / name).stat()
            key.append((name, stat.st_size, stat.st_mtime_ns))
        except OSError:
            continue
    cached = _CACHE.get(tuple(key))
    if cached is None:
        if len(_CACHE) > 64:
            _CACHE.clear()
        cached = _CACHE[tuple(key)] = _read_requirements(RevisionContext(root=project.root, files=files))
    return cached


def _read_requirements(context: RevisionContext) -> dict[str, str | None]:
    names: dict[str, str | None] = {}
    pyproject = context.read_text("pyproject.toml")
    if pyproject:
        try:
            data = tomllib.loads(pyproject)
        except tomllib.TOMLDecodeError:
            data = {}
        project_table = data.get("project") or {}
        found = _names_from_specs(project_table.get("dependencies"))
        for group in (project_table.get("optional-dependencies") or {}).values():
            found |= _names_from_specs(group)
        for group in (data.get("dependency-groups") or {}).values():
            found |= _names_from_specs(group)
        poetry = (data.get("tool") or {}).get("poetry") or {}
        found |= {normalize_name(n) for n in (poetry.get("dependencies") or {}) if n != "python"}
        found |= {normalize_name(n) for n in (poetry.get("dev-dependencies") or {})}
        for group in (poetry.get("group") or {}).values():
            found |= {normalize_name(n) for n in (group.get("dependencies") or {})}
        names.update(dict.fromkeys(found))
    for path in [*requirement_files(context), "Pipfile", "setup.py", "setup.cfg"]:
        text = context.read_text(path) or ""
        if path == "setup.py":
            names.update(dict.fromkeys(setup_py_requirements(text)))
            continue
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if path == "Pipfile":
                line = line.split("=", 1)[0].strip().strip('"')
            match = _REQUIREMENT_NAME.match(line) if line and not line.startswith(("-", "[")) else None
            if match:
                names.setdefault(normalize_name(match.group(1)), None)
    try:
        for record in provide_installed_packages(context):
            names[record.name] = record.version
    except Exception:  # noqa: BLE001 — an unreadable lockfile still leaves the manifests
        pass
    return names


def setup_py_requirements(text: str) -> set[str]:
    """Normalized names in ``setup()``'s ``install_requires``, ``tests_require`` and ``extras_require``, read with
    ``ast``: list literals, module-level constants and ``+`` of those; the file is never imported or run."""
    module = parse_module("setup.py", text)
    if module is None:
        return set()
    facts = PythonFacts(modules={module.path: module})

    def listed(node: ast.AST | None, depth: int = 0) -> list[str]:
        """List items through module-level constants and ``+`` concatenation."""
        if isinstance(node, ast.Name) and node.id in module.constants and depth < 6:
            return listed(module.constants[node.id], depth + 1)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and depth < 6:
            return listed(node.left, depth + 1) + listed(node.right, depth + 1)
        return facts.strings(node, module)

    specs: list[str] = []
    for node in ast.walk(module.tree):
        if not isinstance(node, ast.Call) or (call_name(node) or "").rpartition(".")[2] != "setup":
            continue
        for name in ("install_requires", "tests_require"):
            specs += listed(keyword(node, name))
        extras = keyword(node, "extras_require")
        if isinstance(extras, ast.Name):
            extras = module.constants.get(extras.id)
        if isinstance(extras, ast.Dict):
            for value in extras.values:
                specs += listed(value)
    return _names_from_specs(specs)


_IMPORTS: dict[tuple[str, int, int], frozenset[str]] = {}


def _file_imports(path: Path) -> frozenset[str]:
    """A file's top-level imports, cached by path, size and mtime: detection asks once per plugin and capability."""
    try:
        stat = path.stat()
    except OSError:
        return frozenset()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    cached = _IMPORTS.get(key)
    if cached is None:
        module = None
        if stat.st_size <= MAX_FILE_BYTES:
            try:
                module = parse_module(path.name, path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                module = None
        if len(_IMPORTS) > 20_000:
            _IMPORTS.clear()
        cached = _IMPORTS[key] = frozenset(top_level_imports(module.tree)) if module else frozenset()
    return cached


def imports_module(project: Project, top_level: str, limit: int = 400) -> bool:
    """Whether a Python file imports ``top_level`` (projects without any dependency manifest), read with ``ast``."""
    seen = 0
    for path in project.files:
        if path.suffix != ".py" or SKIP_PARTS & set(path.relative_to(project.root).parts[:-1]):
            continue
        seen += 1
        if seen > limit:
            break
        if top_level in _file_imports(path):
            return True
    return False


def detect_package(name: str, project: Project, package: str, import_name: str,
                   extra_markers: tuple[str, ...] = ()) -> DetectionResult:
    requirements = declared_requirements(project)
    if package in requirements:
        return DetectionResult(name=name, confidence=PYTHON_CONFIDENCE, version=requirements[package])
    if any((project.root / marker).is_file() for marker in extra_markers) or imports_module(project, import_name):
        return DetectionResult(name=name, confidence=0.7)
    return DetectionResult(name=name, confidence=0.0)


# --- routes ---------------------------------------------------------------------------------------------

def join(*parts: str) -> str:
    path = "/" + "/".join(p.strip("/") for p in parts if p and p.strip("/"))
    trailing = next((p for p in reversed(parts) if p), "")
    return path + "/" if trailing.endswith("/") and path != "/" else path


def handler_name(module: PythonModule, function: str, cls: str | None = None) -> str:
    """The handler as the symbol graph names it: ``app\\views\\detail`` or ``app\\views\\UserView::get``."""
    base = symbol_path(module.path)
    return f"{base}\\{cls}::{function}" if cls else f"{base}\\{function}"


def assigned_calls(module: PythonModule, *callee_suffixes: str) -> dict[str, ast.Call]:
    """Module-level ``name = Callee(...)`` assignments whose callee ends with one of the suffixes."""
    found: dict[str, ast.Call] = {}
    for node in module.tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        value = getattr(node, "value", None)
        name = call_name(value) or ""
        if isinstance(value, ast.Call) and any(name == s or name.endswith("." + s) for s in callee_suffixes):
            for target in targets:
                if isinstance(target, ast.Name):
                    found[target.id] = value
    return found


def factory_functions(module: PythonModule, callee: str) -> list[str]:
    """Module-level functions that build the app inside (``def create_app(): app = Flask(__name__)``)."""
    names = []
    for node in module.tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(isinstance(n, ast.Call) and (call_name(n) or "").rsplit(".", 1)[-1] == callee for n in ast.walk(node)):
                names.append(node.name)
    return names


# --- run hints ------------------------------------------------------------------------------------------

def install_hints(framework: str, context: RevisionContext) -> list[RunHintRecord]:
    def hint(kind: str, name: str, detail: str, file: str = "", line: int | None = None) -> RunHintRecord:
        return RunHintRecord(framework=framework, kind=kind, name=name, detail=detail, file=file, line=line)

    hints: list[RunHintRecord] = []
    if context.exists("uv.lock"):
        hints.append(hint("command", "uv sync", "Install the locked dependencies.", "uv.lock"))
    elif context.exists("poetry.lock"):
        hints.append(hint("command", "poetry install", "Install the locked dependencies.", "poetry.lock"))
    elif context.exists("Pipfile.lock") or context.exists("Pipfile"):
        hints.append(hint("command", "pipenv install --dev", "Install the dependencies.", "Pipfile"))
    else:
        for path in requirement_files(context)[:3]:
            hints.append(hint("command", f"pip install -r {path}", "Install the dependencies in a virtual environment.", path))
        if not hints and context.exists("pyproject.toml"):
            hints.append(hint("command", "pip install -e .", "Install the project in a virtual environment.", "pyproject.toml"))
    example = next((name for name in _ENV_EXAMPLES if context.exists(name)), None)
    if example:
        hints.append(hint("command", f"cp {example} .env", "Create the environment file.", example))
        for number, raw in enumerate((context.read_text(example) or "").splitlines(), start=1):
            key = raw.split("=", 1)[0].strip()
            if re.fullmatch(r"[A-Z][A-Z0-9_]*", key) and re.search(r"(DATABASE|DB_|SECRET|_URL$|REDIS|SETTINGS)", key):
                hints.append(hint("env", key, "Set this variable before starting the app.", example, number))
    return hints


# --- probe hints ----------------------------------------------------------------------------------------

def probe_hints(framework: str, context: RevisionContext, facts: PythonFacts | None,
                validation_bases: tuple[str, ...]) -> list[ParamHintRecord]:
    """Fixture files, factory_boy factories, and classes that validate request bodies."""
    hints: list[ParamHintRecord] = []
    for path in context.files:
        parts = path.split("/")
        if "fixtures" in parts[:-1] and path.endswith((".json", ".yaml", ".yml", ".xml")):
            hints.append(ParamHintRecord(framework=framework, kind="fixture", name=parts[-1].rsplit(".", 1)[0], file=path))
    for module in (facts.files() if facts else []):
        for node in module.tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = [module.resolve(n) or n for n in (dotted(b) for b in node.bases) if n]
            kind = None
            if any("factory" in b.lower() and b.endswith("Factory") for b in bases):
                kind = "factory"
            elif any(b.rsplit(".", 1)[-1] in validation_bases for b in bases):
                kind = "validation"
            if kind:
                hints.append(ParamHintRecord(framework=framework, kind=kind, name=node.name, file=module.path,
                                             line=node.lineno))
    order = {"fixture": 0, "factory": 1, "validation": 2}
    hints.sort(key=lambda h: (order.get(h.kind, 9), h.file, h.line or 0))
    return hints[:MAX_HINTS]


# --- characterization tests -----------------------------------------------------------------------------

HEADER = '''"""Characterization tests from a Developer Assistant regression check.

They pin the responses the base version gave on the database the baseline was recorded on.
Run them against a copy of that database: first on the base version (they must pass), then on
the changed version. They do not reset, migrate or load fixtures.
"""'''

# Python's == treats True as 1 and 1.0 as 1; JSON does not, so values are compared with their type.
SAME = '''def _same(actual, expected):
    """Equal and of the same JSON type: true is not 1, and 1.0 is not 1."""
    return type(actual) is type(expected) and actual == expected
'''

ROUTE_TEST = '''

def test_{test_name}({fixture}):
    # {note}
    body = {body}
    response = _request({client}, {method}, {path}, body)

    assert response.status_code == {status}, {title}
    data = _json(response)
{assertions}'''


def pytest_template(framework: str, package: str, *, file: str, setup: str, request: str, json_reader: str,
                    text_reader: str, client: str, fixture: str = "", run_command: str, setup_note: str,
                    verified_range: tuple[str, str] | tuple = ()) -> TestTemplateRecord:
    """A pytest file: a header, imports and client ``setup``, one ``_request`` and ``_json`` helper, the tests."""
    file_template = (f"{HEADER}\n\nimport json\n\nimport pytest\n{setup}\n\n{request}\n\n"
                     f"def _json(response):\n    try:\n        return {json_reader}\n"
                     "    except ValueError:\n        return None\n"
                     f"\n\n{SAME}"
                     "{tests}\n")
    return TestTemplateRecord(
        framework=framework, runner="pytest", language="python", package=package, file=file,
        file_template=file_template,
        route_test=ROUTE_TEST.replace("{fixture}", fixture).replace("{client}", client),
        json_assertion="    assert _same(data{bracket_path}, {value})",
        text_assertion=f"    assert {{text}} in {text_reader}",
        json_value="json.loads({json})", no_body="None", true_literal="True", false_literal="False",
        null_literal="None", uses_dot_path=False, run_command=run_command, setup_note=setup_note,
        verified_range=verified_range,
    )


def first_app_module(facts: PythonFacts | None, callee: str) -> tuple[PythonModule, str, bool] | None:
    """The module that builds the app: (module, name, is_factory); a module-level instance wins over a factory."""
    if facts is None:
        return None
    instances = [(m, name) for m in facts.files() for name in assigned_calls(m, callee)]
    factories = [(m, name) for m in facts.files() for name in factory_functions(m, callee)]
    ranked = sorted(instances, key=lambda item: (item[0].path.count("/"), "test" in item[0].path, item[0].path))
    if ranked:
        return ranked[0][0], ranked[0][1], False
    ranked = sorted(factories, key=lambda item: (item[0].path.count("/"), "test" in item[0].path, item[0].path))
    return (ranked[0][0], ranked[0][1], True) if ranked else None


# --- app and router objects (FastAPI, Flask) ------------------------------------------------------------

ObjectKey = tuple[str, str]   # (module name, variable)


def object_key(facts: PythonFacts, module: PythonModule, name: str | None,
               objects: dict[ObjectKey, Any]) -> ObjectKey | None:
    """The app or router object a name in ``module`` refers to: defined there, imported, or ``pkg.router``."""
    if not name:
        return None
    if (module.name, name) in objects:
        return module.name, name
    target = module.resolve(name)
    if target:
        owner, _, variable = target.rpartition(".")
        found = facts.module(owner)
        if found is not None and (found.name, variable) in objects:
            return found.name, variable
        # ``from app.api import router`` where app/api/__init__.py re-exports it
        definition = facts.definition(target)
        if definition and (definition[0].name, variable) in objects:
            return definition[0].name, variable
    return None


def mounted_prefixes(key: ObjectKey, own: dict[ObjectKey, str],
                     edges: list[tuple[ObjectKey | None, ObjectKey, str | None]], roots: set[ObjectKey], *,
                     include_overrides: bool = False, depth: int = 0) -> list[str]:
    """Every path prefix under which an object's routes are served.

    ``own`` is the object's own prefix (``APIRouter(prefix=...)``, ``Blueprint(url_prefix=...)``); ``edges`` are
    (parent, child, prefix given when including it, or None); a parent of None is an app that could not be resolved
    (a local variable in an app factory). FastAPI adds the include prefix before the router's own; Flask's
    ``register_blueprint(url_prefix=...)`` replaces the blueprint's own (``include_overrides``). An object that is
    never included and is not an app is listed under its own prefix, so its routes are still seen.
    """
    if key in roots or depth > 8:
        return [own.get(key, "")]
    parents = [(parent, prefix) for parent, child, prefix in edges if child == key and parent != key]
    if not parents:
        return [own.get(key, "")]
    found: list[str] = []
    for parent, prefix in parents:
        bases = [""] if parent is None else mounted_prefixes(parent, own, edges, roots,
                                                              include_overrides=include_overrides, depth=depth + 1)
        if include_overrides and prefix is not None:
            tail = [prefix]
        else:
            tail = [prefix or "", own.get(key, "")]
        found += [join(base, *tail) if (base or any(tail)) else "" for base in bases]
    return list(dict.fromkeys(found))


def import_name(module: PythonModule) -> str:
    """How tests run from the project root import the module; a ``src/`` layout imports without ``src.``."""
    return module.name.removeprefix("src.")
