"""Frontend rules in ESLint (spec @.archcore/code-quality/language-fact-producers.spec.md, rules 35-37).

The pinned ESLint and plugins of ts-facts, the application's flat configuration, no project
configuration and no inline configuration; disable comments counted as suppressed. Tests that run
Node skip when ts-facts is not installed (the API image installs it at /opt/ts-facts).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_language_pack")

from projects.ui_source.frontend_checks import ESLINT_RULES, MIGRATED_RULES, RULES, check_sources
from infra import ts_facts

needs_node = pytest.mark.skipif(not ts_facts.installed(), reason="ts-facts is not installed")
CONFIG = Path(__file__).resolve().parents[2] / "node" / "ts-facts" / "src" / "eslint" / "config.mjs"

VUE = """<template>
  <div>
    <img src="a.png">
    <div @click="open">Open</div>
    <li v-for="item in items">{{ item }}</li>
    <p v-html="description"></p>
    <!-- eslint-disable-next-line vuejs-accessibility/alt-text -->
    <img src="b.png">
  </div>
</template>
<script setup lang="ts">
const run = (code: string) => eval(code);
</script>
"""

JSX = """export function Card({ items, onPick }) {
  return (
    <section>
      <img src="a.png" />
      {items.map((item, index) => <li key={index}>{item}</li>)}
      {items.map((item) => <li>{item}</li>)}
      <span dangerouslySetInnerHTML={{ __html: html }} />
      <span tabIndex={3}>x</span>
    </section>
  );
}
// eslint-disable-next-line no-new-func
export const f = new Function("a", "return a");
/* eslint no-eval: off */
export const g = (c: string) => eval(c);
"""

ANGULAR = """<ul>
  <li *ngFor="let row of rows">{{ row.name }}</li>
</ul>
<img src="logo.png">
"""

INLINE = """import { Component } from '@angular/core';
@Component({
  selector: 'app-x',
  template: `
    <div (click)="save()">Save</div>
  `,
})
export class XComponent {}
"""


def test_the_python_table_maps_every_configured_rule_and_retires_the_in_house_ones():
    configured = set()
    for line in CONFIG.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith('"') and ': "error"' in stripped:
            configured.add(stripped.split('"')[1])
    configured.discard("da/disable-directives")
    assert configured == set(ESLINT_RULES)
    assert {replaced for _area, _severity, replaced in ESLINT_RULES.values()} >= set(MIGRATED_RULES)
    assert not set(MIGRATED_RULES) & set(RULES)


@needs_node
def test_eslint_rules_cover_vue_jsx_and_angular_with_mapped_areas():
    result = check_sources([("src/Page.vue", VUE.encode()), ("src/Card.tsx", JSX.encode()),
                            ("src/app/list.component.html", ANGULAR.encode()),
                            ("src/app/x.component.ts", INLINE.encode())])
    eslint = {(f["file"], f["rule"], f["line"]) for f in result["findings"] if f.get("tool") == "eslint"}
    assert {
        ("src/Page.vue", "vuejs-accessibility/alt-text", 3),
        ("src/Page.vue", "vuejs-accessibility/click-events-have-key-events", 4),
        ("src/Page.vue", "vue/require-v-for-key", 5),
        ("src/Page.vue", "vue/no-v-html", 6),
        ("src/Page.vue", "no-eval", 12),
        ("src/Card.tsx", "jsx-a11y/alt-text", 4),
        ("src/Card.tsx", "react/no-array-index-key", 5),
        ("src/Card.tsx", "react/jsx-key", 6),
        ("src/Card.tsx", "react/no-danger", 7),
        ("src/Card.tsx", "jsx-a11y/tabindex-no-positive", 8),
        ("src/app/list.component.html", "@angular-eslint/template/use-track-by-function", 2),
        ("src/app/list.component.html", "@angular-eslint/template/alt-text", 4),
        ("src/app/x.component.ts", "@angular-eslint/template/click-events-have-key-events", 5),
    } <= eslint
    by_rule = {f["rule"]: f for f in result["findings"]}
    assert (by_rule["no-eval"]["area"], by_rule["no-eval"]["severity"]) == ("security", "ERROR")
    assert (by_rule["react/no-array-index-key"]["area"], by_rule["react/no-array-index-key"]["severity"]) == ("reliability", "INFO")
    assert result["eslint"]["status"] == "complete" and result["unavailable_rules"] == []


@needs_node
def test_disable_comments_count_as_suppressed_and_inline_configuration_is_ignored():
    result = check_sources([("src/Page.vue", VUE.encode()), ("src/Card.tsx", JSX.encode())])
    lines = {(f["file"], f["rule"], f["line"]) for f in result["findings"]}
    # Suppressed by a disable comment: counted, not reported.
    assert ("src/Page.vue", "vuejs-accessibility/alt-text", 8) not in lines
    assert ("src/Card.tsx", "no-new-func", 13) not in lines
    assert result["eslint"]["suppressed_by_rule"] == {"no-new-func": 1, "vuejs-accessibility/alt-text": 1}
    # `/* eslint no-eval: off */` is inline configuration: it changes nothing.
    assert ("src/Card.tsx", "no-eval", 15) in lines


@needs_node
def test_project_eslint_configuration_is_never_loaded(tmp_path):
    from projects.ui_source.frontend_checks import run_on_directory

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "A.vue").write_text("<template><img src='a.png'></template>\n")
    # A project config that would turn the rule off and run code if it were loaded.
    (tmp_path / "eslint.config.js").write_text("throw new Error('project config loaded');\n")
    (tmp_path / "package.json").write_text(json.dumps({"eslintConfig": {"rules": {"vuejs-accessibility/alt-text": "off"}}}))
    result = run_on_directory(tmp_path)
    assert [f["rule"] for f in result["findings"]] == ["vuejs-accessibility/alt-text"]
