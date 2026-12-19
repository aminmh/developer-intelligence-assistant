<script setup lang="ts">
// The live part of a saved report: what was tested, how it went, and what it found
// (@.archcore/code-quality/live-target-evidence.spec.md clauses 36-42). Confirmation badges on static findings are
// shown in the findings list; this section counts them.
import { computed } from 'vue';
import { Activity } from 'lucide-vue-next';
import {
  OUTCOME_LABELS, confirmationCounts, reasonLabel, revisionLabel, revisionTone, routesReached, type LiveReport,
} from '../../code-quality/liveReport';

const props = defineProps<{ live: LiveReport }>();
const emit = defineEmits<{ openFinding: [evidenceId: string] }>();

const counts = computed(() => confirmationCounts(props.live));
const routes = computed(() => routesReached(props.live.request_log));
const findings = computed(() => props.live.findings || []);
const outcomeTone = computed(() => (props.live.outcome === 'completed' ? 'ok' : props.live.outcome === 'partial' ? 'warn' : 'bad'));
const levelLabel = (level?: number) => (level === 0 ? '0 · passive' : level === 1 ? '1 · safe probes' : level === 2 ? '2 · active' : '—');
const tools = computed(() => [
  ...(props.live.benchmark ? [{ name: 'Benchmark (k6)', ...props.live.benchmark }] : []),
  ...(props.live.browser ? [{ name: 'Browser audits (Lighthouse)', ...props.live.browser }] : []),
  ...Object.entries(props.live.scanners || {}).map(([name, run]) => ({ name: name === 'zap' ? 'ZAP active scan' : name === 'schemathesis' ? 'Schemathesis' : name, ...run })),
]);
const revision = computed(() => props.live.revision || null);
const shortCommit = (value?: string | null) => (value ? value.slice(0, 12) : '—');
const ms = (value?: number | null) => (typeof value === 'number' ? `${Math.round(value)} ms` : '—');
</script>

<template>
  <section class="cq-card" aria-labelledby="cq-live-title">
    <div class="cq-sec-head">
      <h3 id="cq-live-title" class="cq-sec-title"><Activity aria-hidden="true" />Live checks</h3>
      <span class="cq-tag" :data-tone="outcomeTone">{{ OUTCOME_LABELS[live.outcome || ''] || live.outcome }}</span>
      <span v-if="revision?.state" class="cq-tag" :data-tone="revisionTone(revision.state)">{{ revisionLabel(revision.state) }}</span>
      <span class="cq-hint cq-push">{{ live.target_name }} · {{ live.origin }}</span>
    </div>
    <p v-if="live.reason" class="cq-note" :data-tone="outcomeTone === 'ok' ? undefined : 'warn'">{{ reasonLabel(live.reason) }}</p>

    <dl class="cq-live-facts">
      <div><dt>Level</dt><dd>{{ levelLabel(live.level) }}{{ live.disposable ? ' · disposable target' : '' }}</dd></div>
      <div v-if="revision"><dt>Running commit</dt><dd>{{ shortCommit(revision.running) }} · assessed {{ shortCommit(revision.assessed) }}<template v-if="live.health_path"> · health {{ live.health_path }}</template></dd></div>
      <div><dt>Authentication</dt><dd>{{ live.auth_mode || 'public' }}</dd></div>
      <div><dt>Requests</dt><dd>{{ live.requests ?? 0 }} in {{ live.seconds ?? 0 }} s · {{ live.probes ?? 0 }} probes</dd></div>
      <div><dt>Blocked</dt><dd>{{ live.blocked?.requests ?? 0 }} requests · {{ live.blocked?.hosts ?? 0 }} hosts</dd></div>
      <div><dt>Static findings</dt><dd>{{ counts.confirmed }} confirmed · {{ counts.not_reproduced }} not reproduced · {{ counts.not_tested }} not tested</dd></div>
      <div><dt>Live findings</dt><dd>{{ findings.length }}</dd></div>
    </dl>

    <ul v-if="tools.length" class="cq-live-tools" aria-label="Live tools">
      <li v-for="tool in tools" :key="tool.name">
        <b>{{ tool.name }}</b>
        <span class="cq-tag" :data-tone="tool.status === 'completed' ? 'ok' : tool.status === 'failed' ? 'bad' : 'warn'">{{ tool.status.replace(/_/g, ' ') }}</span>
        <span v-if="tool.reason" class="cq-hint">{{ reasonLabel(tool.reason) }}</span>
        <span v-if="tool.version" class="cq-hint">{{ tool.version }}</span>
      </li>
    </ul>
    <p v-if="live.reset" class="cq-hint">Reset: POST {{ live.reset.path }} answered {{ live.reset.status ?? 'nothing' }}.</p>
    <p v-if="live.runtime" class="cq-hint">Runtime spans: {{ live.runtime.available ? `${live.runtime.reached_routes ?? 0} of ${live.runtime.known_routes ?? 0} known routes reached` : reasonLabel(live.runtime.reason) }}</p>

    <h4 class="cq-h4">Live findings</h4>
    <p v-if="!findings.length" class="cq-hint">No live findings. This doesn't establish that the running app has no issues.</p>
    <ul v-else class="cq-live-list">
      <li v-for="finding in findings" :key="finding.evidence_id">
        <button type="button" class="cq-live-link" @click="emit('openFinding', finding.evidence_id)">
          <span class="cq-tag" :data-tone="finding.severity === 'error' ? 'bad' : finding.severity === 'warning' ? 'warn' : undefined">{{ finding.severity || 'info' }}</span>
          <span class="cq-file">{{ finding.live?.method }} {{ finding.live?.route }}</span>
          <span>{{ finding.message }}</span>
        </button>
      </li>
    </ul>

    <template v-if="live.audited_pages?.length">
      <h4 class="cq-h4">Audited pages</h4>
      <table class="cq-live-table">
        <thead><tr><th scope="col">Page</th><th scope="col">LCP</th><th scope="col">TBT</th><th scope="col">CLS</th><th scope="col">Runs</th><th scope="col">Blocked</th></tr></thead>
        <tbody>
          <tr v-for="page in live.audited_pages" :key="page.route">
            <td class="cq-file">{{ page.path }}</td><td>{{ ms(page.metrics.lcp_ms) }}</td><td>{{ ms(page.metrics.tbt_ms) }}</td>
            <td>{{ page.metrics.cls ?? '—' }}</td><td>{{ page.runs }}</td><td>{{ page.blocked_requests ?? 0 }} req · {{ page.blocked_hosts ?? 0 }} hosts</td>
          </tr>
        </tbody>
      </table>
      <p v-if="live.lighthouse" class="cq-hint">Medians of {{ live.lighthouse.runs }} Lighthouse runs · {{ live.lighthouse.form_factor }} · {{ live.lighthouse.throttling }} throttling.</p>
    </template>
    <p v-if="live.browser?.not_tested?.length" class="cq-hint">Pages not audited: {{ live.browser.not_tested.map((item) => `${item.route} (${reasonLabel(item.reason)})`).join(', ') }}</p>
    <p v-if="live.attempt_limits?.length" class="cq-hint">Login attempt limits: {{ live.attempt_limits.map((item) => `${item.route} ${item.reason ? reasonLabel(item.reason) : item.refused ? 'refused' : item.slowed ? 'slowed' : `accepted ${item.attempts}`}`).join(' · ') }}</p>

    <details v-if="routes.length" class="cq-finding-more">
      <summary>Routes reached · {{ routes.length }}</summary>
      <ul class="cq-live-routes">
        <li v-for="route in routes.slice(0, 100)" :key="`${route.method} ${route.path}`"><span class="cq-file">{{ route.method }} {{ route.path }}</span> · {{ route.status ?? 'no answer' }} · {{ route.requests }}×</li>
      </ul>
    </details>
    <details v-if="live.stages?.length" class="cq-finding-more">
      <summary>Stages</summary>
      <ul class="cq-live-routes">
        <li v-for="stage in live.stages" :key="stage.name">{{ stage.name.replace(/_/g, ' ') }} · {{ stage.status }}<template v-if="stage.reason"> · {{ reasonLabel(stage.reason) }}</template></li>
      </ul>
    </details>
  </section>
</template>

<style scoped>
.cq-live-facts { display: grid; gap: 0.5rem 1rem; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); margin: 0.75rem 0; }
.cq-live-facts dt { font-size: 0.75rem; opacity: 0.7; }
.cq-live-facts dd { margin: 0; }
.cq-live-tools, .cq-live-list, .cq-live-routes { list-style: none; margin: 0.5rem 0; padding: 0; display: grid; gap: 0.35rem; }
.cq-live-tools li { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
.cq-live-link { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.5rem; text-align: left; background: none; border: 0; padding: 0; color: inherit; cursor: pointer; }
.cq-live-link:hover span:last-child, .cq-live-link:focus-visible span:last-child { text-decoration: underline; }
.cq-live-table { width: 100%; border-collapse: collapse; font-size: 0.85rem; margin: 0.5rem 0; }
.cq-live-table th, .cq-live-table td { text-align: left; padding: 0.3rem 0.5rem; border-bottom: 1px solid rgb(148 163 184 / 0.15); }
</style>
