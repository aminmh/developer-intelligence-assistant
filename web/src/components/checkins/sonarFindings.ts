// Pure helpers for the SonarQube findings list in Check-ins.
export type SonarIssue = {
  key: string; rule: string; severity: string; type: string; status: string;
  file: string; line: number | null; message: string; tags: string[]; created_at: string | null;
};
export type SonarIssueFilter = { severities: string[]; types: string[] };

/** SonarQube severities, worst first. */
export const SEVERITIES = ['blocker', 'critical', 'major', 'minor', 'info'] as const;

/** 4 for blocker down to 0 for info; an unknown severity ranks last. */
export const severityRank = (severity: string): number => {
  const index = SEVERITIES.indexOf(severity as typeof SEVERITIES[number]);
  return index === -1 ? 0 : SEVERITIES.length - 1 - index;
};

/** Keeps issues matching every non-empty group of the filter. */
export const filterIssues = (issues: SonarIssue[], filter: SonarIssueFilter): SonarIssue[] => issues.filter((issue) =>
  (!filter.severities.length || filter.severities.includes(issue.severity))
  && (!filter.types.length || filter.types.includes(issue.type)));
