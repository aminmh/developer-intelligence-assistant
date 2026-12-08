import assert from 'node:assert/strict';
import test from 'node:test';
import { compact, markdownBlocks, markdownPdf } from '../src/components/checkins/planExport';

// .archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md: the PDF is drawn from the plan's Markdown.
const MARKDOWN = `# Improvement plan: pizza

## P0 · Do first

### 1. Fix the crash

**Why:** It hits checkout.

**Steps:**

1. Reproduce
2. Fix

**Evidence:** [2 Sentry issues (1,200 events)](<https://acme.sentry.io/issues/?query=issue.id%3A%5B1%2C2%5D>). 0 of 2 resolved.

| Metric | Baseline | Now |
| --- | --- | --- |
| Active check-ins | 6 | 2 |

- Freeze
`;

test('markdown becomes headings, labelled paragraphs, list items and table rows', () => {
  const blocks = markdownBlocks(MARKDOWN);
  assert.deepEqual(blocks.slice(0, 5), [
    { kind: 'h1', text: 'Improvement plan: pizza' }, { kind: 'h2', text: 'P0 · Do first' }, { kind: 'h3', text: '1. Fix the crash' },
    { kind: 'p', label: 'Why:', text: 'It hits checkout.' }, { kind: 'p', label: 'Steps:', text: '' }]);
  assert.deepEqual(blocks.slice(5, 7), [{ kind: 'li', marker: '1.', text: 'Reproduce' }, { kind: 'li', marker: '2.', text: 'Fix' }]);
  assert.deepEqual(blocks.filter((block) => block.kind === 'row'), [
    { kind: 'row', cells: ['Metric', 'Baseline', 'Now'] }, { kind: 'row', cells: ['Active check-ins', '6', '2'] }]);
  assert.deepEqual(blocks.at(-1), { kind: 'li', marker: '•', text: 'Freeze' });
});

test('the pdf is a real PDF file', async () => {
  const blob = await markdownPdf(MARKDOWN);
  const head = Buffer.from(await blob.arrayBuffer()).subarray(0, 5).toString();
  assert.equal(head, '%PDF-');
  assert.ok(blob.size > 1000);
});

test('event counts are compact', () => {
  assert.deepEqual([compact(140), compact(1_250), compact(14_200), compact(140_250), compact(1_250_000)], ['140', '1.3k', '14k', '140k', '1.3M']);
});

test('markdown links become their text with the link kept for the pdf', () => {
  const evidence = markdownBlocks(MARKDOWN).find((block) => block.kind === 'p' && block.label === 'Evidence:');
  assert.deepEqual(evidence, { kind: 'p', label: 'Evidence:', text: '2 Sentry issues (1,200 events). 0 of 2 resolved.',
    links: [{ text: '2 Sentry issues (1,200 events)', url: 'https://acme.sentry.io/issues/?query=issue.id%3A%5B1%2C2%5D' }] });
  const [plain] = markdownBlocks('- [x](<javascript:alert(1)>) stays text');
  assert.deepEqual(plain, { kind: 'li', marker: '•', text: 'x stays text' });  // only http(s) links are kept
});

test('the pdf carries the link as a clickable annotation', async () => {
  const pdf = Buffer.from(await (await markdownPdf(MARKDOWN)).arrayBuffer()).toString('latin1');
  assert.match(pdf, /\/URI \(https:\/\/acme\.sentry\.io\/issues\/\?query=issue\.id%3A%5B1%2C2%5D\)/);
});

test('the plain [text](url) link form is read the same way', () => {
  const [block] = markdownBlocks('**Evidence:** [3 Sentry issues](https://acme.sentry.io/issues/?query=issue.id%3A%5B1%5D). 0 of 3 resolved.');
  assert.deepEqual(block, { kind: 'p', label: 'Evidence:', text: '3 Sentry issues. 0 of 3 resolved.',
    links: [{ text: '3 Sentry issues', url: 'https://acme.sentry.io/issues/?query=issue.id%3A%5B1%5D' }] });
});
