"""JavaScript ``source_links``: what each file loads and what its top-level names use, from Tree-sitter facts.

Spec: @.archcore/test-bootstrapper/test-readiness.spec.md. Nothing is run. ``loads`` holds every import, export,
``require``, ``import()`` and mock, and every string that is a path to a project file. ``uses`` follows a name to the
file that defines it, through barrels. A Vue or Svelte component counts as one name, ``default``.
"""

from __future__ import annotations

import json
import posixpath
from pathlib import Path
from typing import Any

from agent.core.js_facts import MAX_FILE_BYTES, SKIP_PARTS, JsFacts, JsModule, _read_module, _resolve, js_paths
from agent.core.records import SourceLinkRecord
from agent.core.revision import RevisionContext
from agent.plugins.languages.javascript.testing import is_test_file
from projects.ui_source.parsing import Parsed, call_arguments, call_name, field, parse_file, string_value, text

COMPONENTS = (".vue", ".svelte")
_LOADERS = {"glob", "require", "requireActual", "requireMock", "importActual", "importMock"}
_MOCKS = {"mock", "doMock"}
_RUNNERS = {"jest", "vitest", "vite", "playwright", "cypress"}
_FUNCTIONS = ("function_declaration", "function_expression", "arrow_function", "method_definition",
              "generator_function_declaration", "generator_function")
_METHODS = ("method_definition", "field_definition", "public_field_definition")
_CLASSES = ("class_declaration", "class", "abstract_class_declaration")


def _specifier(node: Any, source: bytes) -> str | None:
    """What an import names; ``./locales/*`` for a template with a computed end. None when nothing fixed is left."""
    value = string_value(node, source)
    if value is not None or node.type != "template_string":
        return value
    start = text(node, source)[1:-1].split("${", 1)[0]
    if start.startswith("data:"):
        return start
    if "?" in start:
        return start.split("?", 1)[0]
    return start + "*" if start.startswith((".", "/")) and "/" in start.strip("./") else None


class _Links:
    def __init__(self, context: RevisionContext, facts: JsFacts) -> None:
        self.facts = facts
        components = [path for path in context.files if path.endswith(COMPONENTS) and not SKIP_PARTS & set(path.split("/")[:-1])]
        self.files = {*js_paths(context.files), *components}
        self.resolver = self._aliases(context)
        self.folders = {part for path in self.files for part in path.split("/")[:-1]}
        self.runner_configs = [path for path in self.files if (name := path.rsplit("/", 1)[-1].split("."))[0] in _RUNNERS
                               and name[1:2] == ["config"]]
        self.installed: set[str] = set()
        self.workspaces: dict[str, str] = {}            # package name → its folder in this repository
        for path in context.files:
            if path.rsplit("/", 1)[-1] == "package.json" and not SKIP_PARTS & set(path.split("/")[:-1]):
                self._manifest(path, context.read_text(path, MAX_FILE_BYTES))
        self.modules: dict[str, JsModule] = dict(facts.modules)
        self.broken: dict[str, str] = {path: reason for path, reason in facts.errors if path not in facts.modules}
        self.partial = {path: f"{path} {reason}, so an import may have been missed." for path, reason in facts.errors
                        if path in facts.modules}
        for path in components:
            source = context.read_text(path, MAX_FILE_BYTES)
            if source is None:
                self.broken[path] = "is unreadable or larger than 1 MB"
                continue
            try:
                blocks, _template = parse_file(posixpath.splitext(path)[1], source.encode("utf-8"))
                self.modules[path] = _read_module(path, blocks, self.files, self.resolver)
            except Exception as exc:  # noqa: BLE001 — one bad component never stops the rest
                self.broken[path] = f"could not be parsed ({type(exc).__name__})"

    def _aliases(self, context: RevisionContext) -> Any:
        try:
            from projects.ui_source.ui_map import ImportResolver

            return ImportResolver(Path(context.root), self.files)
        except Exception:  # noqa: BLE001 — an unreadable tsconfig leaves the built-in aliases
            return None

    def _manifest(self, path: str, source: str | None) -> None:
        try:
            data = json.loads(source or "{}")
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            if isinstance(data.get(key), dict):
                self.installed.update(data[key])
        if isinstance(data.get("name"), str) and "/" in path:
            self.workspaces[data["name"]] = posixpath.dirname(path)

    def resolve(self, path: str, specifier: str) -> str | None:
        found = _resolve(path, specifier, self.files, self.resolver)
        if found is None and not specifier.startswith((".", "/")):
            found = _resolve(path, "/" + specifier, self.files, self.resolver)      # ``src/prices`` from the root
        return found

    def loaded(self, path: str, specifier: str) -> tuple[set[str], bool]:
        """The project files a specifier can stand for, and whether it may be a project file DIA cannot name."""
        specifier = specifier.split("?", 1)[0]           # ``./logo.svg?raw``, ``./auth.ts?fresh=1``
        if "*" in specifier and specifier.startswith((".", "/")):    # ``import.meta.glob("./pages/*.vue")``
            start = specifier.split("*", 1)[0]
            start = start.lstrip("/") if start.startswith("/") else posixpath.normpath(posixpath.join(posixpath.dirname(path), start)) \
                + ("/" if start.endswith("/") else "")
            return {file for file in self.files if file.startswith(start)}, False
        if found := self.resolve(path, specifier):
            return {found}, False
        parts = specifier.split("/")
        package = "/".join(parts[:2]) if specifier.startswith("@") else parts[0]
        if package in self.workspaces:
            folder = self.workspaces[package] + "/"
            return {file for file in self.files if file.startswith(folder)}, False
        if specifier.startswith((".", "/", "data:")) or package in self.installed:
            return set(), False                          # an asset such as a stylesheet, or a package
        return set(), specifier.startswith(("#", "~", "$", "@/")) or parts[0].lstrip("@") in self.folders

    def configs(self, path: str) -> set[str]:
        """The test runner's configuration above a test file: it names the setup files that run before each test."""
        folders = path.split("/")[:-1]
        above = {"/".join(folders[:depth]) for depth in range(len(folders) + 1)}
        return {file for file in self.runner_configs if posixpath.dirname(file) in above}

    def target(self, module: JsModule, name: str) -> tuple[str, str] | None:
        """(file, top-level name) a local name stands for."""
        imported = module.imports.get(name)
        if imported is not None and name not in module.declarations:
            path = imported.path or self.resolve(module.path, imported.specifier)
            if path is not None and path.endswith(COMPONENTS):
                return path, "default"
        if module.path.endswith(COMPONENTS) and name in module.declarations:
            return None                                  # a component is one name; its own parts are inside it
        found = self.facts.target(module, name)
        return (found[0].path, found[1]) if found else None

    def record(self, module: JsModule) -> SourceLinkRecord:
        component = module.path.endswith(COMPONENTS)
        reader = _Reader(self, module, component)
        for parsed in module.blocks:
            reader.read(parsed)
        if component:                                     # a template uses what its script imports
            for name in module.imports:
                if found := self.target(module, name):
                    reader.uses.add(("default", *found))
        loads = reader.loads | set(module.star_exports) | (self.configs(module.path) if is_test_file(module.path) else set())
        return SourceLinkRecord("javascript", module.path, tuple(sorted(reader.names)),
                                loads=tuple(sorted(loads - {module.path})), uses=tuple(sorted(reader.uses)),
                                members=tuple(sorted(reader.members)), methods=tuple(sorted(reader.methods)),
                                replaces=tuple(sorted(reader.replaces)), called=tuple(reader.called),
                                unfollowed=reader.unfollowed or self.partial.get(module.path))


class _Reader:
    """One module's links, read in a single walk that knows which part of the file each node belongs to."""

    def __init__(self, links: _Links, module: JsModule, component: bool) -> None:
        self.links, self.module, self.component = links, module, component
        self.names = {"default"} if component else {*module.exports, *module.declarations}
        self.parts: dict[tuple[int, int, int], set[str]] = {}
        if not component:
            for name, item in (*module.exports.items(), *module.declarations.items()):
                self.parts.setdefault((id(item.parsed), item.node.start_byte, item.node.end_byte), set()).add(name)
        self.loads: set[str] = set()
        self.uses: set[tuple[str, str, str]] = set()
        self.members: set[tuple[str, str]] = set()
        self.methods: set[tuple[str, str]] = set()
        self.replaces: set[tuple[str, str]] = set()
        self.called: list[tuple[int, int]] = []
        self.unfollowed: str | None = None

    def read(self, parsed: Parsed) -> None:
        source = parsed.source
        stack: list[tuple[Any, tuple[str, ...]]] = [(parsed.root, ("default",) if self.component else ("",))]
        while stack:
            node, owners = stack.pop()
            if own := self.parts.get((id(parsed), node.start_byte, node.end_byte)):
                owners = tuple(sorted(own))
            kind = node.type
            if kind in ("import_statement", "export_statement") and (origin := field(node, "source")) is not None:
                self.load(string_value(origin, source), parsed.line(node))
                continue
            if kind in _METHODS and not self.component and (method := self.method(node, owners, source)):
                owners = method
            if kind in _FUNCTIONS:
                self.function(parsed, node)
            if kind == "string":
                value = string_value(node, source) or ""
                if value in self.links.files:                  # a path from the project's root, given to a bundler
                    self.loads.add(value)
                elif value.startswith(("./", "../", "@/", "~/")) and (found := self.links.resolve(self.module.path, value)):
                    self.loads.add(found)
            elif kind == "call_expression":
                self.call(parsed, node)
            elif kind == "member_expression":
                holder, prop = field(node, "object"), field(node, "property")
                if prop is not None:
                    member = text(prop, source)
                    self.members.update((owner, member) for owner in owners)
                    if holder is not None and holder.type == "identifier" and self.namespace(text(holder, source), member, owners):
                        continue
            elif kind in ("identifier", "shorthand_property_identifier"):
                if found := self.links.target(self.module, text(node, source)):
                    self.uses.update((owner, *found) for owner in owners if found != (self.module.path, owner))
            stack.extend((child, owners) for child in node.named_children)

    def load(self, specifier: str | None, line: int) -> set[str]:
        if specifier is None:
            self.unfollowed = f"{self.module.path} imports a file by a computed name (line {line})."
            return set()
        found, unsure = self.links.loaded(self.module.path, specifier)
        self.loads.update(found)
        if unsure:
            self.unfollowed = f"{self.module.path} imports \"{specifier}\", which DIA could not match to a file or a package."
        return found

    def call(self, parsed: Parsed, node: Any) -> None:
        function, args = field(node, "function"), call_arguments(node)
        if function is None or not args:
            return
        name = "import" if function.type == "import" else call_name(node, parsed.source)[1]
        plain = function.type in ("import", "identifier")
        specifier = _specifier(args[0], parsed.source)
        if name in _MOCKS and specifier is not None:
            self.replaces.update((file, "") for file in self.load(specifier, parsed.line(node)))
        elif name in _LOADERS and (specifier is not None or plain) or name == "import" and function.type == "import":
            self.load(specifier, parsed.line(node))

    def method(self, node: Any, owners: tuple[str, ...], source: bytes) -> tuple[str, ...] | None:
        """``Cart.checkout`` for a method, or an arrow function kept in a field, of a top-level class."""
        holder = node.parent.parent if node.parent is not None and node.parent.type == "class_body" else None
        name = field(node, "name") or field(node, "property")
        value = field(node, "value")
        if holder is None or holder.type not in _CLASSES or name is None or owners == ("",) or any("." in o for o in owners) \
                or node.type != "method_definition" and (value is None or value.type not in _FUNCTIONS):
            return None
        method = text(name, source)
        self.methods.update((owner, method) for owner in owners)
        return tuple(f"{owner}.{method}" for owner in owners)

    def function(self, parsed: Parsed, node: Any) -> None:
        """Lines of a function's body. Loading a file runs its other lines, so only these show that a test ran it."""
        body = field(node, "body")
        first = next(iter(body.named_children), None) if body is not None and body.type == "statement_block" else body
        if first is not None and first.start_point.row > node.start_point.row:
            self.called.append((parsed.line(first), parsed.line(first) + body.end_point.row - first.start_point.row))

    def namespace(self, holder: str, prop: str, owners: tuple[str, ...]) -> bool:
        """``prices.total`` after ``import * as prices``: the one name it uses."""
        imported = self.module.imports.get(holder)
        other = self.links.modules.get(imported.path or "") if imported is not None and imported.name == "*" else None
        if other is None or prop not in {*other.exports, *other.declarations}:
            return False
        self.uses.update((owner, other.path, prop) for owner in owners)
        return True


def provide_links(context: RevisionContext, facts: JsFacts) -> list[Any]:
    links = _Links(context, facts)
    broken = [SourceLinkRecord("javascript", path, (), unfollowed=f"{path} {reason}, so what it imports is not known.")
              for path, reason in links.broken.items()]
    return [*(links.record(module) for module in links.modules.values()), *broken]
