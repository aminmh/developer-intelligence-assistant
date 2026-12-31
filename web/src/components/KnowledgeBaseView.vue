<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue';
import { Files, FileJson, GitBranch, Scale, UploadCloud, FileArchive, CircleCheck, CircleAlert, Filter, GitCommitHorizontal, Play, TriangleAlert, Check, RefreshCw, LoaderCircle, X } from 'lucide-vue-next';
import type { UploadedFile, RAGConfig } from '../types';
import { useUrlTab } from '../composables/useUrlTab';
import { useModules } from '../composables/useModules';
import { KNOWLEDGE_PANELS } from '../utils/modules';
import ModuleOff from './ModuleOff.vue';
import { makeRequest } from '../ui/makeRequest';
import RAGFiles from './RAGFiles.vue';
import GitSourceSetup from './code-quality/GitSourceSetup.vue';
import BusinessRuleManager from './code-quality/BusinessRuleManager.vue';
import ApiContractManager from './contracts/ApiContractManager.vue';
import { validateUploadIdentity } from '../services/uploadIdentity';
import { useProjectScope, type ScopeRevision } from '../composables/useProjectScope';
import { describeRevision, relativeAge } from '../utils/chatRevisions';
import { fileIndexStatus } from '../utils/fileIndexStatus';
import { describeGaps, describeLead, SHOWN_LEADS, type RuntimeLead } from '../utils/graphGaps';
import { canAddEmbeddings, describeStage, readyNote, stagePercent, stagesMayChange, unfinishedStage, wasStopped, type IndexStage } from '../utils/indexStages';
import { toastMessage } from '../composables/useToasts';

const props = defineProps<{
  files: UploadedFile[];
  uploading: boolean;
  uploadProgress: Record<string, number>;
  parsingFileId: string | null;
  indexingProgress: { total: number; indexed: number; status: string; stage?: string; error?: string };
  indexedFileIds: Set<string>;
  embeddingProvider: RAGConfig['embeddingProvider'];
  projectId: string;
  commitSha: string;
}>();
const emit = defineEmits<{
  uploadFiles: [files: FileList];
  deleteFile: [id: string, name: string];
  indexFile: [id: string, name: string];
  rebuildCohereEmbeddings: [id: string, name: string];
  'update:projectId': [value: string];
  'update:commitSha': [value: string];
}>();

type KnowledgeTab = typeof KNOWLEDGE_PANELS[number];
const modules = useModules();
const activeTab = useUrlTab<KnowledgeTab>({ values: KNOWLEDGE_PANELS, fallback: 'files' });

// ---- Upload identity (owned by App; this card edits it) --------------------
const projectInput = ref<HTMLInputElement | null>(null);
const commitInput = ref<HTMLInputElement | null>(null);
const fileInput = ref<HTMLInputElement | null>(null);
const projectDraft = ref(props.projectId);
watch(() => props.projectId, (projectId) => { projectDraft.value = projectId; });
const uploadValidation = computed(() => validateUploadIdentity(projectDraft.value, props.commitSha));
const commitProject = () => {
  if (!projectDraft.value.trim() || !uploadValidation.value.projectError) {
    emit('update:projectId', projectDraft.value.trim());
  }
};
const canUpload = computed(() => !!uploadValidation.value.identity && !props.uploading);
const uploadBusy = computed(() => props.uploading || Object.keys(props.uploadProgress).length > 0);
// ---- The selected project (header switcher) ------------------------------
const scope = useProjectScope();
const showAllProjects = ref(false);
const visibleFiles = computed(() => showAllProjects.value || !props.projectId.trim()
  ? props.files
  : props.files.filter((file) => file.projectId === props.projectId.trim()));
const projectRevisions = computed(() => scope.currentProject.value?.revisions ?? []);
const revisionSource = (rev: ScopeRevision) => rev.source_kind === 'git' ? 'Git sync' : rev.source_kind === 'working_tree' ? 'Working tree' : 'ZIP upload';
// Re-index rebuilds a Git revision's vectors and graph from its stored source. The old index is replaced, so confirm first.
type IndexProgress = { state: string; stage: string | null; percent: number; detail: string | null; stages?: IndexStage[] };
const progressByRevision = ref<Record<string, IndexProgress>>({});
const reindexing = ref(false);
const reindexNotice = toastMessage('success');
const reindexError = toastMessage('error');
const isIndexing = (rev: ScopeRevision) => rev.state === 'queued' || rev.state === 'indexing';
const progressOf = (rev: ScopeRevision): IndexProgress =>
  progressByRevision.value[rev.revision_id] ?? { state: rev.state || 'queued', stage: rev.state === 'queued' ? 'Queued' : 'Starting', percent: 0, detail: null };
// A ready revision is usable while its remaining embeddings are made in the background.
const stagesOf = (rev: ScopeRevision): IndexStage[] =>
  rev.state === 'ready' ? progressByRevision.value[rev.revision_id]?.stages ?? rev.stages ?? [] : [];
const improvingStage = (rev: ScopeRevision) => unfinishedStage(stagesOf(rev));
const stageNote = (rev: ScopeRevision) => stagesOf(rev).map(describeStage).filter(Boolean).join(' · ');
// Calls that Runtime saw and the code graph does not have, read when someone opens the warnings of a revision.
const leadsByRevision = ref<Record<string, RuntimeLead[]>>({});
const loadLeads = async (rev: ScopeRevision, open: boolean) => {
  const project = props.projectId.trim();
  if (!open || !project || leadsByRevision.value[rev.revision_id]) return;
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project)}/revisions/${encodeURIComponent(rev.revision_id)}/graph-gaps`);
    if (!response.ok) return;   // the warnings stand without them
    const data = await response.json();
    leadsByRevision.value = { ...leadsByRevision.value, [rev.revision_id]: data.runtime_leads ?? [] };
  } catch { /* the warnings stand without them */ }
};
const reindexRevision = async (rev: ScopeRevision) => {
  const project = props.projectId.trim();
  if (!project || reindexing.value) return;
  if (!window.confirm('Re-index this revision? Its current index is deleted and rebuilt from the stored source. The revision is unavailable until its source is indexed again. Its references and embeddings follow afterwards, in the background.')) return;
  reindexing.value = true;
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project)}/revisions/${encodeURIComponent(rev.revision_id)}/reindex`, { method: 'POST' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'The revision could not be re-indexed.');
    progressByRevision.value = { ...progressByRevision.value, [rev.revision_id]: { state: 'queued', stage: 'Queued', percent: 0, detail: null } };
    await scope.load();
  } catch (cause: any) { reindexError.value = cause?.message || 'The revision could not be re-indexed.'; }
  finally { reindexing.value = false; }
};
// Cancel an unfinished index job. A running one stops at its next checkpoint, so the revision reads "Cancelled" right away.
const cancelling = ref<Record<string, boolean>>({});
const cancelIndex = async (projectId: string | undefined, revisionId: string | undefined) => {
  const project = (projectId || props.projectId).trim();
  if (!project || !revisionId || cancelling.value[revisionId]) return;
  const usable = projectRevisions.value.some((rev) => rev.revision_id === revisionId && rev.state === 'ready');
  cancelling.value = { ...cancelling.value, [revisionId]: true };
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project)}/revisions/${encodeURIComponent(revisionId)}/cancel-index`, { method: 'POST' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Indexing could not be cancelled.');
    reindexNotice.value = usable ? 'Background indexing stopped. The revision stays usable, but callers can be missing, and code without an embedding is found by keywords only.'
      : 'Indexing cancelled. Index the revision again whenever you are ready.';
    await reloadRevision(revisionId);
  } catch (cause: any) { reindexError.value = cause?.message || 'Indexing could not be cancelled.'; }
  finally { cancelling.value = { ...cancelling.value, [revisionId]: false }; }
};
// Load the list again and drop the progress that was read before the change.
const reloadRevision = async (revisionId: string) => {
  await scope.load();
  const { [revisionId]: _outdated, ...others } = progressByRevision.value;
  progressByRevision.value = others;
};
const continuing = ref<Record<string, boolean>>({});
const continueIndex = async (rev: ScopeRevision) => {
  const project = props.projectId.trim();
  if (!project || continuing.value[rev.revision_id]) return;
  continuing.value = { ...continuing.value, [rev.revision_id]: true };
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project)}/revisions/${encodeURIComponent(rev.revision_id)}/continue-index`, { method: 'POST' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Indexing could not be continued.');
    reindexNotice.value = wasStopped(stagesOf(rev)) ? 'Background indexing goes on where it stopped.' : 'Embeddings are being made in the background.';
    await reloadRevision(rev.revision_id);
  } catch (cause: any) { reindexError.value = cause?.message || 'Indexing could not be continued.'; }
  finally { continuing.value = { ...continuing.value, [rev.revision_id]: false }; }
};
// While the index of any revision of the project changes, poll its progress; refresh the list once it finishes.
const isChanging = (rev: ScopeRevision) => isIndexing(rev) || stagesMayChange(stagesOf(rev));
let progressTimer: ReturnType<typeof setInterval> | null = null;
const pollProgress = async () => {
  const project = props.projectId.trim();
  const active = projectRevisions.value.filter(isChanging);
  if (!project || !active.length) { stopProgressPolling(); return; }
  let finished = '';
  await Promise.all(active.map(async (rev) => {
    try {
      const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project)}/revisions/${encodeURIComponent(rev.revision_id)}/index-progress`);
      if (!response.ok) return;
      const data: IndexProgress = await response.json();
      const wasIndexing = isIndexing(rev);
      progressByRevision.value = { ...progressByRevision.value, [rev.revision_id]: data };
      if (wasIndexing && data.state !== 'queued' && data.state !== 'indexing') {
        finished = data.state === 'ready' && unfinishedStage(data.stages) ? 'The revision is usable. Its index is completed in the background.' : 'Indexing finished.';
      } else if (!wasIndexing && !stagesMayChange(data.stages)) finished = 'Background indexing finished.';
    } catch { /* keep the last known progress */ }
  }));
  if (finished) {
    await scope.load();
    reindexNotice.value = finished;
  }
};
const stopProgressPolling = () => { if (progressTimer) { clearInterval(progressTimer); progressTimer = null; } };
watch(() => projectRevisions.value.some(isChanging), (active) => {
  if (active && !progressTimer) { void pollProgress(); progressTimer = setInterval(() => void pollProgress(), 2500); }
  if (!active) stopProgressPolling();
}, { immediate: true });
onUnmounted(stopProgressPolling);
const focusUploadIdentity = () => {
  if (uploadValidation.value.projectError) projectInput.value?.focus();
  else commitInput.value?.focus();
};

const dragOver = ref(false);
const chooseFiles = () => {
  if (!canUpload.value) {
    focusUploadIdentity();
    return;
  }
  commitProject();
  fileInput.value?.click();
};
const onFilesChosen = (event: Event) => {
  const target = event.target as HTMLInputElement;
  if (!canUpload.value) {
    target.value = '';
    focusUploadIdentity();
    return;
  }
  if (target.files?.length) {
    commitProject();
    emit('uploadFiles', target.files);
  }
  target.value = '';
};
const onDrop = (event: DragEvent) => {
  dragOver.value = false;
  if (!canUpload.value) {
    focusUploadIdentity();
    return;
  }
  if (event.dataTransfer?.files?.length) {
    commitProject();
    emit('uploadFiles', event.dataTransfer.files);
  }
};

// ---- Summary numbers --------------------------------------------------------
const stats = computed(() => {
  const projects = new Set(visibleFiles.value.map((file) => file.projectId || '__legacy'));
  const chunks = visibleFiles.value.reduce((sum, file) => sum + (file.chunkCount || 0), 0);
  const indexed = visibleFiles.value.filter((file) => file.status !== 'failed' && fileIndexStatus(file, scope.projects.value, scope.loaded.value && !scope.loadError.value) === 'indexed').length;
  return { projects: projects.size, revisions: visibleFiles.value.length, chunks, indexed };
});

// ---- Tab status dots: is a Git source synced / an Outline collection connected? ----
const gitReady = ref(false);
const rulesConnected = ref(false);
const hasContracts = ref(false);
let statusTimer: ReturnType<typeof setTimeout> | null = null;
let statusSequence = 0;
const loadStatus = async (projectId: string) => {
  const sequence = ++statusSequence;
  gitReady.value = false;
  rulesConnected.value = false;
  hasContracts.value = false;
  if (!projectId) return;
  const base = `/api/code-quality/projects/${encodeURIComponent(projectId)}`;
  const read = async (path: string) => {
    try {
      const response = await makeRequest(path);
      return response.ok ? await response.json() : null;
    } catch { return null; }
  };
  const [git, outline, contracts] = await Promise.all([read(`${base}/git-source`), modules.on('business-rules') ? read(`${base}/outline`) : null,
    modules.on('frontend') ? read(`/api/projects/${encodeURIComponent(projectId)}/contracts`) : null]);
  if (sequence !== statusSequence) return;
  gitReady.value = git?.source?.status === 'ready';
  rulesConnected.value = !!outline?.connection;
  hasContracts.value = (contracts?.sources?.length || 0) + (contracts?.attachments?.length || 0) > 0;
};
watch(() => [props.projectId.trim(), activeTab.value] as const, ([projectId]) => {
  if (statusTimer) clearTimeout(statusTimer);
  statusTimer = setTimeout(() => void loadStatus(projectId), 500);
}, { immediate: true });
onUnmounted(() => { if (statusTimer) clearTimeout(statusTimer); });

const tabs = computed(() => [
  { id: 'files' as const, label: 'Files and indexing', icon: Files, ready: false, readyLabel: '' },
  { id: 'git-source' as const, label: 'Git source', icon: GitBranch, ready: gitReady.value, readyLabel: 'Synced' },
  { id: 'business-rules' as const, label: 'Business rules', icon: Scale, ready: rulesConnected.value, readyLabel: 'Connected' },
  { id: 'api-contracts' as const, label: 'API contracts', icon: FileJson, ready: hasContracts.value, readyLabel: 'Has contracts' },
].filter((tab) => modules.shown(`files/${tab.id}`)));
</script>

<template>
  <section class="kb-page" aria-label="Knowledge base">
    <div class="kb-wrap">
      <div class="kb-topbar">
        <div class="kb-tabs" role="tablist" aria-label="Knowledge base sections">
          <button
            v-for="tab in tabs"
            :key="tab.id"
            type="button"
            role="tab"
            :aria-selected="activeTab === tab.id"
            @click="activeTab = tab.id"
          >
            <component :is="tab.icon" aria-hidden="true" />{{ tab.label }}
            <span v-if="tab.ready" class="kb-tab-dot" :title="tab.readyLabel"><span class="sr-only">({{ tab.readyLabel }})</span></span>
          </button>
        </div>
        <div v-if="activeTab === 'files' && visibleFiles.length" class="kb-stats" aria-label="Summary">
          <span class="kb-stat"><b>{{ stats.projects }}</b>{{ stats.projects === 1 ? 'project' : 'projects' }}</span>
          <span class="kb-stat"><b>{{ stats.revisions }}</b>{{ stats.revisions === 1 ? 'revision' : 'revisions' }}</span>
          <span v-if="stats.chunks" class="kb-stat"><b>{{ stats.chunks.toLocaleString() }}</b>chunks</span>
          <span v-if="scope.loaded.value && !scope.loadError.value" class="kb-stat"><b>{{ stats.indexed }}/{{ stats.revisions }}</b>indexed</span>
        </div>
      </div>

      <ModuleOff :view="`files/${activeTab}`" />
      <template v-if="!modules.stopped(`files/${activeTab}`).length">
      <div v-if="activeTab === 'files'" role="tabpanel" aria-label="Files and indexing" class="kb-grid">
        <div class="kb-main">
        <div v-if="props.projectId.trim()" class="kb-scope">
          <Filter aria-hidden="true" />
          <span v-if="!showAllProjects">Showing <b>{{ props.projectId.trim() }}</b> only</span>
          <span v-else>Showing all projects</span>
          <button type="button" class="kb-link" @click="showAllProjects = !showAllProjects">{{ showAllProjects ? `Show ${props.projectId.trim()} only` : 'Show all projects' }}</button>
        </div>

        <section v-if="props.projectId.trim() && !showAllProjects" class="kb-panel kb-revisions" aria-labelledby="kb-revisions-title">
          <h2 id="kb-revisions-title" class="kb-panel-title kb-panel-title-sm"><GitBranch aria-hidden="true" />{{ props.projectId.trim() }} · revisions</h2>
          <p v-if="!projectRevisions.length" class="kb-lead">No revisions yet. Upload a ZIP or connect a Git source to create the first one.</p>
          <ul v-else class="kb-rev-list">
            <li v-for="rev in projectRevisions" :key="rev.revision_id" class="kb-rev-item">
              <GitCommitHorizontal aria-hidden="true" />
              <span class="kb-rev-text">
                <b>{{ describeRevision({ ...rev, created_at: null }) }}</b>
                <span>{{ revisionSource(rev) }}<template v-if="relativeAge(rev.created_at)"> · {{ relativeAge(rev.created_at) }}</template><template v-if="rev.vectors_missing"> · indexed data missing</template></span>
              </span>
              <span class="kb-rev-actions">
                <button v-if="rev.source_kind === 'git' && !isIndexing(rev) && (rev.indexed || rev.state === 'failed')" type="button" class="kb-btn" :disabled="reindexing" :title="'Delete and rebuild this revision\'s index'" @click="reindexRevision(rev)"><LoaderCircle v-if="reindexing" class="kb-spin" aria-hidden="true" /><RefreshCw v-else aria-hidden="true" />Re-index</button>
                <button v-if="canAddEmbeddings(stagesOf(rev), props.embeddingProvider) && !wasStopped(stagesOf(rev))" type="button" class="kb-btn" :disabled="continuing[rev.revision_id]" title="Make the embeddings in the background. The revision stays usable." @click="continueIndex(rev)"><Play aria-hidden="true" />Add embeddings</button>
                <button v-if="improvingStage(rev)" type="button" class="kb-btn" :disabled="cancelling[rev.revision_id]" title="Stop completing the index. The revision stays usable." @click="cancelIndex(props.projectId, rev.revision_id)"><X aria-hidden="true" />Stop</button>
                <button v-else-if="wasStopped(stagesOf(rev))" type="button" class="kb-btn" :disabled="continuing[rev.revision_id]" title="Complete the index from where it stopped" @click="continueIndex(rev)"><Play aria-hidden="true" />Continue</button>
                <button v-if="isIndexing(rev)" type="button" class="kb-btn" :disabled="cancelling[rev.revision_id]" title="Stop indexing this revision" @click="cancelIndex(props.projectId, rev.revision_id)"><X aria-hidden="true" />Cancel</button>
                <span v-if="isIndexing(rev)" class="kb-tag" data-tone="warn"><LoaderCircle class="kb-spin-live" aria-hidden="true" />{{ progressOf(rev).percent }}%</span>
                <span v-else-if="rev.indexed && improvingStage(rev)" class="kb-tag" data-tone="ok"><Check aria-hidden="true" />Ready to use</span>
                <span v-else-if="rev.indexed" class="kb-tag" data-tone="ok"><Check aria-hidden="true" />Indexed</span>
                <span v-else class="kb-tag" data-tone="warn"><TriangleAlert aria-hidden="true" />{{ rev.vectors_missing ? 'Data missing' : rev.state === 'failed' ? (rev.error_code === 'indexing_cancelled' ? 'Cancelled' : 'Failed') : 'Not indexed' }}</span>
              </span>
              <div v-if="isIndexing(rev)" class="kb-progress-row">
                <div class="kb-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="progressOf(rev).percent" :aria-label="`Indexing ${progressOf(rev).percent}%`"><span :style="{ width: progressOf(rev).percent + '%' }"></span></div>
                <span class="kb-progress-label">{{ progressOf(rev).stage || 'Starting' }}<template v-if="progressOf(rev).detail"> · {{ progressOf(rev).detail }}</template></span>
              </div>
              <div v-else-if="stageNote(rev)" class="kb-progress-row">
                <div v-if="improvingStage(rev)" class="kb-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="stagePercent(improvingStage(rev)!)" :aria-label="describeStage(improvingStage(rev)!)"><span :style="{ width: stagePercent(improvingStage(rev)!) + '%' }"></span></div>
                <span v-if="readyNote(stagesOf(rev))" class="kb-progress-label">{{ readyNote(stagesOf(rev)) }}</span>
                <span class="kb-progress-label"><template v-if="improvingStage(rev)">Background step · </template>{{ stageNote(rev) }}</span>
              </div>
              <details v-if="!isIndexing(rev) && describeGaps(rev.graph_gaps).length" class="kb-progress-row kb-gaps" @toggle="loadLeads(rev, ($event.target as HTMLDetailsElement).open)">
                <summary>What the code graph can miss ({{ describeGaps(rev.graph_gaps).length }})</summary>
                <ul><li v-for="gap in describeGaps(rev.graph_gaps)" :key="gap">{{ gap }}</li></ul>
                <template v-if="leadsByRevision[rev.revision_id]?.length">
                  <p>Runtime saw these calls and the code graph does not have them. They are leads, not errors: a framework calls handlers and listeners itself.</p>
                  <ul><li v-for="lead in leadsByRevision[rev.revision_id].slice(0, SHOWN_LEADS)" :key="describeLead(lead)">{{ describeLead(lead) }}</li></ul>
                </template>
              </details>
            </li>
          </ul>
        </section>

        <RAGFiles
          v-if="visibleFiles.length || showAllProjects || !projectRevisions.length"
          :files="visibleFiles"
          :parsing-file-id="props.parsingFileId"
          :indexing-progress="props.indexingProgress"
          :indexed-file-ids="props.indexedFileIds"
          :embedding-provider="props.embeddingProvider"
          @choose-upload="chooseFiles"
          @connect-git="activeTab = 'git-source'"
          @delete-file="(id, name) => emit('deleteFile', id, name)"
          @index-file="(id, name) => emit('indexFile', id, name)"
          @cancel-index="(file) => cancelIndex(file.projectId, file.revisionId)"
          @rebuild-cohere-embeddings="(id, name) => emit('rebuildCohereEmbeddings', id, name)"
        />
        </div>

        <aside class="kb-aside">
          <fieldset class="kb-upload" :disabled="uploadBusy">
            <legend class="kb-upload-title"><UploadCloud aria-hidden="true" />Upload a new revision</legend>
            <p id="knowledge-upload-help" class="kb-lead">Drop a ZIP for the selected project. The server automatically creates the revision ID and verifies the archive checksum. No Git repository or commit SHA is required.</p>

            <div class="kb-field">
              <label for="knowledge-upload-project">Project ID</label>
              <input
                id="knowledge-upload-project"
                ref="projectInput"
                class="kb-input"
                v-model="projectDraft"
                maxlength="128"
                spellcheck="false"
                autocomplete="off"
                aria-describedby="knowledge-project-help"
                :aria-invalid="!projectDraft.trim() || !!uploadValidation.projectError"
                placeholder="Enter a project ID"
                @blur="commitProject"
              />
              <span id="knowledge-project-help" class="kb-help" :data-tone="projectDraft.trim() && uploadValidation.projectError ? 'bad' : undefined">{{ (projectDraft.trim() && uploadValidation.projectError) || 'Enter a project ID or choose a project in the header.' }}</span>
            </div>

            <div class="kb-field">
              <label for="knowledge-upload-commit">Commit SHA <em>(optional)</em></label>
              <input
                id="knowledge-upload-commit"
                ref="commitInput"
                class="kb-input"
                :value="props.commitSha"
                maxlength="64"
                spellcheck="false"
                autocomplete="off"
                aria-describedby="knowledge-commit-help"
                :aria-invalid="!!props.commitSha.trim() && !!uploadValidation.commitError"
                placeholder="Leave empty for an automatic upload revision"
                @input="emit('update:commitSha', ($event.target as HTMLInputElement).value)"
              />
              <span id="knowledge-commit-help" class="kb-help" :data-tone="uploadValidation.commitError ? 'bad' : undefined">{{ uploadValidation.commitError || 'Only add a real Git commit if you want to link this upload to it.' }}</span>
            </div>

            <input ref="fileInput" id="file-upload-input" type="file" multiple accept=".zip" class="hidden" :disabled="!canUpload" @change="onFilesChosen" />
            <button
              type="button"
              class="kb-drop"
              :class="{ 'is-over': dragOver }"
              :aria-disabled="!canUpload"
              aria-describedby="knowledge-upload-help"
              @click="chooseFiles"
              @dragover.prevent="dragOver = true"
              @dragleave="dragOver = false"
              @drop.prevent="onDrop"
            >
              <span class="kb-drop-icon"><FileArchive aria-hidden="true" /></span>
              <b>{{ canUpload ? 'Choose or drop ZIP archives' : uploadBusy ? 'Upload in progress…' : uploadValidation.projectError ? 'Enter a valid project ID first' : 'Fix the commit SHA first' }}</b>
              <span>{{ canUpload ? 'Source is parsed when you index it.' : 'Then choose or drop ZIP archives.' }}</span>
            </button>

            <p role="status" aria-live="polite" class="kb-ready" :data-tone="uploadValidation.identity ? 'ok' : 'warn'">
              <CircleCheck v-if="uploadValidation.identity" aria-hidden="true" />
              <CircleAlert v-else aria-hidden="true" />
              {{ uploadValidation.identity ? `Ready to upload to ${projectDraft.trim()}.` : !projectDraft.trim() ? 'Enter a project ID or choose a project in the header.' : uploadValidation.projectError || uploadValidation.commitError }}
            </p>

            <div v-if="uploading || Object.keys(uploadProgress).length" class="kb-uploads">
              <div v-if="uploading && !Object.keys(uploadProgress).length" class="kb-upload-row">
                <div class="kb-progress-top"><span>Storing project archive…</span></div>
                <div class="kb-track" data-indeterminate="true"></div>
              </div>
              <div v-for="(progress, name) in uploadProgress" :key="name" class="kb-upload-row">
                <div class="kb-progress-top"><span class="truncate">{{ name }}</span><span>{{ (progress * 100).toFixed(0) }}%</span></div>
                <div class="kb-track" role="progressbar" :aria-label="`Uploading ${name}`" :aria-valuenow="Math.round(progress * 100)" aria-valuemin="0" aria-valuemax="100">
                  <i :style="{ transform: `scaleX(${progress})` }"></i>
                </div>
              </div>
            </div>
          </fieldset>
        </aside>
      </div>

      <div v-else-if="activeTab === 'git-source'" role="tabpanel" aria-label="Git source">
        <GitSourceSetup :default-project-id="props.projectId" />
      </div>
      <div v-else-if="activeTab === 'business-rules'" role="tabpanel" aria-label="Business rules">
        <BusinessRuleManager :project-id="props.projectId" />
      </div>
      <div v-else role="tabpanel" aria-label="API contracts">
        <ApiContractManager :project-id="props.projectId" @changed="hasContracts = $event" />
      </div>
      </template>
    </div>
  </section>
</template>
