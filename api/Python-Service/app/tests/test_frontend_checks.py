"""Front-end static checks (front-end assistance plan, Phase 6): the in-house rules.

The rules that moved to ESLint are tested in test_frontend_eslint.py; here ESLint is switched off
(``no_eslint``) so these tests read only the in-house rules.
"""

from __future__ import annotations

import io
import zipfile

import pytest

pytest.importorskip("tree_sitter_language_pack")

from projects.ui_source.frontend_checks import check_file, check_sources, run_on_archive, run_on_directory, template_elements


@pytest.fixture
def no_eslint(monkeypatch):
    from infra import ts_facts

    monkeypatch.setattr(ts_facts, "installed", lambda: False)


def rules(path: str, source: str) -> list[tuple[str, int]]:
    return [(finding["rule"], finding["line"]) for finding in check_file(path, source.encode())]


VUE = """<template>
  <div>
    <img src="a.png">
    <img src="b.png" alt="">
    <img :src="c" :alt="name">
    <div @click="open(a > b)">Open</div>
    <div role="button" tabindex="0" @click="open">Open</div>
    <button @click="close"><svg /></button>
    <button aria-label="Close" @click="close"><svg /></button>
    <button>Save</button>
    <input v-model="email">
    <label>Email <input v-model="email"></label>
    <label for="phone">Phone</label><input id="phone" v-model="phone">
    <input type="hidden" name="t">
    <a @click="go">Go</a>
    <a href="/x"><img src="i.png" alt="Home"></a>
    <li v-for="item in items">{{ item }}</li>
    <li v-for="(item, index) in items" :key="index">{{ item }}</li>
    <li v-for="item in items" :key="item.id" tabindex="3">{{ item }}</li>
    <p v-html="description"></p>
    <!-- <img src="commented.png"> -->
  </div>
</template>

<script setup lang="ts">
// eval('not code');
localStorage.setItem('access_token', token);
localStorage.setItem('theme', 'dark');
const timer = setInterval(tick, 1000);
window.addEventListener('resize', onResize);
</script>
"""


def test_vue_template_and_script_rules_report_the_right_lines():
    # Missing alt text, click handlers, positive tabindex, missing keys and v-html run in ESLint.
    assert rules("src/Page.vue", VUE) == sorted([
        ("a11y-control-no-name", 8), ("a11y-input-no-label", 11), ("a11y-link-no-href", 15),
        ("frontend-index-as-key", 18),
        ("frontend-token-in-web-storage", 27), ("frontend-timer-not-cleared", 29), ("frontend-listener-not-removed", 30),
    ])


def test_cleanup_and_safe_patterns_are_not_reported():
    clean = """<template><ul><li v-for="row in rows" :key="row.id">{{ row.name }}</li></ul></template>
<script setup>
const timer = setInterval(tick, 1000);
onUnmounted(() => { clearInterval(timer); window.removeEventListener('resize', onResize); });
window.addEventListener('resize', onResize);
sessionStorage.setItem('lastTab', tab);
</script>
"""
    assert rules("src/List.vue", clean) == []


def test_jsx_rules_use_the_syntax_tree():
    source = """export function Card({ items, onPick, ...rest }) {
  return (
    <section>
      <img src="a.png" />
      <img src="b.png" alt="Logo" />
      <img {...rest} />
      <div onClick={() => onPick(items.length > 2)}>Pick</div>
      <button onClick={onPick}><Icon name="x" /></button>
      <button onClick={onPick} aria-label="Remove"><Icon name="x" /></button>
      <button>{label}</button>
      {items.map((item, index) => <li key={index}>{item}</li>)}
      <span dangerouslySetInnerHTML={{ __html: html }} />
      <input value={v} onChange={f} />
      <label>Name <input value={v} onChange={f} /></label>
    </section>
  );
}
"""
    # Alt text, click handlers, index keys and dangerouslySetInnerHTML run in ESLint.
    assert rules("src/Card.tsx", source) == sorted([("a11y-control-no-name", 8), ("a11y-input-no-label", 13)])


def test_angular_templates_external_and_inline():
    html = """<ul>
  <li *ngFor="let row of rows">{{ row.name }}</li>
  <li *ngFor="let row of rows; trackBy: byId">{{ row.name }}</li>
</ul>
<div (click)="open()">Open</div>
<span [innerHTML]="body"></span>
<a routerLink="/home">Home</a>
<input [(ngModel)]="q" aria-label="Search">
"""
    assert rules("src/app/list.component.html", html) == [("frontend-raw-html", 6)]
    component = """import { Component } from '@angular/core';
@Component({
  selector: 'app-x',
  template: `
    <img src="a.png">
    <button (click)="save()">Save</button>
  `,
})
export class XComponent {
  constructor(private s: DomSanitizer) { this.html = s.bypassSecurityTrustHtml(raw); }
  run(code: string) { return new Function(code)(); }
}
"""
    assert rules("src/app/x.component.ts", component) == [("frontend-raw-html", 10)]


def test_large_components_and_scanner_details():
    big = "<template><div /></template>\n<script setup>\n" + "const a = 1;\n" * 620 + "</script>\n"
    finding = check_file("src/Big.vue", big.encode())[0]
    assert finding["rule"] == "frontend-large-component" and finding["area"] == "maintainability" and "623 lines" in finding["message"]
    elements = list(template_elements('<a href="/x?a=1&b=2" title="1 > 0">Go <b>now</b></a>\n<br/><input disabled>'))
    assert [(e.tag, e.line, e.has_text) for e in elements] == [("a", 1, True), ("b", 1, True), ("br", 2, False), ("input", 2, False)]
    assert elements[0].attributes == {"href": "/x?a=1&b=2", "title": "1 > 0"} and elements[3].attributes == {"disabled": None}
    assert elements[1].inside == ("a",)


def test_directories_and_archives_skip_tests_vendor_and_plain_html(tmp_path, no_eslint):
    files = {
        "src/A.vue": "<template><a @click='go'>Go</a></template>\n",
        "src/A.spec.ts": "localStorage.setItem('token', t);\n",
        "node_modules/x/B.vue": "<template><a @click='go'>Go</a></template>\n",
        "public/index.html": "<span [innerHTML]='x'></span>\n",
        "src/api.ts": "export const keep = (t: string) => localStorage.setItem('token', t);\n",
    }
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    result = run_on_directory(tmp_path)
    assert [(f["file"], f["rule"]) for f in result["findings"]] == [("src/A.vue", "a11y-link-no-href"),
                                                                     ("src/api.ts", "frontend-token-in-web-storage")]
    assert result["files_checked"] == 2 and result["by_area"]["accessibility"] == 1 and result["by_area"]["security"] == 1
    # Without Node the ESLint rules are unavailable, not clean (failure rule 6).
    assert result["eslint"]["status"] == "unavailable" and "a11y-img-alt" in result["unavailable_rules"]

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    archived = run_on_archive(buffer.getvalue(), ["src/A.vue", "src/api.ts", "src/A.spec.ts"])
    assert [f["rule"] for f in archived["findings"]] == ["a11y-link-no-href", "frontend-token-in-web-storage"]
    assert run_on_archive(buffer.getvalue(), ["src/api.ts"]) is None      # no component source: not a front-end project


def test_frequent_rules_are_capped(no_eslint):
    many = "<template>" + "<a @click='go'>Go</a>\n" * 200 + "</template>\n"
    result = check_sources([("A.vue", many.encode())])
    assert len(result["findings"]) == 150 and result["rule_counts"]["a11y-link-no-href"] == 200 and result["notes"]


def test_revision_checks_are_cached_by_archive(tmp_path, no_eslint):
    from types import SimpleNamespace

    from projects.frontend.service import UiMapUnavailable, checks_for_revision

    root = tmp_path / "source"
    (root / "src").mkdir(parents=True)
    (root / "src/A.vue").write_text("<template><a @click='go'>Go</a></template>\n")
    revision = {"revision_id": "rev_" + "a" * 32, "state": "ready", "source_archive_sha256": "c" * 64}
    registry = SimpleNamespace(latest_ready=lambda _project: revision, get_by_revision_id=lambda _project, _id: revision)
    options = {"registry": registry, "source_resolver": lambda _context: SimpleNamespace(path=root, archive_sha256="c" * 64),
               "cache_dir": tmp_path}
    first = checks_for_revision("web", **options)
    assert first["revision_id"] == revision["revision_id"] and [f["rule"] for f in first["findings"]] == ["a11y-link-no-href"]
    (root / "src/A.vue").unlink()
    assert checks_for_revision("web", **options)["findings"] == first["findings"]
    empty = SimpleNamespace(latest_ready=lambda _project: None, get_by_revision_id=lambda _project, _id: None,
                            project_revisions=lambda _project: [])
    with pytest.raises(UiMapUnavailable):
        checks_for_revision("web", **{**options, "registry": empty})


def test_deprecated_apis():
    def deprecated(path: str, source: str) -> list[tuple[str, int]]:
        return [(rule, line) for rule, line in rules(path, source) if rule.startswith("deprecated/")]

    angular = """import { Http } from '@angular/http';
@Injectable()
export class AuthGuard implements CanActivate {
  constructor(private resolver: ComponentFactoryResolver) {}
  load() { return this.http.get('/x').toPromise(); }
  // old: this.items$.toPromise()
  next() { return firstValueFrom(this.items$); }
}
"""
    assert deprecated("src/app/auth.guard.ts", angular) == [
        ("deprecated/angular-class-guard", 3), ("deprecated/angular-component-factory-resolver", 4),
        ("deprecated/angular-http-module", 1), ("deprecated/rxjs-to-promise", 5)]
    react = """import ReactDOM from 'react-dom';
class Old extends React.Component {
  componentWillMount() {}
  UNSAFE_componentWillReceiveProps() {}
  render() { return <div ref={(el) => ReactDOM.findDOMNode(el)} />; }
}
ReactDOM.render(<Old />, document.getElementById('root'));
"""
    assert deprecated("src/Old.jsx", react) == [
        ("deprecated/react-dom-render", 7), ("deprecated/react-find-dom-node", 5), ("deprecated/react-legacy-lifecycle", 3)]
    vue = """<template><child :title.sync="title" @click.native="go" /></template>
<script>
export default {
  filters: { money: (v) => v },
  beforeDestroy() { this.$off('x'); },
};
</script>
"""
    found = deprecated("src/Old.vue", vue)
    assert {rule for rule, _line in found} == {"deprecated/vue-sync-modifier", "deprecated/vue-native-modifier",
                                               "deprecated/vue-filters", "deprecated/vue-destroy-hooks", "deprecated/vue-event-api"}
    finding = next(f for f in check_file("src/Old.vue", vue.encode()) if f["rule"] == "deprecated/vue-destroy-hooks")
    assert finding["area"] == "maintainability" and finding["severity"] == "WARNING" and "beforeUnmount" in finding["message"]


def test_deprecations_follow_the_declared_version(tmp_path, no_eslint):
    """A deprecation is reported only when the project's version of the framework is at least the one that deprecated
    it: the lockfile's installed version first, else the lowest version the package.json range allows."""
    import json

    guard = "export class AuthGuard implements CanActivate { load() { return this.x.toPromise(); } }\n"

    def deprecated(files: dict[str, str]) -> list[str]:
        root = tmp_path / str(len(list(tmp_path.iterdir())))
        for name, content in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(content)
        return sorted({f["rule"] for f in run_on_directory(root)["findings"] if f["rule"].startswith("deprecated/")})

    angular_15_0 = json.dumps({"dependencies": {"@angular/core": "15.0.4", "rxjs": "~7.8.1"}})
    assert deprecated({"package.json": angular_15_0, "src/app/auth.guard.ts": guard}) == ["deprecated/rxjs-to-promise"]
    # A caret range may install a newer version: the lockfile decides.
    caret = json.dumps({"dependencies": {"@angular/core": "^15.0.0", "rxjs": "^6.6.0"}})
    lock = json.dumps({"lockfileVersion": 3, "packages": {"node_modules/@angular/core": {"version": "15.2.9"},
                                                          "node_modules/rxjs": {"version": "6.6.7"}}})
    assert deprecated({"package.json": caret, "package-lock.json": lock, "src/app/auth.guard.ts": guard}) == [
        "deprecated/angular-class-guard"]
    # Without a lockfile, the lowest version the range allows.
    assert deprecated({"package.json": caret, "src/app/auth.guard.ts": guard}) == []
    # A Vue 2 project may use the Vue 2 API; a Vue 3 project may not.
    vue = "<script>\nexport default { beforeDestroy() { this.$off('x'); } };\n</script>\n"
    assert deprecated({"package.json": json.dumps({"dependencies": {"vue": "^2.7.14"}}), "src/Old.vue": vue}) == []
    assert deprecated({"package.json": json.dumps({"dependencies": {"vue": "^3.4.0"}}), "src/Old.vue": vue}) == [
        "deprecated/vue-destroy-hooks", "deprecated/vue-event-api"]
    # In a workspace, the nearest package.json that declares the package decides; unknown versions still report.
    assert deprecated({"package.json": json.dumps({"private": True}),
                       "apps/old/package.json": angular_15_0, "apps/old/src/auth.guard.ts": guard,
                       "apps/new/package.json": json.dumps({"dependencies": {"@angular/core": "17.1.0"}}),
                       "apps/new/src/auth.guard.ts": guard}) == ["deprecated/angular-class-guard", "deprecated/rxjs-to-promise"]
    assert deprecated({"src/app/auth.guard.ts": guard}) == ["deprecated/angular-class-guard", "deprecated/rxjs-to-promise"]


def test_deprecation_messages_read_for_one_api_or_several():
    guard = "export class AuthGuard implements CanActivate {}\n"
    message = next(f["message"] for f in check_file("src/auth.guard.ts", guard.encode()) if f["rule"] == "deprecated/angular-class-guard")
    assert message == "Class-based route guards: deprecated since Angular 15.2. Use functional guards (CanActivateFn)."
