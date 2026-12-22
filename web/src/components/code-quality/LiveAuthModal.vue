<script setup lang="ts">
// Shown while a run's live checks wait for authentication: the developer tries a Bearer token or their app's login,
// sees what the app answered, and retries until it works. Nothing entered here is saved.
import { reactive, ref } from 'vue';
import { LoaderCircle } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';

export type LiveAuthRequest = {
  reason: string; target_name?: string | null; origin?: string | null; expires_at: number;
  login: { login_path?: string | null; username_field?: string | null; password_field?: string | null };
};

const props = defineProps<{ request: LiveAuthRequest; url: string }>();
const emit = defineEmits<{ done: [] }>();

const method = ref<'bearer' | 'login'>(props.request.login.login_path ? 'login' : 'bearer');
const token = ref('');
const login = reactive({
  login_path: props.request.login.login_path || '/login', body: 'json' as 'json' | 'form',
  username_field: props.request.login.username_field || 'email', password_field: props.request.login.password_field || 'password',
  token_field: 'token', username: '', password: '',
});
const busy = ref(false);
const failure = ref('');

const send = async (payload: Record<string, unknown>) => {
  busy.value = true; failure.value = '';
  try {
    const response = await makeRequest(props.url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Authentication could not be tried.');
    if (data.ok) emit('done');
    else failure.value = data.message || 'Your app did not accept it.';
  } catch (cause: any) {
    failure.value = cause?.message || 'Authentication could not be tried.';
  } finally {
    busy.value = false;
  }
};
const submit = () => send(method.value === 'bearer' ? { method: 'bearer', token: token.value } : { method: 'login', ...login });
const deadline = new Date(props.request.expires_at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
</script>

<template>
  <div class="cq-auth-backdrop">
    <form class="cq-auth" role="dialog" aria-modal="true" aria-labelledby="cq-auth-title" @submit.prevent="submit">
      <h3 id="cq-auth-title" class="cq-h4">Authenticate with your app</h3>
      <p class="cq-hint">{{ request.reason }}</p>
      <p class="cq-hint">{{ request.target_name }} · {{ request.origin }}. The assessment is paused until {{ deadline }}. Nothing you enter is saved.</p>
      <div class="cq-auth-tabs" role="radiogroup" aria-label="How to authenticate">
        <label><input v-model="method" type="radio" value="bearer" :disabled="busy" /> Bearer token</label>
        <label><input v-model="method" type="radio" value="login" :disabled="busy" /> Login form</label>
      </div>
      <template v-if="method === 'bearer'">
        <label class="cq-hint">Token<input v-model="token" class="cq-input" type="password" autocomplete="off" required :disabled="busy" /></label>
      </template>
      <template v-else>
        <div class="cq-auth-grid">
          <label class="cq-hint">Login path<input v-model="login.login_path" class="cq-input" required :disabled="busy" placeholder="/api/login" /></label>
          <label class="cq-hint">Sent as
            <select v-model="login.body" class="cq-input" :disabled="busy"><option value="json">JSON</option><option value="form">Form fields</option></select>
          </label>
          <label class="cq-hint">Username field<input v-model="login.username_field" class="cq-input" required :disabled="busy" /></label>
          <label class="cq-hint">Password field<input v-model="login.password_field" class="cq-input" required :disabled="busy" /></label>
          <label class="cq-hint">Username<input v-model="login.username" class="cq-input" autocomplete="username" required :disabled="busy" /></label>
          <label class="cq-hint">Password<input v-model="login.password" class="cq-input" type="password" autocomplete="current-password" required :disabled="busy" /></label>
        </div>
        <label class="cq-hint">Response field holding the token<input v-model="login.token_field" class="cq-input" :disabled="busy" placeholder="token or data.access_token" /></label>
      </template>
      <p v-if="failure" class="cq-hint" data-tone="bad" role="alert">{{ failure }}</p>
      <div class="cq-auth-actions">
        <button type="button" class="cq-btn" :disabled="busy" @click="send({ method: 'skip' })">Continue without authentication</button>
        <button type="submit" class="cq-btn" data-variant="primary" :disabled="busy">
          <LoaderCircle v-if="busy" class="cq-spin" aria-hidden="true" />{{ busy ? 'Trying…' : 'Authenticate' }}
        </button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.cq-auth-backdrop { position: fixed; inset: 0; z-index: 60; display: grid; place-items: center; padding: 1rem; background: rgb(2 6 23 / 0.7); }
.cq-auth { width: min(34rem, 100%); max-height: calc(100vh - 2rem); overflow: auto; padding: 1.25rem; border: 1px solid var(--shell-line-strong); border-radius: 0.875rem; background: var(--shell-field); color: var(--shell-text); display: grid; gap: 0.6rem; }
.cq-auth-tabs { display: flex; gap: 1.25rem; font-size: 0.8125rem; }
.cq-auth-grid { display: grid; gap: 0.5rem; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); }
.cq-auth-actions { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0.5rem; }
</style>
