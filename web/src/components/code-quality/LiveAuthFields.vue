<script setup lang="ts">
// The two ways to authenticate a live part: a Bearer token, or the app's login.
import type { LiveAuthDraft } from './liveAuth';

defineProps<{ disabled?: boolean; required?: boolean }>();
const draft = defineModel<LiveAuthDraft>({ required: true });
</script>

<template>
  <div class="cq-auth-fields">
    <div class="cq-auth-tabs" role="radiogroup" aria-label="How to authenticate">
      <label><input v-model="draft.method" type="radio" value="bearer" :disabled="disabled" /> Bearer token</label>
      <label><input v-model="draft.method" type="radio" value="login" :disabled="disabled" /> Login form</label>
    </div>
    <template v-if="draft.method === 'bearer'">
      <label class="cq-hint">Token<input v-model="draft.token" class="cq-input" type="password" autocomplete="off" :required="required" :disabled="disabled" /></label>
    </template>
    <template v-else>
      <div class="cq-auth-grid">
        <label class="cq-hint">Login path<input v-model="draft.login_path" class="cq-input" :required="required" :disabled="disabled" placeholder="/api/login" /></label>
        <label class="cq-hint">Sent as
          <select v-model="draft.body" class="cq-input" :disabled="disabled"><option value="json">JSON</option><option value="form">Form fields</option></select>
        </label>
        <label class="cq-hint">Username field<input v-model="draft.username_field" class="cq-input" :required="required" :disabled="disabled" /></label>
        <label class="cq-hint">Password field<input v-model="draft.password_field" class="cq-input" :required="required" :disabled="disabled" /></label>
        <label class="cq-hint">Username<input v-model="draft.username" class="cq-input" autocomplete="username" :required="required" :disabled="disabled" /></label>
        <label class="cq-hint">Password<input v-model="draft.password" class="cq-input" type="password" autocomplete="current-password" :required="required" :disabled="disabled" /></label>
      </div>
      <label class="cq-hint">Response field holding the token<input v-model="draft.token_field" class="cq-input" :disabled="disabled" placeholder="token or data.access_token" /></label>
      <p class="cq-hint">If your app sets its token or session in a cookie instead, nothing to change here: the cookie is kept and used.</p>
    </template>
  </div>
</template>

<style scoped>
.cq-auth-fields { display: grid; gap: 0.6rem; }
.cq-auth-tabs { display: flex; gap: 1.25rem; font-size: 0.8125rem; }
.cq-auth-grid { display: grid; gap: 0.5rem; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); }
</style>
