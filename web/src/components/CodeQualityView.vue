<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import {
  AlertCircle, Copy, Flag, ArrowDownRight, ArrowRight, ArrowUpRight, Boxes, Bug, Calendar, ChevronDown, ChevronsUpDown, CircleCheck, Code, Cpu,
  Download, Eye, Files, FileSearch, FlaskConical, Gauge, GitBranch, GitCommitHorizontal, GitCompareArrows, Library, LifeBuoy, ListChecks,
  LoaderCircle, Play, Radar, RefreshCw, Save, SearchCode, ShieldAlert, SlidersHorizontal, Sparkles, Trash2, TriangleAlert,
  Waypoints, Wrench, X, Zap, Workflow, BookOpen, Languages, Accessibility, ShieldCheck, Rocket, Activity, CircleStop,
} from 'lucide-vue-next';
import ConfirmModal from './ConfirmModal.vue';
import { toastMessage } from '../composables/useToasts';
import { makeRequest } from '../ui/makeRequest';
import PerformanceSetup from './code-quality/PerformanceSetup.vue';
import RegressionCheck from './regression/RegressionCheck.vue';
import TestsView from './regression/TestsView.vue';
import ReleaseGate from './release/ReleaseGate.vue';
import RuleManager from './code-quality/RuleManager.vue';
import SourcePreview from './code-quality/SourcePreview.vue';
import DirectoryExclusionTree from './code-quality/DirectoryExclusionTree.vue';
import LiveCheckChoice, { type LiveChoice } from './code-quality/LiveCheckChoice.vue';
import LiveAuthModal, { type LiveAuthRequest } from './code-quality/LiveAuthModal.vue';
import LiveChecksReport from './code-quality/LiveChecksReport.vue';
import BusinessRuleReviews from './code-quality/BusinessRuleReviews.vue';
import { useUrlTab } from '../composables/useUrlTab';
import { useModules } from '../composables/useModules';
import { QUALITY_PANELS } from '../utils/modules';
import ModuleOff from './ModuleOff.vue';
import { useProjectScope } from '../composables/useProjectScope';
import type { UploadedFile } from '../types';
import { mayOperate, openLegacyGateLink } from '../utils/releaseGate';
import { captureHtml, documentHtml, downloadHtml } from '../utils/exportRenderedHtml';
import { commitSubject } from '../utils/chatRevisions';
import { assessmentRevisions, isWorkingTreeRevision, revisionKey, type ProjectRevision } from '../code-quality/projectRevisions';
import { liveDifferences, producerDifferences, withoutRunLocation, type ProducerRow } from '../code-quality/reportEquivalence';
import { confirmationLabel, confirmationTone, type Confirmation, type LiveReport } from '../code-quality/liveReport';

const props = defineProps<{ files: UploadedFile[]; roles: { project_id: string; role: string }[] }>();
const emit = defineEmits<{ openKnowledgeBase: []; revisionRemoved: []; askAgent: [prompt: string] }>();

const categories = [
  { id: 'security', label: 'Security' },
  { id: 'clean_code', label: 'Architecture and design' },
  { id: 'maintainability', label: 'Maintainability' },
  { id: 'reliability', label: 'Reliability' },
  { id: 'performance', label: 'Performance' },
  // Scored only from their own non-source evidence; unassessed with a reason when there is none.
  { id: 'process', label: 'Process' },
  { id: 'testing', label: 'Testing' },
  { id: 'documentation', label: 'Documentation' },
  { id: 'localization', label: 'Localization' },
  { id: 'accessibility', label: 'Accessibility' },
] as const;
type CategoryId = typeof categories[number]['id'];
type AiOpinion = { assessed: boolean; score: number | null; reason: string; evidence_ids: string[] };
type CategoryScore = { assessed: boolean; applicable?: boolean; score: number | null; reason: string; evidence_ids: string[]; score_method?: string; metric_schema?: string; rubric_version?: string; assessment_status?: 'scored' | 'provisional' | 'unavailable'; confidence?: 'high' | 'medium' | 'low'; confidence_reasons?: string[]; finding_count?: number; deterministic_evidence_ids?: string[]; ai_opinion?: AiOpinion };
type FlowTrace = { nodes: Array<{ symbol: string; file: string; start_line: number; end_line: number }>; edges: Array<{ type: string; from: string; to: string; file: string; line: number }> };
type PhpDesignSignals = { status: 'complete' | 'partial' | 'unavailable'; revision_id: string; analyzer_version: string; languages: string[]; principles_with_static_signals: string[]; principles_requiring_semantic_evidence: string[]; chunk_count: number; class_count: number; method_count: number; signal_count: number; signals_truncated: boolean; limits?: Record<string, number>; reason: string };
// Installed framework version against the range its plugin is verified for (spec framework-version-support, rule 11).
type FrameworkVersion = { framework: string; package: string; installed: string | null; source: 'lockfile' | 'constraint' | 'unknown'; supported: string | null; verified: boolean };
type AssessmentEvidence = { evidence_id: string; kind?: 'finding' | 'coverage' | 'semantic_trace' | 'semantic_context' | 'architectural_signal' | 'runtime_measurement'; category: CategoryId | 'business_rule'; rule: string; file: string | null; line: number | null; message: string; trace?: FlowTrace };
// Budgeted per-category model reviews (assessment plan Phase 4): findings are kept only with verified citations.
type ReviewTraceRow = { tool: string; arguments: Record<string, unknown>; ok: boolean; error?: string | null; result_bytes: number; truncated: boolean; ranges_returned: number };
type CategoryReview = { category: string; status: 'complete' | 'partial' | 'unavailable'; reason: string | null; summary: string | null;
  budget: { max_tool_calls: number; max_tokens: number; max_seconds: number };
  usage: { tool_calls: number; total_tokens: number; estimated: boolean; seconds: number };
  trace: ReviewTraceRow[]; accepted_findings: number; rejected_citations: number };
type CategoryReviews = { status: 'complete' | 'partial' | 'disabled' | 'unavailable'; version: string; reason?: string; model?: string;
  config: { max_tool_calls: number; max_tokens: number; max_seconds: number; global_max_tokens: number; parallel: number; tools: string[] };
  categories: Record<string, CategoryReview>; total_tokens?: number; seconds?: number };
type BusinessRuleSnapshot = { rule_id: string; version: number; title: string; statement: string; category: string; source?: 'outline'; collection_id?: string; updated_at?: string; content_hash?: string };
type BusinessRuleReview = { rule_id: string; version: number; status: 'supported' | 'concern' | 'unknown'; reason: string; evidence_ids: string[] };
type TokenUsage = { prompt_tokens: number | null; completion_tokens: number | null; total_tokens: number; estimated: boolean; source: 'provider' | 'estimate'; batch_count?: number; summarized_evidence_count?: number; unscored_evidence_count?: number };
type Report = {
  report_id: string; project_id: string; revision_id: string; commit_sha: string | null; created_at: string;
  overall_score: number | null; overall_basis?: { included: CategoryId[]; not_applicable: CategoryId[] }; categories: Record<CategoryId, CategoryScore>; weights: Record<CategoryId, number>; shadow_scoring?: { version: string; status: string; categories: Record<CategoryId, CategoryScore> };
  coverage: { files: number; scanned_files: number; skipped_files: number; excluded_files?: number; user_excluded_files?: number; user_exclusion_patterns?: string[]; scanned_bytes: number; languages: Record<string, number>; unsupported_extensions: Record<string, number>; producers?: ProducerRow[]; unavailable_rules?: Array<{ language: string; rule: string; missing_field: string }>; analyzer_failures: Array<{ name: string; reason: string }>; categories: Record<CategoryId, { supported: boolean; status?: 'covered' | 'partial' | 'unavailable'; evidence_count: number; reason?: string | null }>; analyzers: Array<{ name: string; version: string; rules_version?: string; languages: string[]; categories: string[]; status?: string; server_version?: string; server_edition?: string; scanned_files?: number; skipped_files?: number; finding_count?: number; reason?: string | null; unresolved?: string[]; framework_versions?: FrameworkVersion[] }>; external_analyzers?: { sonarqube?: { status: string; version?: string; server_version?: string; server_edition?: string; scanned_files?: number; skipped_files?: number; finding_count?: number; reason?: string | null } }; business_rule_review?: { status: string; reason?: string | null; collection_id?: string | null; document_count?: number; imported_count?: number; omitted_count?: number; oversized_count?: number; limit_exceeded?: boolean; synchronized_at?: string | null }; semantic_context?: { status: 'available' | 'available_no_matches' | 'unavailable'; revision_id: string; retriever_version: string; query_count: number; business_rule_query_count?: number; omitted_business_rule_ids?: string[]; evidence_count: number; failure_code?: string | null; diagnostic_detail?: string | null; searched_collection_count?: number; candidate_count?: number; rejected_revision_count?: number; rejected_source_count?: number; category_search?: Partial<Record<CategoryId, { attempted_queries: number; candidate_count: number; accepted_count: number; rejected_revision_count: number; rejected_source_count: number }>>; reason?: string | null }; category_review_context?: { status: 'available' | 'partial' | 'unavailable' | 'not_needed'; source: string | null; excerpt_count: number; categories: Record<CategoryId, number>; scanned_files: number; scanned_bytes: number; reason: string }; semantic_flow_tracing?: { status: 'complete' | 'partial' | 'unavailable'; revision_id: string; tracer_version: string; languages?: string[]; flow_types: string[]; node_count: number; edge_count: number; trace_count: number; unresolved_edge_count: number; unresolved_edges?: Array<{ source_symbol: string; file: string; line: number; target_symbol: string | null; reason: string; count: number }>; limits_reached?: string[]; reason: string }; php_design_signals?: PhpDesignSignals };
  token_usage?: TokenUsage | null;
  category_reviews?: CategoryReviews;
  custom_rules?: Array<{ rule_id: string; title: string; content_hash: string; yaml: string }>;
  findings: Array<{ evidence_id: string; category: CategoryId; rule: string; file: string; line: number; message: string; severity?: string; tool?: string; tool_version?: string; fix_diff?: string; fingerprint?: string;
    /** Set when live checks tested this static finding (live-target-evidence spec clauses 26-30). */
    confirmation?: Confirmation }>;
  evidence: AssessmentEvidence[];
  business_rules?: BusinessRuleSnapshot[];
  business_rule_reviews?: BusinessRuleReview[];
  false_positives?: { suppressed: SuppressedFinding[] };
  rubric_version: string; scoring_parameters?: { temperature: number; top_p: number }; model: string; provider: string;
  // Present only when the assessment ran live checks against a target (live-target-evidence spec clause 39).
  live?: LiveReport;
};
type FalsePositiveMark = { mark_id: string; scope: 'project' | 'global'; project_id: string | null; rule: string; category: string; file?: string | null; line?: number | null; message?: string | null; reason: string; updated_at?: string };
type SuppressedFinding = { evidence_id: string; category: CategoryId; rule: string; file?: string; line?: number; message: string; false_positive: { mark_id: string; scope: 'project' | 'global'; reason: string } };
type ReportFinding = Report['findings'][number];
type ReportEvidenceRow = { key: string; evidenceId: string; evidence: AssessmentEvidence | null; finding: ReportFinding | null };
type HistoryRow = Pick<Report, 'report_id' | 'project_id' | 'revision_id' | 'commit_sha' | 'created_at' | 'overall_score' | 'categories' | 'weights' | 'rubric_version' | 'scoring_parameters' | 'model' | 'provider' | 'token_usage'> & { coverage: number; languages: Record<string, number> };

const registeredRevisions = ref<ProjectRevision[]>([]);
const projects = computed(() => assessmentRevisions(props.files, registeredRevisions.value));
type QualityTab = typeof QUALITY_PANELS[number];
const modules = useModules();
type ReportSection = 'diagnostics' | 'plan' | 'findings' | 'live';
// The sections of one report, as tabs under the scores; kept in the URL (?section=) so a reload or a shared link opens the same one.
const reportSection = useUrlTab<ReportSection>({ values: ['diagnostics', 'plan', 'findings', 'live'], fallback: 'findings', queryKey: 'section' });
// Gate links posted before the release gate had its own tab named `panel=regression`; open them on the gate tab.
openLegacyGateLink();
const activeTab = useUrlTab<QualityTab>({ values: QUALITY_PANELS, fallback: () => modules.first(QUALITY_PANELS, 'code-quality') });
const visibleTabs = computed(() => qualityTabs.filter((tab) => modules.shown(`code-quality/${tab.id}`)));
// This page also holds the regression check, the tests and the release gate, which run without the assessment.
const assessmentOn = computed(() => modules.on('code-quality'));
const panelOff = computed(() => modules.stopped(`code-quality/${activeTab.value}`).length > 0);
// The check a link on the Regression check tab opens on the Tests tab; opening Tests any other way shows the newest one.
const testsCheckId = ref('');
const openTests = (checkId: string) => { testsCheckId.value = checkId; activeTab.value = 'tests'; };
watch(activeTab, (tab) => { if (tab !== 'tests') testsCheckId.value = ''; });
const selectedRevision = ref('');
// The header switcher picks the project; this page lists that project's revisions.
const scope = useProjectScope();
const scopedProjects = computed(() => scope.projectId.value
  ? projects.value.filter((project) => project.project_id === scope.projectId.value)
  : projects.value);
const newestAssessable = (list: ProjectRevision[]) =>
  list.find((project) => !isWorkingTreeRevision(project) && project.state !== 'not_indexed')
  ?? list.find((project) => !isWorkingTreeRevision(project)) ?? list[0];
const preferredRevisionKey = () => {
  const list = scopedProjects.value;
  if (!list.length) return '';
  if (scope.revision.value !== 'latest') {
    const pinned = list.find((project) => project.revision_id === scope.revision.value);
    if (pinned) return revisionKey(pinned);
  }
  const first = newestAssessable(list);
  return first ? revisionKey(first) : '';
};
let syncingFromScope = false;
const applyScope = (force: boolean) => {
  const inScope = scopedProjects.value.some((project) => revisionKey(project) === selectedRevision.value);
  if (!force && inScope) return;
  const next = preferredRevisionKey();
  if (next === selectedRevision.value) return;
  syncingFromScope = true;
  selectedRevision.value = next;
  void nextTick(() => { syncingFromScope = false; });
};
let keepLocalPick = false;
watch(() => [scope.projectId.value, scope.revision.value] as const, () => {
  if (keepLocalPick) { keepLocalPick = false; return; }
  applyScope(true);
});
// Picking a revision here becomes the app-wide choice; the newest one stays "latest".
watch(selectedRevision, (key) => {
  if (syncingFromScope || !key) return;
  const picked = projects.value.find((project) => revisionKey(project) === key);
  if (!picked) return;
  const isNewest = newestAssessable(projects.value.filter((project) => project.project_id === picked.project_id)) === picked;
  const nextRevision = isNewest || !picked.revision_id ? 'latest' : picked.revision_id;
  // Keep this exact pick (e.g. an upload not indexed yet) rather than snapping to the newest revision.
  if (picked.project_id !== scope.projectId.value || nextRevision !== scope.revision.value) keepLocalPick = true;
  scope.select(picked.project_id, nextRevision);
});
const equalWeights = () => Object.fromEntries(categories.map((item) => [item.id, 100 / categories.length])) as Record<CategoryId, number>;
const weights = ref<Record<CategoryId, number>>(equalWeights());
const savedWeights = ref<Record<CategoryId, number>>(equalWeights());
const history = ref<HistoryRow[]>([]);
const selectedReportId = ref('');
const leftCompareId = ref('');
const rightCompareId = ref('');
const currentReport = ref<Report | null>(null);
const selectedSource = ref<{ file: string; line: number } | null>(null);
const selectedEvidenceId = ref<string | null>(null);
const compareReports = ref<[Report | null, Report | null]>([null, null]);
const loadingProjects = ref(true);
const loadingHistory = ref(false);
const loadingReport = ref(false);
const loadingExclusions = ref(false);
const exclusionSettingsUnavailable = ref(false);
const savingExclusions = ref(false);
const exclusionPatterns = ref<string[]>([]);
const savedExclusionPatterns = ref<string[]>([]);
const exclusionMessage = toastMessage('success');
const sourceDirectories = ref<string[]>([]);
const sourceWrapper = ref('');
const loadingSourceDirectories = ref(false);
const sourceDirectoryError = ref('');
const customExclusionInput = ref('');
const assessing = ref(false);
const checkingIndex = ref(false);
const indexReadiness = ref<{ ready: boolean; reason: string } | null>(null);
let indexCheckRequest = 0;
const savingWeights = ref(false);
const deletingReportId = ref('');
const deleteTarget = ref<HistoryRow | null>(null);
const deleteReportError = ref('');
const revisionDeleteTarget = ref<ProjectRevision | null>(null);
const deletingRevision = ref(false);
const revisionDeleteError = ref('');
const error = ref('');
const preferenceMessage = toastMessage('success');
const recoveryAction = ref<'projects' | 'history' | 'report' | 'comparison' | 'weights' | 'exclusions' | 'saveExclusions' | 'assessment'>('projects');
let historyRequest = 0;
let reportRequest = 0;
let exclusionsRequest = 0;

const selectedProject = computed(() => projects.value.find((item) => revisionKey(item) === selectedRevision.value) || null);
// Reports saved before the ten-category rubric hold only the five source categories.
const reportCategories = computed(() => categories.filter((item) => currentReport.value?.categories?.[item.id]));
const totalWeight = computed(() => categories.reduce((total, item) => total + Number(weights.value[item.id] || 0), 0));
const weightsChanged = computed(() => categories.some((item) => Number(weights.value[item.id]) !== savedWeights.value[item.id]));
const parsedExclusionPatterns = computed(() => [...new Set(exclusionPatterns.value.map((item) => item.trim()).filter(Boolean))].sort());
const exclusionsChanged = computed(() => JSON.stringify(parsedExclusionPatterns.value) !== JSON.stringify([...savedExclusionPatterns.value].sort()));
const unassessedCategories = computed(() => categories
  .filter((item) => currentReport.value?.categories?.[item.id]?.assessed !== true && currentReport.value?.categories?.[item.id]?.applicable !== false)
  .map((item) => item.label));
// Categories with nothing to assess (no translations or templates) are left out of the overall score, not failed.
const notApplicableCategories = computed(() => categories
  .filter((item) => currentReport.value?.categories?.[item.id]?.applicable === false)
  .map((item) => item.label));
const compareIsEquivalent = computed(() => {
  const [left, right] = compareReports.value;
  if (!left || !right) return true;
  const analyzer = (report: Report) => report.coverage.analyzers.map((item) => `${item.name}:${item.version}:${item.rules_version || ''}`).sort();
  // Different review models, budgets or tool sets make scores non-equivalent (review spec clause 12).
  const review = (report: Report) => {
    const reviews = report.category_reviews;
    return reviews && reviews.status !== 'disabled' ? { model: reviews.model, config: reviews.config } : null;
  };
  return left.rubric_version === right.rubric_version
    && JSON.stringify(review(left)) === JSON.stringify(review(right))
    && left.categories.clean_code?.score_method === right.categories.clean_code?.score_method
    && left.categories.clean_code?.metric_schema === right.categories.clean_code?.metric_schema
    && left.categories.clean_code?.rubric_version === right.categories.clean_code?.rubric_version
    && left.model === right.model
    && left.provider === right.provider
    && JSON.stringify(left.scoring_parameters || null) === JSON.stringify(right.scoring_parameters || null)
    && JSON.stringify(analyzer(left)) === JSON.stringify(analyzer(right))
    && JSON.stringify((left.custom_rules || []).map((rule) => rule.content_hash).sort()) === JSON.stringify((right.custom_rules || []).map((rule) => rule.content_hash).sort())
    && JSON.stringify((left.business_rules || []).map((rule) => `${rule.rule_id}:${rule.version}:${rule.title}:${rule.statement}:${rule.category}`).sort())
      === JSON.stringify((right.business_rules || []).map((rule) => `${rule.rule_id}:${rule.version}:${rule.title}:${rule.statement}:${rule.category}`).sort())
    // Where a producer or analyzer ran is not a scoring input (language-fact-producers spec rule 15).
    && JSON.stringify(withoutRunLocation(left.coverage)) === JSON.stringify(withoutRunLocation(right.coverage))
    && JSON.stringify(left.weights) === JSON.stringify(right.weights)
    // Live evidence depends on the target and its settings (live-target-evidence spec clause 43).
    && liveDifferences(left.live, right.live).length === 0;
});
// Categories whose producer set or tiers differ for any language, with what differs (spec rule 41).
const categoryProducerChanges = computed<Record<string, string>>(() => {
  const [left, right] = compareReports.value;
  if (!left || !right) return {};
  return producerDifferences(left.coverage.producers, right.coverage.producers);
});
const findingChanges = computed(() => {
  const [left, right] = compareReports.value;
  if (!left || !right) return { added: [], removed: [] };
  const leftIds = new Set(left.findings.map((item) => item.evidence_id));
  const rightIds = new Set(right.findings.map((item) => item.evidence_id));
  return {
    added: right.findings.filter((item) => !leftIds.has(item.evidence_id)),
    removed: left.findings.filter((item) => !rightIds.has(item.evidence_id)),
  };
});
const visibleEvidence = computed(() => {
  const report = currentReport.value;
  if (!report) return [];
  const findingsById = new Set(report.findings.map((finding) => finding.evidence_id));
  return report.evidence.filter((item) => item.kind !== 'coverage'
    && (item.kind !== 'semantic_context' || findingsById.has(item.evidence_id)));
});
const cleanCodeReviewWithoutFinding = computed(() => {
  const report = currentReport.value;
  if (!report?.categories.clean_code.assessed) return false;
  const citedEvidence = new Set(report.categories.clean_code.evidence_ids);
  const reviewedContext = report.evidence.some((item) => item.kind === 'semantic_context'
    && item.category === 'clean_code' && citedEvidence.has(item.evidence_id));
  const hasCleanCodeFinding = report.findings.some((item) => item.category === 'clean_code');
  return reviewedContext && !hasCleanCodeFinding;
});
const reportEvidenceRows = computed<ReportEvidenceRow[]>(() => {
  const report = currentReport.value;
  if (!report) return [];
  // Older reports can repeat an evidence id (two routes to one handler): pair them in order, and give each row
  // its own key, or the list keeps a stale row on screen when the filter changes.
  const findingsById = new Map<string, Report['findings']>();
  for (const finding of report.findings) findingsById.set(finding.evidence_id, [...(findingsById.get(finding.evidence_id) || []), finding]);
  const seen = new Map<string, number>();
  const rows = visibleEvidence.value.map((evidence): ReportEvidenceRow => {
    const id = evidence.evidence_id;
    const nth = seen.get(id) || 0;
    seen.set(id, nth + 1);
    return { key: nth ? `${id}-${nth + 1}` : id, evidenceId: id, evidence, finding: findingsById.get(id)?.[nth] || null };
  });
  const includedIds = new Set(seen.keys());
  for (const finding of report.findings) {
    if (!includedIds.has(finding.evidence_id)) {
      rows.push({ key: finding.evidence_id, evidenceId: finding.evidence_id, evidence: null, finding });
    }
  }
  return rows;
});

const categoryLabel = (category: CategoryId | 'business_rule') => category === 'business_rule'
  ? 'Business rule'
  : categories.find((item) => item.id === category)?.label || 'Assessment';
const confidenceLabel = (category: CategoryScore) => category.confidence ? `${category.confidence} confidence` : 'confidence unavailable';
const ruleLabel = (rule: string) => {
  const known: Record<string, string> = {
    'large-file': 'Large file',
    'long-lines': 'Long lines',
    'builtin-dynamic-code-execution': 'Dynamic code execution',
    'ai-clean-code-review': 'AI Clean Code review',
  };
  return known[rule] || rule.replace(/^(builtin-|custom-)/, '').replace(/[-_]+/g, ' ')
    .replace(/\b\w/g, (letter) => letter.toUpperCase()) || 'Code evidence';
};
const findingSummary = (finding: Report['findings'][number]) => {
  const lineCount = finding.message.match(/\b(\d+)\s+lines?\b/i)?.[1];
  if (finding.rule === 'ai-clean-code-review') {
    return { title: 'AI Clean Code observation', detail: finding.message };
  }
  if (finding.rule === 'large-file') {
    const count = lineCount ? Number(lineCount).toLocaleString() : 'many';
    return { title: `Large file · ${count} lines`, detail: 'Review whether this file has distinct responsibilities that would be clearer as separate modules.' };
  }
  if (finding.rule === 'long-lines') {
    return { title: 'Several unusually long lines', detail: 'More than ten lines exceed 160 characters, which can make code harder to scan.' };
  }
  if (finding.rule === 'builtin-dynamic-code-execution') {
    return { title: 'Dynamic code execution needs review', detail: 'Check whether executable input can come from an untrusted source and whether a safer alternative is available.' };
  }
  return { title: finding.message.replace(/[.!?]+$/, ''), detail: finding.message };
};
const evidenceLabel = (evidenceId: string, index: number) => {
  const item = currentReport.value?.evidence.find((evidence) => evidence.evidence_id === evidenceId);
  if (!item) return `Assessment evidence ${index + 1}`;
  const category = categoryLabel(item.category);
  if (!item.kind || item.kind === 'finding') return `${category} · ${ruleLabel(item.rule)} · ${index + 1}`;
  if (item.kind === 'coverage') return `${category} · Analyzer coverage · ${index + 1}`;
  if (item.kind === 'semantic_trace') return `${category} · Source flow trace · ${index + 1}`;
  return `${category} · Retrieved code context · ${index + 1}`;
};
const openFindingSource = (file: string, line: number | null | undefined, evidenceId?: string) => {
  if (evidenceId) reportSection.value = 'findings';
  selectedSource.value = { file, line: line && line > 0 ? line : 1 };
  selectedEvidenceId.value = evidenceId && currentReport.value?.evidence.some((item) => item.evidence_id === evidenceId)
    ? evidenceId : null;
  if (selectedEvidenceId.value) {
    void nextTick(() => document.getElementById(selectedEvidenceId.value || '')?.scrollIntoView({
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
      block: 'center',
    }));
  }
};
const closeSourcePreview = () => {
  selectedSource.value = null;
  selectedEvidenceId.value = null;
};

const readError = async (response: Response, fallback: string) => {
  const body = await response.json().catch(() => ({}));
  return body.detail || body.error || fallback;
};

const removeRevision = async () => {
  const target = revisionDeleteTarget.value;
  if (!target?.revision_id || deletingRevision.value) return;
  deletingRevision.value = true;
  revisionDeleteError.value = '';
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(target.project_id)}/revisions/${encodeURIComponent(target.revision_id)}`, { method: 'DELETE' });
    if (!response.ok) throw new Error(await readError(response, 'Revision could not be removed.'));
    revisionDeleteTarget.value = null;
    registeredRevisions.value = registeredRevisions.value.filter(item => item.revision_id !== target.revision_id);
    currentReport.value = null;
    history.value = [];
    emit('revisionRemoved');
    await loadProjectsAndPreferences();
  } catch (cause: any) {
    revisionDeleteError.value = cause?.message || 'Revision could not be removed.';
  } finally {
    deletingRevision.value = false;
  }
};

const loadProjectsAndPreferences = async () => {
  loadingProjects.value = true;
  error.value = '';
  try {
    const [projectResponse, preferenceResponse] = await Promise.all([
      makeRequest('/api/code-quality/projects'), assessmentOn.value ? makeRequest('/api/code-quality/preferences') : null,
    ]);
    if (!projectResponse.ok) throw new Error(await readError(projectResponse, 'Indexed projects are unavailable.'));
    registeredRevisions.value = (await projectResponse.json()).projects || [];
    if (preferenceResponse && !preferenceResponse.ok) throw new Error(await readError(preferenceResponse, 'Assessment preferences are unavailable.'));
    const preference = await preferenceResponse?.json();
    if (preference?.weights) { weights.value = preference.weights; savedWeights.value = { ...preference.weights }; }
    applyScope(false);
  } catch (cause: any) {
    recoveryAction.value = 'projects';
    error.value = cause?.message || 'Code quality assessment is unavailable.';
  } finally {
    loadingProjects.value = false;
  }
};

const loadProjectExclusions = async (projectId = selectedProject.value?.project_id) => {
  const requestId = ++exclusionsRequest;
  exclusionMessage.value = '';
  exclusionSettingsUnavailable.value = false;
  if (!projectId || !assessmentOn.value) {
    exclusionPatterns.value = [];
    savedExclusionPatterns.value = [];
    loadingExclusions.value = false;
    return;
  }
  loadingExclusions.value = true;
  error.value = '';
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(projectId)}/exclusions`);
    if (!response.ok) throw new Error(await readError(response, 'Project assessment exclusions could not be loaded.'));
    const result = await response.json();
    if (requestId !== exclusionsRequest) return;
    const patterns = Array.isArray(result.patterns) ? result.patterns.filter((item: unknown): item is string => typeof item === 'string') : [];
    savedExclusionPatterns.value = patterns;
    exclusionPatterns.value = patterns;
  } catch (cause: any) {
    if (requestId === exclusionsRequest) {
      exclusionSettingsUnavailable.value = true;
      recoveryAction.value = 'exclusions';
      error.value = cause?.message || 'Project assessment exclusions could not be loaded.';
    }
  } finally {
    if (requestId === exclusionsRequest) loadingExclusions.value = false;
  }
};

let sourceDirectoriesRequest = 0;
const loadSourceDirectories = async () => {
  const project = selectedProject.value;
  const requestId = ++sourceDirectoriesRequest;
  sourceDirectoryError.value = '';
  if (!project?.revision_id || project.state !== 'ready' || !assessmentOn.value) {
    sourceDirectories.value = [];
    sourceWrapper.value = '';
    loadingSourceDirectories.value = false;
    return;
  }
  loadingSourceDirectories.value = true;
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project.project_id)}/revisions/${encodeURIComponent(project.revision_id)}/directories`);
    if (!response.ok) throw new Error(await readError(response, 'Project folders could not be loaded.'));
    const result = await response.json();
    if (requestId !== sourceDirectoriesRequest) return;
    sourceWrapper.value = typeof result.wrapper === 'string' ? result.wrapper : '';
    sourceDirectories.value = Array.isArray(result.directories)
      ? result.directories.filter((item: unknown): item is string => typeof item === 'string') : [];
  } catch (cause: any) {
    if (requestId === sourceDirectoriesRequest) {
      sourceDirectoryError.value = cause?.message || 'Project folders could not be loaded.';
      sourceDirectories.value = [];
      sourceWrapper.value = '';
    }
  } finally {
    if (requestId === sourceDirectoriesRequest) loadingSourceDirectories.value = false;
  }
};

const toggleFolderExclusion = (value: { path: string; fullPath: string; excluded: boolean }) => {
  const folderPattern = `${value.path}/**`;
  if (value.excluded) {
    if (!exclusionPatterns.value.includes(folderPattern)) exclusionPatterns.value = [...exclusionPatterns.value, folderPattern];
    return;
  }
  // Patterns may name the folder with or without the archive's wrapper folder.
  const names = [value.path, value.fullPath];
  exclusionPatterns.value = exclusionPatterns.value.filter((pattern) =>
    !names.some((name) => pattern === `${name}/**` || pattern === name || pattern.startsWith(`${name}/`)));
};

const addCustomExclusion = () => {
  const pattern = customExclusionInput.value.trim();
  if (!pattern || exclusionPatterns.value.includes(pattern)) return;
  exclusionPatterns.value = [...exclusionPatterns.value, pattern];
  customExclusionInput.value = '';
};

const saveProjectExclusions = async (): Promise<boolean> => {
  const projectId = selectedProject.value?.project_id;
  if (!projectId || savingExclusions.value) return false;
  const patterns = parsedExclusionPatterns.value;
  savingExclusions.value = true;
  exclusionMessage.value = '';
  error.value = '';
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(projectId)}/exclusions`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patterns }),
    });
    if (!response.ok) throw new Error(await readError(response, 'Project assessment exclusions could not be saved.'));
    const result = await response.json();
    if (selectedProject.value?.project_id !== projectId) return false;
    savedExclusionPatterns.value = result.patterns || [];
    exclusionPatterns.value = savedExclusionPatterns.value;
    exclusionMessage.value = 'Exclusions saved for this project.';
    return true;
  } catch (cause: any) {
    recoveryAction.value = 'saveExclusions';
    error.value = cause?.message || 'Project assessment exclusions could not be saved.';
    return false;
  } finally {
    savingExclusions.value = false;
  }
};

// ---- AI suggestions: a fix for one piece of evidence, and an improvement plan for the report -------------------------------------
// Both are started by a developer with a button and only advise; nothing is applied. They run on the server and are saved with the
// report, so they are still there after leaving this page.
type AiFix = { summary: string; fix: string; patch: string | null; steps: string[]; risks: string[]; tests: string[]; confidence: 'high' | 'medium' | 'low' };
type AiPlanTask = { title: string; why: string; category: CategoryId | null; evidence_ids: string[]; effort: 'S' | 'M' | 'L'; impact: 'high' | 'medium' | 'low' };
type AiPlan = { summary: string; phases: Array<{ name: string; goal: string; tasks: AiPlanTask[] }>; risks: string[] };
type AiOutput = { output_id: string; kind: 'fix' | 'plan'; evidence_id: string | null; content: any; model: string; provider: string; created_at: string };
type AiPending = { run_id: string; kind: 'fix' | 'plan'; evidence_id: string | null; error?: string };
const aiOutputs = ref<AiOutput[]>([]);
const aiRunning = ref<AiPending[]>([]);
const aiFailed = ref<AiPending[]>([]);
const aiError = ref('');
let aiPoll: ReturnType<typeof setTimeout> | null = null;
const aiPath = () => `/api/code-quality/projects/${encodeURIComponent(currentReport.value?.project_id || '')}/reports/${encodeURIComponent(currentReport.value?.report_id || '')}/suggestions`;
const stopAiPoll = () => { if (aiPoll) clearTimeout(aiPoll); aiPoll = null; };
const loadAiOutputs = async () => {
  stopAiPoll();
  const reportId = currentReport.value?.report_id;
  if (!reportId) { aiOutputs.value = []; aiRunning.value = []; aiFailed.value = []; return; }
  try {
    const response = await makeRequest(aiPath());
    if (!response.ok || currentReport.value?.report_id !== reportId) return;
    const data = await response.json();
    aiOutputs.value = data.outputs || []; aiRunning.value = data.running || []; aiFailed.value = data.failed || [];
    if (aiRunning.value.length) aiPoll = setTimeout(() => void loadAiOutputs(), 2500);
  } catch { /* suggestions are optional */ }
};
watch(() => currentReport.value?.report_id, () => { aiError.value = ''; void loadAiOutputs(); }, { immediate: true });
onUnmounted(stopAiPoll);
const startAi = async (kind: 'fix' | 'plan', evidenceId?: string) => {
  aiError.value = '';
  try {
    const response = await makeRequest(aiPath(), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind, evidence_id: evidenceId }),
    });
    if (!response.ok) throw new Error(await readError(response, 'The AI suggestion could not be started.'));
    await loadAiOutputs();
  } catch (cause: any) { aiError.value = cause?.message || 'The AI suggestion could not be started.'; }
};
const aiFixFor = (evidenceId: string): AiFix | null =>
  (aiOutputs.value.find((item) => item.kind === 'fix' && item.evidence_id === evidenceId)?.content as AiFix) || null;
const aiFixRunning = (evidenceId: string) => aiRunning.value.some((item) => item.kind === 'fix' && item.evidence_id === evidenceId);
const aiFixFailure = (evidenceId: string) => aiFailed.value.find((item) => item.kind === 'fix' && item.evidence_id === evidenceId)?.error || '';
const aiPlan = computed<AiPlan | null>(() => (aiOutputs.value.find((item) => item.kind === 'plan')?.content as AiPlan) || null);
const aiPlanRunning = computed(() => aiRunning.value.some((item) => item.kind === 'plan'));
const aiPlanFailure = computed(() => aiFailed.value.find((item) => item.kind === 'plan')?.error || '');
const aiModelOf = (kind: 'fix' | 'plan', evidenceId?: string) => {
  const item = aiOutputs.value.find((row) => row.kind === kind && (kind === 'plan' || row.evidence_id === evidenceId));
  return item ? `${item.model}` : '';
};
const planMarkdown = (plan: AiPlan) => [
  `# Improvement plan`, '', plan.summary, '',
  ...plan.phases.flatMap((phase) => [`## ${phase.name}`, phase.goal, '', ...phase.tasks.map((task) =>
    `- [ ] **${task.title}** (effort ${task.effort}, impact ${task.impact}${task.category ? `, ${categoryLabel(task.category)}` : ''}) — ${task.why}`), '']),
  ...(plan.risks.length ? ['## Risks', ...plan.risks.map((risk) => `- ${risk}`)] : []),
].join('\n');
const planCopied = ref(false);
// A plan made before the latest false-positive mark still lists what that mark has since ruled out.
const planIsStale = computed(() => {
  const made = aiOutputs.value.find((item) => item.kind === 'plan')?.created_at;
  return Boolean(made && falsePositiveMarks.value.some((mark) => mark.updated_at && mark.updated_at > made));
});
const copyPlan = async (plan: AiPlan) => {
  try { await navigator.clipboard.writeText(planMarkdown(plan)); planCopied.value = true; setTimeout(() => { planCopied.value = false; }, 1800); }
  catch { aiError.value = 'Clipboard access is unavailable. Select the plan text and copy it manually.'; }
};
// The agent's tools only read the project, so these prompts ask for a reviewed diff, never a write.
const fixRequest = (what: string, finding: { rule: string; file: string; line: number; message: string }, suggestion: string) =>
  `Prepare ${what} for \`${finding.file}\` near line ${finding.line} (rule ${finding.rule}: ${finding.message}).\n\n`
  + 'How to answer:\n'
  + `- Read \`${finding.file}\` yourself with the code tools (in consecutive windows if it is long) and read any file you need to move code into or update callers. Do not ask me to paste code; the suggestion below was written from a short excerpt, so check it against the real file.\n`
  + '- Reply with the change as one unified diff per file in a ```diff block, plus a two-line summary. You cannot write files, so I will apply the diff myself.\n'
  + '- Do not ask for confirmation first; if something is genuinely ambiguous, state the assumption you made and go on.\n\n'
  + suggestion;
const askAgentToApplyAiFix = (finding: ReportFinding, fix: AiFix) => {
  emit('askAgent', fixRequest('the suggested fix', finding, `Suggested fix:\n${fix.fix}\n\n${fix.patch ? `\`\`\`diff\n${fix.patch}\n\`\`\`` : ''}`));
};
const jumpToEvidence = (evidenceId: string) => { reportSection.value = 'findings'; findingFilter.value = 'all'; void nextTick(() => document.getElementById(evidenceId)?.scrollIntoView({ block: 'center' })); };

// ---- False positives: a reviewer's reason is remembered and applied to later assessments ----------------------------------
const falsePositiveMarks = ref<FalsePositiveMark[]>([]);
const fpDraft = ref<{ evidenceId: string; reason: string; scope: 'project' | 'global' } | null>(null);
const fpSaving = ref(false);
const fpError = ref('');
const fpPath = (suffix = '') => `/api/code-quality/projects/${encodeURIComponent(selectedProject.value?.project_id || '')}/false-positives${suffix}`;
const loadFalsePositives = async () => {
  falsePositiveMarks.value = [];
  if (!selectedProject.value || !assessmentOn.value) return;
  try {
    const response = await makeRequest(fpPath());
    if (response.ok) falsePositiveMarks.value = (await response.json()).marks || [];
  } catch { /* marks are optional context */ }
};
const markFor = (finding: ReportFinding | null) =>
  finding ? falsePositiveMarks.value.find((mark) => mark.rule === finding.rule && mark.category === finding.category) || null : null;
const openFalsePositive = (row: ReportEvidenceRow) => { fpError.value = ''; fpDraft.value = { evidenceId: row.evidenceId, reason: '', scope: 'project' }; };
const saveFalsePositive = async (finding: ReportFinding) => {
  if (!fpDraft.value || fpSaving.value) return;
  fpSaving.value = true; fpError.value = '';
  try {
    const response = await makeRequest(fpPath(), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rule: finding.rule, category: finding.category, file: finding.file, line: finding.line, message: finding.message,
        reason: fpDraft.value.reason, scope: fpDraft.value.scope }),
    });
    if (!response.ok) throw new Error(await readError(response, 'The false positive could not be saved.'));
    fpDraft.value = null;
    await loadFalsePositives();
  } catch (cause: any) { fpError.value = cause?.message || 'The false positive could not be saved.'; }
  finally { fpSaving.value = false; }
};
const removeFalsePositive = async (markId: string) => {
  fpError.value = '';
  try {
    const response = await makeRequest(fpPath(`/${encodeURIComponent(markId)}`), { method: 'DELETE' });
    if (!response.ok) throw new Error(await readError(response, 'The false-positive mark could not be removed.'));
    await loadFalsePositives();
  } catch (cause: any) { fpError.value = cause?.message || 'The false-positive mark could not be removed.'; }
};
watch(selectedProject, () => { void loadFalsePositives(); }, { immediate: true });

const loadHistory = async (options: { preserveReport?: boolean; preferredReportId?: string } = {}) => {
  const requestId = ++historyRequest;
  const project = selectedProject.value;
  history.value = [];
  if (!options.preserveReport) {
    reportRequest += 1;
    loadingReport.value = false;
    selectedReportId.value = '';
    currentReport.value = null;
    compareReports.value = [null, null];
    leftCompareId.value = '';
    rightCompareId.value = '';
  }
  if (!project || !assessmentOn.value) return;
  loadingHistory.value = true;
  error.value = '';
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project.project_id)}/reports`);
    if (!response.ok) throw new Error(await readError(response, 'Assessment history could not be loaded.'));
    const result = await response.json();
    if (requestId !== historyRequest) return;
    history.value = result.reports || [];
    if (history.value.length) {
      const preferred = options.preferredReportId && history.value.some((item) => item.report_id === options.preferredReportId)
        ? options.preferredReportId
        : history.value[0].report_id;
      selectedReportId.value = preferred;
      if (!options.preserveReport) {
        leftCompareId.value = history.value[0].report_id;
        if (history.value.length > 1) rightCompareId.value = history.value[1].report_id;
      }
    }
  } catch (cause: any) {
    if (requestId === historyRequest) { recoveryAction.value = 'history'; error.value = cause?.message || 'Assessment history could not be loaded.'; }
  } finally {
    if (requestId === historyRequest) loadingHistory.value = false;
  }
};

const loadFullReport = async (reportId: string): Promise<Report | null> => {
  const project = selectedProject.value;
  if (!project || !reportId) return null;
  const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project.project_id)}/reports/${encodeURIComponent(reportId)}`);
  if (!response.ok) throw new Error(await readError(response, 'Assessment report could not be loaded.'));
  return response.json();
};

const chooseReport = async (reportId: string) => {
  const requestId = ++reportRequest;
  selectedReportId.value = reportId;
  selectedSource.value = null;
  selectedEvidenceId.value = null;
  currentReport.value = null;
  if (!reportId) return;
  loadingReport.value = true;
  error.value = '';
  try {
    const report = await loadFullReport(reportId);
    if (requestId === reportRequest && selectedReportId.value === reportId) currentReport.value = report;
  } catch (cause: any) {
    if (requestId === reportRequest) {
      recoveryAction.value = 'report';
      error.value = cause?.message || 'Assessment report could not be loaded. Retry.';
    }
  } finally {
    if (requestId === reportRequest) loadingReport.value = false;
  }
};

const removeReport = async () => {
  const project = selectedProject.value;
  const report = deleteTarget.value;
  if (!project || !report || deletingReportId.value) return;
  deletingReportId.value = report.report_id;
  deleteReportError.value = '';
  try {
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project.project_id)}/reports/${encodeURIComponent(report.report_id)}`, { method: 'DELETE' });
    if (!response.ok) throw new Error(await readError(response, 'Assessment report could not be removed.'));
    deleteTarget.value = null;
    await loadHistory();
  } catch (cause: any) {
    recoveryAction.value = 'history';
    deleteReportError.value = cause?.message || 'Assessment report could not be removed.';
  } finally {
    deletingReportId.value = '';
  }
};

const loadComparison = async () => {
  compareReports.value = [null, null];
  if (!leftCompareId.value || !rightCompareId.value || leftCompareId.value === rightCompareId.value) return;
  try {
    const [left, right] = await Promise.all([loadFullReport(leftCompareId.value), loadFullReport(rightCompareId.value)]);
    compareReports.value = [left, right];
  } catch (cause: any) {
    recoveryAction.value = 'comparison';
    error.value = cause?.message || 'Selected reports could not be compared. Retry.';
  }
};

const saveWeights = async () => {
  if (totalWeight.value !== 100) return;
  savingWeights.value = true;
  preferenceMessage.value = '';
  error.value = '';
  try {
    const response = await makeRequest('/api/code-quality/preferences', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ weights: weights.value }),
    });
    if (!response.ok) throw new Error(await readError(response, 'Weights could not be saved.'));
    const result = await response.json();
    weights.value = result.weights;
    savedWeights.value = { ...result.weights };
    preferenceMessage.value = 'Weights saved for your next assessment.';
  } catch (cause: any) { recoveryAction.value = 'weights'; error.value = cause?.message || 'Weights could not be saved.'; }
  finally { savingWeights.value = false; }
};

const runAssessment = async () => {
  const project = selectedProject.value;
  if (!project?.revision_id || checkingIndex.value || exclusionSettingsUnavailable.value || loadingExclusions.value) return;
  if (!(await checkIndex())) return;
  assessing.value = true;
  error.value = '';
  let handedOver = false;   // once the run has started, followAssessment owns `assessing`
  try {
    if (totalWeight.value !== 100) throw new Error('Category weights must total 100% before assessment.');
    if (exclusionsChanged.value && !(await saveProjectExclusions())) return;
    if (weightsChanged.value) {
      const preferenceResponse = await makeRequest('/api/code-quality/preferences', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ weights: weights.value }),
      });
      if (!preferenceResponse.ok) throw new Error(await readError(preferenceResponse, 'Weights could not be saved.'));
      const preference = await preferenceResponse.json();
      weights.value = preference.weights;
      savedWeights.value = { ...preference.weights };
    }
    // The assessment runs on the server as a background run, so it keeps going when this tab is left or the page is reloaded.
    // Live checks against a saved target are optional; the login, if any, is used for this run only.
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project.project_id)}/revisions/${encodeURIComponent(project.revision_id)}/assess?background=true`,
      liveChoice.value ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ live: liveChoice.value }) } : { method: 'POST' });
    if (!response.ok) throw new Error(await readError(response, 'Assessment failed. Check the configured model and retry.'));
    handedOver = true;
    await followAssessment(project.project_id, project.revision_id);
  } catch (cause: any) { recoveryAction.value = 'assessment'; error.value = cause?.message || 'Assessment failed. Retry the request.'; }
  finally { if (!handedOver) assessing.value = false; }
};

type AssessmentRun = { id: string; status: string; error?: string | null; result_ref?: string | null; finished_at?: string | null; auth_request?: LiveAuthRequest | null; steps?: AssessmentStep[] };
type AssessmentStep = { agent: string; task: string; percent: number | null; state: 'running' | 'done' };
let assessmentFollow = 0;
const assessmentRunPath = (projectId: string, revisionId: string) =>
  `/api/code-quality/projects/${encodeURIComponent(projectId)}/revisions/${encodeURIComponent(revisionId)}/assessment-run`;
// Follow a background assessment until it ends. Starting a new follow (or leaving the page) stops the previous one.
const followAssessment = async (projectId: string, revisionId: string) => {
  const token = ++assessmentFollow;
  assessing.value = true;
  try {
    for (;;) {
      let run: AssessmentRun | null | undefined;
      try {
        const response = await makeRequest(assessmentRunPath(projectId, revisionId));
        if (response.ok) run = (await response.json() as { run: AssessmentRun | null }).run;
      } catch { /* the API may be restarting; keep following */ }
      if (token !== assessmentFollow) return;
      if (run === null) return;
      runningAssessment.value = run && (run.status === 'queued' || run.status === 'running') ? { projectId, revisionId, id: run.id } : null;
      assessmentSteps.value = run?.steps || [];
      liveAuth.value = run?.status === 'running' && run.auth_request ? { projectId, revisionId, runId: run.id, request: run.auth_request } : null;
      if (run && run.status === 'succeeded') {
        const reportId = run.result_ref || '';
        const report = reportId ? await loadFullReport(reportId) : null;
        if (token !== assessmentFollow) return;
        assessing.value = false;
        if (report) {
          reportRequest += 1;
          loadingReport.value = false;
          selectedReportId.value = report.report_id;
          currentReport.value = report;
        }
        void loadHistory({ preserveReport: true, preferredReportId: report?.report_id });
        return;
      }
      if (run && run.status !== 'queued' && run.status !== 'running') {
        throw new Error(run.error || 'Assessment failed. Retry the request.');
      }
      await new Promise((resolve) => setTimeout(resolve, 2000));
      if (token !== assessmentFollow) return;
    }
  } catch (cause: any) {
    if (token === assessmentFollow) { recoveryAction.value = 'assessment'; error.value = cause?.message || 'Assessment failed. Retry the request.'; }
  } finally {
    if (token === assessmentFollow) { assessing.value = false; runningAssessment.value = null; liveAuth.value = null; assessmentSteps.value = []; }
  }
};
// Only the user who started a run may cancel it; the API stops its live checks and saves no report.
const runningAssessment = ref<{ projectId: string; revisionId: string; id: string } | null>(null);
const cancellingAssessment = ref(false);
const cancelAssessment = async () => {
  const run = runningAssessment.value;
  if (!run || cancellingAssessment.value) return;
  cancellingAssessment.value = true;
  try {
    const response = await makeRequest(`${assessmentRunPath(run.projectId, run.revisionId)}/${encodeURIComponent(run.id)}/cancel`, { method: 'POST' });
    if (!response.ok) throw new Error(await readError(response, 'The assessment could not be cancelled.'));
    toastMessage('Cancelling the assessment. No report is saved.');
  } catch (cause: any) { error.value = cause?.message || 'The assessment could not be cancelled.'; }
  finally { cancellingAssessment.value = false; }
};
// What each agent of the running assessment is doing, in the order the tasks started.
const assessmentSteps = ref<AssessmentStep[]>([]);
const stepLine = (step: AssessmentStep) => [step.agent, step.task,
  step.percent !== null ? `${step.percent}%` : step.state === 'done' ? 'done' : ''].filter(Boolean).join(': ');
const liveChoice = ref<LiveChoice | null>(null);
// Set while a run's live checks wait for the developer to authenticate.
const liveAuth = ref<{ projectId: string; revisionId: string; runId: string; request: LiveAuthRequest } | null>(null);
const rowConfirmation = (row: ReportEvidenceRow): Confirmation | null =>
  row.finding?.confirmation || currentReport.value?.live?.confirmations?.[row.evidenceId] || null;
const openLiveFinding = (evidenceId: string) => {
  findingFilter.value = 'all';
  reportSection.value = 'findings';
  void nextTick(() => document.getElementById(evidenceId)?.scrollIntoView({ block: 'center' }));
};
// Pick up an assessment of the selected revision that is already running (the page was reloaded, or this tab was left).
const resumeAssessment = async () => {
  assessmentFollow += 1;
  assessing.value = false;
  const project = selectedProject.value;
  if (!project?.revision_id || !assessmentOn.value) return;
  try {
    const response = await makeRequest(assessmentRunPath(project.project_id, project.revision_id));
    if (!response.ok) return;
    const { run } = await response.json() as { run: AssessmentRun | null };
    if (run && (run.status === 'queued' || run.status === 'running')) void followAssessment(project.project_id, project.revision_id);
  } catch { /* the page still works without it */ }
};
onUnmounted(() => { assessmentFollow += 1; });

const retryLastAction = () => {
  error.value = '';
  if (recoveryAction.value === 'projects') return loadProjectsAndPreferences();
  if (recoveryAction.value === 'history') return loadHistory();
  if (recoveryAction.value === 'report') return chooseReport(selectedReportId.value);
  if (recoveryAction.value === 'comparison') return loadComparison();
  if (recoveryAction.value === 'weights') return saveWeights();
  if (recoveryAction.value === 'exclusions') return loadProjectExclusions();
  if (recoveryAction.value === 'saveExclusions') return saveProjectExclusions();
  return runAssessment();
};

const formatDate = (value: string) => new Date(value).toLocaleString();
const formatScore = (value: number | null | undefined) => value == null ? 'Not assessed' : `${Math.round(value)}`;
const formatTokenUsage = (usage?: TokenUsage | null, provider?: string) => usage
  ? `${usage.total_tokens.toLocaleString()} tokens${usage.estimated ? ' (estimate)' : ''}`
  : provider === 'not-run' ? 'No model call' : 'Unavailable';
const reportCategoryScore = (report: Report | null, category: CategoryId) => report?.categories?.[category]?.assessed ? report.categories[category].score : null;
const scoreDelta = (category: CategoryId) => {
  const left = reportCategoryScore(compareReports.value[0], category);
  const right = reportCategoryScore(compareReports.value[1], category);
  return left == null || right == null ? null : right - left;
};

const checkIndex = async () => {
  const requestId = ++indexCheckRequest;
  const project = selectedProject.value;
  indexReadiness.value = null;
  if (!assessmentOn.value) return false;
  checkingIndex.value = true;
  try {
    if (!project?.revision_id) {
      indexReadiness.value = { ready: false, reason: 'Index this project revision in Knowledge Base → Files & indexing before running an assessment.' };
      return false;
    }
    const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(project.project_id)}/revisions/${encodeURIComponent(project.revision_id)}/precheck`);
    if (!response.ok) throw new Error(await readError(response, 'The project index could not be checked.'));
    const result = await response.json();
    if (requestId !== indexCheckRequest) return false;
    indexReadiness.value = { ready: result.ready === true, reason: result.reason || 'Index this revision in Knowledge Base before assessment.' };
    return indexReadiness.value.ready;
  } catch (cause: any) {
    if (requestId === indexCheckRequest) indexReadiness.value = { ready: false, reason: cause?.message || 'The project index could not be checked. Retry.' };
    return false;
  } finally {
    if (requestId === indexCheckRequest) checkingIndex.value = false;
  }
};

watch(selectedProject, () => {
  void loadHistory();
  void loadSourceDirectories();
  void checkIndex();
  void resumeAssessment();
});
watch(projects, () => applyScope(false));
watch(() => selectedProject.value?.project_id, (projectId) => loadProjectExclusions(projectId), { immediate: true });
watch([leftCompareId, rightCompareId], loadComparison);
onMounted(loadProjectsAndPreferences);

// ---- Page presentation helpers ----------------------------------------------
const categoryMeta: Record<CategoryId, { color: string; icon: unknown }> = {
  security: { color: '#fb7185', icon: ShieldAlert },
  clean_code: { color: '#818cf8', icon: Sparkles },
  maintainability: { color: '#22d3ee', icon: Wrench },
  reliability: { color: '#34d399', icon: LifeBuoy },
  performance: { color: '#fbbf24', icon: Zap },
  process: { color: '#a78bfa', icon: Workflow },
  testing: { color: '#2dd4bf', icon: FlaskConical },
  documentation: { color: '#60a5fa', icon: BookOpen },
  localization: { color: '#f472b6', icon: Languages },
  accessibility: { color: '#a3e635', icon: Accessibility },
};
const qualityTabs = [
  { id: 'assessment' as const, label: 'Assessment', icon: Gauge, domId: 'quality-assessment-tab', panel: 'quality-assessment-panel' },
  { id: 'compare' as const, label: 'Compare', icon: GitCompareArrows, domId: 'quality-compare-tab', panel: 'quality-compare-panel' },
  { id: 'regression' as const, label: 'Regression check', icon: ShieldCheck, domId: 'quality-regression-tab', panel: 'quality-regression-panel' },
  { id: 'tests' as const, label: 'Tests', icon: FlaskConical, domId: 'quality-tests-tab', panel: 'quality-tests-panel' },
  { id: 'release-gate' as const, label: 'Release gate', icon: Rocket, domId: 'quality-release-gate-tab', panel: 'quality-release-gate-panel' },
  { id: 'performance' as const, label: 'Performance', icon: Zap, domId: 'quality-performance-tab', panel: 'quality-performance-panel' },
  { id: 'rules' as const, label: 'Checks', icon: ListChecks, domId: 'quality-rules-tab', panel: 'quality-rules-panel' },
];
// On a narrow screen the tabs scroll sideways; keep the selected one visible.
const revealActiveTab = () => {
  const id = qualityTabs.find((tab) => tab.id === activeTab.value)?.domId;
  if (id) document.getElementById(id)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
};
watch(activeTab, () => void nextTick(revealActiveTab));
onMounted(() => void nextTick(revealActiveTab));

const revisionLabel = (project: ProjectRevision) => {
  const subject = commitSubject(project);
  const sha = project.commit_sha ? project.commit_sha.slice(0, 7) : '';
  const identity = subject ? `“${subject}” (${sha})` : project.commit_sha ? project.commit_sha.slice(0, 12) : project.revision_id || 'upload revision';
  return `${project.project_id} · ${identity}${isWorkingTreeRevision(project) ? ' · working tree (can’t assess uncommitted edits)' : ''}`;
};

const reportEl = ref<HTMLElement | null>(null);
const exportReportHtml = async () => {
  const report = currentReport.value;
  const root = reportEl.value;
  if (!report || !root) return;
  // Save every finding and every report section; the saved file has its own tabs and filter chips.
  // What was open on screen comes back afterwards.
  const shownFilter = findingFilter.value;
  const shownSection = reportSection.value;
  const sections: ReportSection[] = ['diagnostics', 'plan', 'findings'];
  const slug = (text: string) => text.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
  const name = ['code-quality', slug(report.project_id), slug(report.commit_sha?.slice(0, 12) || report.revision_id), report.created_at.slice(0, 10)].filter(Boolean).join('-');
  const wrap = (kind: 'panel' | 'nav', id: ReportSection, html: string) =>
    `<div data-export-${kind}="${id}" style="display:${id === shownSection ? 'block' : 'none'}">${html}</div>`;
  try {
    findingFilter.value = 'all';
    const parts: string[] = [];
    const navs: string[] = [];
    const panels: string[] = [];
    let panelSlot = -1;
    for (const section of sections) {
      reportSection.value = section;
      await nextTick();
      const children = Array.from(root.children);
      children.forEach((child, index) => {
        if (child.matches('[role="tabpanel"]')) {
          panelSlot = index;
          panels.push(wrap('panel', section, captureHtml([child])));
        } else if (child.matches('nav[role="tablist"]')) {
          navs.push(wrap('nav', section, captureHtml([child])));
        } else if (section === sections[0]) {
          parts[index] = captureHtml([child]);
        }
      });
    }
    // Tell each tab which section it opens, then lay out: everything before the tabs, the tab rows, the panels, the rest.
    const tabbed = navs.map((html, i) => {
      let n = 0;
      return html.replace(/<button /g, () => `<button data-export-tab="${sections[n++] ?? sections[i]}" `);
    });
    const children = Array.from(root.children);
    const navIndex = children.findIndex((child) => child.matches('nav[role="tablist"]'));
    const body = children.map((_, index) => {
      if (index === navIndex) return tabbed.join('\n');
      if (index === panelSlot) return panels.join('\n');
      return parts[index] ?? '';
    }).join('\n');
    downloadHtml(documentHtml(body, {
      title: `Code quality assessment · ${report.project_id}`,
      subtitle: `Code quality assessment · ${report.project_id} · exported ${new Date().toLocaleString()}`,
      theme: root.firstElementChild ?? root,
    }), `${name}.html`);
  } finally {
    reportSection.value = shownSection;
    findingFilter.value = shownFilter;
  }
};

const exportingReportId = ref('');
// Opens the chosen report, lets its entrance animation finish so the colours are final, then saves it.
const exportHistoryReport = async (reportId: string) => {
  if (exportingReportId.value) return;
  exportingReportId.value = reportId;
  try {
    if (selectedReportId.value !== reportId || !currentReport.value) await chooseReport(reportId);
    if (currentReport.value?.report_id !== reportId) return;
    await nextTick();
    await exportReportHtml();
  } finally {
    exportingReportId.value = '';
  }
};

const indexState = computed<'checking' | 'ready' | 'blocked' | 'loading'>(() => {
  if (loadingProjects.value) return 'loading';
  if (checkingIndex.value) return 'checking';
  if (!selectedProject.value || indexReadiness.value?.ready === false) return 'blocked';
  return indexReadiness.value?.ready === true ? 'ready' : 'checking';
});
const canAssess = computed(() => !(assessing.value || checkingIndex.value || indexReadiness.value?.ready !== true || savingWeights.value
  || savingExclusions.value || loadingExclusions.value || exclusionSettingsUnavailable.value || !selectedProject.value || totalWeight.value !== 100));
const startAssessment = () => {
  activeTab.value = 'assessment';
  void runAssessment();
};

const setupOpen = ref(false);
const setupSummary = computed(() => {
  const parts = categories.map((item) => Number(weights.value[item.id] || 0)).join(' · ');
  const count = parsedExclusionPatterns.value.length;
  return `weights ${parts} · ${count} ${count === 1 ? 'exclusion' : 'exclusions'}`;
});

// Score ring: circumference of r=50 is 2πr.
const RING = 2 * Math.PI * 50;
const ringOffset = computed(() => RING * (1 - Math.max(0, Math.min(100, currentReport.value?.overall_score ?? 0)) / 100));

// Findings filter: by category, or only AI review findings.
type FindingFilter = 'all' | 'ai' | CategoryId;
const findingFilter = ref<FindingFilter>('all');
const rowCategory = (row: ReportEvidenceRow) => (row.finding?.category || row.evidence?.category || 'security') as CategoryId | 'business_rule';
const rowIsAi = (row: ReportEvidenceRow) => row.finding?.tool === 'ai-semantic-review';
const findingFilters = computed(() => {
  const rows = reportEvidenceRows.value;
  const items: Array<{ id: FindingFilter; label: string; count: number }> = [{ id: 'all', label: 'All', count: rows.length }];
  for (const category of categories) {
    const count = rows.filter((row) => rowCategory(row) === category.id).length;
    if (count) items.push({ id: category.id, label: category.label, count });
  }
  const ai = rows.filter(rowIsAi).length;
  if (ai) items.push({ id: 'ai', label: 'AI review', count: ai });
  return items;
});
const visibleEvidenceRows = computed(() => reportEvidenceRows.value.filter((row) => findingFilter.value === 'all'
  || (findingFilter.value === 'ai' ? rowIsAi(row) : rowCategory(row) === findingFilter.value)));
watch(() => currentReport.value?.report_id, () => { findingFilter.value = 'all'; });
const severityColor = (row: ReportEvidenceRow) => {
  const severity = (row.finding?.severity || '').toLowerCase();
  if (['critical', 'high', 'error', 'blocker'].includes(severity)) return '#fb7185';
  if (['medium', 'major', 'warning'].includes(severity)) return '#fbbf24';
  if (rowIsAi(row)) return '#818cf8';
  const category = rowCategory(row);
  return category in categoryMeta ? categoryMeta[category as CategoryId].color : '#8591a8';
};
// Semgrep's autofix is a suggestion; the agent checks it against the real file and returns a diff to review.
const askAgentToApplyFix = (finding: { rule: string; file: string; line: number; message: string; fix_diff?: string }) => {
  emit('askAgent', fixRequest('the Semgrep autofix', finding, `Semgrep's autofix:\n\`\`\`diff\n${finding.fix_diff || ''}\n\`\`\``));
};
const severityTone = (severity?: string) => {
  const value = (severity || '').toLowerCase();
  if (['critical', 'high', 'error', 'blocker'].includes(value)) return 'bad';
  if (['medium', 'major', 'warning'].includes(value)) return 'warn';
  return undefined;
};

// History trend: oldest → newest, scored reports only.
const trend = computed(() => [...history.value]
  .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
  .slice(-12)
  .map((report) => ({ id: report.report_id, score: report.overall_score, date: report.created_at })));
const shortDate = (value: string) => new Date(value).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });

const frameworkVersions = computed<FrameworkVersion[]>(() =>
  currentReport.value?.coverage.analyzers.find((item) => item.name === 'framework-checks')?.framework_versions ?? []);
const unverifiedFrameworks = computed(() => frameworkVersions.value.filter((row) => !row.verified).length);
const frameworkVersionText = (row: FrameworkVersion) => row.installed
  ? `${row.installed} (${row.source === 'lockfile' ? 'from the lockfile' : 'lowest the constraint allows'})`
  : 'unknown';
const statusTone = (status?: string) => (status === 'complete' || status === 'available' || status === 'synchronized'
  ? 'ok' : status === 'partial' || status === 'available_no_matches' ? 'warn' : status === 'unavailable' ? 'warn' : undefined);
</script>

<template>
  <section role="region" aria-label="Code quality assessment" tabindex="0" class="cq-page">
    <div class="cq-wrap">
      <!-- Control bar: the revision row (revision, index status, revision actions), then the sections -->
      <div class="cq-bar">
        <div class="cq-bar-row">
        <label class="cq-rev" for="quality-revision">
          <GitBranch aria-hidden="true" />
          <span class="sr-only">Project revision</span>
          <select id="quality-revision" v-model="selectedRevision" :disabled="loadingProjects || assessing || checkingIndex || !scopedProjects.length">
            <option v-if="loadingProjects" value="">Loading project revisions…</option>
            <option v-else-if="!scopedProjects.length" value="">{{ scope.projectId.value ? `No ${scope.projectId.value} revisions in Knowledge Base` : 'No project revisions in Knowledge Base' }}</option>
            <option v-for="project in scopedProjects" :key="revisionKey(project)" :value="revisionKey(project)" :title="project.revision_id || project.commit_sha || 'Upload revision'" :disabled="isWorkingTreeRevision(project)">
              {{ revisionLabel(project) }}
            </option>
          </select>
          <ChevronsUpDown aria-hidden="true" />
        </label>
        <span v-if="assessmentOn" class="cq-state" :data-tone="indexState === 'ready' ? 'ok' : indexState === 'blocked' ? 'warn' : undefined" role="status">
          <LoaderCircle v-if="indexState === 'checking' || indexState === 'loading'" class="cq-spin" aria-hidden="true" />
          <CircleCheck v-else-if="indexState === 'ready'" aria-hidden="true" />
          <TriangleAlert v-else aria-hidden="true" />
          {{ indexState === 'ready' ? 'Index ready' : indexState === 'blocked' ? 'Not ready' : indexState === 'loading' ? 'Loading…' : 'Checking index…' }}
        </span>

        <div class="cq-bar-actions">
          <button v-if="selectedProject?.revision_id" type="button" class="cq-btn cq-btn-sm" data-variant="danger" :disabled="assessing || deletingRevision" @click="revisionDeleteTarget = selectedProject; revisionDeleteError = ''">
            <Trash2 aria-hidden="true" />Remove revision
          </button>
          <button v-if="currentReport" type="button" class="cq-btn cq-btn-sm" title="Save this report as an HTML file that looks like the screen" @click="exportReportHtml">
            <Download aria-hidden="true" />Export HTML
          </button>
          <button v-if="assessmentOn" type="button" class="cq-btn cq-btn-lg" data-variant="primary" :disabled="!canAssess" @click="startAssessment">
            <LoaderCircle v-if="assessing" class="cq-spin" aria-hidden="true" /><Play v-else aria-hidden="true" />
            {{ assessing ? 'Assessing revision…' : weightsChanged ? 'Save weights and assess' : 'Assess this revision' }}
          </button>
        </div>
        </div>

        <nav class="cq-tabs" role="tablist" aria-label="Code Quality sections">
          <button
            v-for="tab in visibleTabs"
            :id="tab.domId"
            :key="tab.id"
            type="button"
            role="tab"
            :aria-selected="activeTab === tab.id"
            :aria-controls="tab.panel"
            @click="activeTab = tab.id"
          ><component :is="tab.icon" aria-hidden="true" />{{ tab.label }}</button>
        </nav>
      </div>

      <!-- Precheck: blocked revision -->
      <div v-if="!loadingProjects && !checkingIndex && (!selectedProject || indexReadiness?.ready === false)" role="status" class="cq-banner" data-tone="warn">
        <TriangleAlert aria-hidden="true" />
        <span class="cq-banner-text">{{ indexReadiness?.reason || 'Add a project revision to Knowledge Base and index it before running an assessment.' }}</span>
        <button type="button" class="cq-btn" @click="emit('openKnowledgeBase')"><Library aria-hidden="true" />Open Knowledge Base</button>
        <button v-if="selectedProject" type="button" class="cq-btn" @click="loadProjectsAndPreferences().then(checkIndex)"><RefreshCw aria-hidden="true" />Check again</button>
      </div>

      <ModuleOff :view="`code-quality/${activeTab}`" />
      <template v-if="!panelOff">
      <!-- ================= Assessment ================= -->
      <div v-if="activeTab === 'assessment'" id="quality-assessment-panel" role="tabpanel" aria-labelledby="quality-assessment-tab" class="cq-layout">
        <div class="cq-main">
          <div v-if="error" role="alert" class="cq-banner" data-tone="bad">
            <AlertCircle aria-hidden="true" /><span class="cq-banner-text">{{ error }}</span>
            <button type="button" class="cq-btn" @click="retryLastAction"><RefreshCw aria-hidden="true" />Retry</button>
          </div>

          <!-- Setup: weights and exclusions -->
          <details class="cq-setup" :open="setupOpen || totalWeight !== 100 || weightsChanged || exclusionsChanged" @toggle="setupOpen = ($event.target as HTMLDetailsElement).open">
            <summary>
              <SlidersHorizontal aria-hidden="true" /><b>Assessment setup</b>
              <span class="cq-setup-sum">{{ setupSummary }}</span>
              <span v-if="liveChoice" class="cq-tag">Live checks · level {{ liveChoice.level }}</span>
              <span v-if="totalWeight !== 100" class="cq-tag" data-tone="warn">Weights total {{ totalWeight }}%</span>
              <span v-else-if="weightsChanged || exclusionsChanged" class="cq-tag" data-tone="warn">Unsaved changes</span>
              <ChevronDown class="cq-chev" aria-hidden="true" />
            </summary>
            <div class="cq-setup-body">
              <div>
                <h3 class="cq-h4">Category weights</h3>
                <p class="cq-hint">The weighted total covers every category that applies; Localization and Accessibility are left out, and the other weights rescaled, when the project has no translations or templates. Any other unassessed category hides the total. Scoring uses a fixed rubric, temperature 0 and top_p 1. Providers can still change behaviour; comparisons flag known differences in model, rubric, analyzers, coverage, weights and scoring settings.</p>
                <div class="cq-weights">
                  <label v-for="category in categories" :key="category.id" class="cq-weight" :style="{ '--c': categoryMeta[category.id].color }">
                    <span>{{ category.label }}</span>
                    <span class="cq-weight-input"><input v-model.number="weights[category.id]" type="number" min="0" max="100" :aria-label="`${category.label} weight`" /><i>%</i></span>
                  </label>
                </div>
                <div class="cq-total">
                  <span class="cq-total-bar" aria-hidden="true">
                    <i v-for="category in categories" :key="category.id" :style="{ width: `${Math.max(0, Number(weights[category.id] || 0)) / Math.max(totalWeight, 100) * 100}%`, background: categoryMeta[category.id].color }"></i>
                  </span>
                  <span :data-tone="totalWeight === 100 ? 'ok' : 'warn'">Total <strong>{{ totalWeight }}%</strong><template v-if="totalWeight !== 100"> · weights must total 100%</template></span>
                  <button type="button" class="cq-btn cq-btn-sm" :disabled="totalWeight !== 100 || savingWeights" @click="saveWeights"><Save aria-hidden="true" />{{ savingWeights ? 'Saving…' : 'Save weights' }}</button>
                </div>
                <p v-if="weightsChanged && totalWeight === 100" class="cq-hint">Changes apply when you save or start an assessment.</p>
              </div>

              <div>
                <h3 class="cq-h4">Excluded files and folders</h3>
                <p class="cq-hint">Saved for {{ selectedProject?.project_id || 'this project' }} and applied to future assessments. Built-in artifact exclusions still apply.</p>
                <div v-if="loadingSourceDirectories" class="cq-hint cq-inline"><LoaderCircle class="cq-spin" aria-hidden="true" />Loading revision folders…</div>
                <div v-else-if="sourceDirectoryError" class="cq-hint cq-inline" data-tone="bad" role="alert">
                  {{ sourceDirectoryError }}
                  <button type="button" class="cq-link" @click="loadSourceDirectories">Retry folder loading</button>
                </div>
                <DirectoryExclusionTree v-else :directories="sourceDirectories" :wrapper="sourceWrapper" :patterns="parsedExclusionPatterns" :disabled="loadingExclusions || exclusionSettingsUnavailable || savingExclusions || assessing" class="cq-tree" @toggle="toggleFolderExclusion" />
                <form class="cq-addrow" @submit.prevent="addCustomExclusion">
                  <label for="quality-custom-exclusion" class="sr-only">Add a file path or exclusion glob</label>
                  <input id="quality-custom-exclusion" v-model="customExclusionInput" class="cq-input" :disabled="loadingExclusions || exclusionSettingsUnavailable || savingExclusions || assessing" type="text" maxlength="300" placeholder="Add a file path or glob, e.g. src/LegacyReport.php" />
                  <button type="submit" class="cq-btn cq-btn-sm" :disabled="!customExclusionInput.trim() || loadingExclusions || exclusionSettingsUnavailable || savingExclusions || assessing">Add</button>
                </form>
                <ul v-if="parsedExclusionPatterns.length" class="cq-pats" :aria-label="`Excluded patterns (${parsedExclusionPatterns.length})`">
                  <li v-for="pattern in parsedExclusionPatterns" :key="pattern" class="cq-pat">
                    <span>{{ pattern }}</span>
                    <button type="button" :disabled="loadingExclusions || exclusionSettingsUnavailable || savingExclusions || assessing" :aria-label="`Remove exclusion ${pattern}`" @click="exclusionPatterns = exclusionPatterns.filter((item) => item !== pattern)"><X aria-hidden="true" /></button>
                  </li>
                </ul>
                <p class="cq-hint">The tree shows folders only; selecting one excludes everything inside it. Patterns use `/`; `*` and `?` match within a path segment, and `**` can match across folders.</p>
                <div class="cq-inline">
                  <button type="button" class="cq-btn cq-btn-sm" :disabled="!selectedProject || loadingExclusions || exclusionSettingsUnavailable || savingExclusions || !exclusionsChanged" @click="saveProjectExclusions">
                    <LoaderCircle v-if="savingExclusions" class="cq-spin" aria-hidden="true" /><Save v-else aria-hidden="true" />{{ savingExclusions ? 'Saving…' : 'Save exclusions' }}
                  </button>
                </div>
              </div>
              <LiveCheckChoice v-model="liveChoice" :project-id="selectedProject?.project_id" :disabled="assessing" />
            </div>
          </details>

          <!-- Running -->
          <div v-if="assessing" class="cq-running" role="status" aria-live="polite">
            <div class="cq-running-top"><LoaderCircle class="cq-spin" aria-hidden="true" />Assessing {{ selectedProject ? revisionLabel(selectedProject) : '' }}<span class="cq-tag">in progress</span></div>
            <div role="progressbar" aria-label="Project assessment progress" aria-valuetext="Assessment is running" class="cq-track" data-indeterminate="true"></div>
            <ul v-if="assessmentSteps.length" class="cq-steps" aria-label="Assessment steps" aria-live="polite">
              <li v-for="(step, index) in assessmentSteps" :key="index" :data-state="step.state">{{ stepLine(step) }}</li>
            </ul>
            <p>Running source checks and evidence-based scoring. The report appears here when it's done; you can keep using the app.</p>
            <button v-if="runningAssessment" type="button" class="cq-btn cq-btn-sm" :disabled="cancellingAssessment" @click="cancelAssessment"><CircleStop aria-hidden="true" />{{ cancellingAssessment ? 'Cancelling…' : 'Cancel assessment' }}</button>
          </div>

          <!-- Report -->
          <div v-if="currentReport" ref="reportEl" style="display: contents">
            <section class="cq-card cq-hero" aria-labelledby="cq-report-title">
              <div class="cq-ring" :aria-label="currentReport.overall_score == null ? 'Overall score unavailable' : `Overall score ${currentReport.overall_score} out of 100`" role="img">
                <svg viewBox="0 0 120 120" aria-hidden="true">
                  <defs><linearGradient id="cq-ring-gradient" x1="0" y1="0" x2="1" y2="1"><stop style="stop-color: rgb(var(--shell-grad-a-rgb))" /><stop offset="1" style="stop-color: var(--accent-primary)" /></linearGradient></defs>
                  <circle cx="60" cy="60" r="50" class="cq-ring-track" />
                  <circle v-if="currentReport.overall_score != null" cx="60" cy="60" r="50" class="cq-ring-value" :stroke-dasharray="RING" :stroke-dashoffset="ringOffset" />
                </svg>
                <div class="cq-ring-label"><b>{{ currentReport.overall_score ?? '—' }}</b><span>{{ currentReport.overall_score == null ? 'no overall score' : 'out of 100' }}</span></div>
              </div>
              <div class="min-w-0">
                <p class="cq-eyebrow">Assessment report</p>
                <h2 id="cq-report-title" class="cq-hero-title">{{ currentReport.overall_score == null ? 'Overall score unavailable' : `${currentReport.overall_score} / 100` }}</h2>
                <p v-if="currentReport.overall_score == null && unassessedCategories.length" class="cq-hint" data-tone="warn">Not assessed: {{ unassessedCategories.join(', ') }}. Each category card explains why.</p>
                <p v-if="notApplicableCategories.length" class="cq-hint">{{ currentReport.overall_score == null ? 'Not applicable' : `Based on ${categories.length - notApplicableCategories.length} of ${categories.length} categories; not applicable` }}: {{ notApplicableCategories.join(', ') }}.</p>
                <div class="cq-meta">
                  <span class="cq-tag"><Calendar aria-hidden="true" />{{ formatDate(currentReport.created_at) }}</span>
                  <span class="cq-tag"><GitCommitHorizontal aria-hidden="true" />{{ currentReport.commit_sha?.slice(0, 12) || currentReport.revision_id }}</span>
                  <span class="cq-tag"><Files aria-hidden="true" />{{ currentReport.coverage.scanned_files }} / {{ currentReport.coverage.files }} files scanned</span>
                  <span class="cq-tag"><Code aria-hidden="true" />{{ Object.keys(currentReport.coverage.languages).join(', ') || 'No detected languages' }}</span>
                  <span class="cq-tag" :data-tone="currentReport.token_usage?.estimated ? 'warn' : undefined"><Cpu aria-hidden="true" />
                    <template v-if="currentReport.token_usage">{{ formatTokenUsage(currentReport.token_usage) }} · {{ currentReport.token_usage.estimated ? 'estimated' : 'provider-reported' }}</template>
                    <template v-else>{{ formatTokenUsage(null, currentReport.provider) }}</template>
                  </span>
                </div>
                <p v-if="currentReport.token_usage" class="cq-hint">Evaluator input {{ currentReport.token_usage.prompt_tokens?.toLocaleString() ?? 'unavailable' }} · output {{ currentReport.token_usage.completion_tokens?.toLocaleString() ?? 'unavailable' }}<template v-if="currentReport.token_usage.batch_count"> · {{ currentReport.token_usage.summarized_evidence_count }} evidence items summarized across {{ currentReport.token_usage.batch_count }} requests before scoring; summaries may omit details</template><template v-if="currentReport.token_usage.unscored_evidence_count"> · {{ currentReport.token_usage.unscored_evidence_count }} more evidence items did not fit the model's limit and did not affect the scores</template>.</p>
                <p class="cq-hint">
                  <template v-if="currentReport.coverage.skipped_files">{{ currentReport.coverage.skipped_files }} over scan limits · </template>
                  <template v-if="currentReport.coverage.excluded_files">{{ currentReport.coverage.excluded_files }} artifacts excluded · </template>
                  <template v-if="currentReport.coverage.user_excluded_files">{{ currentReport.coverage.user_excluded_files }} excluded by project settings · </template>
                  {{ currentReport.model }} · rubric {{ currentReport.rubric_version }}
                </p>
              </div>
            </section>

            <div class="cq-cats">
              <article v-for="category in reportCategories" :key="category.id" class="cq-cat" :style="{ '--c': categoryMeta[category.id].color }" :data-assessed="currentReport.categories[category.id].assessed">
                <div class="cq-cat-top"><component :is="categoryMeta[category.id].icon" aria-hidden="true" />{{ category.label }}</div>
                <div class="cq-cat-score">{{ currentReport.categories[category.id].applicable === false ? 'Not applicable' : formatScore(currentReport.categories[category.id].score) }}<small v-if="currentReport.categories[category.id].assessed"> /100</small></div>
                <div class="cq-cat-bar" aria-hidden="true"><i :style="{ transform: `scaleX(${(currentReport.categories[category.id].score ?? 0) / 100})` }"></i></div>
                <p>{{ currentReport.categories[category.id].reason }}</p>
                <p class="cq-cat-foot">{{ currentReport.coverage.categories[category.id].status || (currentReport.coverage.categories[category.id].supported ? 'covered' : 'unavailable') }} · {{ currentReport.coverage.categories[category.id].evidence_count }} signals · {{ currentReport.categories[category.id].applicable === false ? 'left out of the overall score' : `weight ${currentReport.weights[category.id]}%` }}</p>
                <p v-if="currentReport.shadow_scoring" class="cq-cat-foot" data-tone="ai">Experimental: {{ formatScore(currentReport.shadow_scoring.categories[category.id].score) }} · {{ confidenceLabel(currentReport.shadow_scoring.categories[category.id]) }} · {{ currentReport.shadow_scoring.categories[category.id].finding_count ?? 0 }} findings</p>
              </article>
            </div>

            <BusinessRuleReviews v-if="currentReport.business_rules?.length" :rules="currentReport.business_rules" :reviews="currentReport.business_rule_reviews || []" :evidence="currentReport.evidence" @view-source="openFindingSource" />
            <div v-if="currentReport.coverage.business_rule_review && !currentReport.business_rules?.length" class="cq-banner" :data-tone="currentReport.coverage.business_rule_review.status === 'unavailable' ? 'warn' : undefined">
              <Radar aria-hidden="true" />
              <span v-if="currentReport.coverage.business_rule_review.status === 'not_configured'" class="cq-banner-text">Business rule review isn't configured for this project. Connect an Outline collection in Knowledge Base → Business rules.</span>
              <span v-else-if="currentReport.coverage.business_rule_review.status === 'unavailable'" class="cq-banner-text">Business rule review couldn't sync Outline: {{ currentReport.coverage.business_rule_review.reason }}</span>
              <span v-else class="cq-banner-text">Outline synced, but the selected collection has no usable business rule documents.</span>
            </div>
            <p v-else-if="currentReport.coverage.business_rule_review && currentReport.business_rules?.length" class="cq-hint">Outline snapshot: {{ currentReport.coverage.business_rule_review.imported_count }} documents reviewed from collection {{ currentReport.coverage.business_rule_review.collection_id }}.</p>

            <nav class="cq-subtabs" role="tablist" aria-label="Report sections">
              <button type="button" role="tab" :aria-selected="reportSection === 'diagnostics'" @click="reportSection = 'diagnostics'"><Radar aria-hidden="true" />Coverage and diagnostics</button>
              <button type="button" role="tab" :aria-selected="reportSection === 'plan'" @click="reportSection = 'plan'"><ListChecks aria-hidden="true" />Improvement plan<span v-if="aiPlan" class="cq-tab-dot" aria-label="A plan has been made"></span></button>
              <button type="button" role="tab" :aria-selected="reportSection === 'findings'" @click="reportSection = 'findings'"><Bug aria-hidden="true" />Findings and evidence<span class="cq-tab-count">{{ reportEvidenceRows.length }}</span></button>
              <button v-if="currentReport.live" type="button" role="tab" :aria-selected="reportSection === 'live'" @click="reportSection = 'live'"><Activity aria-hidden="true" />Live checks<span class="cq-tab-count">{{ currentReport.live.findings?.length ?? 0 }}</span></button>
            </nav>

            <div v-if="reportSection === 'live' && currentReport.live" role="tabpanel"><LiveChecksReport :live="currentReport.live" @open-finding="openLiveFinding" /></div>
            <p v-else-if="reportSection === 'live'" class="cq-note">This report has no live checks.</p>

            <!-- Coverage and diagnostics -->
            <section v-if="reportSection === 'diagnostics'" class="cq-card" role="tabpanel" aria-labelledby="cq-diag-title">
              <div class="cq-sec-head"><h3 id="cq-diag-title" class="cq-sec-title"><Radar aria-hidden="true" />Coverage and diagnostics</h3><span class="cq-hint cq-push">How the scores were produced</span></div>

              <details v-if="frameworkVersions.length" class="cq-diag" :open="unverifiedFrameworks > 0">
                <summary><Boxes aria-hidden="true" />Framework versions<span class="cq-tag" :data-tone="unverifiedFrameworks ? 'warn' : 'ok'">{{ unverifiedFrameworks ? `${unverifiedFrameworks} unverified` : 'Verified' }}</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <div class="cq-diag-body">
                  <div class="cq-mini-grid" aria-label="Installed framework versions and verified ranges">
                    <div v-for="row in frameworkVersions" :key="row.framework" class="cq-mini">
                      <b>{{ row.framework }} · {{ row.package }}</b>
                      <span>Installed {{ frameworkVersionText(row) }}</span>
                      <span>Verified range {{ row.supported || 'none yet' }}</span>
                      <span :data-tone="row.verified ? undefined : 'warn'">{{ row.verified ? 'Verified' : 'Unverified: errors from its records are shown as warnings' }}</span>
                    </div>
                  </div>
                  <p v-if="unverifiedFrameworks" class="cq-hint" data-tone="warn">Findings from an unverified framework version are kept but may be incomplete or wrong.</p>
                </div>
              </details>

              <details v-if="currentReport.coverage.user_exclusion_patterns?.length" class="cq-diag">
                <summary><Files aria-hidden="true" />Project exclusions used<span class="cq-tag">{{ currentReport.coverage.user_exclusion_patterns.length }}</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <ul class="cq-diag-body cq-mono"><li v-for="pattern in currentReport.coverage.user_exclusion_patterns" :key="pattern">{{ pattern }}</li></ul>
              </details>

              <details v-if="currentReport.coverage.semantic_context" class="cq-diag">
                <summary><SearchCode aria-hidden="true" />Revision-matched code context<span class="cq-tag" :data-tone="statusTone(currentReport.coverage.semantic_context.status)">{{ currentReport.coverage.semantic_context.status === 'available' ? 'Retrieved' : currentReport.coverage.semantic_context.status === 'available_no_matches' ? 'No matches' : 'Unavailable' }}</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <div class="cq-diag-body" aria-live="polite">
                  <p>{{ currentReport.coverage.semantic_context.evidence_count }} code excerpts from {{ currentReport.coverage.semantic_context.query_count }} bounded searches for this revision<span v-if="currentReport.coverage.semantic_context.business_rule_query_count">, including {{ currentReport.coverage.semantic_context.business_rule_query_count }} business rule searches</span>. {{ currentReport.coverage.semantic_context.reason || "Retrieved snippets provide context; they don't prove complete control-flow coverage." }}</p>
                  <p v-if="currentReport.coverage.semantic_context.failure_code" class="cq-hint">Diagnostic: {{ currentReport.coverage.semantic_context.failure_code.replaceAll('_', ' ') }}<span v-if="currentReport.coverage.semantic_context.diagnostic_detail"> · {{ currentReport.coverage.semantic_context.diagnostic_detail }}</span> · {{ currentReport.coverage.semantic_context.candidate_count ?? 0 }} candidates · {{ currentReport.coverage.semantic_context.searched_collection_count ?? 0 }} collections searched<span v-if="currentReport.coverage.semantic_context.rejected_revision_count"> · {{ currentReport.coverage.semantic_context.rejected_revision_count }} revision-mismatched candidates discarded</span><span v-if="currentReport.coverage.semantic_context.rejected_source_count"> · {{ currentReport.coverage.semantic_context.rejected_source_count }} out-of-scope candidates discarded</span></p>
                  <div v-if="currentReport.coverage.semantic_context.category_search" class="cq-mini-grid" aria-label="Semantic retrieval by assessment category">
                    <div v-for="category in categories" :key="category.id" class="cq-mini">
                      <b>{{ category.label }}</b>
                      <span>{{ currentReport.coverage.semantic_context.category_search[category.id]?.attempted_queries ?? 0 }} queries · {{ currentReport.coverage.semantic_context.category_search[category.id]?.accepted_count ?? 0 }} accepted</span>
                      <span v-if="(currentReport.coverage.semantic_context.category_search[category.id]?.rejected_revision_count ?? 0) + (currentReport.coverage.semantic_context.category_search[category.id]?.rejected_source_count ?? 0) > 0" data-tone="warn">{{ currentReport.coverage.semantic_context.category_search[category.id]?.rejected_revision_count ?? 0 }} revision mismatch · {{ currentReport.coverage.semantic_context.category_search[category.id]?.rejected_source_count ?? 0 }} out of scope</span>
                    </div>
                  </div>
                  <p v-if="currentReport.coverage.semantic_context.omitted_business_rule_ids?.length" class="cq-hint" data-tone="warn">{{ currentReport.coverage.semantic_context.omitted_business_rule_ids.length }} business rules exceeded the retrieval limit; their reviews remain unknown.</p>
                </div>
              </details>

              <details v-if="currentReport.coverage.category_review_context && currentReport.coverage.category_review_context.status !== 'not_needed'" class="cq-diag">
                <summary><FileSearch aria-hidden="true" />Source samples used for category scores<span class="cq-tag">{{ currentReport.coverage.category_review_context.excerpt_count }} excerpts</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <div class="cq-diag-body">
                  <p>{{ currentReport.coverage.category_review_context.excerpt_count }} bounded source excerpts from {{ currentReport.coverage.category_review_context.scanned_files }} files were taken from this revision to fill categories without other evidence. They're review context, not findings. {{ currentReport.coverage.category_review_context.reason }}</p>
                  <div class="cq-mini-grid">
                    <div v-for="category in categories" :key="category.id" class="cq-mini"><b>{{ category.label }}</b><span>{{ currentReport.coverage.category_review_context.categories[category.id] || 0 }} excerpts</span></div>
                  </div>
                </div>
              </details>

              <details v-if="currentReport.category_reviews" class="cq-diag">
                <summary><Radar aria-hidden="true" />Category reviews<span class="cq-tag" :data-tone="statusTone(currentReport.category_reviews.status)">{{ currentReport.category_reviews.status === 'disabled' ? 'Off' : currentReport.category_reviews.status }}</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <div class="cq-diag-body" aria-live="polite">
                  <p v-if="currentReport.category_reviews.status === 'disabled' || !Object.keys(currentReport.category_reviews.categories).length">{{ currentReport.category_reviews.reason }}</p>
                  <template v-else>
                    <p>{{ currentReport.category_reviews.model }} explored this revision with read-only tools, one budgeted review per category ({{ currentReport.category_reviews.config.max_tool_calls }} tool calls, {{ currentReport.category_reviews.config.max_tokens.toLocaleString() }} tokens and {{ currentReport.category_reviews.config.max_seconds }} s each; {{ (currentReport.category_reviews.total_tokens || 0).toLocaleString() }} of {{ currentReport.category_reviews.config.global_max_tokens.toLocaleString() }} tokens used in {{ currentReport.category_reviews.seconds }} s). Findings are kept only when a tool showed the cited lines.</p>
                    <div v-for="(review, key) in currentReport.category_reviews.categories" :key="key" class="cq-review">
                      <p class="cq-review-head"><b>{{ categoryLabel(key as CategoryId) }}</b>
                        <span class="cq-tag" :data-tone="statusTone(review.status)">{{ review.status }}</span>
                        <span>{{ review.usage.tool_calls }}/{{ review.budget.max_tool_calls }} tool calls · {{ review.usage.total_tokens.toLocaleString() }}{{ review.usage.estimated ? ' (estimated)' : '' }} tokens · {{ review.usage.seconds }} s · {{ review.accepted_findings }} kept</span>
                        <span v-if="review.rejected_citations" data-tone="warn">· {{ review.rejected_citations }} rejected citations</span></p>
                      <p v-if="review.reason" class="cq-hint" data-tone="warn">{{ review.reason }}</p>
                      <p v-if="review.summary" class="cq-hint">{{ review.summary }}</p>
                      <ul v-if="review.trace.length" class="cq-mono">
                        <li v-for="(step, index) in review.trace" :key="index">{{ step.ok ? '✓' : '✗' }} {{ step.tool }} {{ Object.values(step.arguments).map((value) => String(value)).join(' ').slice(0, 120) }} · {{ step.result_bytes.toLocaleString() }} bytes<span v-if="step.ranges_returned"> · {{ step.ranges_returned }} citable ranges</span><span v-if="step.error"> · {{ step.error }}</span></li>
                      </ul>
                    </div>
                  </template>
                </div>
              </details>

              <details v-if="currentReport.coverage.semantic_flow_tracing" class="cq-diag">
                <summary><Waypoints aria-hidden="true" />Semantic flow tracing<span class="cq-tag" :data-tone="statusTone(currentReport.coverage.semantic_flow_tracing.status)">{{ currentReport.coverage.semantic_flow_tracing.status === 'complete' ? 'Complete within scope' : currentReport.coverage.semantic_flow_tracing.status === 'partial' ? 'Partial' : 'Unavailable' }}</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <div class="cq-diag-body" aria-live="polite">
                  <p>{{ currentReport.coverage.semantic_flow_tracing.trace_count }} request-to-sensitive-operation paths · {{ currentReport.coverage.semantic_flow_tracing.node_count }} symbols · {{ currentReport.coverage.semantic_flow_tracing.edge_count }} resolved calls · {{ currentReport.coverage.semantic_flow_tracing.unresolved_edge_count }} unresolved. {{ currentReport.coverage.semantic_flow_tracing.reason }}</p>
                  <ul v-if="currentReport.coverage.semantic_flow_tracing.unresolved_edges?.length" class="cq-mono" data-tone="warn">
                    <li v-for="(edge, index) in currentReport.coverage.semantic_flow_tracing.unresolved_edges.slice(0, 8)" :key="`${edge.file}:${edge.line}:${edge.source_symbol}:${index}`">{{ edge.file }}:{{ edge.line }} · {{ edge.source_symbol }} → {{ edge.target_symbol || 'unresolved reference' }} ({{ edge.reason }})</li>
                  </ul>
                  <p v-if="currentReport.coverage.semantic_flow_tracing.limits_reached?.length" class="cq-hint" data-tone="warn">Limits reached: {{ currentReport.coverage.semantic_flow_tracing.limits_reached.join(', ') }}</p>
                </div>
              </details>

              <details v-if="currentReport.coverage.php_design_signals" class="cq-diag">
                <summary><Boxes aria-hidden="true" />PHP design review signals<span class="cq-tag" :data-tone="statusTone(currentReport.coverage.php_design_signals.status)">{{ currentReport.coverage.php_design_signals.status === 'complete' ? 'Indexed scope complete' : currentReport.coverage.php_design_signals.status === 'partial' ? 'Partial' : 'Unavailable' }}</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <div class="cq-diag-body" aria-live="polite">
                  <p v-if="currentReport.coverage.php_design_signals.status !== 'unavailable'">{{ currentReport.coverage.php_design_signals.class_count }} classes · {{ currentReport.coverage.php_design_signals.method_count }} methods · {{ currentReport.coverage.php_design_signals.signal_count }} review signals. Static checks cover {{ currentReport.coverage.php_design_signals.principles_with_static_signals.join(', ') }} within the indexed PHP scope. {{ currentReport.coverage.php_design_signals.reason }}</p>
                  <p v-else>{{ currentReport.coverage.php_design_signals.reason }}</p>
                  <p v-if="currentReport.coverage.php_design_signals.signals_truncated" class="cq-hint" data-tone="warn">The signal limit was reached; more candidates may be omitted.</p>
                </div>
              </details>

              <details v-if="currentReport.coverage.analyzer_failures.length || Object.keys(currentReport.coverage.unsupported_extensions).length || currentReport.coverage.skipped_files || currentReport.coverage.excluded_files" class="cq-diag">
                <summary><TriangleAlert aria-hidden="true" />Analyzer warnings<span class="cq-tag" :data-tone="currentReport.coverage.analyzer_failures.length ? 'warn' : undefined">{{ currentReport.coverage.analyzer_failures.length ? `${currentReport.coverage.analyzer_failures.length} ${currentReport.coverage.analyzer_failures.length === 1 ? 'pass' : 'passes'} incomplete` : 'Coverage notes' }}</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <div class="cq-diag-body">
                  <p v-if="currentReport.coverage.analyzer_failures.length" data-tone="warn">Some analyzer passes couldn't complete: {{ currentReport.coverage.analyzer_failures.map((item) => `${item.name}: ${item.reason}`).join(' · ') }}</p>
                  <p v-if="Object.keys(currentReport.coverage.unsupported_extensions).length">Source-like file types without an analyzer: {{ Object.entries(currentReport.coverage.unsupported_extensions).map(([extension, count]) => `${extension} (${count})`).join(', ') }}</p>
                  <p v-if="currentReport.coverage.skipped_files">{{ currentReport.coverage.skipped_files }} files exceeded source scan limits and weren't analyzed.</p>
                  <p v-if="currentReport.coverage.excluded_files">{{ currentReport.coverage.excluded_files }} source-like files in dependency, build, cache, log, generated or temporary paths were excluded.</p>
                </div>
              </details>

              <details v-if="currentReport.custom_rules?.length" class="cq-diag">
                <summary><ListChecks aria-hidden="true" />Custom rule snapshots used<span class="cq-tag">{{ currentReport.custom_rules.length }}</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <ul class="cq-diag-body cq-mono"><li v-for="rule in currentReport.custom_rules" :key="rule.rule_id">{{ rule.title }} · {{ rule.content_hash }}</li></ul>
              </details>

              <details v-if="currentReport.shadow_scoring" class="cq-diag">
                <summary><FlaskConical aria-hidden="true" />Experimental analyzer baseline<span class="cq-tag" data-tone="ai">Not used for scores</span><ChevronDown class="cq-chev" aria-hidden="true" /></summary>
                <div class="cq-diag-body"><p>These experimental scores are being evaluated and don't determine the report's official scores. Coverage and rule weights still need calibration. Each category card shows its experimental value.</p></div>
              </details>
            </section>

            <SourcePreview v-if="selectedSource && !selectedEvidenceId" :key="`${currentReport.report_id}:${selectedSource.file}:${selectedSource.line}`" :project-id="currentReport.project_id" :revision-id="currentReport.revision_id" :commit-sha="currentReport.commit_sha" :file-path="selectedSource.file" :line="selectedSource.line" @close="closeSourcePreview" />

            <!-- Findings -->
            <section v-if="reportSection === 'plan'" id="assessment-plan" class="cq-card" role="tabpanel" aria-labelledby="cq-plan-title">
              <div class="cq-sec-head">
                <h3 id="cq-plan-title" class="cq-sec-title"><ListChecks aria-hidden="true" />Improvement plan</h3>
                <button type="button" class="cq-btn cq-btn-sm cq-push" :disabled="aiPlanRunning" @click="startAi('plan')">
                  <LoaderCircle v-if="aiPlanRunning" class="cq-spin-live" aria-hidden="true" /><Sparkles v-else aria-hidden="true" />{{ aiPlanRunning ? 'Making the plan…' : aiPlan ? 'Make a new plan' : 'Make plan' }}
                </button>
              </div>
              <p v-if="!aiPlan && !aiPlanRunning" class="cq-hint">Ask the AI for an improvement plan built from this assessment: phases of tasks ordered by value for effort, each tied to its evidence.</p>
              <p v-if="aiPlanFailure" class="cq-note" data-tone="bad" role="alert">{{ aiPlanFailure }}</p>
              <p v-if="aiPlan && planIsStale" class="cq-note" data-tone="warn">Findings were marked false positive after this plan was made. Make a new plan to leave them out.</p>
              <p v-if="aiError" class="cq-note" data-tone="bad" role="alert">{{ aiError }}</p>
              <template v-if="aiPlan">
                <p class="cq-finding-text">{{ aiPlan.summary }}</p>
                <div v-for="phase in aiPlan.phases" :key="phase.name" class="cq-plan-phase">
                  <h4>{{ phase.name }}</h4>
                  <p class="cq-hint">{{ phase.goal }}</p>
                  <article v-for="task in phase.tasks" :key="task.title" class="cq-plan-task">
                    <b>{{ task.title }}</b>
                    <span class="cq-tag">effort {{ task.effort }}</span>
                    <span class="cq-tag" :data-tone="task.impact === 'high' ? 'ok' : undefined">impact {{ task.impact }}</span>
                    <span v-if="task.category" class="cq-tag">{{ categoryLabel(task.category) }}</span>
                    <p class="cq-finding-text">{{ task.why }}</p>
                    <p v-if="task.evidence_ids.length" class="cq-hint">Evidence: <button v-for="id in task.evidence_ids" :key="id" type="button" class="cq-btn cq-btn-sm" @click="jumpToEvidence(id)">{{ id.slice(0, 10) }}</button></p>
                  </article>
                </div>
                <p v-if="aiPlan.risks.length" class="cq-hint">Risks: {{ aiPlan.risks.join(' · ') }}</p>
                <p class="cq-hint">AI advice from {{ aiModelOf('plan') }}, based on this report. Nothing is changed by it.</p>
                <button type="button" class="cq-btn cq-btn-sm" @click="copyPlan(aiPlan)"><Copy aria-hidden="true" />{{ planCopied ? 'Copied' : 'Copy as Markdown' }}</button>
              </template>
            </section>

            <section v-if="reportSection === 'findings'" id="assessment-evidence" class="cq-card" role="tabpanel" aria-labelledby="cq-findings-title">
              <div class="cq-sec-head">
                <h3 id="cq-findings-title" class="cq-sec-title"><Bug aria-hidden="true" />Findings and evidence</h3>
                <span class="cq-tag">{{ reportEvidenceRows.length }}</span>
                <div v-if="findingFilters.length > 2" class="cq-filters cq-push" role="group" aria-label="Filter findings">
                  <button v-for="item in findingFilters" :key="item.id" type="button" class="cq-fchip" :data-export-filter="item.id" :aria-pressed="findingFilter === item.id" @click="findingFilter = item.id">{{ item.label }} <span>{{ item.count }}</span></button>
                </div>
              </div>
              <p v-if="reportEvidenceRows.length" class="cq-hint">Each finding appears once with its source evidence and any available trace.</p>
              <p v-if="cleanCodeReviewWithoutFinding" class="cq-note">The AI reviewed revision-matched Clean Code excerpts but didn't substantiate a specific Clean Code problem. The excerpts are review context, not findings.</p>
              <p v-if="!reportEvidenceRows.length" class="cq-note">No findings or source-level evidence were emitted. This doesn't establish that the code has no issues.</p>

              <article v-for="(row, evidenceIndex) in visibleEvidenceRows" :id="row.key" :key="row.key" :data-export-tags="rowIsAi(row) ? `ai ${rowCategory(row)}` : rowCategory(row)" class="cq-finding" :style="{ '--s': severityColor(row) }">
                <span class="cq-finding-bar" aria-hidden="true"></span>
                <div class="min-w-0">
                  <div class="cq-finding-top">
                    <b>{{ row.finding ? findingSummary(row.finding).title : evidenceLabel(row.evidenceId, evidenceIndex) }}</b>
                    <span v-if="row.finding?.tool === 'ai-semantic-review'" class="cq-tag" data-tone="ai">AI review</span>
                    <span v-else class="cq-tag" :data-tone="severityTone(row.finding?.severity)">{{ row.finding?.severity || row.evidence?.kind || 'evidence' }}</span>
                    <span class="cq-tag">{{ categoryLabel(row.finding?.category || row.evidence?.category || 'security') }}</span>
                    <span v-if="row.finding?.tool === 'live-checks'" class="cq-tag" data-tone="warn">Live check</span>
                    <span v-else-if="rowConfirmation(row)" class="cq-tag" :data-tone="confirmationTone(rowConfirmation(row)!.state)" :title="rowConfirmation(row)!.route ? `Tested on ${rowConfirmation(row)!.route}` : undefined">{{ confirmationLabel(rowConfirmation(row)!) }}</span>
                  </div>
                  <p v-if="row.finding" class="cq-finding-text">{{ findingSummary(row.finding).detail }}</p>
                  <p v-else-if="row.evidence" class="cq-finding-text">{{ row.evidence.message }}</p>
                  <details v-if="row.finding && row.evidence" class="cq-finding-more">
                    <summary>{{ row.finding.tool === 'ai-semantic-review' ? 'Cited code context' : 'Analyzer evidence' }} · {{ ruleLabel(row.evidence.rule) }}</summary>
                    <p>{{ row.evidence.message }}</p>
                  </details>
                  <p v-else-if="row.finding" class="cq-finding-text">{{ row.finding.message }}</p>
                  <div v-if="row.finding?.file || row.evidence?.file" class="cq-finding-loc">
                    <span class="cq-file">{{ row.finding?.file || row.evidence?.file }}<template v-if="row.finding?.line || row.evidence?.line">:{{ row.finding?.line || row.evidence?.line }}</template></span>
                    <span v-if="row.finding?.line === 1">· file-level anchor</span>
                    <button v-if="(row.finding?.file || row.evidence?.file) && (row.finding?.line || row.evidence?.line)" type="button" class="cq-btn cq-btn-sm" @click="openFindingSource(row.finding?.file || row.evidence?.file || '', row.finding?.line || row.evidence?.line, row.evidenceId)"><Eye aria-hidden="true" />View source</button>
                  </div>
                  <div v-if="row.finding" class="cq-fp">
                    <template v-if="markFor(row.finding)">
                      <span class="cq-tag" data-tone="ok">False positive<template v-if="markFor(row.finding)?.scope === 'global'"> · all projects</template></span>
                      <span class="cq-fp-reason">{{ markFor(row.finding)?.reason }}</span>
                      <span class="cq-hint">Left out of the score from the next assessment.</span>
                      <button type="button" class="cq-btn cq-btn-sm" @click="removeFalsePositive(markFor(row.finding)!.mark_id)">Unmark</button>
                    </template>
                    <button v-else-if="fpDraft?.evidenceId !== row.evidenceId" type="button" class="cq-btn cq-btn-sm" @click="openFalsePositive(row)"><Flag aria-hidden="true" />Mark false positive</button>
                    <form v-if="fpDraft?.evidenceId === row.evidenceId && row.finding" class="cq-fp-form" @submit.prevent="saveFalsePositive(row.finding)">
                      <label>Why is this a false positive?
                        <textarea v-model="fpDraft.reason" class="cq-input" rows="2" maxlength="300" required placeholder="Short reason, e.g. generated code that is never deployed"></textarea>
                      </label>
                      <label>Remember it for
                        <select v-model="fpDraft.scope" class="cq-input"><option value="project">This project</option><option value="global">All projects</option></select>
                      </label>
                      <p class="cq-hint">Matches this rule in this category, not this file or line. Later assessments leave it out of the score and tell the AI your reason.</p>
                      <div class="cq-fp-actions">
                        <button type="submit" class="cq-btn cq-btn-sm" data-variant="primary" :disabled="fpSaving || fpDraft.reason.trim().length < 3"><LoaderCircle v-if="fpSaving" class="cq-spin" aria-hidden="true" />Save</button>
                        <button type="button" class="cq-btn cq-btn-sm" :disabled="fpSaving" @click="fpDraft = null">Cancel</button>
                      </div>
                    </form>
                  </div>
                  <div v-if="row.finding && row.finding.file" class="cq-ai">
                    <button v-if="!aiFixFor(row.evidenceId) && !aiFixRunning(row.evidenceId)" type="button" class="cq-btn cq-btn-sm" @click="startAi('fix', row.evidenceId)"><Sparkles aria-hidden="true" />Suggest fix</button>
                    <span v-if="aiFixRunning(row.evidenceId)" class="cq-tag" data-tone="warn" role="status"><LoaderCircle class="cq-spin-live" aria-hidden="true" />Writing a fix…</span>
                    <span v-if="aiFixFailure(row.evidenceId)" class="cq-note" data-tone="bad" role="alert">{{ aiFixFailure(row.evidenceId) }}</span>
                    <details v-if="aiFixFor(row.evidenceId)" class="cq-finding-more cq-ai-fix" open>
                      <summary>AI suggested fix · {{ aiFixFor(row.evidenceId)!.confidence }} confidence</summary>
                      <p><b>{{ aiFixFor(row.evidenceId)!.summary }}</b></p>
                      <p>{{ aiFixFor(row.evidenceId)!.fix }}</p>
                      <ol v-if="aiFixFor(row.evidenceId)!.steps.length"><li v-for="step in aiFixFor(row.evidenceId)!.steps" :key="step">{{ step }}</li></ol>
                      <pre v-if="aiFixFor(row.evidenceId)!.patch" class="cq-fix-diff">{{ aiFixFor(row.evidenceId)!.patch }}</pre>
                      <p v-if="aiFixFor(row.evidenceId)!.risks.length" class="cq-hint">Risks: {{ aiFixFor(row.evidenceId)!.risks.join(' · ') }}</p>
                      <p v-if="aiFixFor(row.evidenceId)!.tests.length" class="cq-hint">Test: {{ aiFixFor(row.evidenceId)!.tests.join(' · ') }}</p>
                      <p class="cq-hint">AI advice from {{ aiModelOf('fix', row.evidenceId) }}. It is not applied; review it before using it.</p>
                      <div class="cq-fp-actions">
                        <button v-if="modules.on('chat')" type="button" class="cq-btn cq-btn-sm" @click="askAgentToApplyAiFix(row.finding, aiFixFor(row.evidenceId)!)">Ask the agent to apply</button>
                        <button type="button" class="cq-btn cq-btn-sm" @click="startAi('fix', row.evidenceId)"><RefreshCw aria-hidden="true" />Regenerate</button>
                      </div>
                    </details>
                  </div>
                  <details v-if="row.finding?.fix_diff" class="cq-finding-more">
                    <summary>Suggested fix from {{ ruleLabel(row.finding.rule) }}</summary>
                    <pre class="cq-fix-diff">{{ row.finding.fix_diff }}</pre>
                    <button v-if="modules.on('chat')" type="button" class="cq-btn cq-btn-sm" @click="askAgentToApplyFix(row.finding)">Ask the agent to apply</button>
                  </details>
                  <ol v-if="row.evidence?.trace?.nodes?.length" class="cq-trace">
                    <li v-for="(node, index) in row.evidence.trace.nodes" :key="`${node.file}:${node.start_line}:${node.symbol}`">
                      <span class="cq-trace-sym">{{ node.symbol }}</span>
                      <span> · {{ node.file }}:{{ node.start_line }}–{{ node.end_line }}</span>
                      <span v-if="index < (row.evidence?.trace?.edges.length || 0)"> · calls →</span>
                    </li>
                  </ol>
                  <p v-if="row.evidence?.trace?.nodes?.length" class="cq-hint">Call reachability only; this trace doesn't prove that a specific input value reaches the operation.</p>
                  <SourcePreview v-if="selectedSource && selectedEvidenceId === row.evidenceId" :key="`${currentReport.report_id}:${selectedSource.file}:${selectedSource.line}`" class="cq-finding-source" :project-id="currentReport.project_id" :revision-id="currentReport.revision_id" :commit-sha="currentReport.commit_sha" :file-path="selectedSource.file" :line="selectedSource.line" @close="closeSourcePreview" />
                </div>
              </article>
              <p v-if="reportEvidenceRows.length && !visibleEvidenceRows.length" class="cq-note">No findings match this filter.</p>
              <p v-if="fpError" role="alert" class="cq-note" data-tone="bad">{{ fpError }}</p>
              <div v-if="currentReport.false_positives?.suppressed?.length" class="cq-card cq-fp-list">
                <h3>Marked false positive · left out of this score ({{ currentReport.false_positives.suppressed.length }})</h3>
                <p class="cq-hint">Reviewers marked these as false positives. They are kept here for transparency and were not counted.</p>
                <article v-for="item in currentReport.false_positives.suppressed" :key="item.evidence_id" class="cq-fp-item">
                  <span class="cq-tag">{{ categoryLabel(item.category) }}</span>
                  <b>{{ ruleLabel(item.rule) }}</b>
                  <span v-if="item.file" class="cq-file">{{ item.file }}<template v-if="item.line">:{{ item.line }}</template></span>
                  <span class="cq-fp-reason">{{ item.false_positive.reason }}</span>
                  <span v-if="item.false_positive.scope === 'global'" class="cq-tag" data-tone="ok">all projects</span>
                  <button type="button" class="cq-btn cq-btn-sm" @click="removeFalsePositive(item.false_positive.mark_id)">Unmark</button>
                </article>
              </div>
            </section>
          </div>

          <div v-else-if="loadingReport" class="cq-card cq-inline" role="status"><LoaderCircle class="cq-spin" aria-hidden="true" />Loading report…</div>
          <div v-else-if="!loadingHistory && !history.length" class="cq-empty">
            <span class="cq-empty-icon"><Gauge aria-hidden="true" /></span>
            <h2>No assessment reports yet</h2>
            <p>Pick weights in Assessment setup, or keep the equal-weight default, then assess this indexed revision.</p>
            <button type="button" class="cq-btn cq-btn-lg" data-variant="primary" :disabled="!canAssess" @click="startAssessment"><Play aria-hidden="true" />Assess this revision</button>
          </div>
        </div>

        <!-- History rail -->
        <aside class="cq-rail" aria-labelledby="cq-history-title">
          <div class="cq-card">
            <div class="cq-sec-head">
              <h2 id="cq-history-title" class="cq-sec-title">Report history</h2>
              <LoaderCircle v-if="loadingHistory" class="cq-spin cq-push" aria-hidden="true" />
            </div>
            <p class="cq-hint">{{ history.length }} saved for this project</p>
            <div v-if="trend.length > 1" class="cq-spark" role="img" :aria-label="`Overall score trend across ${trend.length} reports`">
              <i v-for="item in trend" :key="item.id" :class="{ 'is-on': item.id === selectedReportId, 'is-empty': item.score == null }" :style="{ height: `${Math.max(6, item.score ?? 6)}%` }" :title="`${shortDate(item.date)} · ${item.score ?? 'no overall score'}`"></i>
            </div>
            <div v-if="trend.length > 1" class="cq-spark-labels"><span>{{ shortDate(trend[0].date) }}</span><span>{{ shortDate(trend[trend.length - 1].date) }}</span></div>

            <div v-if="history.length" class="cq-history">
              <div v-for="report in history" :key="report.report_id" class="cq-hist" :aria-current="selectedReportId === report.report_id ? 'true' : undefined">
                <button type="button" class="cq-hist-main" :aria-label="`Show assessment report from ${formatDate(report.created_at)}`" :aria-pressed="selectedReportId === report.report_id" :aria-busy="selectedReportId === report.report_id && loadingReport" @click="chooseReport(report.report_id)">
                  <span class="cq-hist-score">{{ report.overall_score ?? '—' }}</span>
                  <span class="cq-hist-meta">
                    <b>{{ formatDate(report.created_at) }}</b>
                    <span>{{ report.commit_sha?.slice(0, 12) || report.revision_id }} · {{ report.coverage }} files</span>
                    <span>{{ formatTokenUsage(report.token_usage, report.provider) }}</span>
                  </span>
                </button>
                <button type="button" class="cq-hist-del cq-hist-export" :aria-label="`Export assessment from ${formatDate(report.created_at)} as HTML`" :title="exportingReportId === report.report_id ? 'Preparing export' : 'Export as HTML'" :disabled="!!exportingReportId" @click="exportHistoryReport(report.report_id)">
                  <LoaderCircle v-if="exportingReportId === report.report_id" class="cq-spin" aria-hidden="true" /><Download v-else aria-hidden="true" />
                </button>
                <button type="button" class="cq-hist-del" :aria-label="`Delete assessment from ${formatDate(report.created_at)}`" :title="deletingReportId === report.report_id ? 'Deleting report' : 'Delete report'" :disabled="!!deletingReportId" @click="deleteTarget = report; deleteReportError = ''">
                  <LoaderCircle v-if="deletingReportId === report.report_id" class="cq-spin" aria-hidden="true" /><Trash2 v-else aria-hidden="true" />
                </button>
              </div>
            </div>
            <p v-else-if="!loadingHistory" class="cq-hint">Reports from every indexed revision in this project will appear here.</p>
          </div>
        </aside>
      </div>

      <!-- ================= Compare ================= -->
      <div v-else-if="activeTab === 'compare'" id="quality-compare-panel" role="tabpanel" aria-labelledby="quality-compare-tab">
        <section class="cq-card">
          <div class="cq-sec-head"><h2 class="cq-sec-title"><GitCompareArrows aria-hidden="true" />Compare saved reports</h2></div>
          <p class="cq-hint">Choose two reports from {{ selectedProject?.project_id || 'this project' }} to compare their scores and findings.</p>
          <div class="cq-cmp-pick">
            <label class="cq-field">Earlier report
              <select v-model="leftCompareId" class="cq-input"><option value="">Select a report</option><option v-for="report in history" :key="report.report_id" :value="report.report_id">{{ formatDate(report.created_at) }} · {{ report.overall_score ?? 'Unscored' }}</option></select>
            </label>
            <span class="cq-cmp-arrow" aria-hidden="true"><ArrowRight /></span>
            <label class="cq-field">Later report
              <select v-model="rightCompareId" class="cq-input"><option value="">Select a report</option><option v-for="report in history" :key="report.report_id" :value="report.report_id">{{ formatDate(report.created_at) }} · {{ report.overall_score ?? 'Unscored' }}</option></select>
            </label>
          </div>
          <template v-if="compareReports[0] && compareReports[1]">
            <div v-if="!compareIsEquivalent" class="cq-banner" data-tone="warn"><AlertCircle aria-hidden="true" /><span class="cq-banner-text">Scoring inputs, coverage, weights or provenance differ. Treat score deltas as non-equivalent.</span></div>
            <div class="cq-cmp-rows">
              <div v-for="category in categories" :key="category.id" class="cq-cmp-row" :style="{ '--c': categoryMeta[category.id].color }">
                <span>{{ category.label }}</span>
                <div class="cq-cmp-bars">
                  <div><span class="cq-cmp-val">{{ formatScore(reportCategoryScore(compareReports[0], category.id)) }}</span><span class="cq-cmp-bar" data-old><i :style="{ transform: `scaleX(${(reportCategoryScore(compareReports[0], category.id) ?? 0) / 100})` }"></i></span></div>
                  <div><span class="cq-cmp-val">{{ formatScore(reportCategoryScore(compareReports[1], category.id)) }}</span><span class="cq-cmp-bar"><i :style="{ transform: `scaleX(${(reportCategoryScore(compareReports[1], category.id) ?? 0) / 100})` }"></i></span></div>
                </div>
                <span v-if="scoreDelta(category.id) != null" class="cq-delta" :data-dir="(scoreDelta(category.id) || 0) >= 0 ? 'up' : 'down'">
                  <ArrowUpRight v-if="(scoreDelta(category.id) || 0) >= 0" aria-hidden="true" /><ArrowDownRight v-else aria-hidden="true" />{{ Math.abs(scoreDelta(category.id) || 0) }}
                </span>
                <span v-else class="cq-delta">—</span>
                <span v-if="categoryProducerChanges[category.id]" class="cq-delta" data-tone="warn" :title="categoryProducerChanges[category.id]">Non-equivalent: {{ categoryProducerChanges[category.id] }}</span>
              </div>
            </div>
            <p class="cq-hint">Evaluator tokens: <strong>{{ formatTokenUsage(compareReports[0].token_usage, compareReports[0].provider) }} → {{ formatTokenUsage(compareReports[1].token_usage, compareReports[1].provider) }}</strong></p>
            <div class="cq-diff">
              <div class="cq-diff-col"><h3 data-tone="ok">New findings · {{ findingChanges.added.length }}</h3><p v-for="item in findingChanges.added.slice(0, 12)" :key="item.evidence_id"><span class="cq-file">{{ item.file }}:{{ item.line }}</span> · {{ item.message }}</p></div>
              <div class="cq-diff-col"><h3>No longer present · {{ findingChanges.removed.length }}</h3><p v-for="item in findingChanges.removed.slice(0, 12)" :key="item.evidence_id"><span class="cq-file">{{ item.file }}:{{ item.line }}</span> · {{ item.message }}</p></div>
            </div>
          </template>
          <p v-else-if="history.length < 2" class="cq-note">You need at least two saved reports to compare results.</p>
          <p v-else class="cq-note">Choose two saved reports to compare their category scores and findings.</p>
        </section>
      </div>

      <div v-else-if="activeTab === 'regression'" id="quality-regression-panel" role="tabpanel" aria-labelledby="quality-regression-tab" class="cq-legacy">
        <RegressionCheck @ask-agent="(prompt: string) => emit('askAgent', prompt)" @open-tests="openTests" :project-id="selectedProject?.project_id || ''" :candidate-revision-id="selectedProject?.revision_id || ''"
                         :revisions="projects.filter((item) => item.project_id === selectedProject?.project_id)" />
      </div>
      <div v-else-if="activeTab === 'tests'" id="quality-tests-panel" role="tabpanel" aria-labelledby="quality-tests-tab" class="cq-legacy">
        <TestsView @ask-agent="(prompt: string) => emit('askAgent', prompt)" :project-id="selectedProject?.project_id || ''" :candidate-revision-id="selectedProject?.revision_id || ''"
                   :revisions="projects.filter((item) => item.project_id === selectedProject?.project_id)" :preferred-check-id="testsCheckId" />
      </div>
      <div v-else-if="activeTab === 'release-gate'" id="quality-release-gate-panel" role="tabpanel" aria-labelledby="quality-release-gate-tab" class="cq-legacy">
        <ReleaseGate :project-id="selectedProject?.project_id || ''" :candidate-commit="selectedProject?.commit_sha || ''"
                     :can-operate="mayOperate(roles, selectedProject?.project_id || '')" />
      </div>
      <div v-else-if="activeTab === 'performance'" id="quality-performance-panel" role="tabpanel" aria-labelledby="quality-performance-tab" class="cq-legacy">
        <PerformanceSetup :project-id="selectedProject?.project_id || ''" :revision-id="selectedProject?.revision_id || ''" />
      </div>
      <div v-else-if="activeTab === 'rules'" id="quality-rules-panel" role="tabpanel" aria-labelledby="quality-rules-tab" class="cq-legacy">
        <RuleManager :project-id="selectedProject?.project_id || ''" :revision-id="selectedProject?.revision_id || ''" />
      </div>
      </template>
    </div>
    <LiveAuthModal v-if="liveAuth" :key="liveAuth.runId" :request="liveAuth.request"
      :url="`${assessmentRunPath(liveAuth.projectId, liveAuth.revisionId)}/${encodeURIComponent(liveAuth.runId)}/authenticate`"
      @done="liveAuth = null" />
  </section>
  <ConfirmModal :show="!!deleteTarget" title="Delete assessment report?" :message="deleteTarget ? `This permanently removes the report from ${formatDate(deleteTarget.created_at)} and comparison history. This cannot be undone.` : ''" confirm-label="Delete report" :busy="!!deletingReportId" :error="deleteReportError" @confirm="removeReport" @cancel="deleteTarget = null; deleteReportError = ''" />
  <ConfirmModal :show="!!revisionDeleteTarget" title="Remove project revision?" :message="revisionDeleteTarget ? `Permanently remove ${revisionDeleteTarget.project_id} (${revisionDeleteTarget.revision_id}), its uploaded source, graph, vectors, assessment reports and configured runtime telemetry. Other revisions and shared project settings remain. This cannot be undone.` : ''" confirm-label="Remove revision" :busy="deletingRevision" :error="revisionDeleteError" @confirm="removeRevision" @cancel="revisionDeleteTarget = null; revisionDeleteError = ''" />
</template>

<style scoped>
.cq-steps { list-style: none; margin: 0.5rem 0 0; padding: 0; max-height: 12rem; overflow: auto; display: grid; gap: 0.15rem; font-family: var(--font-mono); font-size: 0.75rem; line-height: 1.55; color: var(--shell-text); }
.cq-steps li[data-state="done"] { color: var(--shell-text-3); }
</style>
