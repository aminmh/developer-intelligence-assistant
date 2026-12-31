/** Mutation reports on the Tests tab (.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md clause 18). */
import assert from 'node:assert/strict';
import test from 'node:test';
import { renderView } from './viewHarness';

const row = { file: 'src/cart.js', line: 12, mutator: 'EqualityOperator', replacement: 'total >= 10' };
const report = (extra = {}) => ({ tool: 'mutation-testing-report-schema', role: 'candidate', score: 0.75, totals: { killed: 3, survived: 1, no_coverage: 0 },
  files: [{ file: 'src/cart.js', killed: 3, survived: 1 }], survivors: [row], changed_lines: { survivors: 1, rows: [row] }, ...extra });
const text = async (mutation: unknown) => (await renderView('components/regression/MutationTesting.vue', { props: { mutation } }))
  .replace(/<[^>]+>/g, ' ').replace(/&gt;/g, '>').replace(/\s+/g, ' ');

test('without a report it says what mutation testing is and how to get one', async () => {
  const html = await text(null);
  for (const part of ['surviving mutant', 'Stryker', 'Infection', 'mutmut export-cicd-stats', 'mutation.json']) assert.ok(html.includes(part), part);
});

test('surviving mutants on changed lines are listed with what they changed', async () => {
  const html = await text(report());
  assert.match(html, /\(Stryker\) ?: score 75%/);
  assert.match(html, /lines you changed \(1\)/);
  assert.match(html, /src\/cart\.js:12 EqualityOperator total >= 10/);
  assert.match(await text(report({ changed_lines: { survivors: 0, rows: [] } })), /None in this report/);
});

test('it never reads as clean when the survivors are not known', async () => {
  const cases: [object, RegExp][] = [
    [{ role: 'base' }, /from the base version/],
    [{ tool: 'mutmut', files: [], survivors: [], survivors_note: 'totals only', changed_lines: { survivors: 0, rows: [] } }, /totals only/],
    [{ changed_lines: undefined }, /not known/],
  ];
  for (const [extra, expected] of cases) {
    const html = await text(report(extra));
    assert.match(html, expected);
    assert.equal(/None in this report|lines you changed \(/.test(html), false);
  }
  assert.match(await text(report({ totals: { killed: 3, survived: 250 }, changed_lines: { survivors: 0, rows: [] } })), /Only 1 of the report's 250|Only 1 of the report&#39;s 250/);
});
