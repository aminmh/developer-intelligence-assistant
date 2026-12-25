/* Compares the shape of a real answer with the fields the project's code reads and with the API contract. A shape has field
 * names and types only, never a value: {t: types, k: fields, i: list item, e: empty list, cut: not all of it was looked at}.
 * Runs in the background worker. */
(function (root) {
  'use strict';
  const NAME = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;                              // a key can be data, such as an id: those are never named
  const WORDS = { string: 'text', number: 'a number', integer: 'a number', boolean: 'true or false', array: 'a list', object: 'an object', null: 'null' };
  const MAX_DEPTH = 12;
  const segments = (path) => String(path).split('.').flatMap((part) => { const [name, ...lists] = part.split('[]'); return [...(name ? [name] : []), ...lists.map(() => '[]')]; });
  const join = (path, name) => (name === '[]' ? `${path}[]` : path ? `${path}.${name}` : name);

  // --- the contract's side
  const refName = (schema) => (typeof schema?.$ref === 'string' ? schema.$ref.replace(/^#\/schemas\//, '') : null);
  /** A schema without references and `allOf`; null when it says something this comparison does not know. */
  function plain(schema, schemas, depth = 0) {
    if (!schema || typeof schema !== 'object' || depth > MAX_DEPTH) return null;
    const name = refName(schema);
    if (name !== null) return plain(schemas[name], schemas, depth + 1);
    if (['not', 'if', 'patternProperties', 'prefixItems', '$dynamicRef', 'discriminator'].some((word) => word in schema)) return null;
    if (!Array.isArray(schema.allOf)) return schema;
    const parts = [{ ...schema, allOf: undefined }, ...schema.allOf.map((part) => plain(part, schemas, depth + 1))];
    if (parts.includes(null)) return null;
    const type = parts.map((part) => part.type).find(Boolean);
    return Object.assign({}, ...parts, { ...(type ? { type } : {}), nullable: parts.some((part) => part.nullable === true),
      properties: Object.assign({}, ...parts.map((part) => part.properties)), required: parts.flatMap((part) => part.required || []) });
  }
  function typesOf(schema) {
    const types = [].concat(schema.type || (schema.properties ? 'object' : schema.items ? 'array' : []));
    return types.length ? new Set([...types.map((type) => (type === 'integer' ? 'number' : type)), ...(schema.nullable === true ? ['null'] : [])]) : null;
  }
  /** The schema at a field's path; undefined when the contract cannot tell, null when it does not have the field. */
  function schemaAt(schema, schemas, path) {
    let node = plain(schema, schemas);
    for (const part of segments(path)) {
      while (node && part !== '[]' && node.items && !node.properties) node = plain(node.items, schemas);
      if (!node || node.oneOf || node.anyOf) return undefined;
      if (part === '[]') { node = plain(node.items, schemas); continue; }
      if (!node.properties || !Object.keys(node.properties).length) return undefined;
      if (!Object.hasOwn(node.properties, part)) return node.additionalProperties ? undefined : null;
      node = plain(node.properties[part], schemas) || undefined;
    }
    return node || undefined;
  }

  const bare = (name) => name.toLowerCase().replace(/[^a-z0-9]/g, '');
  function distance(one, other) {
    let row = Array.from({ length: other.length + 1 }, (_, index) => index);
    for (let i = 1; i <= one.length; i += 1) {
      const next = [i];
      for (let j = 1; j <= other.length; j += 1) next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (one[i - 1] === other[j - 1] ? 0 : 1));
      row = next;
    }
    return row[other.length];
  }
  /** Whether one name can be the other after a rename: totalItems and total_items, paging and pagination, sku and productSku. */
  function alike(one, other) {
    const [a, b] = [bare(one), bare(other)];
    if (a === b) return true;
    const [short, long] = a.length < b.length ? [a, b] : [b, a];
    if (short.length < 3) return false;
    return long.startsWith(short) || long.endsWith(short) || (short.length > 4 && (distance(a, b) <= 2 || long.startsWith(short.slice(0, Math.max(4, short.length - 3)))));
  }

  /** What is in the answer beside a missing field and may be that field under a new name. `known` are the names already accounted for. */
  function renamed(node, name, known) {
    return Object.keys(node.k || {}).filter((key) => NAME.test(key) && !known.has(key) && alike(key, name)).slice(0, 3);
  }

  /** Where the answer differs from the contract. */
  function differences(node, schema, schemas, path = '', depth = 0) {
    const wanted = plain(schema, schemas);
    if (!node || !wanted || depth > MAX_DEPTH) return [];
    const options = wanted.oneOf || wanted.anyOf;
    if (Array.isArray(options)) {
      const tried = options.map((option) => (plain(option, schemas) ? differences(node, option, schemas, path, depth + 1) : []));
      return tried.some((found) => !found.length) || (node.t.includes('null') && wanted.nullable) ? [] : [{ path, kind: 'none' }];
    }
    const types = typesOf(wanted), found = [];
    if (types) {
      const wrong = node.t.filter((type) => !types.has(type) && !(type === 'array' && node.e && types.has('object')));    // PHP writes an empty object as []
      if (wrong.length) found.push({ path, kind: 'type', came: wrong, says: [...types] });
      if (wrong.some((type) => type !== 'null')) return found;
    }
    if (node.k && wanted.properties) {
      const names = Object.keys(wanted.properties), known = new Set(names);
      for (const name of names) {
        const at = join(path, name);
        if (Object.hasOwn(node.k, name)) found.push(...differences(node.k[name], wanted.properties[name], schemas, at, depth + 1));
        else if (!node.cut && Object.keys(node.k).length) {
          const near = renamed(node, name, known);
          if (near.length || (wanted.required || []).includes(name)) found.push({ path: at, kind: 'missing', near, has: true });
        }
      }
    }
    if (node.i && wanted.items) found.push(...differences(node.i, wanted.items, schemas, `${path}[]`, depth + 1));
    return found;
  }

  // --- the code's side
  /** Follows a field the code reads into the answer. `missing` is the first part of the path the answer does not have. */
  function follow(shape, path) {
    let node = shape, at = '';
    for (const part of segments(path)) {
      while (node && part !== '[]' && !node.k && node.t.includes('array')) { node = node.i; at = `${at}[]`; }
      if (!node || (part === '[]' ? !node.i : !node.k)) return {};            // null, an empty list, or something else: it cannot tell
      if (part === '[]') { node = node.i; at = `${at}[]`; continue; }
      if (!Object.hasOwn(node.k, part)) return node.cut || !Object.keys(node.k).length ? {} : { missing: join(at, part), parent: at, node, name: part };
      node = node.k[part];
      at = join(at, part);
    }
    return {};
  }

  const sites = new WeakMap();                                              // UI map -> place in the code -> the requests it seems to read from
  function sitesOf(map) {
    if (!sites.has(map)) {
      const found = new Map();
      for (const component of map.components || []) for (const read of component.field_reads || []) {
        const call = map.http_calls?.[read.call], key = `${read.file}:${read.line}:${read.path}`;
        if (call) found.set(key, (found.get(key) || new Set()).add(`${call.method} ${call.url}`));
      }
      sites.set(map, found);
    }
    return sites.get(map);
  }
  /** The fields the code reads from the answers of `calls`: path -> {places, components, shared}. `shared` when every place
   * that reads it also seems to read it from other requests, so it may not be meant for this one. */
  function readsOf(map, calls) {
    const wanted = new Set(calls.map((call) => (map.http_calls || []).indexOf(call))), known = sitesOf(map), reads = new Map();
    for (const component of map.components || []) for (const read of component.field_reads || []) {
      if (!wanted.has(read.call)) continue;
      const entry = reads.get(read.path) || { path: read.path, places: [], components: new Set(), shared: true };
      if (!entry.places.some((place) => place.file === read.file && place.line === read.line)) entry.places.push({ file: read.file, line: read.line });
      entry.components.add(component.id);
      if (known.get(`${read.file}:${read.line}:${read.path}`).size === 1) entry.shared = false;
      reads.set(read.path, entry);
    }
    return [...reads.values()];
  }

  const plainPath = (path) => path.replace(/\[\]/g, '');
  const reaches = (read, path) => { const [one, other] = [plainPath(read), plainPath(path)]; return !other || one === other || one.startsWith(`${other}.`); };

  /** The differences worth telling, the ones in fields the code reads first. `schema` is undefined without a contract for this answer. */
  function check(shape, reads, schema, schemas = {}) {
    const found = new Map();
    for (const item of schema ? differences(shape, schema, schemas) : []) found.set(item.path, item);
    for (const read of reads) {
      const { missing, parent, node, name } = follow(shape, read.path);
      if (!missing) continue;
      const at = schema ? schemaAt(schema, schemas, missing) : undefined;
      const names = schema ? Object.keys(schemaAt(schema, schemas, parent)?.properties || {}) : [];
      const beside = reads.map((other) => plainPath(other.path)).filter((other) => !plainPath(parent) || other.startsWith(`${plainPath(parent)}.`))
        .map((other) => (plainPath(parent) ? other.slice(plainPath(parent).length + 1) : other).split('.')[0]);
      const near = renamed(node, name, new Set([...names, ...beside]));
      const has = !schema || at === undefined ? null : at !== null;
      if (read.shared && has !== true && !near.length) continue;
      if (!found.has(missing)) found.set(missing, { path: missing, kind: 'missing', near, has });
      found.get(missing).sure = true;
    }
    const items = [...found.values()].map((item) => ({ ...item, reads: reads.filter((read) => reaches(read.path, item.path) && (item.path || item.kind !== 'type')) }));
    return items.map((item) => ({ ...item, read: item.sure === true || (item.kind !== 'missing' && item.reads.length > 0) }))
      .sort((one, other) => Number(other.read) - Number(one.read));
  }

  const place = ({ file, line }) => `${String(file).split('/').pop()}${line ? `:${line}` : ''}`;
  const words = (types) => types.map((type) => WORDS[type] || type).join(' or ');
  /** One difference in words. Field names stand between backticks. */
  function say(item) {
    const what = item.path ? `\`${item.path}\`` : 'The answer';
    const first = item.reads?.find((read) => read.path === item.path) || item.reads?.[0];
    const more = first ? first.places.length - 1 : 0;
    const read = first ? ` Your code reads ${first.path === item.path ? 'it' : `\`${first.path}\``} in ${place(first.places[0])}${more ? ` and ${more} more ${more === 1 ? 'place' : 'places'}` : ''}.` : '';
    if (item.kind === 'type') return `${what} is ${words(item.came)}, but the contract says ${words(item.says)}.${read}`;
    if (item.kind === 'none') return `${what} fits none of the shapes in the contract.${read}`;
    return `${what} is missing.${read}${item.near.length ? ` The answer has ${item.near.map((name) => `\`${name}\``).join(' and ')}: it may have been renamed.` : ''}${
      item.has === true ? ' The contract has it.' : item.has === false ? ' The contract does not have it either.' : ''}`;
  }

  /** The paths of empty lists: they explain an empty table, and are no problem by themselves. */
  function empties(node, path = '', found = []) {
    if (!node || found.length > 4) return found;
    if (node.e) found.push(path || 'the answer');
    for (const [name, child] of Object.entries(node.k || {})) if (NAME.test(name)) empties(child, join(path, name), found);
    return found;
  }

  /** The JSON schema a contract's operation gives for one status. */
  function schemaFor(operation, status) {
    const responses = operation?.responses || {};
    const content = (responses[String(status)] || responses['2XX'] || responses['2xx'] || responses.default)?.content || {};
    return Object.entries(content).find(([media]) => /json|^\*\/\*$/.test(media))?.[1];
  }

  /** A shape came through the page, so only its known parts are kept, within bounds. */
  function cleanShape(raw, depth = 0, left = { count: 600 }) {
    if (!raw || typeof raw !== 'object' || !Array.isArray(raw.t) || depth > 9) return null;
    const node = { t: raw.t.filter((type) => Object.hasOwn(WORDS, type)).slice(0, 6) };
    if (raw.e === true) node.e = true;
    if (raw.cut === true) node.cut = true;
    if (raw.k && typeof raw.k === 'object') {
      node.k = {};
      for (const [name, child] of Object.entries(raw.k)) {
        const clean = (left.count -= 1) > 0 ? cleanShape(child, depth + 1, left) : null;
        if (clean) Object.defineProperty(node.k, name, { value: clean, enumerable: true, configurable: true }); else node.cut = true;
      }
    }
    if (raw.i) { const item = cleanShape(raw.i, depth + 1, left); if (item) node.i = item; }
    return node;
  }

  const api = { check, say, readsOf, empties, schemaFor, cleanShape, alike };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.IndexrContract = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
