/** Settings: the built-in embedding model, and what the screen says about it (code-search spec, clause 22). */
import assert from 'node:assert/strict';
import test from 'node:test';
import { renderView } from './viewHarness.ts';

const config = (embeddingProvider: string) => ({ embeddingProvider, ollamaEmbedModel: 'bge-m3', ollamaLlmModel: 'gemma3-4b', ollamaEvalModel: '' });
const card = (name: string, provider: string) => renderView(`components/config/${name}.vue`,
  { props: { config: config(provider), updateField: () => {} } });

test('the built-in model can be chosen, tested, and says when it works well', async () => {
  const html = await card('ExternalModelCard', 'builtIn');
  assert.match(html, /<option value="builtIn"[^>]*>Built-in: fast, no GPU<\/option>/);
  assert.match(html, /works well when an external model answers the chat/);
  assert.match(html, /Test embedding/);
  assert.doesNotMatch(await card('ExternalModelCard', 'ollama'), /works well when an external model/);
});

test('the Ollama embedding model is off for the choices that do not use it', async () => {
  for (const [provider, reason] of [['builtIn', 'Built-in'], ['none', 'None']]) {
    assert.match(await card('LlmProvidersCard', provider), new RegExp(`<select[^>]*disabled[^>]*set to ${reason}"`));
  }
  assert.doesNotMatch(await card('LlmProvidersCard', 'ollama'), /Not used: the embedding provider/);
});
