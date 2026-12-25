"""Static checks for Angular, React, and Vue source: accessibility, security, reliability, performance.

Plan: @.archcore/frontend-assist/frontend-developer-assistance.plan.md (Phase 6, task 32), and
@.archcore/code-quality/implement-language-fact-producers.plan.md (Phase 5).

Rules with a bundled ESLint equivalent run in ESLint (spec
@.archcore/code-quality/language-fact-producers.spec.md, rules 35-37): the pinned ESLint and plugins
of the ``ts-facts`` package, the application's own flat configuration, no project configuration and
no inline configuration. ``ESLINT_RULES`` maps each to its area and severity. Disable comments are
detected by the application; their findings are counted as suppressed, not reported.

The in-house rules below have no bundled equivalent yet and still read source text. No project
dependency is installed and no project code runs. Markup is read tag by tag (Vue templates, Angular
templates, and JSX through its syntax tree), so a rule sees an element's attributes.

Areas: ``accessibility`` is reported on its own. The other areas map onto the
Code Quality categories (security, reliability, performance, maintainability),
so an assessment can count them.
"""

from __future__ import annotations

import io
import json
import os
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

CHECKS_VERSION = "frontend-checks-4"   # 4: migrated rules run in ESLint
MAX_FILES = 4000
MAX_FILE_BYTES = 1_000_000
MAX_MANIFEST_BYTES = 30_000_000              # package-lock.json files of large workspaces
MAX_FINDINGS = 1000
MAX_PER_RULE = 150
LARGE_COMPONENT_LINES = 600
AREAS = ("accessibility", "security", "reliability", "performance", "maintainability")
_SKIP_DIRS = {"node_modules", "vendor", "dist", "build", "coverage", ".next", ".nuxt", ".output", ".angular",
              "storybook-static", "__tests__", "__mocks__", "e2e", "cypress", "public"}
_SKIP_FILE = re.compile(r"\.(spec|test|stories|d|min)\.[cm]?[jt]sx?$")
_SUFFIXES = (".vue", ".jsx", ".tsx", ".ts", ".js", ".mjs", ".html")

# rule id -> (area, severity, message)
RULES: dict[str, tuple[str, str, str]] = {
    "a11y-control-no-name": ("accessibility", "WARNING", "This {tag} has no accessible name: it shows no text and has no aria-label."),
    "a11y-input-no-label": ("accessibility", "WARNING", "Form field has no label. Wrap it in a label, or add aria-label or a matching label for=."),
    "a11y-link-no-href": ("accessibility", "WARNING", "Link has a click handler but no destination, so it is not a link to keyboards and "
                          "screen readers. Use a button, or give it an href."),
    "frontend-raw-html": ("security", "WARNING", "Raw HTML is rendered ({how}). If any part of it comes from a user or an API, this allows "
                          "script injection. Render text, or sanitize the HTML first."),
    "frontend-token-in-web-storage": ("security", "WARNING", "A credential is written to browser storage, where any script on the page "
                                      "can read it. Prefer an HttpOnly cookie."),
    "frontend-index-as-key": ("reliability", "INFO", "The list index is used as the key. Reordering or removing items will reuse the wrong "
                              "element state. Use a stable ID."),
    "frontend-timer-not-cleared": ("reliability", "WARNING", "This file starts an interval but never clears one, so it keeps running after "
                                   "the component is gone."),
    "frontend-listener-not-removed": ("reliability", "WARNING", "This file adds a window or document listener but never removes one."),
    "frontend-large-component": ("maintainability", "INFO", "This component file has {lines} lines. Files this long are hard to review and "
                                 "test; consider splitting it."),
}
# Frontend rules that run in ESLint (spec rule 36): ESLint rule -> (area, severity, the in-house rule it
# replaced). The runner's configuration (ts-facts src/eslint/config.mjs) enables exactly these rules.
ESLINT_RULES: dict[str, tuple[str, str, str]] = {
    "jsx-a11y/alt-text": ("accessibility", "WARNING", "a11y-img-alt"),
    "vuejs-accessibility/alt-text": ("accessibility", "WARNING", "a11y-img-alt"),
    "@angular-eslint/template/alt-text": ("accessibility", "WARNING", "a11y-img-alt"),
    "jsx-a11y/click-events-have-key-events": ("accessibility", "WARNING", "a11y-click-on-noninteractive"),
    "jsx-a11y/no-static-element-interactions": ("accessibility", "WARNING", "a11y-click-on-noninteractive"),
    "vuejs-accessibility/click-events-have-key-events": ("accessibility", "WARNING", "a11y-click-on-noninteractive"),
    "@angular-eslint/template/click-events-have-key-events": ("accessibility", "WARNING", "a11y-click-on-noninteractive"),
    "@angular-eslint/template/interactive-supports-focus": ("accessibility", "WARNING", "a11y-click-on-noninteractive"),
    "jsx-a11y/tabindex-no-positive": ("accessibility", "WARNING", "a11y-positive-tabindex"),
    "vuejs-accessibility/tabindex-no-positive": ("accessibility", "WARNING", "a11y-positive-tabindex"),
    "@angular-eslint/template/no-positive-tabindex": ("accessibility", "WARNING", "a11y-positive-tabindex"),
    "no-eval": ("security", "ERROR", "frontend-eval"),
    "no-new-func": ("security", "ERROR", "frontend-eval"),
    "vue/no-v-html": ("security", "WARNING", "frontend-raw-html"),
    "react/no-danger": ("security", "WARNING", "frontend-raw-html"),
    "vue/require-v-for-key": ("reliability", "WARNING", "frontend-list-without-key"),
    "react/jsx-key": ("reliability", "WARNING", "frontend-list-without-key"),
    "react/no-array-index-key": ("reliability", "INFO", "frontend-index-as-key"),
    "@angular-eslint/template/use-track-by-function": ("performance", "INFO", "frontend-ngfor-without-trackby"),
}
# In-house rules that no longer run in Python: unavailable, not clean, when ESLint cannot run (failure rule 6).
MIGRATED_RULES = ("a11y-click-on-noninteractive", "a11y-img-alt", "a11y-positive-tabindex", "frontend-eval",
                  "frontend-list-without-key", "frontend-ngfor-without-trackby")

_INTERACTIVE = {"button", "a", "input", "select", "textarea", "summary", "label", "option", "details"}
_NAME_ATTRIBUTES = ("aria-label", "aria-labelledby", "title", ":aria-label", "[attr.aria-label]", "[aria-label]",
                    ":title", "[title]", "v-bind:aria-label", "v-tooltip", "matTooltip", "[matTooltip]")
_CLICK = ("@click", "v-on:click", "(click)", "onclick")
_CREDENTIAL_KEY = re.compile(r"(token|jwt|secret|password|passwd|api[_-]?key|credential|session[_-]?id|bearer)", re.IGNORECASE)


@dataclass
class Element:
    tag: str
    attributes: dict[str, str | None]
    line: int
    has_text: bool = False                 # shows text or an expression to the user
    inside: tuple[str, ...] = field(default_factory=tuple)   # tags of enclosing elements, nearest last

    def has(self, *names: str) -> bool:
        lowered = {key.lower() for key in self.attributes}
        return any(name.lower() in lowered for name in names)

    def value(self, name: str) -> str | None:
        return next((value for key, value in self.attributes.items() if key.lower() == name.lower()), None)

    def bound(self, name: str) -> bool:
        """The attribute is present in any of its plain or framework-bound spellings."""
        return self.has(name, f":{name}", f"v-bind:{name}", f"[{name}]", f"[attr.{name}]")


# ── markup scanners ──────────────────────────────────────────────────────────

_TAG_NAME = re.compile(r"[A-Za-z][A-Za-z0-9.:-]*")
_VOID = {"img", "input", "br", "hr", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}


def template_elements(markup: str, first_line: int = 1) -> Iterator[Element]:
    """Elements of an HTML-like template (Vue or Angular), in document order.

    A small scanner instead of a regex: attribute values are quoted strings that may contain ``>``.
    """
    position, length = 0, len(markup)
    stack: list[tuple[str, Element]] = []
    while position < length:
        start = markup.find("<", position)
        if start < 0:
            break
        if markup.startswith("<!--", start):
            end = markup.find("-->", start + 4)
            position = length if end < 0 else end + 3
            continue
        if markup.startswith("</", start):
            name = _TAG_NAME.match(markup, start + 2)
            close = markup.find(">", start)
            if name:
                tag = name.group(0).lower()
                for index in range(len(stack) - 1, -1, -1):
                    if stack[index][0] == tag:
                        del stack[index:]
                        break
            position = length if close < 0 else close + 1
            continue
        name = _TAG_NAME.match(markup, start + 1)
        if not name:
            position = start + 1
            continue
        tag, cursor = name.group(0), name.end()
        attributes: dict[str, str | None] = {}
        self_closing = False
        while cursor < length:
            while cursor < length and markup[cursor].isspace():
                cursor += 1
            if cursor >= length:
                break
            if markup[cursor] == ">":
                cursor += 1
                break
            if markup.startswith("/>", cursor):
                self_closing, cursor = True, cursor + 2
                break
            key_start = cursor
            while cursor < length and not markup[cursor].isspace() and markup[cursor] not in "=>" and not markup.startswith("/>", cursor):
                cursor += 1
            key = markup[key_start:cursor]
            if not key:
                cursor += 1
                continue
            value: str | None = None
            if cursor < length and markup[cursor] == "=":
                cursor += 1
                if cursor < length and markup[cursor] in "\"'":
                    quote = markup[cursor]
                    end = markup.find(quote, cursor + 1)
                    end = length if end < 0 else end
                    value, cursor = markup[cursor + 1:end], end + 1
                else:
                    value_start = cursor
                    while cursor < length and not markup[cursor].isspace() and markup[cursor] != ">":
                        cursor += 1
                    value = markup[value_start:cursor]
            attributes[key] = value
        element = Element(tag=tag, attributes=attributes, line=first_line + markup.count("\n", 0, start),
                          inside=tuple(name for name, _element in stack))
        # Text directly inside any open element counts as visible text for all of them.
        if not self_closing and tag.lower() not in _VOID:
            following = markup.find("<", cursor)
            text = markup[cursor: following if following >= 0 else length]
            if text.strip():
                element.has_text = True
                for _name, parent in stack:
                    parent.has_text = True
            stack.append((tag.lower(), element))
        elif tag.lower() in ("img", "svg") and (element.bound("alt") and element.value("alt") or element.bound("aria-label")):
            for _name, parent in stack:
                parent.has_text = True
        yield element
        position = cursor
    return


def jsx_elements(source: bytes, grammar: str) -> list[Element]:
    """Elements of JSX, read from the syntax tree."""
    from projects.ui_source.parsing import field as node_field, text, walk
    from tree_sitter_language_pack import get_parser

    root = get_parser(grammar).parse(source).root_node
    elements: list[Element] = []
    for node in walk(root):
        if node.type not in ("jsx_self_closing_element", "jsx_opening_element"):
            continue
        name = node_field(node, "name")
        if name is None:
            continue
        attributes: dict[str, str | None] = {}
        for child in node.named_children:
            if child.type != "jsx_attribute" or not child.named_children:
                continue
            key = text(child.named_children[0], source)
            raw = text(child.named_children[1], source) if len(child.named_children) > 1 else None
            attributes[key] = raw[1:-1] if raw and raw[:1] in "\"'{" else raw
        if any(child.type == "jsx_expression" and text(child, source).startswith("{...") for child in node.named_children):
            attributes["{...spread}"] = None            # props passed through: an attribute may be there at run time
        has_text = False
        parent = node.parent
        if node.type == "jsx_opening_element" and parent is not None:
            inner = source[node.end_byte:parent.end_byte].decode("utf-8", errors="replace")
            has_text = bool(re.sub(r"<[^<>]*>", "", inner).strip(" \n\t")) or "aria-label" in inner or "alt=" in inner
        inside = []
        ancestor = parent.parent if node.type == "jsx_opening_element" and parent is not None else parent
        while ancestor is not None:
            if ancestor.type == "jsx_element":
                opening = next((c for c in ancestor.named_children if c.type == "jsx_opening_element"), None)
                opening_name = node_field(opening, "name") if opening is not None else None
                if opening_name is not None:
                    inside.append(text(opening_name, source).lower())
            ancestor = ancestor.parent
        elements.append(Element(tag=text(name, source), attributes=attributes, line=int(node.start_point.row) + 1,
                                has_text=has_text, inside=tuple(reversed(inside))))
    return elements


# ── rules ────────────────────────────────────────────────────────────────────

def _markup_findings(elements: list[Element], framework: str) -> Iterator[tuple[str, int, dict[str, Any]]]:
    labelled_ids = {element.value("for") or element.value("htmlFor") for element in elements if element.tag.lower() == "label"}
    for element in elements:
        tag = element.tag.lower()
        spread = element.has("{...spread}", "v-bind")          # attributes may arrive at run time
        clicks = element.has(*_CLICK) if framework != "jsx" else element.has("onClick")
        named = element.has_text or any(element.has(name) for name in _NAME_ATTRIBUTES) or spread
        if tag == "button" and not named and not element.has("v-text", "v-html", "[innerText]", "[textContent]", "children"):
            yield "a11y-control-no-name", element.line, {"tag": "button"}
        if tag == "a":
            destination = element.bound("href") or element.has("routerLink", "[routerLink]", "to", ":to", "v-bind:to")
            if clicks and not destination and not spread:
                yield "a11y-link-no-href", element.line, {}
            elif destination and not named:
                yield "a11y-control-no-name", element.line, {"tag": "link"}
        if tag in ("input", "select", "textarea") and not spread:
            kind = (element.value("type") or "text").lower()
            identifier = element.value("id")
            labelled = (any(element.bound(name) for name in ("aria-label", "aria-labelledby", "title"))
                        or "label" in element.inside or (identifier is not None and identifier in labelled_ids)
                        or element.bound("id") and not identifier)             # a bound id may match a label at run time
            if kind not in ("hidden", "submit", "button", "reset", "image") and not labelled:
                yield "a11y-input-no-label", element.line, {}
        # v-html and dangerouslySetInnerHTML run in ESLint (vue/no-v-html, react/no-danger).
        if element.has("[innerHTML]"):
            yield "frontend-raw-html", element.line, {"how": "[innerHTML]"}
        # Missing keys run in ESLint (vue/require-v-for-key, react/jsx-key), and so do JSX index keys
        # (react/no-array-index-key); Vue has no bundled index-key rule.
        loop = element.value("v-for")
        if loop is not None and tag != "template":
            key = element.value(":key") or element.value("v-bind:key")
            if key and re.fullmatch(r"\s*(index|idx|i)\s*", key) and re.search(r",\s*(index|idx|i)\s*\)", loop):
                yield "frontend-index-as-key", element.line, {}


# Deprecated framework and library APIs (spec frontend-release-checks, clause 1):
# id -> (pattern, what, where it was deprecated, replacement).
DEPRECATED: dict[str, tuple[re.Pattern, str, str, str]] = {
    "angular-http-module": (re.compile(r"""from\s+['"]@angular/http['"]"""), "@angular/http", "Angular 5",
                            "HttpClient from @angular/common/http"),
    "angular-component-factory-resolver": (re.compile(r"\bComponentFactoryResolver\b"), "ComponentFactoryResolver",
                                           "Angular 13", "ViewContainerRef.createComponent with the component class"),
    "angular-class-guard": (re.compile(r"\bimplements\s+[^{]*\b(CanActivate|CanActivateChild|CanDeactivate|CanLoad|CanMatch)\b"),
                            "Class-based route guards", "Angular 15.2", "functional guards (CanActivateFn)"),
    "angular-entry-components": (re.compile(r"\bentryComponents\s*:"), "entryComponents", "Angular 9 (Ivy)",
                                 "nothing: Ivy needs no entry components"),
    "rxjs-to-promise": (re.compile(r"\.toPromise\s*\("), "Observable.toPromise()", "RxJS 7",
                        "firstValueFrom() or lastValueFrom()"),
    "react-legacy-lifecycle": (re.compile(r"(?<![\w$])(componentWillMount|componentWillReceiveProps|componentWillUpdate)\s*\("),
                               "Legacy lifecycle methods", "React 16.3", "componentDidMount, getDerivedStateFromProps or hooks"),
    "react-dom-render": (re.compile(r"\bReactDOM\.(render|hydrate)\s*\("), "ReactDOM.render and hydrate", "React 18",
                         "createRoot or hydrateRoot from react-dom/client"),
    "react-find-dom-node": (re.compile(r"\bfindDOMNode\s*\("), "findDOMNode", "React 16.6 (removed in 19)", "a ref"),
    "react-create-class": (re.compile(r"\bReact\.(createClass|PropTypes)\b"), "React.createClass and React.PropTypes",
                           "React 15.5", "class components and the prop-types package"),
    "vue-global-api": (re.compile(r"\bVue\.(extend|component|filter|directive|mixin|use)\s*\(|\bnew\s+Vue\s*\("),
                       "The Vue 2 global API", "Vue 3", "createApp() and its app instance"),
    "vue-event-api": (re.compile(r"\$(on|off|once)\s*\("), "$on, $off and $once", "Vue 3", "emits, or an event library"),
    "vue-destroy-hooks": (re.compile(r"\b(beforeDestroy|destroyed)\s*(\(|:)"), "beforeDestroy and destroyed", "Vue 3",
                          "beforeUnmount and unmounted"),
    "vue-filters": (re.compile(r"\bfilters\s*:\s*\{"), "Filters", "Vue 3", "methods or computed properties"),
    "vue-listeners-scoped-slots": (re.compile(r"\$(listeners|scopedSlots)\b"), "$listeners and $scopedSlots", "Vue 3",
                                   "$attrs and $slots"),
    "vue-sync-modifier": (re.compile(r"[:\w-]+\.sync\s*="), "The .sync modifier", "Vue 3", "v-model:prop"),
    "vue-native-modifier": (re.compile(r"(?:@|v-on:)[\w-]+(?:\.[\w-]+)*\.native\b"), "The .native modifier", "Vue 3",
                            "emits, so native listeners fall through"),
}
for _api, (_pattern, _what, _since, _instead) in DEPRECATED.items():
    RULES[f"deprecated/{_api}"] = ("maintainability", "WARNING", f"{_what}: deprecated since {_since}. Use {_instead}.")


# The package and version that deprecated each API: a project whose declared version is older is not told to move off
# it (spec frontend-release-checks, invariant on versions). Versions are (major, minor).
DEPRECATED_SINCE: dict[str, tuple[str, tuple[int, int]]] = {
    "angular-http-module": ("@angular/core", (5, 0)), "angular-component-factory-resolver": ("@angular/core", (13, 0)),
    "angular-class-guard": ("@angular/core", (15, 2)), "angular-entry-components": ("@angular/core", (9, 0)),
    "rxjs-to-promise": ("rxjs", (7, 0)),
    "react-legacy-lifecycle": ("react", (16, 3)), "react-dom-render": ("react-dom", (18, 0)),
    "react-find-dom-node": ("react-dom", (16, 6)), "react-create-class": ("react", (15, 5)),
    **{api: ("vue", (3, 0)) for api in ("vue-global-api", "vue-event-api", "vue-destroy-hooks", "vue-filters",
                                        "vue-listeners-scoped-slots", "vue-sync-modifier", "vue-native-modifier")},
}
_VERSION_NUMBER = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def _version(text: Any) -> tuple[int, int, int] | None:
    """The version a lockfile pins, or the lowest one a package.json range allows; None for tags and local links."""
    if not isinstance(text, str) or text.startswith(("workspace:", "file:", "link:", "git", "http")):
        return None
    match = _VERSION_NUMBER.search(text.rsplit("@", 1)[-1])
    return tuple(int(part or 0) for part in match.groups()) if match else None  # type: ignore[return-value]


def declared_versions(manifests: Iterable[tuple[str, bytes]]) -> dict[str, dict[str, tuple[int, int, int]]]:
    """Folder -> {package: version} from ``(path, content)`` of package.json and package-lock.json files. A lockfile's
    installed version replaces the range of the package.json beside it."""
    folders: dict[str, dict[str, tuple[int, int, int]]] = {}
    locks: list[tuple[str, dict[str, Any]]] = []
    for path, content in manifests:
        folder = posixpath.dirname(path)
        try:
            data = json.loads(content)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        if path.endswith("package-lock.json"):
            locks.append((folder, data))
            continue
        found = folders.setdefault(folder, {})
        for section in ("peerDependencies", "devDependencies", "dependencies"):
            for name, spec in (data.get(section) or {}).items() if isinstance(data.get(section), dict) else ():
                if (version := _version(spec)) is not None:
                    found[name] = version
    for folder, data in locks:
        found = folders.setdefault(folder, {})
        packages = data.get("packages") if isinstance(data.get("packages"), dict) else {}
        legacy = data.get("dependencies") if isinstance(data.get("dependencies"), dict) else {}
        for name in list(found) + [key[len("node_modules/"):] for key in packages if key.startswith("node_modules/")]:
            row = packages.get(f"node_modules/{name}") or legacy.get(name)
            if isinstance(row, dict) and (version := _version(row.get("version"))) is not None:
                found[name] = version
    return folders


def _version_for(versions: dict[str, dict[str, tuple[int, int, int]]], path: str, package: str) -> tuple[int, int, int] | None:
    """The version of ``package`` declared by the nearest folder above ``path`` that declares it."""
    folder = posixpath.dirname(path)
    while True:
        if package in versions.get(folder, {}):
            return versions[folder][package]
        if not folder:
            return None
        folder = posixpath.dirname(folder)


def _predates(rule: str, path: str, versions: dict[str, dict[str, tuple[int, int, int]]] | None) -> bool:
    """False when the project's declared version predates the deprecation ``rule`` reports."""
    since = DEPRECATED_SINCE.get(rule.removeprefix("deprecated/")) if rule.startswith("deprecated/") else None
    if since is None or not versions:
        return False
    version = _version_for(versions, path, since[0])
    return version is not None and version[:2] < since[1]


def _deprecated_findings(text: str) -> Iterator[tuple[str, int, dict[str, Any]]]:
    """Deprecated API use anywhere in a file (script and template), with JavaScript comments blanked out."""
    code = _COMMENT.sub(lambda match: re.sub(r"[^\n]", " ", match.group(0)), text)
    for api, (pattern, _what, _since, _instead) in DEPRECATED.items():
        for match in pattern.finditer(code):
            yield f"deprecated/{api}", 1 + code.count("\n", 0, match.start()), {}


_SCRIPT_RULES = (
    ("frontend-raw-html", re.compile(r"\bbypassSecurityTrust(Html|Script|Url|ResourceUrl|Style)\s*\("), {"how": "bypassSecurityTrust"}),
    ("frontend-raw-html", re.compile(r"\.innerHTML\s*=(?!=)"), {"how": "innerHTML"}),
)
_STORAGE_WRITE = re.compile(r"\b(localStorage|sessionStorage)\s*\.\s*setItem\s*\(\s*([^,)]{1,120})")
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)


def _script_findings(script: str, first_line: int = 1) -> Iterator[tuple[str, int, dict[str, Any]]]:
    # Blank out comments but keep line breaks, so commented-out code is not reported and lines stay right.
    code = _COMMENT.sub(lambda match: re.sub(r"[^\n]", " ", match.group(0)), script)
    line = lambda position: first_line + code.count("\n", 0, position)  # noqa: E731
    for rule, pattern, details in _SCRIPT_RULES:
        for match in pattern.finditer(code):
            yield rule, line(match.start()), details
    for match in _STORAGE_WRITE.finditer(code):
        if _CREDENTIAL_KEY.search(match.group(2)):
            yield "frontend-token-in-web-storage", line(match.start()), {}
    if re.search(r"\bsetInterval\s*\(", code) and not re.search(r"\bclearInterval\s*\(", code):
        yield "frontend-timer-not-cleared", line(re.search(r"\bsetInterval\s*\(", code).start()), {}
    added = re.search(r"\b(window|document)\s*\.\s*addEventListener\s*\(", code)
    if added and not re.search(r"\bremoveEventListener\s*\(", code) and "AbortController" not in code:
        yield "frontend-listener-not-removed", line(added.start()), {}


def check_file(path: str, source: bytes) -> list[dict[str, Any]]:
    """Findings for one source file."""
    suffix = Path(path).suffix.lower()
    text = source.decode("utf-8", errors="replace")
    raw: list[tuple[str, int, dict[str, Any]]] = []
    component = False
    if suffix == ".vue":
        from projects.ui_source.parsing import split_vue

        scripts, template = split_vue(source)
        component = True
        if template:
            offset = source.count(b"\n", 0, source.find(template)) + 1
            raw.extend(_markup_findings(list(template_elements(template.decode("utf-8", errors="replace"), offset)), "vue"))
        for script, _grammar, offset in scripts:
            raw.extend(_script_findings(script.decode("utf-8", errors="replace"), offset + 1))
    elif suffix == ".html":
        raw.extend(_markup_findings(list(template_elements(text)), "angular"))
    else:
        if suffix in (".jsx", ".tsx") or (suffix == ".js" and re.search(r"<[A-Za-z][\w.]*[\s/>]", text) and "React" in text):
            try:
                elements = jsx_elements(source, "tsx" if suffix == ".tsx" else "javascript")
            except (ValueError, RuntimeError, ImportError):
                elements = []
            component = bool(elements)
            raw.extend(_markup_findings(elements, "jsx"))
        inline = re.search(r"\btemplate\s*:\s*`", text) if "@Component" in text else None
        if inline:                                                   # an Angular component with an inline template
            end = text.find("`", inline.end())
            raw.extend(_markup_findings(list(template_elements(text[inline.end(): end if end > 0 else len(text)],
                                                               text.count("\n", 0, inline.end()) + 1)), "angular"))
        component = component or "@Component" in text
        raw.extend(_script_findings(text))
    if suffix != ".html":
        raw.extend(_deprecated_findings(text))
    lines = len(text.splitlines())
    if component and lines > LARGE_COMPONENT_LINES:
        raw.append(("frontend-large-component", 1, {"lines": lines}))
    findings = []
    for rule, line, details in sorted(set((rule, line, tuple(sorted(details.items()))) for rule, line, details in raw)):
        area, severity, message = RULES[rule]
        findings.append({"file": path, "line": line, "rule": rule, "area": area, "severity": severity,
                         "message": message.format(**dict(details)) if details else message})
    return findings


def _wanted(path: str) -> bool:
    lowered = path.lower()
    if not lowered.endswith(_SUFFIXES) or _SKIP_FILE.search(lowered):
        return False
    if lowered.endswith(".html") and not lowered.endswith(".component.html"):
        return False
    return not any(part in _SKIP_DIRS for part in lowered.split("/")[:-1])


def eslint_findings(sources: list[tuple[str, bytes]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Findings of the ESLint-backed rules for ``(path, content)`` pairs, and the run's status.

    The files are written to a temporary root that holds nothing else, so ESLint sees exactly the
    checked files and no project configuration. Never raises: a failed run is reported in the status.
    """
    import tempfile

    from infra import ts_facts

    if not ts_facts.installed():
        return [], {"status": "unavailable", "reason": "Node or ts-facts is not installed, so the ESLint rules did not run."}
    with tempfile.TemporaryDirectory(prefix="frontend-eslint-") as scratch:
        root = Path(scratch).resolve()
        for path, data in sources:
            target = (root / path).resolve()
            if not target.is_relative_to(root):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        try:
            output = ts_facts.lint(root)
        except ts_facts.TsFactsError as exc:
            return [], {"status": "failed", "reason": f"ESLint could not run: {str(exc)[:240]}"}
    findings: list[dict[str, Any]] = []
    suppressed: dict[str, int] = {}
    for row in output.get("findings") or []:
        rule = row.get("rule")
        if rule not in ESLINT_RULES:
            continue
        if row.get("suppressed"):
            suppressed[rule] = suppressed.get(rule, 0) + 1
            continue
        area, severity, _replaced = ESLINT_RULES[rule]
        findings.append({"file": row["file"], "line": int(row.get("line") or 1), "rule": rule, "area": area,
                         "severity": severity, "message": str(row.get("message") or rule)[:600], "tool": "eslint"})
    unparsed = output.get("unparsed") or {}
    status = {"status": "partial" if unparsed.get("count") else "complete", "version": output.get("version"),
              "eslint": output.get("eslint"), "files": output.get("files"),
              "suppressed": sum(suppressed.values()), "suppressed_by_rule": dict(sorted(suppressed.items())),
              "unparsed": unparsed}
    return findings, status


def check_sources(sources: Iterable[tuple[str, bytes]],
                  versions: dict[str, dict[str, tuple[int, int, int]]] | None = None) -> dict[str, Any]:
    """Run every rule over ``(path, content)`` pairs. ``versions`` (from :func:`declared_versions`) drops deprecations
    that the project's declared framework version predates."""
    sources = list(sources)
    raw: list[dict[str, Any]] = []
    for path, source in sources:
        raw.extend(finding for finding in check_file(path, source) if not _predates(finding["rule"], path, versions))
    linted, eslint_status = eslint_findings(sources)
    findings: list[dict[str, Any]] = []
    per_rule: dict[str, int] = {}
    cut = 0
    for finding in [*raw, *linted]:
        per_rule[finding["rule"]] = per_rule.get(finding["rule"], 0) + 1
        if per_rule[finding["rule"]] > MAX_PER_RULE or len(findings) >= MAX_FINDINGS:
            cut += 1
            continue
        findings.append(finding)
    findings.sort(key=lambda f: (AREAS.index(f["area"]), {"ERROR": 0, "WARNING": 1, "INFO": 2}[f["severity"]],
                                 f["file"], f["line"], f["rule"]))
    by_area = {area: sum(1 for finding in findings if finding["area"] == area) for area in AREAS}
    notes = [f"{cut} more finding(s) were left out; the most frequent rules are capped at {MAX_PER_RULE}."] if cut else []
    unavailable: list[str] = []
    if eslint_status["status"] in ("unavailable", "failed"):
        unavailable = list(MIGRATED_RULES)
        notes.append(f"{eslint_status['reason']} These rules are not measured: {', '.join(unavailable)}.")
    elif eslint_status.get("suppressed"):
        notes.append(f"{eslint_status['suppressed']} ESLint finding(s) are suppressed by disable comments in the source.")
    return {"version": CHECKS_VERSION, "files_checked": len(sources), "findings": findings, "by_area": by_area,
            "rule_counts": dict(sorted(per_rule.items())), "notes": notes, "eslint": eslint_status,
            "unavailable_rules": unavailable}


_MANIFESTS = ("package.json", "package-lock.json")


def run_on_directory(root: str | Path) -> dict[str, Any]:
    root = Path(root)

    def manifests() -> Iterator[tuple[str, bytes]]:
        for directory, dirs, names in os.walk(root):
            dirs[:] = sorted(name for name in dirs if name.lower() not in _SKIP_DIRS and not name.startswith("."))
            for name in names:
                if name in _MANIFESTS:
                    path = Path(directory) / name
                    try:
                        if path.stat().st_size <= MAX_MANIFEST_BYTES:
                            yield path.relative_to(root).as_posix(), path.read_bytes()
                    except OSError:
                        continue

    def sources() -> Iterator[tuple[str, bytes]]:
        count = 0
        for directory, dirs, names in os.walk(root):
            dirs[:] = sorted(name for name in dirs if name.lower() not in _SKIP_DIRS and not name.startswith("."))
            for name in sorted(names):
                path = Path(directory) / name
                relative = path.relative_to(root).as_posix()
                if not _wanted(relative) or count >= MAX_FILES:
                    continue
                try:
                    if path.stat().st_size > MAX_FILE_BYTES:
                        continue
                    data = path.read_bytes()
                except OSError:
                    continue
                count += 1
                yield relative, data

    return check_sources(sources(), declared_versions(manifests()))


def run_on_archive(archive_data: bytes, files: list[str]) -> dict[str, Any] | None:
    """Checks for the assessed files of a revision archive; None when it holds no front-end source."""
    wanted = [path for path in files if _wanted(path)][:MAX_FILES]
    if not any(path.lower().endswith((".vue", ".jsx", ".tsx", ".component.html", ".component.ts")) for path in wanted):
        return None
    selected = set(wanted)

    def manifests() -> Iterator[tuple[str, bytes]]:
        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            for member in archive.infolist():
                parts = member.filename.lower().split("/")
                if parts[-1] in _MANIFESTS and not any(part in _SKIP_DIRS for part in parts[:-1]) \
                        and member.file_size <= MAX_MANIFEST_BYTES:
                    yield member.filename, archive.read(member)

    def sources() -> Iterator[tuple[str, bytes]]:
        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            seen: set[str] = set()
            for member in sorted(archive.infolist(), key=lambda item: item.filename):
                name = member.filename
                if name not in selected or name in seen or member.is_dir() or member.file_size > MAX_FILE_BYTES:
                    continue
                seen.add(name)
                yield name, archive.read(member)

    return check_sources(sources(), declared_versions(manifests()))


# ── findings from CI-uploaded tool reports (spec frontend-tool-reports) ──────

TOOLS = ("eslint", "tsc", "axe", "npm-audit", "npm-outdated", "bundle")
_ESLINT_ACCESSIBILITY = ("jsx-a11y/", "vuejs-accessibility/", "vue-a11y/", "@angular-eslint/template/accessibility")
_ESLINT_SECURITY = ("security/", "no-eval", "no-implied-eval", "no-new-func", "no-script-url")
_AXE_SEVERITY = {"critical": "ERROR", "serious": "ERROR", "moderate": "WARNING"}
_AUDIT_SEVERITY = {"critical": "ERROR", "high": "ERROR", "moderate": "WARNING"}


def uploaded_findings(reports: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """(findings, per-tool measured state) from the stored reports of one commit. A tool without a report reads
    `measured: false`: it was not run, which is not the same as finding nothing."""
    findings: list[dict[str, Any]] = []
    for row in (reports.get("eslint") or {}).get("rows") or []:
        rule = row["rule"]
        area = "accessibility" if rule.startswith(_ESLINT_ACCESSIBILITY) else \
            "security" if rule.startswith(_ESLINT_SECURITY) else "maintainability"
        findings.append({"file": row["file"], "line": row["line"], "rule": rule, "area": area,
                         "severity": "ERROR" if row["severity"] == 2 else "WARNING", "message": row["message"], "tool": "eslint"})
    for row in (reports.get("tsc") or {}).get("rows") or []:
        findings.append({"file": row["file"], "line": row["line"], "rule": row["rule"], "area": "reliability",
                         "severity": "ERROR", "message": row["message"], "tool": "tsc"})
    for row in (reports.get("axe") or {}).get("rows") or []:
        where = row.get("url") or ""
        findings.append({"file": where, "line": 0, "rule": row["rule"], "area": "accessibility",
                         "severity": _AXE_SEVERITY.get(row["impact"], "INFO"),
                         "message": f"{row['message']} ({row['count']} element(s), first: {row['target']})", "tool": "axe"})
    for row in (reports.get("npm-audit") or {}).get("rows") or []:
        fix = "; a fix is available" if row.get("fix_available") else ""
        findings.append({"file": "package.json", "line": 0, "rule": f"npm-audit:{row['package']}", "area": "security",
                         "severity": _AUDIT_SEVERITY.get(row["severity"], "INFO"),
                         "message": f"{row['package']} {row['range']}: {row['title']}{fix}", "tool": "npm-audit"})
    for row in (reports.get("npm-outdated") or {}).get("rows") or []:
        if row.get("behind") in (None, "none"):
            continue
        findings.append({"file": "package.json", "line": 0, "rule": f"npm-outdated:{row['package']}", "area": "maintainability",
                         "severity": "WARNING" if row["behind"] == "major" else "INFO",
                         "message": f"{row['package']} {row['current']} -> {row['latest']} ({row['behind']} version behind)",
                         "tool": "npm-outdated"})
    measured = {tool: ({"measured": True, "uploaded_at": reports[tool]["uploaded_at"]} if tool in reports else {"measured": False})
                for tool in TOOLS}
    return findings, measured
