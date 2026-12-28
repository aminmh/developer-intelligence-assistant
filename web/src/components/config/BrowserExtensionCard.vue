<script setup lang="ts">
/** Settings > Browser extension: get the extension, add it to the browser, connect it, and use its two tools. */
import { onMounted, ref } from 'vue';
import { Copy, Download, KeyRound, LoaderCircle } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';
import { useProjectScope } from '../../composables/useProjectScope';
import { BROWSER_PAGES, browserOf, type Browser } from '../../utils/browserExtension';

const { projectId } = useProjectScope();
const version = ref<string | null>(null);
const loaded = ref(false);
const loadError = ref('');
const browser = ref<Browser>(browserOf(globalThis.navigator?.userAgent ?? ''));
const address = window.location.origin;
const token = ref('');
const creating = ref(false);
const tokenError = ref('');
const copied = ref('');

async function load() {
  try {
    const response = await makeRequest('/api/browser-extension', { cache: 'no-store' });
    if (!response.ok) throw new Error();
    version.value = (await response.json()).version ?? null;
  } catch { loadError.value = 'The download could not be checked. Reload the page to try again.'; }
  finally { loaded.value = true; }
}

async function createToken() {
  creating.value = true; tokenError.value = '';
  try {
    const response = await makeRequest('/api/ide-tokens', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Browser extension' }) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.token) throw new Error(data.detail);
    token.value = data.token;
  } catch (cause: any) { tokenError.value = cause?.message || 'The token could not be created. Try again.'; }
  finally { creating.value = false; }
}

async function copy(key: string, text: string) {
  try {
    await navigator.clipboard.writeText(text);
    copied.value = key;
    setTimeout(() => { if (copied.value === key) copied.value = ''; }, 1600);
  } catch { copied.value = ''; /* no clipboard on a plain http address: the text can be selected */ }
}

onMounted(load);
</script>

<template>
  <section class="st-section" aria-label="Set up the browser extension">
    <div class="st-card br-card">
      <p>Press any part of your running app to see its component, its requests and the back-end code behind them. The extension can also send the speed of each screen to <b>UI map → Live</b>. Your project is not changed.</p>
      <p class="br-hint">Works in Chrome, Edge, Brave and Firefox 140 or newer, on an app started from its development server. Safari is not supported.</p>
    </div>

    <ol class="be-steps">
      <li class="st-card br-card">
        <h3><span class="be-number" aria-hidden="true">1</span>Download the extension</h3>
        <p v-if="!loaded" class="br-meta"><LoaderCircle class="be-spin" aria-hidden="true" /> Checking…</p>
        <template v-else-if="version">
          <a class="st-btn" data-variant="primary" href="/api/browser-extension/download" download><Download aria-hidden="true" />Download version {{ version }}</a>
          <p class="br-hint">Unzip it and keep the folder <code>developer-assistant-extension</code>. The browser runs the extension from it, so it stops working if you delete or move the folder.</p>
        </template>
        <p v-else-if="loadError" role="alert">{{ loadError }}</p>
        <p v-else>This install does not offer the download. Use the folder <code>extension/live-screens</code> of the Developer Assistant repository in step 2.</p>
      </li>

      <li class="st-card br-card">
        <h3><span class="be-number" aria-hidden="true">2</span>Add it to your browser</h3>
        <div class="be-choice" role="group" aria-label="Your browser">
          <button type="button" class="st-btn" :aria-pressed="browser === 'chromium'" @click="browser = 'chromium'">Chrome, Edge, Brave</button>
          <button type="button" class="st-btn" :aria-pressed="browser === 'firefox'" @click="browser = 'firefox'">Firefox</button>
        </div>
        <ol class="be-list">
          <li>Copy this address and open it in a new tab:
            <span class="be-copy"><code>{{ BROWSER_PAGES[browser] }}</code><button type="button" class="st-btn" aria-label="Copy the address of the extensions page" @click="copy('page', BROWSER_PAGES[browser])"><Copy aria-hidden="true" />{{ copied === 'page' ? 'Copied' : 'Copy' }}</button></span>
          </li>
          <template v-if="browser === 'chromium'">
            <li>Turn on <b>Developer mode</b>.</li>
            <li>Press <b>Load unpacked</b> and choose the {{ version ? 'unzipped folder' : 'folder' }} <code>{{ version ? 'developer-assistant-extension' : 'extension/live-screens' }}</code>.
              <span class="be-note">“Manifest file is missing or unreadable” means another folder was chosen, often the one above. Choose the folder that has <code>manifest.json</code> directly inside it.</span></li>
            <li>Pin <b>Developer Assistant</b> from the extensions menu, so its icon stays visible.</li>
          </template>
          <template v-else>
            <li>Press <b>Load Temporary Add-on</b> and choose <code>manifest.json</code> in <code>{{ version ? 'developer-assistant-extension' : 'extension/live-screens' }}</code>.</li>
            <li>Firefox removes the add-on when it quits. Load it again after a restart.</li>
          </template>
        </ol>
      </li>

      <li class="st-card br-card">
        <h3><span class="be-number" aria-hidden="true">3</span>Connect it</h3>
        <p>Open your own app in the browser, press the extension's icon, and enter these values under <b>Connection settings</b>. Then press <b>Save</b> and allow access when the browser asks.</p>
        <dl class="be-values">
          <dt>Developer Assistant address</dt>
          <dd class="be-copy"><code>{{ address }}</code><button type="button" class="st-btn" aria-label="Copy the address" @click="copy('address', address)"><Copy aria-hidden="true" />{{ copied === 'address' ? 'Copied' : 'Copy' }}</button></dd>
          <dt>IDE token</dt>
          <dd v-if="token" class="be-copy" role="status"><code>{{ token }}</code><button type="button" class="st-btn" aria-label="Copy the token" @click="copy('token', token)"><Copy aria-hidden="true" />{{ copied === 'token' ? 'Copied' : 'Copy' }}</button></dd>
          <dd v-else><button type="button" class="st-btn" :disabled="creating" @click="createToken"><KeyRound aria-hidden="true" />{{ creating ? 'Creating…' : 'Create a token' }}</button></dd>
          <dt>Project ID for this site</dt>
          <dd v-if="projectId" class="be-copy"><code>{{ projectId }}</code><button type="button" class="st-btn" aria-label="Copy the project ID" @click="copy('project', projectId)"><Copy aria-hidden="true" />{{ copied === 'project' ? 'Copied' : 'Copy' }}</button></dd>
          <dd v-else>The ID of your front-end project. Select the project at the top of the page to see it here.</dd>
        </dl>
        <p v-if="projectId" class="br-hint">This is the project selected now. It must be the front end you are opening.</p>
        <p v-if="token" class="br-hint">Copy the token now; it is not shown again. It expires after 90 days, and you can revoke it under <b>IDE extension</b>.</p>
        <p v-if="tokenError" role="alert">{{ tokenError }}</p>
      </li>

      <li class="st-card br-card">
        <h3><span class="be-number" aria-hidden="true">4</span>Inspect your app</h3>
        <p>Press <b>Inspect this page</b> in the extension, or <kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd>. Then press any part of the page. <kbd>Esc</kbd> stops.</p>
      </li>

      <li class="st-card br-card">
        <h3><span class="be-number" aria-hidden="true">5</span>Track screen speed <span class="br-status">Optional</span></h3>
        <p>This needs Developer Assistant and its desktop helper on the same computer as your browser.</p>
        <ol class="be-list">
          <li>In <b>UI map → Live → Track on this computer</b>, enter your app's address with its port and press <b>Register this site</b>.</li>
          <li>Open your app, press <b>Track this site</b> in the extension, and click around.</li>
          <li>Press <b>Refresh</b> in Live to see the screens.</li>
        </ol>
      </li>
    </ol>

    <div class="st-card br-card">
      <h3>Updating the extension</h3>
      <p>After Developer Assistant is updated, download the extension again and replace the contents of the same folder. Then press the reload icon on the browser's extensions page. Your connection is kept.</p>
    </div>
  </section>
</template>

<style scoped>
.be-steps { display: flex; flex-direction: column; gap: 0.875rem; margin: 0; padding: 0; list-style: none; }
.be-number { display: inline-grid; place-items: center; width: 1.5rem; height: 1.5rem; border-radius: 999px; background: rgb(var(--shell-grad-a-rgb) / 0.18); font-size: 0.75rem; }
.be-choice { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.be-choice .st-btn[aria-pressed="true"] { border-color: rgb(var(--shell-grad-a-rgb) / 0.7); background: rgb(var(--shell-grad-a-rgb) / 0.18); }
.be-list { display: flex; flex-direction: column; gap: 0.5rem; margin: 0.75rem 0 0; padding-left: 1.25rem; list-style: decimal; font-size: 0.875rem; color: var(--shell-text-2); }
.be-note { display: block; margin-top: 0.25rem; }
.be-copy { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
.be-copy code { min-width: 0; padding: 0.375rem 0.625rem; border-radius: 0.5rem; background: var(--shell-field); overflow-wrap: anywhere; user-select: all; }
.be-copy .st-btn { height: 2rem; padding: 0 0.75rem; }
.be-values { display: grid; gap: 0.375rem; margin: 0.875rem 0 0; font-size: 0.875rem; color: var(--shell-text-2); }
.be-values dt { font-weight: 600; color: var(--shell-text); }
.be-values dd { margin: 0 0 0.5rem; }
.be-spin { display: inline; width: 1rem; height: 1rem; animation: be-spin 1s linear infinite; }
kbd { padding: 0.0625rem 0.375rem; border: 1px solid var(--shell-line-strong); border-radius: 0.375rem; font-family: var(--font-mono); font-size: 0.75rem; }
@keyframes be-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .be-spin { animation: none; } }
</style>
