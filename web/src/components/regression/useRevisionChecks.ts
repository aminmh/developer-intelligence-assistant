/**
 * The regression checks of one candidate revision: the base picker, starting a check, opening one and polling it
 * while it runs. Shared by the Regression check tab and the Tests tab, which show the same check from two sides.
 */
import { computed, onBeforeUnmount, ref, watch, type Ref } from 'vue';
import type { ProjectRevision } from '../../code-quality/projectRevisions';
import { makeRequest } from '../../ui/makeRequest';
import { preselectBase } from './regressionView';

export type CheckHead = { check_id: string; base_revision_id: string; candidate_revision_id: string; state: string;
  error: string | null; created_at: string };
type Source = { projectId: string; candidateRevisionId: string; revisions: ProjectRevision[]; preferredCheckId?: string };

export async function regressionRequest<T>(path: string, init?: RequestInit & { json?: unknown }): Promise<T> {
  const { json, ...rest } = init || {};
  const response = await makeRequest(path, json === undefined ? rest : { ...rest, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(json) });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(typeof body.detail === 'string' ? body.detail : 'The regression check request failed.'), { body });
  return body as T;
}

/** `source` is the component's props object, which is reactive. */
export function useRevisionChecks<C extends CheckHead>(source: Readonly<Source>) {
  const checks = ref([]) as Ref<C[]>;
  const current = ref(null) as Ref<C | null>;
  const base = ref('');
  const busy = ref(false);
  const loaded = ref(false);
  const error = ref('');
  let timer: ReturnType<typeof setTimeout> | null = null;
  // Bumped when the revision changes, another check is opened or the view closes: older answers are then dropped.
  let turn = 0;

  const root = () => `/api/regression/projects/${encodeURIComponent(source.projectId)}/checks`;
  const bases = computed(() => source.revisions.filter((r) => r.revision_id && r.revision_id !== source.candidateRevisionId
    && r.state === 'ready' && r.commit_sha));
  const pairChecks = computed(() => checks.value.filter((c) => c.candidate_revision_id === source.candidateRevisionId));
  const running = computed(() => Boolean(current.value && ['pending', 'running'].includes(current.value.state)));

  function nextTurn(): number {
    if (timer) { clearTimeout(timer); timer = null; }
    turn += 1;
    return turn;
  }
  async function loadList(mine = turn) {
    if (!source.projectId) { checks.value = []; return; }
    try {
      const list = (await regressionRequest<{ checks: C[] }>(root())).checks;
      if (mine === turn) checks.value = list;
    } catch (cause: any) { if (mine === turn) error.value = cause.message; }
  }
  async function open(checkId: string) {
    const mine = nextTurn();
    try {
      const check = await regressionRequest<C>(`${root()}/${encodeURIComponent(checkId)}`);
      if (mine !== turn) return;
      current.value = check;
      if (running.value) timer = setTimeout(() => void open(checkId), 3000);
      else void loadList();
    } catch (cause: any) { if (mine === turn) error.value = cause.message; }
  }
  async function start() {
    error.value = '';
    if (!base.value) return;
    busy.value = true;
    const mine = turn;
    try {
      const check = await regressionRequest<C>(root(), { method: 'POST',
        json: { base_revision_id: base.value, candidate_revision_id: source.candidateRevisionId } });
      if (mine !== turn) { void loadList(); return; }
      await loadList();
      if (mine === turn) await open(check.check_id);
    } catch (cause: any) {
      if (mine !== turn) return;
      error.value = cause.message;
      if (cause.body?.active_check_id) void open(cause.body.active_check_id);
    } finally { busy.value = false; }
  }

  watch(() => [source.projectId, source.candidateRevisionId] as const, async () => {
    const mine = nextTurn();
    current.value = null; loaded.value = false; error.value = '';
    base.value = preselectBase(source.revisions, source.candidateRevisionId);
    await loadList();
    if (mine !== turn) return;
    loaded.value = true;
    const first = pairChecks.value.find((c) => c.check_id === source.preferredCheckId) ?? pairChecks.value[0];
    if (first) void open(first.check_id);
  }, { immediate: true });
  watch(bases, (list) => { if (!list.some((r) => r.revision_id === base.value)) base.value = preselectBase(source.revisions, source.candidateRevisionId); });
  onBeforeUnmount(nextTurn);

  return { base, bases, busy, current, error, loaded, open, pairChecks, root, running, start };
}
