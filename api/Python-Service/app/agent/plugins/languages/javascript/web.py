"""What the Express, NestJS and Next.js plugins share: detection, path templates, run hints and the test template.

Everything is read from files as data or from Tree-sitter facts; no project code is run
(@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).

Generated tests use ``node:test`` and ``fetch`` against the developer's running app (``BASE_URL``): Node 18 or
later has both built in, so the tests need no install and work the same for JavaScript and TypeScript, CommonJS
and ES modules (@.archcore/test-bootstrapper/javascript-tests-call-the-running-app.adr.md).
"""

from __future__ import annotations

import re
from typing import Any

from agent.core.js_facts import JsFacts
from agent.core.records import ParamHintRecord, RunHintRecord, TestTemplateRecord
from agent.core.revision import RevisionContext
from agent.core.types import DetectionResult, Project
from agent.plugins.languages.javascript.packages import dependencies, manifest, provide_installed_packages
from projects.ui_source.parsing import call_arguments, call_name, text, unwrap

JS_CONFIDENCE = 0.85      # above the front-end plugins (0.8): a Next.js or Express app is profiled as a back end
_ENV_EXAMPLES = (".env.example", ".env.sample", ".env.template", ".env.dist", ".env.local.example")
MAX_HINTS = 60


# --- detection ------------------------------------------------------------------------------------------

def detect_package(name: str, project: Project, package: str) -> DetectionResult:
    context = RevisionContext(root=project.root, files=("package.json",))
    if package not in dependencies(context):
        return DetectionResult(name=name, confidence=0.0)
    version = None
    full = RevisionContext(root=project.root, files=tuple(
        f.relative_to(project.root).as_posix() for f in project.files if f.parent == project.root))
    try:
        version = next((r.version for r in provide_installed_packages(full) if r.name == package), None)
    except Exception:  # noqa: BLE001 — an unreadable lockfile still leaves the manifest
        version = None
    return DetectionResult(name=name, confidence=JS_CONFIDENCE, version=version)


# --- routes ---------------------------------------------------------------------------------------------

def join(*parts: str) -> str:
    path = "/" + "/".join(p.strip("/") for p in parts if p and p.strip("/"))
    return path


def express_path(path: str) -> str:
    """``/users/:id`` and ``/files/:name?`` → ``/users/{id}`` and ``/files/{name}``."""
    return re.sub(r":(\w+)(\([^)]*\))?\??", r"{\1}", path)


# --- run hints ------------------------------------------------------------------------------------------

def port(facts: JsFacts | None, default: int = 3000) -> int:
    """The port the app listens on: ``listen(4000)`` or ``process.env.PORT || 4000``; ``default`` otherwise."""
    for module in (facts.files() if facts else []):
        for item in module.nodes():
            node, source = item.node, item.parsed.source
            if node.type != "call_expression" or call_name(node, source)[1] != "listen":
                continue
            args = call_arguments(node)
            if not args:
                continue
            value = text(unwrap(args[0]), source)
            match = re.fullmatch(r"\d{2,5}", value) or re.search(r"(?:\|\||\?\?)\s*['\"]?(\d{2,5})", value)
            if match:
                return int(match.group(1) if match.lastindex else match.group(0))
            if re.fullmatch(r"[A-Za-z_$][\w$]*", value) and value in module.declarations:
                inner = text(unwrap(module.declarations[value].node), module.declarations[value].parsed.source)
                found = re.fullmatch(r"\d{2,5}", inner) or re.search(r"(?:\|\||\?\?)\s*['\"]?(\d{2,5})", inner)
                if found:
                    return int(found.group(1) if found.lastindex else found.group(0))
    return default


def run_hints(framework: str, context: RevisionContext, *, start: str | None, listen_port: int,
              start_script: bool = True) -> list[RunHintRecord]:
    def hint(kind: str, name: str, detail: str, file: str = "", line: int | None = None) -> RunHintRecord:
        return RunHintRecord(framework=framework, kind=kind, name=name, detail=detail, file=file, line=line)

    hints: list[RunHintRecord] = []
    if context.exists("package-lock.json"):
        hints.append(hint("command", "npm ci", "Install the locked dependencies.", "package-lock.json"))
    elif context.exists("pnpm-lock.yaml"):
        hints.append(hint("command", "pnpm install --frozen-lockfile", "Install the locked dependencies.", "pnpm-lock.yaml"))
    elif context.exists("yarn.lock"):
        hints.append(hint("command", "yarn install --frozen-lockfile", "Install the locked dependencies.", "yarn.lock"))
    else:
        hints.append(hint("command", "npm install", "Install the dependencies.", "package.json"))
    example = next((name for name in _ENV_EXAMPLES if context.exists(name)), None)
    if example:
        hints.append(hint("command", f"cp {example} .env", "Create the environment file.", example))
        for number, raw in enumerate((context.read_text(example) or "").splitlines(), start=1):
            key = raw.split("=", 1)[0].strip()
            if re.fullmatch(r"[A-Z][A-Z0-9_]*", key) and re.search(r"(DATABASE|DB_|SECRET|_URL$|REDIS|MONGO|PORT)", key):
                hints.append(hint("env", key, "Set this variable before starting the app.", example, number))
    deps = dependencies(context)
    data = manifest(context)
    if "prisma" in deps or "@prisma/client" in deps:
        hints.append(hint("command", "npx prisma migrate deploy", "Create the schema.", "prisma/schema.prisma"))
        if (data.get("prisma") or {}).get("seed") if isinstance(data.get("prisma"), dict) else False:
            hints.append(hint("command", "npx prisma db seed", "Load the same data for base and candidate.", "package.json"))
    if "knex" in deps:
        hints.append(hint("command", "npx knex migrate:latest", "Create the schema."))
        if any(p.startswith(("seeds/", "db/seeds/")) for p in context.files):
            hints.append(hint("command", "npx knex seed:run", "Load the same data for base and candidate."))
    if "sequelize" in deps:
        hints.append(hint("command", "npx sequelize-cli db:migrate", "Create the schema."))
        if any("/seeders/" in f"/{p}" for p in context.files):
            hints.append(hint("command", "npx sequelize-cli db:seed:all", "Load the same data for base and candidate."))
    scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
    if start:
        hints.append(hint("command", start, "Start the app. Use the same database and data for base and candidate "
                                            "so responses compare.", "package.json"))
    elif start_script and "start" in scripts:
        hints.append(hint("command", "npm start", "Start the app. Use the same database and data for base and "
                                                  "candidate so responses compare.", "package.json"))
    hints.append(hint("port", str(listen_port), f"The app listens on port {listen_port} unless configured otherwise."))
    return hints


# --- probe hints ----------------------------------------------------------------------------------------

_VALIDATION_CALLS = {"object": ("joi", "yup", "zod"), "body": ("express-validator",)}


def probe_hints(framework: str, context: RevisionContext, facts: JsFacts | None) -> list[ParamHintRecord]:
    """Seed files, fixtures and factories, and request validation (class-validator DTOs, zod/joi/yup schemas)."""
    hints: list[ParamHintRecord] = []
    for path in context.files:
        parts = path.split("/")
        if ({"seeds", "seeders", "fixtures"} & set(parts[:-1]) or parts[-1] in ("seed.ts", "seed.js")) \
                and path.endswith((".js", ".ts", ".json", ".sql", ".mjs", ".cjs")) and "node_modules" not in parts:
            hints.append(ParamHintRecord(framework=framework, kind="seeder" if "seed" in path else "fixture",
                                         name=parts[-1].rsplit(".", 1)[0], file=path))
    for module in (facts.files() if facts else []):
        if "node_modules" in module.path:
            continue
        specifiers = {i.specifier for i in module.imports.values()}
        for item in module.nodes():
            node, source = item.node, item.parsed.source
            if node.type == "decorator" and "class-validator" in specifiers:
                owner = node.parent
                while owner is not None and owner.type not in ("class_declaration", "abstract_class_declaration"):
                    owner = owner.parent
                name = owner.child_by_field_name("name") if owner is not None else None
                if name is not None:
                    hints.append(ParamHintRecord(framework=framework, kind="validation", name=text(name, source),
                                                 file=module.path, line=item.parsed.line(owner)))
            elif node.type == "variable_declarator" and specifiers & {"zod", "joi", "yup"}:
                value = node.child_by_field_name("value")
                name = node.child_by_field_name("name")
                if value is not None and name is not None and re.match(r"^(z|Joi|yup)\.object\b", text(value, source)):
                    hints.append(ParamHintRecord(framework=framework, kind="validation", name=text(name, source),
                                                 file=module.path, line=item.line))
    unique = {(h.kind, h.name, h.file): h for h in hints}
    order = {"seeder": 0, "fixture": 1, "factory": 2, "validation": 3}
    return sorted(unique.values(), key=lambda h: (order.get(h.kind, 9), h.file, h.line or 0))[:MAX_HINTS]


# --- characterization tests -----------------------------------------------------------------------------

HEADER = '''// Characterization tests from a Developer Assistant regression check.
//
// They pin the responses the base version gave on the data the baseline was recorded on. Start the app on a
// copy of that data, set BASE_URL, and run them on the base version first (they must pass), then on the change.
// They need Node 18 or later and nothing else: node:test and fetch are built in.
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

const BASE_URL = (process.env.BASE_URL || '__ORIGIN__').replace(/\\/$/, '');

async function request(method, path, body) {
  // The Accept header replay sent, so content negotiation answers as it did for the baseline.
  const init = { method, headers: { accept: 'application/json, text/html;q=0.9, */*;q=0.5' }, redirect: 'manual' };
  if (body !== null) {
    init.headers['content-type'] = 'application/json';
    init.body = typeof body === 'string' ? body : JSON.stringify(body);
  }
  const response = await fetch(BASE_URL + path, init);
  const text = await response.text();
  let data = null;
  try {
    data = JSON.parse(text);
  } catch {
    data = null;
  }
  return { status: response.status, text, data };
}
'''

ROUTE_TEST = '''
test({title}, async () => {
  // {note}
  const body = {body};
  const response = await request({method}, {path}, body);

  assert.equal(response.status, {status});
  const data = response.data;
{assertions}
});
'''


def node_test_template(framework: str, package: str, origin: str, *,
                       verified_range: tuple[str, str] | tuple = ()) -> TestTemplateRecord:
    return TestTemplateRecord(
        framework=framework, runner="node:test", language="javascript", package=package,
        file="tests/characterization/{name}.test.mjs",
        # One describe block named after the file: node:test's JUnit report has no file names, so this is what ties
        # an uploaded result to the generated tests (bootstrap/verify.py).
        file_template=HEADER.replace("__ORIGIN__", origin) + "\ndescribe('{name}', () => {\n{tests}\n});\n",
        route_test=ROUTE_TEST,
        json_assertion="  assert.deepStrictEqual(data{bracket_path}, {value});",
        text_assertion="  assert.ok(response.text.includes({text}));",
        json_value="JSON.parse({json})", no_body="null", uses_dot_path=False,
        run_command=f"BASE_URL={origin} node --test tests/characterization/*.test.mjs",
        setup_note=(f"These tests call the running app at BASE_URL (default {origin}) with fetch. Start the base "
                    "version on a copy of the database the baseline was recorded on and restore that copy before "
                    "each run: write probes change it. Node 18 or later is needed; nothing has to be installed."),
        verified_range=verified_range)


def start_command(context: RevisionContext, preferred: tuple[str, ...] = ("start", "start:prod", "dev")) -> str | None:
    scripts = manifest(context).get("scripts")
    if not isinstance(scripts, dict):
        return None
    runner = "pnpm" if context.exists("pnpm-lock.yaml") else "yarn" if context.exists("yarn.lock") else "npm run"
    for name in preferred:
        if name in scripts:
            return "npm start" if name == "start" and runner == "npm run" else f"{runner} {name}"
    return None


__all__: list[Any] = ["detect_package", "express_path", "join", "node_test_template", "port", "probe_hints",
                      "run_hints", "start_command"]
