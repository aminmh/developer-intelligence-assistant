/**
 * Plan downloads (.archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md): the API writes the plan as
 * Markdown and plain text; the PDF is drawn here from the same Markdown, so the three formats say the same thing.
 * Only the subset the API writes is understood: headings, paragraphs, bullets, numbered steps, bold labels, one table.
 */
export type EvidenceSummary = {
  total: number; closed: number;
  sentry: { issues: number; events: number; closed: number; url: string | null } | null;
  others: { source: string; label: string; count: number; closed: number }[];
};

/** 140 → "140", 14_200 → "14.2k", 1_250_000 → "1.3M". */
export function compact(value: number) {
  if (value < 1000) return String(value);
  if (value < 1_000_000) return `${(value / 1000).toFixed(value < 10_000 ? 1 : 0).replace(/\.0$/, '')}k`;
  return `${(value / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`;
}

/** The non-Sentry evidence of a task in one phrase: "3 code-quality findings, 1 release gate finding". */
export function otherEvidence(summary?: EvidenceSummary) {
  return (summary?.others ?? []).map((other) => `${other.count} ${other.label}${other.count === 1 ? '' : 's'}`).join(', ');
}

export type Link = { text: string; url: string };
export type Block =
  | { kind: 'h1' | 'h2' | 'h3' | 'p'; text: string; label?: string; links?: Link[] }
  | { kind: 'li'; text: string; marker: string; links?: Link[] }
  | { kind: 'row'; cells: string[] };

const BOLD_LABEL = /^\*\*(.+?)\*\*\s*(.*)$/;
const LINK = /\[([^\]]+)\]\((?:<([^>]+)>|([^)\s]+))\)/g;
const stripBold = (text: string) => text.replace(/\*\*(.+?)\*\*/g, '$1');

/** Bold marks dropped and Markdown links reduced to their text, with each link kept beside it. */
function inline(text: string): { text: string; links?: Link[] } {
  const links: Link[] = [];
  const plain = stripBold(text).replace(LINK, (_match, label: string, bracketed?: string, bare?: string) => {
    const url = bracketed ?? bare ?? '';
    if (/^https?:\/\//.test(url)) links.push({ text: label, url });
    return label;
  });
  return links.length ? { text: plain, links } : { text: plain };
}

export function markdownBlocks(markdown: string): Block[] {
  const blocks: Block[] = [];
  for (const raw of markdown.split('\n')) {
    const line = raw.trimEnd();
    if (!line.trim()) continue;
    const heading = /^(#{1,3}) (.*)$/.exec(line);
    if (heading) { blocks.push({ kind: (['h1', 'h2', 'h3'] as const)[heading[1].length - 1], text: stripBold(heading[2]) }); continue; }
    if (/^\|\s*-/.test(line)) continue;
    if (line.startsWith('|')) { blocks.push({ kind: 'row', cells: line.replace(/^\||\|$/g, '').split('|').map((cell) => cell.trim()) }); continue; }
    const item = /^(-|\d+\.) (.*)$/.exec(line);
    if (item) { blocks.push({ kind: 'li', marker: item[1] === '-' ? '•' : item[1], ...inline(item[2]) }); continue; }
    const labelled = BOLD_LABEL.exec(line);
    if (labelled && !labelled[2].includes('**')) { blocks.push({ kind: 'p', label: labelled[1], ...inline(labelled[2]) }); continue; }
    blocks.push({ kind: 'p', ...inline(line) });
  }
  return blocks;
}

/** Hand the browser a file to save. */
export function downloadFile(filename: string, content: BlobPart, type: string) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const PAGE = { margin: 48, line: 1.35 };
const SIZES = { h1: 18, h2: 14, h3: 12, p: 10, li: 10, row: 9 } as const;

/** An A4 PDF of the plan's Markdown, laid out for reading; links stay as clickable text. */
export async function markdownPdf(markdown: string): Promise<Blob> {
  const { jsPDF } = await import('jspdf');
  const doc = new jsPDF({ unit: 'pt', format: 'a4' });
  const width = doc.internal.pageSize.getWidth() - PAGE.margin * 2;
  const bottom = doc.internal.pageSize.getHeight() - PAGE.margin;
  let y = PAGE.margin;
  const room = (height: number) => { if (y + height > bottom) { doc.addPage(); y = PAGE.margin; } };
  /** One line at (x, y); link text on it is drawn blue and clickable. Moves y down one line. */
  const line = (text: string, x: number, size: number, links: Link[] = []) => {
    room(size * PAGE.line);
    const link = links.find((candidate) => text.includes(candidate.text));
    if (!link) {
      doc.text(text, x, y + size);
    } else {
      const at = text.indexOf(link.text);
      const before = text.slice(0, at);
      const start = x + doc.getTextWidth(before);
      const linkWidth = doc.getTextWidth(link.text);
      if (before) doc.text(before, x, y + size);
      doc.setTextColor(37, 99, 235);
      doc.text(link.text, start, y + size);
      doc.setTextColor(0, 0, 0);
      const after = text.slice(at + link.text.length);
      if (after) doc.text(after, start + linkWidth, y + size);
      doc.link(start, y, linkWidth, size * PAGE.line, { url: link.url });
    }
    y += size * PAGE.line;
  };
  const write = (lines: string[], x: number, size: number, links?: Link[]) => { for (const text of lines) line(text, x, size, links); };
  for (const block of markdownBlocks(markdown)) {
    if (block.kind === 'row') {
      doc.setFont('helvetica', 'normal').setFontSize(SIZES.row);
      room(SIZES.row * PAGE.line);
      block.cells.forEach((cell, index) => doc.text(cell, PAGE.margin + (index === 0 ? 0 : width * 0.55 + (index - 1) * width * 0.22), y + SIZES.row));
      y += SIZES.row * PAGE.line;
      continue;
    }
    const size = SIZES[block.kind];
    if (block.kind === 'h1' || block.kind === 'h2' || block.kind === 'h3') {
      y += block.kind === 'h3' ? 6 : 10;
      doc.setFont('helvetica', 'bold').setFontSize(size);
      write(doc.splitTextToSize(block.text, width), PAGE.margin, size);
      y += 2;
      continue;
    }
    doc.setFontSize(size);
    if (block.kind === 'li') {
      doc.setFont('helvetica', 'normal');
      room(size * PAGE.line);
      doc.text(block.marker, PAGE.margin + 4, y + size);
      write(doc.splitTextToSize(block.text, width - 22), PAGE.margin + 22, size, block.links);
      continue;
    }
    if (block.label) {
      doc.setFont('helvetica', 'bold');
      const labelWidth = doc.getTextWidth(`${block.label} `);
      room(size * PAGE.line);
      doc.text(block.label, PAGE.margin, y + size);
      doc.setFont('helvetica', 'normal');
      const lines: string[] = doc.splitTextToSize(block.text, width - labelWidth);
      line(lines[0] ?? '', PAGE.margin + labelWidth, size, block.links);
      if (lines.length > 1) write(doc.splitTextToSize(lines.slice(1).join(' '), width), PAGE.margin, size, block.links);
      y += 3;
      continue;
    }
    doc.setFont('helvetica', 'normal');
    write(doc.splitTextToSize(block.text, width), PAGE.margin, size, block.links);
    y += 3;
  }
  return doc.output('blob');
}
