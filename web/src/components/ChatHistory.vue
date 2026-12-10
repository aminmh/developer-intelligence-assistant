<script setup lang="ts">
import { ref, computed, watch } from 'vue';
import { History, Archive, ArchiveRestore, Trash2, Download, FolderOpen } from 'lucide-vue-next';
import { makeRequest } from '../ui/makeRequest';
import { downloadChat, type ChatExportFormat } from '../utils/chatExport';

interface ThreadSummary { id: string; title: string; message_count: number; archived: boolean; updated_at: string }

const props = defineProps<{ currentId: string; busy: boolean; refreshKey: number }>();
const emit = defineEmits<{
  (e: 'open', thread: { id: string; messages: any[] }): void;
  (e: 'removed', id: string): void;
}>();

const open = ref(false);
const tab = ref<'active' | 'archived'>('active');
const threads = ref<ThreadSummary[]>([]);
const loading = ref(false);
const error = ref('');
const confirmRemove = ref('');
const working = ref('');

const load = async () => {
  loading.value = true;
  error.value = '';
  try {
    const res = await makeRequest(`/api/chat-history${tab.value === 'archived' ? '?archived=true' : ''}`);
    if (!res.ok) throw new Error();
    threads.value = (await res.json()).threads ?? [];
  } catch {
    error.value = 'Chat history could not be loaded.';
    threads.value = [];
  } finally {
    loading.value = false;
  }
};
watch([open, tab, () => props.refreshKey], () => { if (open.value) void load(); });

const when = (iso: string) => {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
};
const fetchThread = async (id: string) => {
  const res = await makeRequest(`/api/chat-history/${encodeURIComponent(id)}`);
  if (!res.ok) throw new Error();
  return res.json();
};
const openThread = async (id: string) => {
  working.value = id;
  try { const thread = await fetchThread(id); emit('open', { id, messages: thread.messages ?? [] }); open.value = false; }
  catch { error.value = 'This chat could not be opened.'; }
  finally { working.value = ''; }
};
const download = async (item: ThreadSummary, format: ChatExportFormat) => {
  working.value = item.id;
  try { const thread = await fetchThread(item.id); downloadChat(thread.messages ?? [], format, { title: item.title }); }
  catch { error.value = 'This chat could not be downloaded.'; }
  finally { working.value = ''; }
};
const setArchived = async (item: ThreadSummary, archived: boolean) => {
  working.value = item.id;
  try {
    const res = await makeRequest(`/api/chat-history/${encodeURIComponent(item.id)}/archive`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ archived }),
    });
    if (!res.ok) throw new Error();
    await load();
  } catch { error.value = 'The chat could not be updated.'; }
  finally { working.value = ''; }
};
const remove = async (item: ThreadSummary) => {
  working.value = item.id;
  try {
    const res = await makeRequest(`/api/chat-history/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
    if (!res.ok && res.status !== 404) throw new Error();
    confirmRemove.value = '';
    emit('removed', item.id);
    await load();
  } catch { error.value = 'The chat could not be removed.'; }
  finally { working.value = ''; }
};
const empty = computed(() => !loading.value && !error.value && threads.value.length === 0);
</script>

<template>
  <div class="chat-history">
    <button type="button" class="chat-btn" :aria-expanded="open" @click="open = !open"><History aria-hidden="true" />History</button>
    <section v-if="open" class="chat-history-panel" aria-label="Chat history">
      <div class="chat-history-tabs" role="tablist">
        <button type="button" role="tab" :aria-selected="tab === 'active'" :data-active="tab === 'active'" @click="tab = 'active'">Chats</button>
        <button type="button" role="tab" :aria-selected="tab === 'archived'" :data-active="tab === 'archived'" @click="tab = 'archived'">Archived</button>
      </div>
      <p v-if="error" class="chat-history-note" role="alert">{{ error }}</p>
      <p v-else-if="loading" class="chat-history-note">Loading…</p>
      <p v-else-if="empty" class="chat-history-note">{{ tab === 'archived' ? 'No archived chats.' : 'No saved chats yet. Chats are saved as you talk.' }}</p>
      <ul v-else class="chat-history-list">
        <li v-for="item in threads" :key="item.id" class="chat-history-item" :data-current="item.id === currentId">
          <div class="chat-history-main">
            <b>{{ item.title }}</b>
            <span>{{ when(item.updated_at) }} · {{ item.message_count }} messages<template v-if="item.id === currentId"> · current</template></span>
          </div>
          <div class="chat-history-actions">
            <template v-if="confirmRemove === item.id">
              <span class="chat-history-confirm">Remove this chat for good?</span>
              <button type="button" class="chat-btn" data-variant="danger" :disabled="working === item.id" @click="remove(item)">Remove</button>
              <button type="button" class="chat-btn" @click="confirmRemove = ''">Cancel</button>
            </template>
            <template v-else>
              <button type="button" class="chat-btn" :disabled="busy || working === item.id || item.id === currentId" :title="busy ? 'Wait for the answer to finish' : 'Continue this chat'" @click="openThread(item.id)"><FolderOpen aria-hidden="true" />Open</button>
              <span class="chat-history-download"><Download aria-hidden="true" />
                <button type="button" class="chat-btn" :disabled="working === item.id" @click="download(item, 'html')">HTML</button>
                <button type="button" class="chat-btn" :disabled="working === item.id" @click="download(item, 'md')">Markdown</button>
                <button type="button" class="chat-btn" :disabled="working === item.id" @click="download(item, 'json')">JSON</button>
              </span>
              <button type="button" class="chat-btn" :disabled="working === item.id" @click="setArchived(item, !item.archived)">
                <component :is="item.archived ? ArchiveRestore : Archive" aria-hidden="true" />{{ item.archived ? 'Restore' : 'Archive' }}
              </button>
              <button type="button" class="chat-btn" :disabled="working === item.id" aria-label="Remove chat" @click="confirmRemove = item.id"><Trash2 aria-hidden="true" />Remove</button>
            </template>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>
