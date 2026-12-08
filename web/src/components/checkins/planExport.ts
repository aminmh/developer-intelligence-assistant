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

export type Block =
  | { kind: 'h1' | 'h2' | 'h3' | 'p'; text: string; label?: string }
  | { kind: 'li'; text: string; marker: string }
  | { kind: 'row'; cells: string[] };

const BOLD_LABEL = /^\*\*(.+?)\*\*\s*(.*)$/;
const stripBold = (text: string) => text.replace(/\*\*(.+?)\*\*/g, '$1');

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
    if (item) { blocks.push({ kind: 'li', marker: item[1] === '-' ? '•' : item[1], text: stripBold(item[2]) }); continue; }
    const labelled = BOLD_LABEL.exec(line);
    if (labelled && !labelled[2].includes('**')) { blocks.push({ kind: 'p', label: labelled[1], text: labelled[2] }); continue; }
    blocks.push({ kind: 'p', text: stripBold(line) });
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
  /** One line at (x, y), with any URL in it made clickable; moves y down one line. */
  const line = (text: string, x: number, size: number) => {
    room(size * PAGE.line);
    doc.text(text, x, y + size);
    const url = /https?:\/\/\S+/.exec(text);
    if (url) {
      const start = doc.getTextWidth(text.slice(0, url.index));
      doc.link(x + start, y, doc.getTextWidth(url[0]), size * PAGE.line, { url: url[0].replace(/[.,;]$/, '') });
    }
    y += size * PAGE.line;
  };
  const write = (lines: string[], x: number, size: number) => { for (const text of lines) line(text, x, size); };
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
      write(doc.splitTextToSize(block.text, width - 22), PAGE.margin + 22, size);
      continue;
    }
    if (block.label) {
      doc.setFont('helvetica', 'bold');
      const labelWidth = doc.getTextWidth(`${block.label} `);
      room(size * PAGE.line);
      doc.text(block.label, PAGE.margin, y + size);
      doc.setFont('helvetica', 'normal');
      const lines: string[] = doc.splitTextToSize(block.text, width - labelWidth);
      line(lines[0] ?? '', PAGE.margin + labelWidth, size);
      if (lines.length > 1) write(doc.splitTextToSize(lines.slice(1).join(' '), width), PAGE.margin, size);
      y += 3;
      continue;
    }
    doc.setFont('helvetica', 'normal');
    write(doc.splitTextToSize(block.text, width), PAGE.margin, size);
    y += 3;
  }
  return doc.output('blob');
}
