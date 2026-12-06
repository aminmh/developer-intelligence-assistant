/** Categories of imported Sentry issues, read from what an issue stores (exception type, message, Sentry's issue type). */
export type CategoryId = 'slow-query' | 'n-plus-one' | 'database' | 'validation' | 'access' | 'template' | 'runtime';

export const CATEGORIES: ReadonlyArray<{ id: CategoryId; label: string }> = [
  { id: 'slow-query', label: 'Slow queries' },
  { id: 'n-plus-one', label: 'N+1 queries' },
  { id: 'database', label: 'Database' },
  { id: 'validation', label: 'Validation & bad requests' },
  { id: 'access', label: 'Not found & access' },
  { id: 'template', label: 'Templates' },
  { id: 'runtime', label: 'Application errors' },
];

type Categorizable = { exception_type: string; normalized_message: string; issue_type?: string | null; duration_ms?: number | null };

const SQL = /^\s*(select|insert|update|delete|with|call|replace)\b/i;

export const categoryOf = (issue: Categorizable): CategoryId => {
  const type = issue.issue_type || '';
  if (type.includes('n_plus_one')) return 'n-plus-one';
  if (type.includes('slow_db') || issue.duration_ms != null || SQL.test(issue.normalized_message)) return 'slow-query';
  if (/doctrine\\dbal|doctrine\\orm|pdoexception|sqlstate|redis|connectionexception|connectionlost/i.test(issue.exception_type)) return 'database';
  if (/badrequest|formexception|validat|unexpectedvalue|invalidargument|requestvalidator/i.test(issue.exception_type)) return 'validation';
  if (/notfound|accessdenied|unauthori|forbidden|authentication/i.test(issue.exception_type)) return 'access';
  if (/twig|template/i.test(issue.exception_type)) return 'template';
  return 'runtime';
};

export const categoryLabel = (id: CategoryId) => CATEGORIES.find((category) => category.id === id)?.label ?? id;

/** "1.5 s" above a second, else "320 ms". */
export const formatDuration = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(ms >= 10_000 ? 0 : 1)} s` : `${ms} ms`);
