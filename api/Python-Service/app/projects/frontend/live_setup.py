"""Automated Live screens setup: the changes a front end and the back end that relays its screen views need.

Built from each project's newest ready indexed revision and returned as a unified diff per repository, so a
developer applies them with ``git apply --3way``, a coding agent applies them in its checkout, or the desktop helper
applies them after its approval dialog. Nothing here writes to a developer's files.

Spec: @.archcore/frontend-assist/live-screens-setup-patch.spec.md
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from typing import Any, Callable

_PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
RELAY = "/_indexer/browser"
MAX_SOURCE_BYTES = 2_000_000

SourceFor = Callable[[str], "tuple[dict[str, Any], Path]"]


class SetupNeedsBackend(ValueError):
    """No single project provides a contract the front end consumes: the caller names the back end."""

    def __init__(self, candidates: list[str]):
        self.candidates = candidates
        super().__init__("Name the back end that serves this front end"
                         + (f": one of {', '.join(candidates)}." if candidates else "."))


def _valid(project_id: str) -> str:
    if not isinstance(project_id, str) or not _PROJECT_ID.match(project_id):
        raise ValueError("Invalid project ID.")
    return project_id


def find_backend(frontend: str, requested: str | None = None, *, store: Any = None) -> tuple[str, str]:
    """(back end, how it was found): the named one, else the single project providing a contract the front end
    consumes. Raises :class:`SetupNeedsBackend` with the candidates when there is not exactly one."""
    _valid(frontend)
    if requested:
        return _valid(requested), "named"
    if store is None:
        from api_contracts.service import contract_service
        store = contract_service.store
    providers: set[str] = set()
    for attachment in store.list_attachments(project_id=frontend):
        if attachment.get("role") != "consumer":
            continue
        for row in store.list_attachments(source_id=attachment["source_id"]):
            if row.get("role") == "provider" and row.get("project_id") != frontend and _PROJECT_ID.match(str(row.get("project_id"))):
                providers.add(row["project_id"])
    if len(providers) == 1:
        return providers.pop(), "contracts"
    raise SetupNeedsBackend(sorted(providers))


# ── reading a revision and writing diffs ─────────────────────────────────────

class _Tree:
    """One project's indexed source, and the edits planned for it."""

    def __init__(self, root: Path):
        self.root = root
        self.edits: dict[str, tuple[str | None, str]] = {}      # path -> (before, after); before None for a new file

    def read(self, path: str) -> str | None:
        full = self.root / path
        try:
            if full.is_file() and full.stat().st_size <= MAX_SOURCE_BYTES:
                return full.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        return None

    def current(self, path: str) -> str | None:
        return self.edits[path][1] if path in self.edits else self.read(path)

    def write(self, path: str, text: str) -> None:
        before = self.edits[path][0] if path in self.edits else self.read(path)
        if before != text:
            self.edits[path] = (before, text)

    def diff(self) -> str:
        return "".join(_file_diff(path, before, after) for path, (before, after) in sorted(self.edits.items()))


def _lines(text: str) -> list[str]:
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n\\ No newline at end of file\n"
    return lines


def _file_diff(path: str, before: str | None, after: str) -> str:
    """A git-style unified diff of one file, which ``git apply`` accepts."""
    header = f"diff --git a/{path} b/{path}\n" + ("new file mode 100644\n" if before is None else "")
    body = difflib.unified_diff(_lines(before or ""), _lines(after), fromfile="/dev/null" if before is None else f"a/{path}",
                                tofile=f"b/{path}", n=3)
    return header + "".join(body)


def _default_source_for(project_id: str) -> tuple[dict[str, Any], Path]:
    from agent_tools.source import resolve_source
    from agent_tools.types import ToolContext
    from telemetry.registry import default_registry

    revision = default_registry().latest_ready(project_id)
    if not revision or revision.get("state") != "ready":
        raise LookupError(f"{project_id} has no indexed revision yet. Index it first.")
    source = resolve_source(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
    return revision, Path(source.path)


# ── the back end's gateway ───────────────────────────────────────────────────

_COMPOSE_FILES = ("docker-compose*.yml", "docker-compose*.yaml", "compose*.yml", "compose*.yaml")
_TRAEFIK_RULE = re.compile(r"traefik\.http\.routers\.([\w-]+)\.rule")
_API_PREFIX = re.compile(r"PathPrefix\(`(/api[^`]*)`\)")
_RULE_HOST = re.compile(r"\bHost\(`([A-Za-z0-9][A-Za-z0-9.-]*)`\)")


def _top_level_files(tree: _Tree, patterns: tuple[str, ...]) -> list[str]:
    names: set[str] = set()
    for pattern in patterns:
        names.update(path.name for path in tree.root.glob(pattern) if path.is_file())
    return sorted(names)


def _gateway_changes(tree: _Tree, out: dict[str, Any]) -> None:
    """Route ``/_indexer`` through the back end's gateway as it already routes ``/api`` (spec
    live-screens-setup-adapts, clauses 3-4): Traefik rules in compose files are edited, nginx and Caddy get a manual
    step naming the file, and a concrete Traefik host becomes the dev-server proxy default."""
    routing: dict[str, Any] = out.setdefault("routing", {"target": None, "files": []})
    for name in _top_level_files(tree, _COMPOSE_FILES):
        text = tree.read(name) or ""
        lines = text.splitlines(keepends=True)
        changed = False
        for index, line in enumerate(lines):
            rule = _TRAEFIK_RULE.search(line)
            if rule is None:
                continue
            host = _RULE_HOST.search(line)
            if host and routing["target"] is None:
                secure = any(f"routers.{rule.group(1)}.tls" in other for other in lines)
                routing["target"] = f"{'https' if secure else 'http'}://{host.group(1)}"
            if "/_indexer" in line or _API_PREFIX.search(line) is None:
                continue
            lines[index] = _API_PREFIX.sub(lambda m: f"(PathPrefix(`{m.group(1)}`) || PathPrefix(`/_indexer`))", line, count=1)
            changed = True
        if changed:
            tree.write(name, "".join(lines))
            routing["files"].append(name)
    if routing["files"]:
        out["notes"].append(f"{', '.join(routing['files'])}: the gateway rule that routes /api now also routes /_indexer. "
                            "Recreate the container so the gateway reloads its labels.")
    for pattern, kind, what in (("nginx*.conf", "nginx", "a `location /_indexer/` block that passes requests on the way `location /api` does"),
                                ("Caddyfile*", "Caddy", "a `handle /_indexer/*` block that proxies like the `/api` one")):
        for name in _top_level_files(tree, (pattern,)):
            text = tree.read(name) or ""
            if re.search(r"/api\b", text) and "/_indexer" not in text:
                out["manual"].append(f"Route /_indexer in {name} ({kind}): add {what}.")


# ── front end ────────────────────────────────────────────────────────────────

_SKIP_DIRS = {"node_modules", ".git", "dist", "build", "coverage", ".angular", ".nx", "tmp", "e2e", "cypress", "vendor"}
_BOOTSTRAP = re.compile(r"\b(bootstrapModule|bootstrapApplication)\s*\(")
SNIPPET_TAG = f'<script src="{RELAY}/script" defer></script>'
PROXY_TARGET = "http://localhost:8000"
SCREENS_FILE = "indexr-screens.ts"
_PROXY_KEEP = ("target", "secure", "changeOrigin", "ws")


def _default_proxy(out: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """The proxy entry to write when the app has no /api entry to copy, and whether its address is only assumed:
    the back end's concrete gateway host when one was read, else the local default."""
    target = (out.get("routing") or {}).get("target")
    if target:
        return {"target": target, "secure": False, "changeOrigin": True}, False
    return {"target": PROXY_TARGET, "secure": False}, True


def _reused_proxy_entry(current: str | None) -> dict[str, Any] | None:
    """The options of the dev-server proxy entry for the app's own API (``/api...``), so ``/_indexer`` reaches the
    same host the same way. None when the file has no such entry (spec live-screens-setup-adapts, clause 1)."""
    try:
        data = json.loads(current or "")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    for key, value in data.items():
        if key.startswith("/api") and isinstance(value, dict) and isinstance(value.get("target"), str):
            entry = {name: value[name] for name in _PROXY_KEEP if name in value}
            entry.setdefault("secure", False)
            return entry
    return None


_VITE_API_TARGET = re.compile(r"""['"]/api[^'"]*['"]\s*:\s*(?:['"]([^'"]+)['"]|\{[^}]*?\btarget\s*:\s*['"]([^'"]+)['"])""")

ANGULAR_SCREENS = """// Names each screen for Developer Assistant's Live tab by its route template (orders/:id), never by its address.
// Added by the Live screens setup; the browser snippet loaded in index.html reports the screen views.
import { Injector } from '@angular/core';
import { ActivatedRouteSnapshot, NavigationEnd, Router } from '@angular/router';
import { filter } from 'rxjs';

export function nameScreens(injector: Injector): void {
  const router = injector.get(Router);
  const name = () => {
    const parts: string[] = [];
    for (let route: ActivatedRouteSnapshot | null = router.routerState.snapshot.root; route; route = route.firstChild) {
      if (route.routeConfig?.path) parts.push(route.routeConfig.path);
    }
    (window as any).indexrBrowser?.setRoute('/' + parts.join('/'));
  };
  if (router.navigated) name();                   // the first navigation can finish before the app boots
  router.events.pipe(filter((event) => event instanceof NavigationEnd)).subscribe(name);
}
"""


def _package_dependencies(tree: _Tree, path: str = "package.json") -> dict[str, str]:
    try:
        data = json.loads(tree.read(path) or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {**(data.get("devDependencies") or {}), **(data.get("dependencies") or {})}


def _files_named(tree: _Tree, name: str) -> list[str]:
    import os

    found: list[str] = []
    for directory, dirs, files in os.walk(tree.root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.endswith("-e2e"))
        if name in files:
            found.append((Path(directory) / name).relative_to(tree.root).as_posix())
    return sorted(found)


def _closing_paren(text: str, opening: int) -> int | None:
    """The index of the parenthesis closing the one at ``opening``, skipping strings."""
    depth, quote, index = 0, "", opening
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = ""
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _insert_line_before(text: str, marker: str, line: str, extra_indent: str = "  ") -> str | None:
    """``line`` on its own line before the line holding ``marker``, indented one level deeper than it."""
    at = text.find(marker)
    if at < 0:
        return None
    start = text.rfind("\n", 0, at) + 1
    indent = re.match(r"[ \t]*", text[start:at]).group(0)
    deeper = "\t" if "\t" in indent else extra_indent
    return text[:start] + indent + deeper + line + "\n" + text[start:]


def _json_with_key(text: str, key: str, value: Any) -> str | None:
    """``text`` (a JSON object) with ``key`` added as its first member, keeping the rest of the file as written."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    if not data:
        return json.dumps({key: value}, indent=2) + "\n"
    return _insert_after_brace(text, text.index("{"), f"{json.dumps(key)}: {json.dumps(value)},")


def _serve_config(tree: _Tree, app_dir: str, src_dir: str) -> tuple[str, dict[str, Any]] | None:
    """(config file, serve target) for an Angular app: Nx project.json beside the app, else its angular.json project."""
    candidates = [f"{app_dir}/project.json" if app_dir else "project.json", "angular.json"]
    for path in candidates:
        text = tree.current(path)
        if text is None:
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        if path.endswith("project.json"):
            serve = ((data.get("targets") or {}).get("serve")) if isinstance(data, dict) else None
            if isinstance(serve, dict):
                return path, serve
        else:
            for project in (data.get("projects") or {}).values() if isinstance(data, dict) else ():
                if isinstance(project, dict) and (project.get("sourceRoot") == src_dir or project.get("root", None) == app_dir):
                    serve = (project.get("architect") or project.get("targets") or {}).get("serve")
                    if isinstance(serve, dict):
                        return path, serve
    return None


def _add_proxy_config(text: str, proxy_path: str) -> str | None:
    """The serve target's options gain "proxyConfig", edited in place in project.json or angular.json."""
    serve = text.find('"serve"')
    if serve < 0:
        return None
    block = text.find("{", serve)
    end = _closing_brace(text, block)
    if end is None:
        return None
    options = text.find('"options"', block, end)
    entry = f'"proxyConfig": {json.dumps(proxy_path)}'
    if options >= 0:
        brace = text.find("{", options, end)
        empty = re.match(r"\s*}", text[brace + 1:])
        if empty:
            return text[:brace + 1] + entry + text[brace + 1:]
        return _insert_after_brace(text, brace, entry + ",")
    return _insert_after_brace(text, block, f'"options": {{ {entry} }},')


def _closing_brace(text: str, opening: int) -> int | None:
    depth, quote, index = 0, False, opening
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == '"':
                quote = False
        elif char == '"':
            quote = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _insert_after_brace(text: str, brace: int, entry: str) -> str:
    """``entry`` as the first member after the ``{`` at ``brace``, indented like the member that follows."""
    following = re.match(r"\s*", text[brace + 1:]).group(0)
    if "\n" in following:
        indent = following.rsplit("\n", 1)[-1]
        return text[:brace + 1] + "\n" + indent + entry + text[brace + 1:]
    return text[:brace + 1] + " " + entry + " " + text[brace + 1:].lstrip()


def _angular_changes(tree: _Tree, out: dict[str, Any]) -> None:
    proxies: list[str] = []
    defaulted: list[str] = []
    for main in _files_named(tree, "main.ts"):
        text = tree.current(main) or ""
        call = _BOOTSTRAP.search(text)
        if call is None:
            continue
        src_dir = main.rsplit("/", 1)[0] if "/" in main else ""
        app_dir = src_dir.rsplit("/", 1)[0] if src_dir.endswith("src") and "/" in src_dir else ("" if src_dir == "src" else src_dir)
        in_app = (tree.root / src_dir / "app").is_dir()
        screens = f"{src_dir}/app/{SCREENS_FILE}" if in_app else f"{src_dir}/{SCREENS_FILE}"
        module = "./app/indexr-screens" if in_app else "./indexr-screens"

        # 1. The screen-names file, and one hook on the bootstrap call that loads it once the app has booted.
        if tree.current(screens) is None:
            tree.write(screens, ANGULAR_SCREENS)
        if "indexr-screens" not in text:
            close = _closing_paren(text, call.end() - 1)
            if close is None:
                out["manual"].append(f"In {main}, call nameScreens(ref.injector) from {screens} once the app has booted.")
            else:
                hook = f".then((ref) => import('{module}').then((screens) => screens.nameScreens(ref.injector)))"
                tree.write(main, text[:close + 1] + hook + text[close + 1:])

        # 2. The snippet, before the app's own scripts.
        page = f"{src_dir}/index.html"
        html = tree.current(page)
        if html is None:
            out["manual"].append(f"Add {SNIPPET_TAG} to the <head> of the page that loads {main} ({page} was not found).")
        elif f"{RELAY}/script" not in html:
            changed = _insert_line_before(html, "</head>", SNIPPET_TAG)
            if changed is None:
                out["manual"].append(f"Add {SNIPPET_TAG} to the <head> of {page}.")
            else:
                tree.write(page, changed)

        # 3. The dev server sends /_indexer to the back end, so the page and the relay share one origin.
        serve = _serve_config(tree, app_dir, src_dir)
        if serve is None:
            out["manual"].append(f"Route {RELAY.rsplit('/', 1)[0]} to the back end in the dev server that serves {main}.")
            continue
        config, target = serve
        proxy = ((target.get("options") or {}).get("proxyConfig")) if isinstance(target.get("options"), dict) else None
        if proxy is None:
            proxy = f"{app_dir}/proxy.conf.json" if app_dir else "proxy.conf.json"
            changed = _add_proxy_config(tree.current(config) or "", proxy)
            if changed is None:
                out["manual"].append(f"Set the serve target's proxyConfig to {proxy} in {config}.")
                continue
            tree.write(config, changed)
        if not str(proxy).endswith(".json"):
            out["manual"].append(f"Route /_indexer to the back end in {proxy}.")
            continue
        current = tree.current(proxy)
        reused = _reused_proxy_entry(current)
        entry, assumed_address = (reused, False) if reused else _default_proxy(out)
        if assumed_address:
            defaulted.append(proxy)
        if current is None:
            tree.write(proxy, json.dumps({"/_indexer": entry}, indent=2) + "\n")
            proxies.append(proxy)
        elif "/_indexer" not in current:
            changed = _json_with_key(current, "/_indexer", entry)
            if changed is None:
                out["manual"].append(f"Route /_indexer to the back end in {proxy}.")
            else:
                tree.write(proxy, changed)
                proxies.append(proxy)
    assumed = [name for name in proxies if name in defaulted]
    if assumed:
        out["manual"].append(f"Set the /_indexer target in {', '.join(assumed)} to the back end's local address "
                             f"({PROXY_TARGET} is assumed).")


_SCRIPT_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs")
_HEADER = ("// Names each screen for Developer Assistant's Live tab by its route template, never by its address.\n"
           "// Added by the Live screens setup; the browser snippet loaded in the page reports the screen views.\n")

VUE_SCREENS = {
    "ts": _HEADER + """import type { Router } from 'vue-router';

export function nameScreens(router: Router): void {
  router.afterEach((to) => (window as any).indexrBrowser?.setRoute(to.matched.at(-1)?.path ?? '(unknown)'));
}
""",
    "js": _HEADER + """export function nameScreens(router) {
  router.afterEach((to) => window.indexrBrowser?.setRoute(to.matched.at(-1)?.path ?? '(unknown)'));
}
""",
}


def _scripts_matching(tree: _Tree, pattern: re.Pattern) -> list[tuple[str, str, re.Match]]:
    """(path, text, first match) of the application's script files that match ``pattern``."""
    import os

    found: list[tuple[str, str, re.Match]] = []
    for directory, dirs, files in os.walk(tree.root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            if not name.endswith(_SCRIPT_SUFFIXES) or re.search(r"\.(spec|test|stories|d)\.", name) or name.startswith("indexr-screens"):
                continue
            path = (Path(directory) / name).relative_to(tree.root).as_posix()
            text = tree.current(path) or ""
            match = pattern.search(text)
            if match:
                found.append((path, text, match))
    return found


def _statement_end(text: str, call: re.Match) -> int | None:
    """The index just past the statement holding ``call`` (its closing parenthesis and an optional semicolon)."""
    close = _closing_paren(text, call.end() - 1)
    if close is None:
        return None
    end = close + 1
    while end < len(text) and text[end] in " \t":
        end += 1
    return end + 1 if end < len(text) and text[end] == ";" else close + 1


def _add_snippet(tree: _Tree, page: str, out: dict[str, Any]) -> None:
    html = tree.current(page)
    if html is None:
        out["manual"].append(f"Add {SNIPPET_TAG} to the <head> of the page that loads the app ({page} was not found).")
    elif f"{RELAY}/script" not in html:
        changed = _insert_line_before(html, "</head>", SNIPPET_TAG)
        if changed is None:
            out["manual"].append(f"Add {SNIPPET_TAG} to the <head> of {page}.")
        else:
            tree.write(page, changed)


def _hooked_router(tree: _Tree, out: dict[str, Any], creates: re.Pattern, screens: dict[str, str], what: str) -> bool:
    """A screen-names file beside the file that creates the router, and one line after it loading the file with the
    router. False when no such file exists."""
    found = _scripts_matching(tree, creates)
    if not found:
        return False
    path, text, match = found[0]
    folder = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
    language = "ts" if path.endswith((".ts", ".tsx", ".mts")) else "js"
    screens_path = f"{folder}indexr-screens.{language}"
    if tree.current(screens_path) is None:
        tree.write(screens_path, screens[language])
    if "indexr-screens" not in text:
        end = _statement_end(text, match)
        if end is None:
            out["manual"].append(f"In {path}, call nameScreens({match.group(1)}) from {screens_path} after {what}.")
        else:
            hook = f"\nimport('./indexr-screens').then((screens) => screens.nameScreens({match.group(1)}));"
            tree.write(path, text[:end] + hook + text[end:])
    return True


REACT_SCREENS = {
    "ts": _HEADER + """type RouterState = { matches: Array<{ route: { path?: string } }> };

const screen = (state: RouterState) =>
  ('/' + state.matches.map((match) => match.route.path).filter(Boolean).join('/')).replace(/\\/{2,}/g, '/');

export function nameScreens(router: { state: RouterState; subscribe: (listener: (state: RouterState) => void) => unknown }): void {
  (window as any).indexrBrowser?.setRoute(screen(router.state));
  router.subscribe((state) => (window as any).indexrBrowser?.setRoute(screen(state)));
}
""",
    "js": _HEADER + """const screen = (state) =>
  ('/' + state.matches.map((match) => match.route.path).filter(Boolean).join('/')).replace(/\\/{2,}/g, '/');

export function nameScreens(router) {
  window.indexrBrowser?.setRoute(screen(router.state));
  router.subscribe((state) => window.indexrBrowser?.setRoute(screen(state)));
}
""",
}


def _react_changes(tree: _Tree, out: dict[str, Any]) -> None:
    creates = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*create(?:Browser|Hash|Memory)Router\s*\(")
    if not _hooked_router(tree, out, creates, REACT_SCREENS, "createBrowserRouter"):
        out["manual"].append("No createBrowserRouter call was found (routes declared with <BrowserRouter> stay inside "
                             "components): call window.indexrBrowser?.setRoute with each page's route pattern, or move "
                             "to createBrowserRouter and prepare the changes again.")
    _add_snippet(tree, "index.html", out)
    _vite_proxy(tree, out)


SVELTE_SCREENS = {
    "ts": _HEADER + """import { afterNavigate } from '$app/navigation';

export function nameScreens(): void {
  afterNavigate(({ to }) => (window as any).indexrBrowser?.setRoute(to?.route.id ?? '(unknown)'));
}
""",
    "js": _HEADER + """import { afterNavigate } from '$app/navigation';

export function nameScreens() {
  afterNavigate(({ to }) => window.indexrBrowser?.setRoute(to?.route.id ?? '(unknown)'));
}
""",
}
_SVELTE_HOOK = "import { nameScreens } from '$lib/indexr-screens'; nameScreens();"
_INSTANCE_SCRIPT = re.compile(r"<script(?![^>]*context\s*=\s*[\"']module)(?![^>]*\bmodule\b)[^>]*>")


def _svelte_changes(tree: _Tree, dependencies: dict[str, str], out: dict[str, Any]) -> None:
    layout_path = "src/routes/+layout.svelte"
    layout = tree.current(layout_path)
    typescript = tree.read("tsconfig.json") is not None or bool(layout and re.search(r"<script[^>]*lang=[\"']ts", layout))
    language = "ts" if typescript else "js"
    if tree.current(f"src/lib/indexr-screens.{language}") is None and tree.current("src/lib/indexr-screens.ts") is None:
        tree.write(f"src/lib/indexr-screens.{language}", SVELTE_SCREENS[language])
    if layout is None:
        major = re.search(r"\d+", dependencies.get("svelte", "")) if dependencies.get("svelte") else None
        if major and int(major.group(0)) >= 5:
            tree.write(layout_path, "<script>\n  import { nameScreens } from '$lib/indexr-screens';\n\n"
                                    "  let { children } = $props();\n  nameScreens();\n</script>\n\n{@render children()}\n")
        else:
            tree.write(layout_path, f"<script>\n  {_SVELTE_HOOK}\n</script>\n\n<slot />\n")
    elif "indexr-screens" not in layout:
        script = _INSTANCE_SCRIPT.search(layout)
        if script is None:
            tree.write(layout_path, f"<script>{_SVELTE_HOOK}</script>\n" + layout)
        else:
            tree.write(layout_path, layout[:script.end()] + f"\n  {_SVELTE_HOOK}" + layout[script.end():])
    _add_snippet(tree, "src/app.html", out)
    _vite_proxy(tree, out)


VITE_CONFIGS = ("vite.config.ts", "vite.config.js", "vite.config.mts", "vite.config.mjs", "vite.config.cjs")


def _vite_proxy(tree: _Tree, out: dict[str, Any]) -> None:
    """The Vite dev server sends /_indexer to the back end, so the page and the relay share one origin."""
    config = next((name for name in VITE_CONFIGS if tree.current(name) is not None), None)
    if config is None:
        out["manual"].append("Route /_indexer to the back end in the dev server that serves this front end.")
        return
    text = tree.current(config) or ""
    if "/_indexer" in text:
        return
    found = _VITE_API_TARGET.search(text)
    reused = (found.group(1) or found.group(2)) if found else None
    gateway = (out.get("routing") or {}).get("target")
    reused = reused or gateway
    entry = (f"'/_indexer': {{ target: '{reused}', changeOrigin: true, secure: false }}" if reused
             else f"'/_indexer': '{PROXY_TARGET}'")
    proxy = re.search(r"\bproxy\s*:\s*\{", text)
    server = re.search(r"\bserver\s*:\s*\{", text)
    root = re.search(r"defineConfig\s*\(\s*\{|export\s+default\s*\{", text)
    if proxy:
        changed = _insert_after_brace(text, proxy.end() - 1, entry + ",")
    elif server:
        changed = _insert_after_brace(text, server.end() - 1, f"proxy: {{ {entry} }},")
    elif root:
        changed = _insert_after_brace(text, root.end() - 1, f"server: {{ proxy: {{ {entry} }} }},")
    else:
        out["manual"].append(f"Route /_indexer to the back end in {config} (server.proxy).")
        return
    tree.write(config, changed)
    if not reused:
        out["manual"].append(f"Set the /_indexer target in {config} to the back end's local address ({PROXY_TARGET} is assumed).")


def _vue_changes(tree: _Tree, out: dict[str, Any]) -> None:
    creates = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*createRouter\s*\(")
    if not _hooked_router(tree, out, creates, VUE_SCREENS, "createRouter"):
        out["manual"].append("No createRouter call was found: name each screen with setRoute on every navigation "
                             "(see the steps in the Live tab).")
    _add_snippet(tree, "index.html", out)
    _vite_proxy(tree, out)


# ── Next, Nuxt and plain HTML (spec live-screens-setup-adapts, clause 9) ──────

NEXT_SCREENS = {
    "ts": _HEADER + """'use client';

import { useParams, usePathname } from 'next/navigation';
import { useEffect } from 'react';

/** The route template of the current address: each dynamic segment's value is put back as [name]. */
export function IndexrScreens() {
  const pathname = usePathname();
  const params = useParams() as Record<string, string | string[] | undefined>;
  useEffect(() => {
    let route = pathname || '/';
    for (const [name, value] of Object.entries(params || {})) {
      const text = Array.isArray(value) ? value.join('/') : value;
      if (text) route = route.replace(text, Array.isArray(value) ? `[...${name}]` : `[${name}]`);
    }
    (window as any).indexrBrowser?.setRoute(route);
  }, [pathname, params]);
  return null;
}
""",
}
NUXT_SCREENS = _HEADER + """export default defineNuxtPlugin(() => {
  useRouter().afterEach((to) => {
    (window as any).indexrBrowser?.setRoute(to.matched.at(-1)?.path ?? to.path);
  });
});
"""


def _next_changes(tree: _Tree, out: dict[str, Any]) -> None:
    layout_path = next((path for path in ("app/layout.tsx", "src/app/layout.tsx", "app/layout.jsx", "src/app/layout.jsx")
                        if tree.current(path) is not None), None)
    if layout_path is None:
        app_path = next((path for path in ("pages/_app.tsx", "src/pages/_app.tsx", "pages/_app.jsx", "src/pages/_app.jsx")
                         if tree.current(path) is not None), None)
        out["manual"].append(
            (f"In {app_path}, call window.indexrBrowser?.setRoute(router.route) from a useEffect on router.asPath (useRouter), "
             if app_path else "Name each screen with window.indexrBrowser?.setRoute(<route template>) on every navigation, ")
            + f"and load {RELAY}/script with <Script strategy=\"afterInteractive\" /> from next/script (no app/layout file was found).")
    else:
        folder = layout_path.rsplit("/", 1)[0]
        component = f"{folder}/indexr-screens.tsx"
        if tree.current(component) is None:
            tree.write(component, NEXT_SCREENS["ts"])
        text = tree.current(layout_path) or ""
        body = re.search(r"<body\b[^>]*>", text)
        if "IndexrScreens" in text:
            pass
        elif body is None:
            out["manual"].append(f"In {layout_path}, render <IndexrScreens /> (from ./indexr-screens) and a <script src=\"{RELAY}/script\" defer /> inside <body>.")
        else:
            line_start = text.rfind("\n", 0, body.start()) + 1
            pad = re.match(r"[ \t]*", text[line_start:]).group(0) + "  "
            changed = (text[:body.end()] + f'\n{pad}<script src="{RELAY}/script" defer />\n{pad}<IndexrScreens />' + text[body.end():])
            first_import = re.search(r"^import .*$", changed, re.MULTILINE)
            statement = "import { IndexrScreens } from './indexr-screens';"
            changed = (changed[:first_import.start()] + statement + "\n" + changed[first_import.start():]) if first_import else statement + "\n" + changed
            tree.write(layout_path, changed)
    config = next((name for name in ("next.config.mjs", "next.config.js", "next.config.ts", "next.config.cjs") if tree.current(name) is not None), None)
    target = (out.get("routing") or {}).get("target") or PROXY_TARGET
    if config is None or "/_indexer" not in (tree.current(config) or ""):
        out["manual"].append(f"Route /_indexer to the back end in {config or 'next.config.js'}: add "
                             f"async rewrites() {{ return [{{ source: '/_indexer/:path*', destination: '{target}/_indexer/:path*' }}]; }}"
                             + ("" if (out.get("routing") or {}).get("target") else f" ({PROXY_TARGET} is assumed; use the back end's address)") + ".")


def _nuxt_changes(tree: _Tree, out: dict[str, Any]) -> None:
    folder = "app/plugins" if tree.root.joinpath("app").is_dir() and not tree.root.joinpath("plugins").is_dir() else "plugins"
    plugin = f"{folder}/indexr-screens.client.ts"
    if tree.current(plugin) is None:
        tree.write(plugin, NUXT_SCREENS)
    config = next((name for name in ("nuxt.config.ts", "nuxt.config.js", "nuxt.config.mjs") if tree.current(name) is not None), None)
    if config is None:
        out["manual"].append(f"Load {RELAY}/script (app.head.script) and route /_indexer to the back end (routeRules) in nuxt.config.")
        return
    text = tree.current(config) or ""
    target = (out.get("routing") or {}).get("target")
    root = re.search(r"defineNuxtConfig\s*\(\s*\{|export\s+default\s*\{", text)
    if "/_indexer" in text:
        return
    if root is None or re.search(r"\bapp\s*:|\brouteRules\s*:", text):
        out["manual"].append(f"In {config}, add app.head.script [{{ src: '{RELAY}/script', defer: true }}] and "
                             f"routeRules {{ '/_indexer/**': {{ proxy: '{target or PROXY_TARGET}/_indexer/**' }} }}.")
    else:
        entry = (f"app: {{ head: {{ script: [{{ src: '{RELAY}/script', defer: true }}] }} }},\n  "
                 f"routeRules: {{ '/_indexer/**': {{ proxy: '{target or PROXY_TARGET}/_indexer/**' }} }},")
        tree.write(config, _insert_after_brace(text, root.end() - 1, entry))
    if not target:
        out["manual"].append(f"Set the /_indexer target in {config} to the back end's local address ({PROXY_TARGET} is assumed).")


def _plain_html_changes(tree: _Tree, out: dict[str, Any]) -> bool:
    """A page with no framework: the snippet reports each page load under its own path. False when there is no index.html."""
    if tree.current("index.html") is None:
        return False
    _add_snippet(tree, "index.html", out)
    out["manual"].append("Route /_indexer to the back end in the server that serves these pages, and add window.indexrBrowser?.setRoute(<route>) "
                         "to any client-side navigation (a single-page app inside plain HTML).")
    return True


def _frontend_changes(tree: _Tree, frontend: str, backend: str | None, out: dict[str, Any]) -> str | None:
    """Plan the front end's edits; returns its framework."""
    dependencies = _package_dependencies(tree)
    if "@angular/core" in dependencies:
        _angular_changes(tree, out)
        return "angular"
    if "next" in dependencies:
        _next_changes(tree, out)
        return "next"
    if "nuxt" in dependencies:
        _nuxt_changes(tree, out)
        return "nuxt"
    if "vue" in dependencies:
        _vue_changes(tree, out)
        return "vue"
    if "react" in dependencies:
        _react_changes(tree, out)
        return "react"
    if "@sveltejs/kit" in dependencies:
        _svelte_changes(tree, dependencies, out)
        return "svelte"
    if not any(name in dependencies for name in ("svelte", "solid-js", "preact", "lit")) and _plain_html_changes(tree, out):
        return "html"
    framework = "svelte" if "svelte" in dependencies else None
    out["manual"].append("Automatic front-end changes do not cover "
                         + (f"this {framework} front end" if framework else "this front end")
                         + " yet. Follow the steps in the Live tab.")
    return framework


# ── back end ─────────────────────────────────────────────────────────────────

def backend_kind(tree: _Tree) -> str | None:
    """laravel, symfony, or php from composer.json; None when the project is not a PHP application."""
    text = tree.read("composer.json")
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return "php"
    require = {**(data.get("require") or {}), **(data.get("require-dev") or {})} if isinstance(data, dict) else {}
    if "laravel/framework" in require:
        return "laravel"
    if "symfony/framework-bundle" in require or "symfony/http-kernel" in require:
        return "symfony"
    return "php"


PACKAGES = {"laravel": "aminmh/developer-assistant-otel-laravel", "symfony": "aminmh/developer-assistant-otel-core",
            "php": "aminmh/developer-assistant-otel-core"}
PACKAGE_VERSION = "^0.1.4"                         # the first release whose snippet reports FCP and TTFB
ENV_EXAMPLES = (".env.example", ".env.dist", ".env.template")
BROWSER_HOOK = "config/indexr_browser.php"
_COOKIE = re.compile(r"\$_COOKIE\[\s*['\"]([A-Za-z0-9_.-]{1,100})['\"]\s*\]")
_FRONT_CONTROLLER_REQUIRE = re.compile(r"^[ \t]*require(?:_once)?\b[^\n]*vendor/autoload(?:_runtime)?\.php[^\n]*$", re.MULTILINE)

PHP_HOOK = """<?php

// Serves Developer Assistant's browser snippet and relays its screen views (Live tab) before the framework boots.
// Added by the Live screens setup. It reads INDEXER_OTEL_BROWSER* from the environment and, for Symfony, the .env
// files, and does nothing for any request outside /_indexer/. A function, so nothing it defines leaks into the
// front controller.
return (static function (): bool {
    $path = (string) parse_url((string) ($_SERVER['REQUEST_URI'] ?? '/'), PHP_URL_PATH);
    if (!str_starts_with($path, '/_indexer/')) {
        return false;
    }
    require_once dirname(__DIR__).'/vendor/autoload.php';
    if (class_exists(Symfony\\Component\\Dotenv\\Dotenv::class) && is_file(dirname(__DIR__).'/.env')) {
        (new Symfony\\Component\\Dotenv\\Dotenv())->bootEnv(dirname(__DIR__).'/.env');
    }

    return Indexr\\Otel\\Core\\BrowserEndpoint::fromEnvironment()?->serve() ?? false;
})();
"""


def _session_cookie(tree: _Tree) -> str | None:
    """The cookie a signed-in page carries, when the back end signs in with one other than PHP's session cookie
    (a JWT cookie read in the front controller)."""
    match = _COOKIE.search(tree.read("public/index.php") or "")
    return match.group(1) if match else None


def _env_lines(frontend: str, sample_rate: str, cookie: str | None, frontend_revision: str | None = None, *, dev_trust: bool = False) -> list[str]:
    """The settings block. ``dev_trust`` (clause 19) is written for the developer's local env file only, never an example file.

    The snippet tags its views with the front end only when it knows both the project and the revision.
    """
    return ["###> developer-assistant-otel: browser screen views for the Live tab ###", "INDEXER_OTEL_BROWSER=true",
            f"INDEXER_OTEL_BROWSER_PROJECT_ID={frontend}",
            *([f"INDEXER_OTEL_BROWSER_REVISION_ID={frontend_revision}"] if frontend_revision else []),
            f"INDEXER_OTEL_BROWSER_SAMPLE_RATE={sample_rate}",
            *([f"INDEXER_OTEL_BROWSER_SESSION_COOKIE={cookie}"] if cookie else []),
            *(["INDEXER_OTEL_BROWSER_DEV_TRUST=true"] if dev_trust else []),
            "###< developer-assistant-otel ###"]


def _backend_changes(tree: _Tree, kind: str, frontend: str, out: dict[str, Any],
                     frontend_revision: str | None = None) -> None:
    """The package, the framework's hook, and the browser settings in the env example file; never .env."""
    package = PACKAGES[kind]
    composer = tree.read("composer.json") or ""
    try:
        required = (json.loads(composer).get("require") or {})
    except (ValueError, AttributeError):
        required = {}
    if package not in required:
        block = re.search(r'"require"\s*:\s*\{', composer)
        if block is None:
            out["manual"].append(f"Require {package} {PACKAGE_VERSION} in composer.json.")
        else:
            tree.write("composer.json", _insert_after_brace(composer, block.end() - 1, f'"{package}": "{PACKAGE_VERSION}",'))
    out["commands"].append(f"composer update {package}")

    cookie = None
    if kind in ("symfony", "php"):
        cookie = _session_cookie(tree)
        if tree.read(BROWSER_HOOK) is None:
            tree.write(BROWSER_HOOK, PHP_HOOK)
        index = tree.read("public/index.php")
        if index is None:
            out["manual"].append(f"Add `if (require dirname(__DIR__).'/{BROWSER_HOOK}') {{ return; }}` to the front controller, "
                                 "before it requires vendor/autoload.php.")
        elif BROWSER_HOOK not in index:
            found = _FRONT_CONTROLLER_REQUIRE.search(index)
            if found is None:
                out["manual"].append(f"In public/index.php, add `if (require dirname(__DIR__).'/{BROWSER_HOOK}') {{ return; }}` "
                                     "before the autoloader is required.")
            else:
                indent = re.match(r"[ \t]*", found.group(0)).group(0)
                line = f"{indent}if (require dirname(__DIR__).'/{BROWSER_HOOK}') {{ return; }}  // Live screens relay\n"
                tree.write("public/index.php", index[:found.start()] + line + index[found.start():])
    else:
        out["commands"].append("php artisan config:clear")

    example = next((name for name in ENV_EXAMPLES if tree.read(name) is not None), ".env.example")
    current = tree.read(example) or ""
    if "INDEXER_OTEL_BROWSER=" not in current:
        lines = _env_lines(frontend, "0.1", cookie, frontend_revision)
        tree.write(example, current + ("" if not current or current.endswith("\n") else "\n")
                   + ("\n" if current.strip() else "") + "\n".join(lines) + "\n")
    local = ".env.local" if kind == "symfony" else ".env"
    out["env"] = {"file": local, "lines": _env_lines(frontend, "1", cookie, frontend_revision, dev_trust=True)}
    out["notes"].append(f"{local} also sets INDEXER_OTEL_BROWSER_DEV_TRUST=true so a dev server without the session cookie still sends views. "
                        "The relay honours it only with a release that supports it and an APP_ENV of local, dev or test; it is ignored in production. "
                        "Keep it out of committed files.")
    if cookie:
        out["notes"].append(f"Signed-in pages carry the {cookie} cookie, so the relay accepts views that carry it "
                            "(INDEXER_OTEL_BROWSER_SESSION_COOKIE). Change it if your sign-in uses another cookie.")
    if frontend_revision:
        out["notes"].append("INDEXER_OTEL_BROWSER_REVISION_ID names the front-end revision the views belong to. "
                            "Update it when you index a new front-end revision.")
    # Clause 16: the relay keeps a view only when it comes from the back end's own pages and carries the session cookie.
    out["notes"].append(f"The relay drops views from visitors without the session cookie ({cookie or 'the PHP session cookie, or the one named in INDEXER_OTEL_BROWSER_SESSION_COOKIE'}). "
                        "When the front end runs on its own origin (a dev server), views arrive only if the dev proxy forwards that cookie: sign in through the proxied origin first. "
                        "Use Test the setup on the Live tab to see which case you are in.")
    out["notes"].append("The relay sends views to the collector and project the back end already uses for runtime "
                        "telemetry (OTEL_EXPORTER_OTLP_ENDPOINT, INDEXER_PROJECT_ID). Set those up on the Runtime page first.")


# ── entry point ──────────────────────────────────────────────────────────────

def setup_changes(frontend: str, backend: str | None = None, *, store: Any = None,
                  source_for: SourceFor | None = None) -> dict[str, Any]:
    """The changes for ``frontend`` and the back end that relays its views, one diff per repository."""
    source_for = source_for or _default_source_for
    backend_id, how_found = find_backend(frontend, backend, store=store)
    out: dict[str, Any] = {"frontend": frontend, "backend": {"project_id": backend_id, "how_found": how_found, "kind": None},
                           "projects": [], "commands": [], "env": None, "manual": [], "notes": []}

    backend_revision, backend_root = source_for(backend_id)
    backend_tree = _Tree(backend_root)
    _gateway_changes(backend_tree, out)          # the gateway host, if any, is the front end's proxy default

    revision, root = source_for(frontend)
    frontend_revision = revision.get("revision_id")
    tree = _Tree(root)
    framework = _frontend_changes(tree, frontend, backend_id, out)
    out["projects"].append({"role": "frontend", "project_id": frontend, "framework": framework,
                            "revision_id": revision.get("revision_id"), "commit_sha": revision.get("commit_sha"),
                            "files": sorted(tree.edits), "diff": tree.diff()})

    revision, tree = backend_revision, backend_tree
    kind = backend_kind(tree)
    out["backend"]["kind"] = kind
    if kind is None:
        out["notes"].append(f"{backend_id} is not a PHP application. The browser relay runs in a PHP back end "
                            "(Laravel, Symfony or plain PHP), so only the front end was changed.")
        if tree.edits:                           # its gateway rule may still need the /_indexer route
            out["projects"].append({"role": "backend", "project_id": backend_id, "framework": None,
                                    "revision_id": revision.get("revision_id"), "commit_sha": revision.get("commit_sha"),
                                    "files": sorted(tree.edits), "diff": tree.diff()})
        return out
    _backend_changes(tree, kind, frontend, out, frontend_revision)
    out["projects"].append({"role": "backend", "project_id": backend_id, "framework": kind,
                            "revision_id": revision.get("revision_id"), "commit_sha": revision.get("commit_sha"),
                            "files": sorted(tree.edits), "diff": tree.diff()})
    return out
