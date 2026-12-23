/* Reads an answer of Developer Assistant's AI: its event stream (in the background worker), and its Markdown as plain
 * blocks (in the panel, which writes them as text nodes; nothing here ever makes HTML). */
(function (root) {
  'use strict';

  /** Feed it the stream's text; it calls `on` with each complete event. */
  function events(on) {
    let rest = '';
    return (text) => {
      rest += text.replace(/\r/g, '');
      for (let end = rest.indexOf('\n\n'); end >= 0; end = rest.indexOf('\n\n')) {
        const data = rest.slice(0, end).split('\n').filter((line) => line.startsWith('data:')).map((line) => line.slice(5).trim()).join('\n');
        rest = rest.slice(end + 2);
        let event = null;
        try { event = JSON.parse(data); } catch (error) { continue; }        // a comment or a broken frame
        if (event && typeof event === 'object') on(event);
      }
    };
  }

  /** What the panel needs of one event; null for the ones it does not show. */
  function shown(event) {
    if (event.type === 'delta') return { type: 'text', text: String(event.text || '') };
    if (event.type === 'tool_started') return { type: 'step', name: String(event.name || '').slice(0, 80) };
    if (event.type === 'error') return { type: 'error', error: String(event.detail || 'Developer Assistant could not answer.').slice(0, 500) };
    if (event.type !== 'done') return null;
    if (event.paused) return { type: 'error', error: 'The AI wants to use a tool that needs your approval, which works only in Developer Assistant\'s chat. Ask it there.' };
    return { type: 'done', answer: typeof event.answer === 'string' ? event.answer : '', cut: event.truncated === true, refused: event.remote_source_blocked === true };
  }

  /** Inline Markdown as [{text, code?, bold?}]; a link becomes its text and address. */
  function inline(text) {
    const parts = [];
    let last = 0;
    for (const match of text.matchAll(/`([^`\n]+)`|\*\*([^*\n]+)\*\*|\[([^\]\n]+)\]\(([^)\s]+)\)/g)) {
      if (match.index > last) parts.push({ text: text.slice(last, match.index) });
      if (match[1] !== undefined) parts.push({ text: match[1], code: true });
      else if (match[2] !== undefined) parts.push({ text: match[2].replace(/`/g, ''), bold: true });
      else parts.push({ text: match[3] === match[4] ? match[3] : `${match[3]} (${match[4]})` });
      last = match.index + match[0].length;
    }
    if (last < text.length) parts.push({ text: text.slice(last) });
    return parts;
  }

  /** Markdown as [{type: 'code'|'title'|'text'|'list'|'table', ...}]. A code fence still being written counts as code. */
  function blocks(markdown) {
    const found = [];
    const lines = String(markdown || '').split('\n');
    let paragraph = [];
    const flush = () => { if (paragraph.length) found.push({ type: 'text', parts: inline(paragraph.join(' ')) }); paragraph = []; };
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index];
      const fence = /^\s*(```+|~~~+)/.exec(line);
      const item = /^(\s*)(?:[-*+]|(\d+)[.)])\s+(.*)$/.exec(line);
      const title = /^#{1,6}\s+(.*?)\s*#*$/.exec(line);
      if (fence) {
        flush();
        const code = [];
        for (index += 1; index < lines.length && !lines[index].trim().startsWith(fence[1]); index += 1) code.push(lines[index]);
        found.push({ type: 'code', text: code.join('\n') });
      } else if (title) { flush(); found.push({ type: 'title', parts: inline(title[1]) }); }
      else if (item) {
        flush();
        const row = { level: Math.min(3, Math.floor(item[1].length / 2)), mark: item[2] ? `${item[2]}.` : '•', parts: inline(item[3]) };
        const last = found[found.length - 1];
        if (last?.type === 'list') last.items.push(row); else found.push({ type: 'list', items: [row] });
      } else if (/^\s*\|.*\|\s*$/.test(line)) {
        flush();
        const last = found[found.length - 1];
        if (last?.type === 'table') last.text += `\n${line.trim()}`; else found.push({ type: 'table', text: line.trim() });
      } else if (!line.trim() || /^\s*([-*_])\s*(\1\s*){2,}$/.test(line)) flush();
      else if (/^\s{2,}\S/.test(line) && !paragraph.length && found[found.length - 1]?.type === 'list') {
        const items = found[found.length - 1].items;                         // a list item that goes on on the next line
        items[items.length - 1].parts.push({ text: ' ' }, ...inline(line.trim()));
      } else paragraph.push(line.trim().replace(/^>\s?/, ''));
    }
    flush();
    return found;
  }

  const api = { events, shown, blocks };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndexrAnswer = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
