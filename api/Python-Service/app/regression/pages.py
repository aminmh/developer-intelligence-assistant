"""Page tests for front ends: Playwright files that pin what each client-side page renders.

Spec: @.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md (clauses 9-11). A single-page app answers
every path with the same HTML, so replaying HTTP cannot show what a change did to a page. These tests open each
page in the developer's browser run and compare its accessibility tree (and any uncaught page errors) with
snapshots that Playwright writes on the base version. The app writes the test file only; it runs nothing.
"""

from __future__ import annotations

import re
from typing import Any

MAX_PAGES = 50
PLAYWRIGHT_MINIMUM = "1.49"     # Locator.ariaSnapshot() first shipped in Playwright 1.49
# A real run passed on @playwright/test 1.49.1 and 1.66.1 with a Vite React app: snapshots recorded on the base
# build, a second base run passed, and a changed page failed (2026-12-19, scripts/javascript_templates_live_check.py).
DEFAULT_PORTS = (("@angular/core", 4200), ("vite", 5173), ("next", 3000), ("nuxt", 3000), ("@vue/cli-service", 8080))

_HEADER = '''// Page characterization tests from a Developer Assistant regression check.
//
// A single-page app answers every path with the same HTML, so these tests open each page in a browser and pin
// what it renders: its accessibility tree and any uncaught page errors. Playwright {minimum} or later is needed.
//
// 1. Start the base version of the front end and record its snapshots:
//      BASE_URL={origin} npx playwright test {path} --update-snapshots
// 2. Run the same command without --update-snapshots, still on the base version. It must pass; a failure means
//    the page is not stable (live data, animations, the time) and that test should be removed or masked.
// 3. Start the changed version and run it again. A failure is a change to what the page shows: review it.
import {{ test, expect }} from '@playwright/test';
import type {{ Page }} from '@playwright/test';

const BASE_URL = (process.env.BASE_URL || '{origin}').replace(/\\/$/, '');

async function rendered(page: Page, path: string): Promise<string> {{
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const response = await page.goto(BASE_URL + path, {{ waitUntil: 'networkidle' }});
  const status = response ? response.status() : 0;
  const tree = await page.locator('body').ariaSnapshot();
  return [`status: ${{status < 400 ? 'ok' : status}}`, tree, ...errors.map((message) => `page error: ${{message}}`)].join('\\n');
}}
'''

_TEST = '''
test({title}, async ({{ page }}) => {{
  expect(await rendered(page, {path})).toMatchSnapshot({snapshot});
}});
'''


def _quote(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def page_origin(installed: dict[str, str]) -> str:
    """Where a front end's dev server listens by default, from its installed packages."""
    port = next((port for package, port in DEFAULT_PORTS if package in installed), 3000)
    return f"http://localhost:{port}"


def page_tests(pages: list[Any], name: str, origin: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """(the Playwright file or None, pages left out and why)."""
    skipped: list[dict[str, Any]] = []
    chosen: list[Any] = []
    for page in sorted(pages, key=lambda p: (p.path.count("/"), p.path)):
        if page.params:
            skipped.append({"probe": f"page {page.path}", "reason": "needs a real value for "
                            + ", ".join("{" + p + "}" for p in page.params) + "; add a test with one by hand"})
        elif len(chosen) >= MAX_PAGES:
            skipped.append({"probe": f"page {page.path}", "reason": f"only the first {MAX_PAGES} pages get a test"})
        else:
            chosen.append(page)
    if not chosen:
        return None, skipped
    path = f"tests/characterization/{name}.pages.spec.ts"
    tests = []
    used: set[str] = set()
    for page in chosen:
        snapshot = re.sub(r"[^A-Za-z0-9]+", "-", page.path).strip("-") or "home"
        while snapshot in used:
            snapshot += "-x"
        used.add(snapshot)
        tests.append(_TEST.format(title=_quote(f"page {page.path}"), path=_quote(page.path),
                                  snapshot=_quote(f"{snapshot}.aria.txt")))
    content = _HEADER.format(origin=origin, path=path, minimum=PLAYWRIGHT_MINIMUM) + "".join(tests)
    return {"path": path, "content": content, "kind": "page_tests", "tests": len(tests)}, skipped
