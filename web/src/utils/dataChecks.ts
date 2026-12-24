import type { NormalizedSchema, RuntimeSchemaSource } from '../types';
import { jsonResponse, RUNTIME_SCHEMA_HELPER } from './runtimeSchema';

/**
 * Data checks in the browser (.archcore/data-repair/data-checks-and-repair.spec.md): the calls, the form that builds a
 * check, and its plain words. A check is structured data. SQL is rendered by the API and the helper, never here.
 */
export type CheckKind = 'orphan' | 'allowed_values' | 'required_when' | 'order' | 'range' | 'aggregate_match' | 'duplicate';
export type Constant = { type: string; value: string | boolean };
export type Expression = { op: string; name?: string; type?: string; value?: string | boolean; child?: string; digits?: number; args?: Expression[] };
export type Definition = {
  kind: CheckKind; namespace: string | null; table: string; columns: string[];
  parameters: Record<string, any>; filter: Expression | null;
};
export type CheckRun = {
  run_id: string; check_version: number; older_version: boolean; rows_checked: number; bad_rows: number;
  missing_parents: number | null; soft_deleted_parents: number | null; earliest: string | null; latest: string | null;
  environment: string; engine: string; engine_version: string; database: string; ran_at: string; ran_by: string;
};
export type SavedCheck = {
  check_id: string; version: number; status: 'draft' | 'confirmed' | 'dismissed'; origin: string; kind: CheckKind;
  namespace: string; table: string; definition: Definition; latest_run?: CheckRun | null;
  source_references: SourceReference[]; updated_by: string;
};
export type SourceReference = { file: string; line: number; symbol?: string | null };
/** A check that is not saved yet: guessed from the database, or drafted by the model with its evidence. */
export type Suggestion = {
  definition: Definition; digest: string; origin: 'database' | 'drafted_by_ai'; reason: string; guessed_from?: 'structure' | 'names';
  source_references?: SourceReference[]; revision_id?: string; rule_document_id?: string | null; rule_title?: string | null; gaps?: string[];
};
export type DraftAnswer = (Suggestion & { status: 'draft'; gaps: string[] }) | { status: 'none'; reason: string; gaps: string[] };
export type CheckTable = {
  namespace: string | null; name: string; columns: Array<{ name: string; type: string }>; primaryKey: string[];
  enums: Record<string, string[]>;
  foreignKeys: Array<{ columns: string[]; target_namespace: string | null; target_table: string; target_columns: string[] }>;
};
export type EnvironmentSettings = {
  environments: Array<{ environment: string; enabled: boolean }>; can_operate: boolean; can_administer: boolean;
  reporting: Array<{ environment: string; production_name: boolean }> | null;
};
export type DatabaseChoices = {
  engine: string; version: string; databases: string[]; configured_database: string | null; schemas: string[]; configured_schemas: string[];
};
export type Sample = { key: Record<string, string | null>; values: Record<string, string | null> };
export type SignedResult = Record<(typeof SIGNED_FIELDS)[number], any>;
export type RunOutcome = {
  status: 'ok' | 'timed_out' | 'schema_mismatch'; detail: string; samples: Sample[];
  counts: { rows_checked: number; bad_rows: number } | null;
  /** Null when nothing was counted, or when the counts could not be stored. */
  run: CheckRun | null;
};
export type RepairRule = 'set_null' | 'set_value' | 'set_column' | 'map_values' | 'recalculate';
export type Repair = { rule: RepairRule; column: string; value?: Constant; source?: string; mapping?: Array<{ from: Constant; to: Constant }> };
export type RepairPreview = {
  status: 'ok' | 'timed_out' | 'schema_mismatch'; detail: string; result: SignedResult | null;
  samples: Array<{ key: Record<string, string>; old: string | null; new: string | null }>;
  update: { triggers: string[]; triggers_known: boolean; on_update: string[] };
};
export type PackageRecord = { repair_id: string; rule: RepairRule; column_name: string; repair_table: string; row_limit: number; downloaded_by: string; downloaded_at: string };
export type RepairPackage = { repair: PackageRecord; files: Array<{ name: string; content: string }>; archive: { name: string; base64: string } };
type Request = (url: string, init?: RequestInit) => Promise<Response>;

const SIGNED_FIELDS = ['operation', 'summary', 'provenance', 'sub', 'origin', 'expires_at', 'receipt'] as const;
const HOUR = 3_600_000;

// ---- Calls ---------------------------------------------------------------------------------------------------------

/** The local helper did not answer. The query can still be downloaded and run by hand. */
export class HelperUnavailable extends Error {}

export async function dataCheckRequest<T = any>(request: Request, projectId: string, path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await request(`/api/runtime/projects/${encodeURIComponent(projectId)}/data-checks${path}`, {
    method, ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
  return response.status === 204 ? undefined as T : jsonResponse(response);
}

async function askHelper(request: Request, helper: Request, projectId: string, operation: 'describe' | 'check' | 'preview', scope: object, extra: object, body: object): Promise<any> {
  const { token } = await dataCheckRequest<{ token: string }>(request, projectId, '/authorization', 'POST', { operation, ...scope, ...extra });
  let response: Response;
  try {
    response = await helper(`${RUNTIME_SCHEMA_HELPER}/runtime-data-checks/${operation}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ ...scope, ...body }), signal: AbortSignal.timeout(60_000),
    });
  } catch {
    throw new HelperUnavailable('The local Runtime helper did not respond. Start the helper on this computer, or download the query and run it yourself.');
  }
  return jsonResponse(response);
}

/** Only the fields the helper signed, whatever else came with them. This is what keeps row values out of the API. */
const signedPart = (result: any): SignedResult =>
  Object.fromEntries(SIGNED_FIELDS.map(field => [field, result?.[field]])) as SignedResult;

export async function describeDatabase(request: Request, projectId: string, source: RuntimeSchemaSource, database = '', schemas: string[] = [], helper: Request = fetch):
Promise<DatabaseChoices & { result: SignedResult | null }> {
  const answer = await askHelper(request, helper, projectId, 'describe', { source, ...(database ? { database } : {}), ...(schemas.length ? { schemas } : {}) }, {}, {});
  return { ...answer, result: answer.result ? signedPart(answer.result) : null };
}

/** Runs a saved check on this computer, then stores its counts. The sample rows stay with the caller. */
export async function runCheck(request: Request, projectId: string, check: SavedCheck, source: RuntimeSchemaSource, database: string, helper: Request = fetch): Promise<RunOutcome> {
  const answer = await askHelper(request, helper, projectId, 'check', { source, database },
    { check_id: check.check_id, version: check.version }, { check: check.definition });
  if (answer.status !== 'ok') return { status: answer.status, detail: answer.detail || '', samples: [], counts: null, run: null };
  const { rows_checked, bad_rows } = answer.result.summary;
  const found = { status: 'ok' as const, samples: answer.samples, counts: { rows_checked, bad_rows } };
  try {
    const { run } = await dataCheckRequest<{ run: CheckRun }>(request, projectId, `/checks/${check.check_id}/runs`, 'POST', signedPart(answer.result));
    return { ...found, detail: '', run };
  } catch (cause: any) {
    return { ...found, detail: `The counts were not saved: ${cause.message}`, run: null };
  }
}

/** What a repair would change, calculated on this computer. The rows stay with the caller, and only the signed part goes on. */
export async function previewRepair(request: Request, projectId: string, check: SavedCheck, repair: Repair, source: RuntimeSchemaSource, database: string, helper: Request = fetch): Promise<RepairPreview> {
  const answer = await askHelper(request, helper, projectId, 'preview', { source, database },
    { check_id: check.check_id, version: check.version, repair }, { check: check.definition, repair });
  return { status: answer.status, detail: answer.detail || '', samples: answer.samples ?? [], result: answer.result ? signedPart(answer.result) : null,
    update: answer.update ?? { triggers: [], triggers_known: false, on_update: [] } };
}

export const requestPackage = (request: Request, projectId: string, check: SavedCheck, repair: Repair, preview: SignedResult, rowLimit: number,
  cause: 'fixed' | 'not_fixed' | 'unknown', revision: string) => dataCheckRequest<RepairPackage>(request, projectId, `/checks/${check.check_id}/package`, 'POST',
  { repair, version: check.version, preview: signedPart(preview), row_limit: rowLimit, cause, ...(cause === 'fixed' ? { cause_revision: revision } : {}) });

/** Asks the external model for a check. It gets the structure of the tables and never a row. */
export const draftCheck = (request: Request, projectId: string, description: string, table: CheckTable, tables: CheckTable[], engine: string) =>
  dataCheckRequest<DraftAnswer>(request, projectId, '/draft', 'POST', { description, engine, table: tables.indexOf(table),
    tables: tables.map(({ namespace, name, columns, primaryKey, foreignKeys, enums }) => ({ namespace, name, columns, primary_key: primaryKey, foreign_keys: foreignKeys, enums })) });

/** What the API stores for an accepted suggestion or draft. */
export const newCheck = (from: Suggestion, definition = from.definition) => ({ definition, origin: from.origin,
  ...(from.source_references?.length ? { source_references: from.source_references, revision_id: from.revision_id ?? '' } : {}),
  ...(from.rule_document_id ? { rule_document_id: from.rule_document_id } : {}) });

// ---- Tables --------------------------------------------------------------------------------------------------------

/** On MySQL and MariaDB a namespace is the name of the database, which a check leaves open. */
export const namesSchema = (engine: string) => engine === 'postgresql';
export const tableKey = (table: { namespace: string | null; name: string }) => JSON.stringify([table.namespace, table.name]);

/** The base tables of a described database. A partition is left out, because its parent has the same rows. */
export function liveTables(summary: { schema: any; facts: any[] }): CheckTable[] {
  const facts = new Map(summary.facts.map(fact => [JSON.stringify([fact.namespace, fact.table]), fact]));
  return summary.schema.tables.flatMap((table: any): CheckTable[] => {
    const fact = facts.get(JSON.stringify([table.namespace, table.name]));
    if (!fact?.base_table || fact.partition) return [];
    const names = new Map(table.columns.map((column: any) => [column.id, column.name]));
    const primary = table.keys.find((key: any) => key.kind === 'primary');
    return [{ namespace: table.namespace, name: table.name, enums: fact.enums,
      foreignKeys: fact.foreign_keys.map(({ columns, target_namespace, target_table, target_columns }: any) => ({ columns, target_namespace, target_table, target_columns })),
      columns: table.columns.map((column: any) => ({ name: column.name, type: column.type })),
      primaryKey: (primary?.column_ids ?? []).map((id: string) => names.get(id)) }];
  });
}

/** The schema on the page, for a developer whose database is out of reach. */
export function savedTables(schema: NormalizedSchema | null): CheckTable[] {
  const byId = new Map((schema?.tables ?? []).map(table => [table.id, table]));
  return (schema?.tables ?? []).map(table => ({ namespace: table.schema || null, name: table.name, enums: {},
    columns: table.fields.map(field => ({ name: field.name, type: field.type })),
    foreignKeys: (schema?.refs ?? []).flatMap(ref => {
      const target = byId.get(ref.targetTable);
      return ref.sourceTable === table.id && target ? [{ columns: [ref.sourceColumn], target_namespace: target.schema || null, target_table: target.name, target_columns: [ref.targetColumn] }] : [];
    }),
    primaryKey: table.fields.filter(field => field.primaryKey).map(field => field.name) }));
}

export type TableDifference = { table: string; missing: boolean; onlySaved: string[]; onlyLive: string[] };

/** Where the schema on the page disagrees with the database, by name. Null when they have no table in common. */
export function compareTables(saved: CheckTable[], live: CheckTable[]): TableDifference[] | null {
  const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();
  const find = (table: CheckTable) => live.find(item => same(item.name, table.name) && item.namespace === table.namespace)
    ?? live.find(item => same(item.name, table.name));
  if (!saved.some(find)) return null;
  return saved.flatMap((table): TableDifference[] => {
    const match = find(table);
    if (!match) return [{ table: table.name, missing: true, onlySaved: [], onlyLive: [] }];
    const without = (from: CheckTable, other: CheckTable) => from.columns.map(column => column.name)
      .filter(name => !other.columns.some(column => same(column.name, name)));
    const onlySaved = without(table, match), onlyLive = without(match, table);
    return onlySaved.length || onlyLive.length ? [{ table: table.name, missing: false, onlySaved, onlyLive }] : [];
  });
}

/** Whether a check is about this database at all. An unknown engine or database hides nothing. */
export function belongsTo(check: { definition: Definition }, engine: string, database: string): boolean {
  const { namespace } = check.definition;
  if (!engine) return true;
  return namesSchema(engine) ? namespace !== null : namespace === null || !database || namespace === database;
}

export const isAbout = (definition: Definition, table: CheckTable) =>
  definition.table === table.name && (definition.namespace === null || table.namespace === null || definition.namespace === table.namespace);

// ---- Column types --------------------------------------------------------------------------------------------------

export function constantType(columnType: string): 'integer' | 'decimal' | 'boolean' | 'date' | 'datetime' | 'text' {
  const type = columnType.toLowerCase().trim();
  if (type.endsWith('[]')) return 'text';
  if (/^(tiny|small|medium|big)?(int|integer|serial)\d?\b/.test(type)) return 'integer';
  if (/^(numeric|decimal|number|real|double|float\d?)\b/.test(type)) return 'decimal';
  if (/^bool(ean)?\b/.test(type)) return 'boolean';
  if (type === 'date') return 'date';
  return /^(timestamp|datetime)/.test(type) ? 'datetime' : 'text';
}
export const isMoment = (type: string) => ['date', 'datetime'].includes(constantType(type));
/** A point in time, which reads differently in each time zone. */
export const hasTimeZone = (type: string) => /^timestamp\b.*with time zone$/i.test(type) || /^timestamp(\(\d\))?$/i.test(type);
export const isNumber = (type: string) => ['integer', 'decimal'].includes(constantType(type));

/** A likely "last changed" column. It lets a result say when the bad rows were written. */
export const likelyTimeColumn = (table: CheckTable) => {
  const moments = table.columns.filter(column => isMoment(column.type)).map(column => column.name);
  return [/^(updated|modified|changed)/i, /^(created|inserted)/i].map(name => moments.find(item => name.test(item))).find(Boolean) ?? '';
};

// ---- Form ----------------------------------------------------------------------------------------------------------

export const OPERATORS = [
  { op: '=', label: 'is' }, { op: '<>', label: 'is not' }, { op: '<', label: 'is less than' }, { op: '<=', label: 'is at most' },
  { op: '>', label: 'is more than' }, { op: '>=', label: 'is at least' }, { op: 'is_null', label: 'is empty' }, { op: 'is_not_null', label: 'is filled in' },
] as const;
export type Condition = { column: string; op: string; value: string };
export type Term = {
  sign: '+' | '-'; source: 'column' | 'sum' | 'count' | 'min' | 'max'; column: string; times: string;
  child: string; childColumn: string; parentColumn: string;
};
export type CheckForm = {
  kind: CheckKind; columns: string[]; target: string; targetColumns: string[]; softDelete: string; values: string;
  condition: Condition[]; minimum: string; maximum: string; terms: Term[]; tolerance: string; timeColumn: string; filter: Condition[];
};
export const emptyCondition = (): Condition => ({ column: '', op: '=', value: '' });
export const emptyTerm = (): Term => ({ sign: '+', source: 'sum', column: '', times: '', child: '', childColumn: '', parentColumn: '' });
export const emptyForm = (kind: CheckKind, table: CheckTable): CheckForm => ({
  kind, columns: kind === 'order' ? ['', ''] : [''], target: '', targetColumns: [''], softDelete: '', values: '', condition: [emptyCondition()],
  minimum: '', maximum: '', terms: [{ ...emptyTerm(), parentColumn: table.primaryKey[0] ?? '' }], tolerance: '0', timeColumn: likelyTimeColumn(table), filter: [],
});

/** The form is not complete. The message says what to fill in. */
export class FormError extends Error {}
const need = (value: string, message: string) => { if (!value) throw new FormError(message); return value; };
const column = (name: string): Expression => ({ op: 'column', name });
const ZERO: Expression = { op: 'constant', type: 'decimal', value: '0' };

function constant(raw: string, columnType: string): Constant {
  const type = constantType(columnType);
  const value = type === 'text' ? raw : raw.trim();
  if (type === 'boolean') {
    if (!/^(true|false)$/i.test(value)) throw new FormError('Enter true or false.');
    return { type, value: value.toLowerCase() === 'true' };
  }
  if (type === 'integer' || type === 'decimal') return number(value);
  if (type !== 'text' && !/^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?)?$/.test(value)) throw new FormError('Enter a date as 2026-12-31, with a time as 2026-12-31 18:00.');
  return { type, value };
}
function number(raw: string): Constant {
  const value = raw.trim();
  if (!/^-?\d{1,38}(\.\d{1,30})?$/.test(value)) throw new FormError(`“${value}” is not a plain number, such as 12 or 0.5.`);
  return { type: value.includes('.') ? 'decimal' : 'integer', value };
}

function conditions(rows: Condition[], table: CheckTable): Expression | null {
  const parts = rows.map((row): Expression => {
    const type = table.columns.find(item => item.name === need(row.column, 'Choose a column for each condition.'))?.type ?? '';
    if (row.op === 'is_null' || row.op === 'is_not_null') return { op: row.op, args: [column(row.column)] };
    if (constantType(type) !== 'text') need(row.value.trim(), `Enter a value to compare ${row.column} with.`);
    return { op: row.op, args: [column(row.column), { op: 'constant', ...constant(row.value, type) }] };
  });
  return parts.length > 1 ? { op: 'and', args: parts } : parts[0] ?? null;
}

/** The normalized definition, in the form the API returns it. Throws FormError while something is missing. */
export function buildDefinition(form: CheckForm, table: CheckTable, tables: CheckTable[], engine: string): Definition {
  const place = (item: CheckTable) => {
    if (!namesSchema(engine)) return null;
    return item.namespace ?? 'public';
  };
  const other = (key: string, message: string) => {
    const found = tables.find(item => tableKey(item) === key);
    if (!found) throw new FormError(message);
    return found;
  };
  const columns = form.columns.map(name => need(name, 'Choose a column.'));
  if (new Set(columns).size !== columns.length) throw new FormError('Choose different columns.');
  const time = { time_column: form.timeColumn || null };
  let parameters: Record<string, any> = time;
  if (form.kind === 'orphan') {
    const target = other(form.target, 'Choose the table it points to.');
    parameters = { target_namespace: place(target), target_table: target.name,
      target_columns: form.targetColumns.map(name => need(name, 'Choose the column it points to.')), soft_delete_column: form.softDelete || null, ...time };
  } else if (form.kind === 'allowed_values') {
    const type = table.columns.find(item => item.name === columns[0])?.type ?? '';
    const values = form.values.split('\n').filter(line => line.trim()).map(line => constant(line, type));
    if (!values.length) throw new FormError('Enter at least one allowed value.');
    const decimal = values.some(item => item.type === 'decimal');       // one type for all of them
    parameters = { values: values.map(item => decimal ? { ...item, type: 'decimal' } : item), ...time };
  } else if (form.kind === 'required_when') {
    const condition = conditions(form.condition, table);
    if (!condition) throw new FormError('Say when the column has to be filled in.');
    parameters = { condition, ...time };
  } else if (form.kind === 'range') {
    if (!form.minimum.trim() && !form.maximum.trim()) throw new FormError('Enter a minimum, a maximum, or both.');
    const limit = (raw: string) => raw.trim() ? number(raw) : null;
    parameters = { minimum: limit(form.minimum), maximum: limit(form.maximum), ...time };
  } else if (form.kind === 'aggregate_match') {
    parameters = { ...calculation(form.terms, other, place), tolerance: number(need(form.tolerance.trim(), 'Enter a tolerance. Use 0 for none.')), ...time };
  }
  return { kind: form.kind, namespace: place(table), table: table.name, columns, parameters, filter: conditions(form.filter, table) };
}

function calculation(terms: Term[], other: (key: string, message: string) => CheckTable, place: (table: CheckTable) => string | null) {
  const children: any[] = [];
  let expression: Expression | null = null;
  for (const term of terms) {
    let part: Expression;
    if (term.source === 'column') part = { op: 'coalesce', args: [column(need(term.column, 'Choose a column for each part of the calculation.')), ZERO] };
    else {
      const child = other(term.child, 'Choose the table to calculate over.');
      const name = `c${children.length + 1}`;
      children.push({ name, namespace: place(child), table: child.name, columns: [need(term.childColumn, `Choose the column of ${child.name} that points to this table.`)],
        parent_columns: [need(term.parentColumn, `Choose the column that ${child.name} points to.`)], filter: null });
      if (term.source === 'count') part = { op: 'count', child: name };
      else {
        const value = column(need(term.column, `Choose the column of ${child.name} to calculate with.`));
        part = { op: term.source, child: name, args: [term.times ? { op: '*', args: [value, column(term.times)] } : value] };
        // No child rows add up to nothing, not to an unknown value.
        if (term.source === 'sum') part = { op: 'coalesce', args: [part, ZERO] };
      }
    }
    expression = expression ? { op: term.sign, args: [expression, part] } : term.sign === '-' ? { op: '-', args: [ZERO, part] } : part;
  }
  if (!expression || !children.length) throw new FormError('Calculate something from at least one other table.');
  return { children, expression };
}

/** The form for a saved check, or null when the form cannot show all of it. Nothing is ever dropped silently. */
export function formFrom(definition: Definition, table: CheckTable, tables: CheckTable[], engine: string): CheckForm | null {
  const wanted = namesSchema(engine) ? definition : withoutNamespaces(definition);
  try {
    const form = readForm(wanted, table, tables);
    return canonical(buildDefinition(form, table, tables, engine)) === canonical(withPlainNames(wanted)) ? form : null;
  } catch { return null; }
}

function readForm(definition: Definition, table: CheckTable, tables: CheckTable[]): CheckForm {
  const { parameters } = definition;
  const keyOf = (namespace: string | null, name: string) => {
    const found = tables.find(item => item.name === name && (namespace === null || item.namespace === null || item.namespace === namespace));
    if (!found) throw new FormError(name);
    return tableKey(found);
  };
  const form = { ...emptyForm(definition.kind, table), columns: [...definition.columns], timeColumn: parameters.time_column ?? '', filter: readConditions(definition.filter) };
  if (definition.kind === 'orphan') Object.assign(form, { target: keyOf(parameters.target_namespace, parameters.target_table), targetColumns: [...parameters.target_columns], softDelete: parameters.soft_delete_column ?? '' });
  if (definition.kind === 'allowed_values') form.values = parameters.values.map((item: Constant) => String(item.value)).join('\n');
  if (definition.kind === 'required_when') form.condition = readConditions(parameters.condition);
  if (definition.kind === 'range') Object.assign(form, { minimum: parameters.minimum?.value ?? '', maximum: parameters.maximum?.value ?? '' });
  if (definition.kind === 'aggregate_match') Object.assign(form, { tolerance: parameters.tolerance.value, terms: readTerms(parameters, keyOf) });
  return form;
}

const readConditions = (node: Expression | null): Condition[] => !node ? [] : (node.op === 'and' ? node.args! : [node]).map(item => ({
  column: item.args?.[0]?.name ?? '', op: item.op, value: String(item.args?.[1]?.value ?? '') }));

function readTerms(parameters: Record<string, any>, keyOf: (namespace: string | null, name: string) => string): Term[] {
  const read = (node: Expression, sign: '+' | '-'): Term => {
    const inner = node.op === 'coalesce' ? node.args![0] : node;
    if (inner.op === 'column') return { ...emptyTerm(), sign, source: 'column', column: inner.name! };
    const child = parameters.children.find((item: any) => item.name === inner.child);
    const value = inner.args?.[0];
    return { sign, source: inner.op as Term['source'], child: keyOf(child.namespace, child.table), childColumn: child.columns[0], parentColumn: child.parent_columns[0],
      column: (value?.op === '*' ? value.args![0].name : value?.name) ?? '', times: value?.op === '*' ? value.args![1].name ?? '' : '' };
  };
  const walk = (node: Expression): Term[] => {
    if (node.op !== '+' && node.op !== '-') return [read(node, '+')];
    const [left, right] = node.args!;
    return left.op === 'constant' ? [read(right, node.op)] : [...walk(left), read(right, node.op)];
  };
  return walk(parameters.expression);
}

function withoutNamespaces(definition: Definition): Definition {
  const parameters = { ...definition.parameters };
  if ('target_namespace' in parameters) parameters.target_namespace = null;
  if (parameters.children) parameters.children = parameters.children.map((child: any) => ({ ...child, namespace: null }));
  return { ...definition, namespace: null, parameters };
}
/** Child tables named as the form names them. The names only connect the parts of one check. */
function withPlainNames(definition: Definition): Definition {
  const { children } = definition.parameters;
  if (!children) return definition;
  const names = new Map<string, string>(children.map((child: any, index: number) => [child.name, `c${index + 1}`]));
  const rename = (node: Expression): Expression => ({ ...node, ...(node.child ? { child: names.get(node.child) } : {}), ...(node.args ? { args: node.args.map(rename) } : {}) });
  return { ...definition, parameters: { ...definition.parameters, expression: rename(definition.parameters.expression),
    children: children.map((child: any) => ({ ...child, name: names.get(child.name) })) } };
}
// An integer and a decimal constant with the same digits give the same SQL, so they count as the same check.
const canonical = (value: unknown): string => JSON.stringify(value, (key, item) => key === 'type' && item === 'integer' ? 'decimal' : item && typeof item === 'object' && !Array.isArray(item)
  ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a < b ? -1 : 1)) : item);

// ---- Repair --------------------------------------------------------------------------------------------------------

export const MAX_REPAIR_ROWS = 100_000;
export const REPAIR_LABELS: Record<RepairRule, string> = {
  set_null: 'Make it empty', set_value: 'Set one value', set_column: 'Copy another column', map_values: 'Replace wrong values', recalculate: 'Calculate it again',
};
/** `to` is the position of an allowed value. */
export type RepairForm = { rule: RepairRule | ''; column: string; value: string; source: string; mapping: Array<{ from: string; to: string }> };
export const emptyRepair = ({ columns }: Definition): RepairForm => ({ rule: '', column: columns.length === 1 ? columns[0] : '', value: '', source: '', mapping: [{ from: '', to: '' }] });

/** The rule as the API reads it. Throws FormError while something is missing. */
export function buildRepair(form: RepairForm, { parameters }: Definition, table: CheckTable | null): Repair {
  if (!form.rule) throw new FormError('Choose what should happen with the bad rows.');
  const repair: Repair = { rule: form.rule, column: need(form.column, 'Choose the column to change.') };
  const type = table?.columns.find(item => item.name === form.column)?.type ?? '';
  if (form.rule === 'set_value') return { ...repair, value: constant(need(form.value, 'Enter the new value.'), type) };
  if (form.rule === 'set_column') return { ...repair, source: need(form.source, 'Choose the column to copy.') };
  if (form.rule === 'map_values') {
    return { ...repair, mapping: form.mapping.map(pair => ({ from: constant(need(pair.from, 'Enter each wrong value.'), parameters.values[0].type === 'text' ? 'text' : type),
      to: parameters.values[Number(need(pair.to, 'Choose the right value for each wrong one.'))] })) };
  }
  return repair;
}

export function explainRepair(repair: Repair, { parameters }: Definition): string {
  const what: Record<RepairRule, () => string> = {
    set_null: () => `Make ${repair.column} empty`,
    set_value: () => `Set ${repair.column} to ${quoted(repair.value!)}`,
    set_column: () => `Set ${repair.column} to the value of ${repair.source} in the same row`,
    map_values: () => `In ${repair.column}, change ${listed(repair.mapping!.map(pair => `${quoted(pair.from)} to ${quoted(pair.to)}`), 'and')}`,
    recalculate: () => `Set ${repair.column} to ${explain(parameters.expression, parameters.children)}`,
  };
  return `${what[repair.rule]()}, in the bad rows that this makes right.`;
}

// ---- Plain words ---------------------------------------------------------------------------------------------------

export const KIND_LABELS: Record<CheckKind, string> = {
  orphan: 'Points to a missing row', allowed_values: 'Value outside a fixed set', required_when: 'Empty when it should not be', order: 'Two values in the wrong order',
  range: 'Number out of range', aggregate_match: 'Stored total differs from its rows', duplicate: 'Repeated value',
};
export const ORIGIN_LABELS: Record<string, string> = {
  database: 'guessed from the database', data_library: 'from the code', drafted_by_ai: 'drafted by AI', manual: 'written by hand',
};
const quoted = (item: { type?: string; value?: string | boolean }) => item.type === 'text' ? `“${item.value}”` : String(item.value);
const listed = (items: string[], word: string) => items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} ${word} ${items[items.length - 1]}`;

/** Complete, because a developer confirms the check from these words. */
export function explainCheck({ kind, namespace, columns, parameters, table, filter }: Definition): string {
  const place = (other: string | null, name: string) => other && other !== namespace ? `${other}.${name}` : name;
  const names = listed(columns, 'and');
  const bad: Record<CheckKind, () => string> = {
    orphan: () => `${names} points to a row of ${place(parameters.target_namespace, parameters.target_table)} (${listed(parameters.target_columns, 'and')}) that does not exist${parameters.soft_delete_column ? `, or that is deleted because ${parameters.soft_delete_column} is filled in` : ''}`,
    allowed_values: () => `${names} is something other than ${listed(parameters.values.map(quoted), 'or')}`,
    required_when: () => `${names} is empty although ${explain(parameters.condition, [])}`,
    order: () => `${columns[0]} is later or larger than ${columns[1]}`,
    range: () => `${names} is ${[parameters.minimum && `below ${parameters.minimum.value}`, parameters.maximum && `above ${parameters.maximum.value}`].filter(Boolean).join(' or ')}`,
    aggregate_match: () => `${names} differs from ${explain(parameters.expression, parameters.children.map((child: any) => ({ ...child, table: place(child.namespace, child.table) })))}${/[1-9]/.test(parameters.tolerance.value) ? ` by more than ${parameters.tolerance.value}` : ''}`,
    duplicate: () => `another row has the same ${names}`,
  };
  return [`A row of ${table} is bad when ${bad[kind]()}.`, filter && `Only rows where ${explain(filter, [])} are checked.`,
    // Stored for everyone in the project, so it belongs to what a developer confirms.
    parameters.time_column && `The earliest and latest ${parameters.time_column} of the bad rows are saved with the counts.`].filter(Boolean).join(' ');
}

function explain(node: Expression, children: any[]): string {
  const parts = (node.args ?? []).map(item => explain(item, children));
  const grouped = (index: number) => ['+', '-', '*', '/', 'and', 'or'].includes(node.args![index].op) ? `(${parts[index]})` : parts[index];
  if (node.op === 'column') return node.name!;
  if (node.op === 'constant') return quoted(node);
  if (node.child) {
    const child = children.find(item => item.name === node.child);
    const link = child.columns.map((name: string, index: number) => `${name} = ${child.parent_columns[index]}`).join(' and ');
    const what = { sum: 'the sum of', min: 'the smallest', max: 'the largest', count: 'the number of' }[node.op];
    return `${what} ${parts[0] ? `${parts[0]} in its ` : ''}${child.table} rows (${link}${child.filter ? `, only where ${explain(child.filter, [])}` : ''})`;
  }
  if (node.op === 'coalesce') return `${grouped(0)} (${parts.slice(1).join(', or ')} when empty)`;
  if (node.op === 'round') return `${parts[0]} rounded to ${node.digits} digits`;
  if (node.op === 'not') return `not (${parts[0]})`;
  if (node.op === 'is_null' || node.op === 'is_not_null') return `${parts[0]} ${node.op === 'is_null' ? 'is empty' : 'is filled in'}`;
  const comparison = OPERATORS.find(item => item.op === node.op);
  if (comparison) return `${parts[0]} ${comparison.label} ${parts[1]}`;
  const word = ({ '+': 'plus', '-': 'minus', '*': '×', '/': '÷' } as Record<string, string>)[node.op] ?? node.op;
  return parts.map((_, index) => grouped(index)).join(` ${word} `);
}

/**
 * Whether so many rows break the rule that the rule itself may be wrong: more than 1,000, or more than 1 in 100 when it is
 * at least 10. A real bug can reach these numbers too, so this only asks for a second look.
 */
export const mayBeAWrongRule = (run: Pick<CheckRun, 'rows_checked' | 'bad_rows'> | null | undefined) =>
  !!run && (run.bad_rows > 1000 || (run.bad_rows >= 10 && run.bad_rows > run.rows_checked / 100));

/**
 * Whether finding nothing may mean that the check is wrong. The model often picks a check that fits the words but not the
 * problem, and such a check mostly finds no rows.
 */
export const mayMissTheProblem = (check: Pick<SavedCheck, 'origin'>, counts: { bad_rows: number } | null) =>
  check.origin === 'drafted_by_ai' && counts?.bad_rows === 0;

/**
 * Whether bad rows were still written shortly before the run (clause 33). A time without a zone is the database's own
 * clock, which can be up to 14 hours away from ours, so those hours count as recent too: a needless warning is the smaller mistake.
 */
export function mayStillHappen(run: Pick<CheckRun, 'latest' | 'ran_at' | 'bad_rows'>): boolean {
  const found = run.bad_rows > 0 && run.latest?.match(/^(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}:\d{2})(\.\d+)?)?(?:([+-]\d{2}):?(\d{2})?)?/);
  if (!found) return false;
  const [, day, time, , zoneHours, zoneMinutes] = found;
  const moment = Date.parse(`${day}T${time ?? '23:59:59'}${zoneHours ? `${zoneHours}:${zoneMinutes ?? '00'}` : 'Z'}`);
  return Date.parse(run.ran_at) - moment <= (zoneHours ? 24 : 38) * HOUR;
}
