import MarkdownIt from 'markdown-it';

/** The part of a chat message the export needs. */
export interface ExportableMessage {
  role: 'user' | 'assistant' | 'orchestration';
  content: string;
  timestamp: string;
  routeName?: string;
  llmUsed?: string;
}

export interface ChatExportMeta {
  /** What the conversation was about: the project or attached ZIP name. */
  title?: string;
  /** When the export was made. */
  exportedAt?: Date;
}

// `html: false` keeps raw HTML in model output inert, so an exported file can't run anything.
const md = new MarkdownIt({ html: false, linkify: true, breaks: true });
const defaultLinkOpen = md.renderer.rules.link_open
  ?? ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options));
md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
  tokens[idx].attrSet('target', '_blank');
  tokens[idx].attrSet('rel', 'noopener noreferrer');
  return defaultLinkOpen(tokens, idx, options, env, self);
};

export const escapeHtml = (value: string): string => value
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');

const STYLE = `
:root { color-scheme: light dark;
  --bg: #f4f5f7; --text: #1b1f27; --muted: #6b7280; --border: #d9dde5;
  --user-bg: #2563eb; --user-text: #ffffff;
  --ai-bg: #ffffff; --ai-text: #1b1f27; --ai-border: #d9dde5; --ai-accent: #10b981;
  --code-bg: #f0f2f6; }
@media (prefers-color-scheme: dark) { :root {
  --bg: #0f1218; --text: #e6e9ef; --muted: #8b93a3; --border: #2a303c;
  --user-bg: #1d4ed8; --user-text: #ffffff;
  --ai-bg: #1a1f29; --ai-text: #e6e9ef; --ai-border: #2f3644; --ai-accent: #34d399;
  --code-bg: #0b0e13; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 15px/1.6 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 820px; margin: 0 auto; padding: 24px 16px 48px; }
header { margin-bottom: 24px; padding-bottom: 12px; border-bottom: 1px solid var(--border); }
header h1 { margin: 0 0 4px; font-size: 1.25rem; }
header p { margin: 0; color: var(--muted); font-size: 0.8125rem; }
.msg { display: flex; flex-direction: column; margin: 0 0 18px; }
.msg.user { align-items: flex-end; }
.msg.assistant { align-items: flex-start; }
.who { margin: 0 4px 4px; font-size: 0.75rem; color: var(--muted); }
.who b { color: var(--text); }
.bubble { max-width: 88%; padding: 10px 14px; border-radius: 16px; overflow-wrap: anywhere; }
.user .bubble { background: var(--user-bg); color: var(--user-text); border-bottom-right-radius: 4px; white-space: pre-wrap; }
.assistant .bubble { background: var(--ai-bg); color: var(--ai-text); border: 1px solid var(--ai-border);
  border-left: 4px solid var(--ai-accent); border-bottom-left-radius: 4px; }
.bubble > :first-child { margin-top: 0; }
.bubble > :last-child { margin-bottom: 0; }
.bubble a { color: inherit; text-decoration: underline; }
.bubble code { font: 0.875em ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  background: var(--code-bg); padding: 0.1em 0.35em; border-radius: 4px; }
.bubble pre { background: var(--code-bg); padding: 10px 12px; border-radius: 8px; overflow-x: auto; }
.bubble pre code { background: none; padding: 0; }
.bubble table { border-collapse: collapse; }
.bubble th, .bubble td { border: 1px solid var(--border); padding: 4px 8px; }
.bubble blockquote { margin: 0.5em 0; padding-left: 12px; border-left: 3px solid var(--border); color: var(--muted); }
@media print { body { background: #fff; } .bubble { max-width: 100%; } }
`;

const AI_NAME = 'dev.assistant';

function renderMessage(message: ExportableMessage): string {
  const isUser = message.role === 'user';
  const details = [
    isUser ? '' : message.routeName,
    isUser ? '' : message.llmUsed,
    message.timestamp,
  ].filter(Boolean).map((part) => escapeHtml(String(part))).join(' · ');
  const body = isUser ? escapeHtml(message.content) : md.render(message.content);
  return `<div class="msg ${isUser ? 'user' : 'assistant'}">`
    + `<div class="who"><b>${isUser ? 'You' : AI_NAME}</b>${details ? ` · ${details}` : ''}</div>`
    + `<div class="bubble">${body}</div></div>`;
}

/** Only real turns are exported: progress/orchestration notes and empty (not yet answered) messages are left out. */
export const exportableMessages = <T extends ExportableMessage>(messages: T[]): T[] =>
  messages.filter((m) => (m.role === 'user' || m.role === 'assistant') && m.content.trim() !== '');

/** A standalone HTML page (inline CSS, no scripts, no network) with my messages and the AI's in different colors. */
export function buildChatExportHtml(messages: ExportableMessage[], meta: ChatExportMeta = {}): string {
  const turns = exportableMessages(messages);
  const title = meta.title ? `Chat · ${meta.title}` : 'Chat conversation';
  const exportedAt = (meta.exportedAt ?? new Date()).toLocaleString();
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(title)}</title>
<style>${STYLE}</style>
</head>
<body>
<main>
<header><h1>${escapeHtml(title)}</h1><p>Exported ${escapeHtml(exportedAt)} · ${turns.length} message${turns.length === 1 ? '' : 's'}</p></header>
${turns.map(renderMessage).join('\n')}
</main>
</body>
</html>
`;
}

/** A file name safe on every OS: `chat-my-project-2026-12-09.html`. */
export function chatExportFileName(title: string | undefined, date: Date = new Date()): string {
  const slug = (title ?? '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
  const day = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  return `chat-${slug ? `${slug}-` : ''}${day}.html`;
}

/** Saves the conversation as an HTML file through the browser's download. */
export function downloadChatHtml(messages: ExportableMessage[], meta: ChatExportMeta = {}): void {
  const exportedAt = meta.exportedAt ?? new Date();
  const html = buildChatExportHtml(messages, { ...meta, exportedAt });
  const url = URL.createObjectURL(new Blob([html], { type: 'text/html;charset=utf-8' }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = chatExportFileName(meta.title, exportedAt);
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

export type ChatExportFormat = 'html' | 'md' | 'json';

/** The conversation as Markdown: one heading per message. */
export function buildChatMarkdown(messages: ExportableMessage[], meta: ChatExportMeta = {}): string {
  const turns = exportableMessages(messages);
  const lines = [`# ${meta.title ? `Chat · ${meta.title}` : 'Chat conversation'}`, '',
    `Exported ${(meta.exportedAt ?? new Date()).toLocaleString()} · ${turns.length} message${turns.length === 1 ? '' : 's'}`, ''];
  for (const message of turns) {
    const who = message.role === 'user' ? 'You' : AI_NAME;
    const details = [message.role === 'user' ? '' : message.routeName, message.role === 'user' ? '' : message.llmUsed, message.timestamp].filter(Boolean).join(' · ');
    lines.push(`## ${who}${details ? ` · ${details}` : ''}`, '', message.content.trim(), '');
  }
  return lines.join('\n');
}

/** The conversation as JSON: the real turns only, with the fields a person or a script would want. */
export function buildChatJson(messages: ExportableMessage[], meta: ChatExportMeta = {}): string {
  const turns = exportableMessages(messages).map((m) => ({
    role: m.role, content: m.content, timestamp: m.timestamp,
    ...(m.routeName ? { route: m.routeName } : {}), ...(m.llmUsed ? { model: m.llmUsed } : {}),
  }));
  return JSON.stringify({ title: meta.title ?? null, exportedAt: (meta.exportedAt ?? new Date()).toISOString(), messages: turns }, null, 2);
}

/** Saves the conversation in the chosen format through the browser's download. */
export function downloadChat(messages: ExportableMessage[], format: ChatExportFormat, meta: ChatExportMeta = {}): void {
  if (format === 'html') return downloadChatHtml(messages, meta);
  const exportedAt = meta.exportedAt ?? new Date();
  const text = format === 'md' ? buildChatMarkdown(messages, { ...meta, exportedAt }) : buildChatJson(messages, { ...meta, exportedAt });
  const type = format === 'md' ? 'text/markdown;charset=utf-8' : 'application/json;charset=utf-8';
  const url = URL.createObjectURL(new Blob([text], { type }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = chatExportFileName(meta.title, exportedAt).replace(/\.html$/, `.${format}`);
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
