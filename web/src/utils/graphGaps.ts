/** What the code graph of a revision lacks, in plain words (the API's `graph_gaps`; .archcore/graph-gaps/graph-gaps.spec.md clause 15). */
export interface GraphGap {
  language: string;
  code: string;
  files?: number | null;
  files_read?: number | null;
  cross_file_share?: number | null;
  imports?: number | null;
  imports_unresolved?: number | null;
  routes_assumed?: number | null;
  references?: number | null;
  max_references?: number | null;
  limits?: string[] | null;
}

const NAMES: Record<string, string> = { php: 'PHP', typescript: 'TypeScript', javascript: 'JavaScript', vue: 'Vue', python: 'Python', java: 'Java',
  go: 'Go', ruby: 'Ruby', rust: 'Rust', csharp: 'C#', cpp: 'C++', c: 'C' };
const LIMITS: Record<string, string> = { max_files: 'the number of files', file_count_limit: 'the number of files', max_definitions: 'the number of classes, methods and functions',
  max_references: 'the number of references', run_timeout: 'the time for one run', request_timeout: 'the time for some answers' };

const count = (value: number | null | undefined): string => (value ?? 0).toLocaleString('en-US');
const files = (value: number | null | undefined): string => `${count(value)} ${value === 1 ? 'file' : 'files'}`;

/** One warning: what was found, and what the user can miss because of it. Empty for a code this version does not know. */
export function describeGap(gap: GraphGap): string {
  const name = NAMES[gap.language] ?? gap.language;
  const share = gap.cross_file_share == null ? 'No calls' : `Only ${Math.round(gap.cross_file_share * 100)}% of the calls that were found`;
  switch (gap.code) {
    case 'language_not_read':
      return `${name}: none of its ${files(gap.files)} could be read. Search, chat and impact know nothing about them.`;
    case 'few_cross_file_calls':
      return gap.cross_file_share == null
        ? `${name}: ${share.toLowerCase()} were found in ${files(gap.files_read)}. Impact and chat can miss callers.`
        : `${name}: ${share} lead to another file. Impact and chat can miss callers in other files.`;
    case 'imports_unresolved':
      return `${name}: ${count(gap.imports_unresolved)} of ${count(gap.imports)} imports of project files lead nowhere, often because of an alias or generated code. Calls behind them are missing.`;
    case 'routes_assumed':
      return `${name}: ${files(gap.routes_assumed)} with routes ${gap.routes_assumed === 1 ? 'is' : 'are'} loaded in a way that could not be followed. A prefix or middleware can be missing from those routes, so they are shown as possible matches.`;
    case 'limit_reached':
      return `${name}: reading stopped at a limit (${(gap.limits ?? []).map((limit) => LIMITS[limit] ?? limit).join(', ')}). Callers can be missing.`;
    case 'limit_near':
      return `${name}: ${count(gap.references)} of at most ${count(gap.max_references)} references are used. Nothing is missing yet; an operator can raise the limit before the project outgrows it.`;
    default:
      return '';
  }
}

/** A call that Runtime saw and the code graph does not have. */
export interface RuntimeLead {
  caller: string;
  callee: string;
  caller_file?: string | null;
  calls?: number | null;
}

export const SHOWN_LEADS = 10;

export const describeLead = (lead: RuntimeLead): string =>
  `${lead.caller} → ${lead.callee}${lead.calls ? ` (${count(lead.calls)} ${lead.calls === 1 ? 'time' : 'times'})` : ''}`;

export const describeGaps = (gaps: GraphGap[] | null | undefined): string[] => (gaps ?? []).map(describeGap).filter(Boolean);
