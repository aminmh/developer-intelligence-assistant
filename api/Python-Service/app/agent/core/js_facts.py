"""JavaScript and TypeScript language facts for framework plugins: modules parsed with Tree-sitter.

Decision: @.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md ("other
languages: their compiler or Tree-sitter queries") and
@.archcore/test-bootstrapper/javascript-facts-come-from-tree-sitter.adr.md. Tree-sitter reads source without
running it; node_modules and build output are never read. Files that do not parse cleanly stay in the facts
(Tree-sitter recovers) and are listed in ``errors`` so plugins can say what they could not read.

Facts are cheap to build, so they are kept in memory per ``RevisionContext`` and not stored.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Iterator

from projects.ui_source.parsing import GRAMMARS, Parsed, field as child, parse_file, string_value, text, unwrap, walk

MAX_FILES = 4000
MAX_FILE_BYTES = 1_000_000
SKIP_PARTS = {"node_modules", "dist", "build", "out", "coverage", ".next", ".nuxt", ".output", ".angular", ".cache",
              ".turbo", ".vercel", ".git", "vendor", "storybook-static"}
SUFFIXES = tuple(GRAMMARS)                       # .js .mjs .cjs .jsx .ts .mts .cts .tsx
_RESOLVE = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")


@dataclass(frozen=True)
class JsImport:
    specifier: str          # as written: './routes/users', 'express'
    name: str               # 'default', '*' (namespace or CommonJS module), or the imported name
    path: str | None        # the project file it resolves to, None for packages


@dataclass(frozen=True)
class JsNode:
    """A syntax node with the parsed block it belongs to (its source and line offset)."""

    parsed: Parsed
    node: Any

    @property
    def line(self) -> int:
        return self.parsed.line(self.node)

    @property
    def text(self) -> str:
        return text(self.node, self.parsed.source)


@dataclass
class JsModule:
    path: str
    blocks: list[Parsed]
    imports: dict[str, JsImport] = field(default_factory=dict)          # local name → import
    exports: dict[str, JsNode] = field(default_factory=dict)            # exported name ('default') → value node
    declarations: dict[str, JsNode] = field(default_factory=dict)       # top-level name → value/declaration node
    star_exports: list[str] = field(default_factory=list)               # resolved paths of `export * from '...'`

    def nodes(self) -> Iterator[JsNode]:
        for parsed in self.blocks:
            for node in walk(parsed.root):
                yield JsNode(parsed, node)


@dataclass
class JsFacts:
    modules: dict[str, JsModule]
    errors: list[tuple[str, str]] = field(default_factory=list)
    truncated: bool = False

    def files(self) -> Iterator[JsModule]:
        return iter(self.modules.values())

    def string(self, value: JsNode | None, module: JsModule | None = None, depth: int = 0) -> str | None:
        """A string value: literals, template strings without fields, ``+`` concatenation and constants."""
        if value is None or depth > 6:
            return None
        node = unwrap(value.node)
        source = value.parsed.source
        direct = string_value(node, source)
        if direct is not None:
            return direct
        if node.type == "binary_expression" and text(child(node, "operator") or node, source) == "+":
            left = self.string(JsNode(value.parsed, child(node, "left")), module, depth + 1)
            right = self.string(JsNode(value.parsed, child(node, "right")), module, depth + 1)
            return left + right if left is not None and right is not None else None
        if node.type == "identifier" and module is not None:
            name = text(node, source)
            if name in module.declarations:
                return self.string(module.declarations[name], module, depth + 1)
            imported = module.imports.get(name)
            target = self.modules.get(imported.path) if imported and imported.path else None
            if target is not None and imported is not None:
                found = target.exports.get(imported.name) or target.declarations.get(imported.name)
                return self.string(found, target, depth + 1) if found else None
        return None

    def target(self, module: JsModule, name: str, depth: int = 0) -> tuple[JsModule, str] | None:
        """Where a local name is defined: (module, top-level name), following imports and re-exports
        (``export { a } from``, ``export * from``) a few files deep."""
        if name in module.declarations:
            return module, name
        imported = module.imports.get(name)
        if imported is None or imported.path is None or imported.path not in self.modules:
            return None
        other = self.modules[imported.path]
        wanted = "default" if imported.name in ("default", "*") else imported.name
        exported = other.exports.get(wanted)
        if exported is not None:
            inner = unwrap(exported.node)
            if inner.type == "identifier":
                local = text(inner, exported.parsed.source)
                if local in other.declarations:
                    return other, local
                if local in other.imports and depth < 6:      # a barrel passing a name on
                    found = self.target(other, local, depth + 1)
                    if found is not None:
                        return found
            return other, wanted
        if imported.name in other.declarations:
            return other, imported.name
        for star in other.star_exports if depth < 6 else ():
            inner_module = self.modules.get(star)
            if inner_module is not None and wanted in inner_module.declarations:
                return inner_module, wanted
        return None


def _resolve(from_path: str, specifier: str, known: set[str], resolver: Any = None) -> str | None:
    if not specifier.startswith((".", "/")):
        if resolver is not None:  # tsconfig/jsconfig `paths` and `baseUrl`, as the UI map reads them
            found = resolver.resolve(specifier, from_path)
            if found in known:
                return found
        if specifier.startswith(("@/", "~/")):  # the common `@/` → `src/` alias
            specifier = "/src/" + specifier[2:]
        else:
            return None
    base = posixpath.normpath(specifier.lstrip("/")) if specifier.startswith("/") else \
        posixpath.normpath(posixpath.join(posixpath.dirname(from_path), specifier))
    stem = re.sub(r"\.(js|mjs|cjs)$", "", base)
    candidates = [base, *(stem + suffix for suffix in _RESOLVE), *(f"{base}/index{suffix}" for suffix in _RESOLVE)]
    return next((candidate for candidate in candidates if candidate in known), None)


def _declarator_names(node: Any, source: bytes) -> list[tuple[str, str]]:
    """``{ a, b: c }`` destructuring → [('a', 'a'), ('c', 'b')] as (local, imported)."""
    found = []
    for item in node.named_children:
        if item.type == "shorthand_property_identifier_pattern":
            found.append((text(item, source), text(item, source)))
        elif item.type == "pair_pattern":
            key, value = child(item, "key"), child(item, "value")
            if key is not None and value is not None and value.type == "identifier":
                found.append((text(value, source), text(key, source)))
    return found


def _require(node: Any, source: bytes) -> str | None:
    node = unwrap(node)
    if node is not None and node.type == "call_expression":
        function = child(node, "function")
        args = child(node, "arguments")
        if function is not None and text(function, source) == "require" and args is not None and args.named_children:
            return string_value(args.named_children[0], source)
    return None


def _read_module(path: str, blocks: list[Parsed], known: set[str], resolver: Any = None) -> JsModule:
    module = JsModule(path=path, blocks=blocks)
    for parsed in blocks:
        source = parsed.source
        for statement in parsed.root.named_children:
            exported = statement.type == "export_statement"
            body = child(statement, "declaration") if exported else statement
            if exported:
                value = child(statement, "value")
                if value is not None:  # export default <expression>
                    module.exports["default"] = JsNode(parsed, value)
                    if value.type in ("class", "function_expression", "arrow_function", "call_expression"):
                        module.declarations.setdefault("default", JsNode(parsed, value))
                from_node = child(statement, "source")                 # export { a } from './x' / export * from './x'
                from_spec = string_value(from_node, source) if from_node is not None else None
                from_path = _resolve(path, from_spec, known, resolver) if from_spec else None
                clauses = [c for c in statement.named_children if c.type == "export_clause"]
                if from_spec and not clauses and from_path:
                    module.star_exports.append(from_path)
                for clause in clauses:
                    for spec in (c for c in clause.named_children if c.type == "export_specifier"):
                        name, alias = child(spec, "name"), child(spec, "alias")
                        if name is not None:
                            module.exports[text(alias or name, source)] = JsNode(parsed, name)
                            if from_spec:   # a re-export is an import of the name it passes on
                                module.imports.setdefault(text(alias or name, source),
                                                          JsImport(from_spec, text(name, source), from_path))
                if body is None:
                    # export default class Foo {} / export default function f() {}
                    for inner in statement.named_children:
                        if inner.type in ("class_declaration", "function_declaration") and "default" in text(statement, source)[:20]:
                            module.exports["default"] = JsNode(parsed, inner)
                            name = child(inner, "name")
                            if name is not None:
                                module.declarations[text(name, source)] = JsNode(parsed, inner)
                    continue
            if body is None:
                continue
            if body.type == "import_statement":
                spec_node = child(body, "source")
                specifier = string_value(spec_node, source) if spec_node is not None else None
                if specifier is None:
                    continue
                resolved = _resolve(path, specifier, known, resolver)
                for clause in (c for c in body.named_children if c.type == "import_clause"):
                    for part in clause.named_children:
                        if part.type == "identifier":
                            module.imports[text(part, source)] = JsImport(specifier, "default", resolved)
                        elif part.type == "namespace_import":
                            ident = next((c for c in part.named_children if c.type == "identifier"), None)
                            if ident is not None:
                                module.imports[text(ident, source)] = JsImport(specifier, "*", resolved)
                        elif part.type == "named_imports":
                            for spec in (c for c in part.named_children if c.type == "import_specifier"):
                                name, alias = child(spec, "name"), child(spec, "alias")
                                if name is not None:
                                    module.imports[text(alias or name, source)] = JsImport(specifier, text(name, source), resolved)
            elif body.type in ("lexical_declaration", "variable_declaration"):
                for declarator in (c for c in body.named_children if c.type == "variable_declarator"):
                    name, value = child(declarator, "name"), child(declarator, "value")
                    if name is None or value is None:
                        continue
                    specifier = _require(value, source)
                    if specifier is not None:
                        resolved = _resolve(path, specifier, known, resolver)
                        if name.type == "identifier":
                            module.imports[text(name, source)] = JsImport(specifier, "*", resolved)
                        elif name.type == "object_pattern":
                            for local, imported in _declarator_names(name, source):
                                module.imports[local] = JsImport(specifier, imported, resolved)
                        continue
                    if name.type == "identifier":
                        module.declarations[text(name, source)] = JsNode(parsed, value)
                        if exported:
                            module.exports[text(name, source)] = JsNode(parsed, value)
            elif body.type in ("function_declaration", "class_declaration", "generator_function_declaration",
                               "abstract_class_declaration"):
                name = child(body, "name")
                if name is not None:
                    node = JsNode(parsed, statement if exported else body)
                    module.declarations[text(name, source)] = JsNode(parsed, body)
                    if exported:
                        module.exports[text(name, source)] = node
                        if any(c.type == "default" for c in statement.children):   # export default function f() {}
                            module.exports["default"] = node
            elif body.type == "expression_statement":
                expression = body.named_children[0] if body.named_children else None
                if expression is None or expression.type != "assignment_expression":
                    continue
                left, right = child(expression, "left"), child(expression, "right")
                target = text(left, source) if left is not None else ""
                if right is None:
                    continue
                if target == "module.exports":
                    module.exports["default"] = JsNode(parsed, right)
                    if unwrap(right).type == "object":  # module.exports = { a, b: c }
                        for item in unwrap(right).named_children:
                            if item.type == "shorthand_property_identifier":
                                module.exports[text(item, source)] = JsNode(parsed, item)
                            elif item.type == "pair" and child(item, "key") is not None:
                                module.exports[text(child(item, "key"), source)] = JsNode(parsed, child(item, "value"))
                elif target.startswith(("module.exports.", "exports.")):
                    module.exports[target.rsplit(".", 1)[1]] = JsNode(parsed, right)
    return module


def js_paths(files: tuple[str, ...] | list[str]) -> list[str]:
    return [p for p in files if p.endswith(SUFFIXES) and not p.endswith(".d.ts")
            and not SKIP_PARTS & set(p.split("/")[:-1])]


def build_facts(context: Any) -> JsFacts | None:
    """Facts for every JavaScript and TypeScript file of a ``RevisionContext``; None when it has none."""
    paths = js_paths(context.files)
    if not paths:
        return None
    known = set(paths)
    resolver = None
    root = getattr(context, "root", None)
    if root is not None:
        try:
            from pathlib import Path

            from projects.ui_source.ui_map import ImportResolver

            resolver = ImportResolver(Path(root), known)
        except Exception:  # noqa: BLE001 — an unreadable tsconfig leaves the built-in `@/` and `~/` aliases
            resolver = None
    modules: dict[str, JsModule] = {}
    errors: list[tuple[str, str]] = []
    for path in paths[:MAX_FILES]:
        text_value = context.read_text(path, MAX_FILE_BYTES)
        if text_value is None:
            errors.append((path, "unreadable or larger than 1 MB"))
            continue
        try:
            blocks, _template = parse_file(posixpath.splitext(path)[1].lower(), text_value.encode("utf-8"))
        except Exception as exc:  # noqa: BLE001 — one bad file never stops the rest
            errors.append((path, f"could not be parsed ({type(exc).__name__})"))
            continue
        if any(block.root.has_error for block in blocks):
            errors.append((path, "has syntax Tree-sitter could not read; the rest of the file was read"))
        modules[path] = _read_module(path, blocks, known, resolver)
    return JsFacts(modules=modules, errors=errors, truncated=len(paths) > MAX_FILES)


def decorators(node: Any) -> list[Any]:
    """Decorators of a class (on it or on its ``export`` statement) or, for a method, the ones just before it."""
    found = [c for c in node.named_children if c.type == "decorator"]
    parent = node.parent
    if node.type in ("class_declaration", "abstract_class_declaration") and parent is not None \
            and parent.type == "export_statement":
        found = [c for c in parent.named_children if c.type == "decorator"] + found
    if node.type in ("method_definition", "abstract_method_signature") and parent is not None:
        siblings = list(parent.named_children)
        index = siblings.index(node) if node in siblings else -1
        before = []
        for sibling in reversed(siblings[:index]):
            if sibling.type != "decorator":
                break
            before.insert(0, sibling)
        found = before + found
    return found


__all__ = ["JsFacts", "JsImport", "JsModule", "JsNode", "build_facts", "decorators", "js_paths"]
