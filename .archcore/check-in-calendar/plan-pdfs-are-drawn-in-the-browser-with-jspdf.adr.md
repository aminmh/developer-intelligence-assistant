---
title: "Plan PDFs Are Drawn in the Browser with jsPDF from the Exported Markdown"
status: draft
tags:
  - "component:check-ins"
  - "frontend"
---

## Context

Developers asked to export the improvement plan as PDF, Markdown or plain text (2026-12-08). Neither the web app (@web/package.json) nor the Python API had a PDF library, and the plan's text is already written once as Markdown by @api/Python-Service/app/checkins/plan_export.py. Asked how the PDF should work, the user chose a "Download PDF" button that produces a file over a print-ready page saved through the browser's print dialog.

## Decision

Plan PDFs are drawn in the browser with jsPDF 2.5.2, imported on demand by @web/src/components/checkins/planExport.ts, from the same Markdown the API exports, so the PDF, Markdown and text downloads say the same thing.

## Alternatives Considered

- **Print to PDF through the browser's print dialog**, with a print stylesheet: rejected because the user wanted one click that saves a file, not a dialog where each reader picks "Save as PDF" and a paper size.
- **A PDF written by the Python API** with a server library such as ReportLab or WeasyPrint: rejected because it adds a server dependency and a second layout path for content the browser already holds as Markdown [assumption].

## Consequences

Positive:

- One content source: the PDF, Markdown and text exports are generated from the same Markdown, and @web/tests/planExport.test.ts checks that the output is a real PDF.
- The dependency costs nothing until someone exports: Vite builds jsPDF into its own chunk of 358 kB (118 kB gzip, `vite build` on 2026-12-08) that loads on the first PDF export.

Trade-offs:

- jsPDF's built-in fonts cover Latin-1 only, so a plan title or error message in another script prints as garbled characters [expected].
- `web/package-lock.json` gains jsPDF's optional dependencies (html2canvas, canvg, DOMPurify, core-js), which the export does not use.
- The PDF layout covers only the Markdown subset the API writes: headings, paragraphs, bullets, numbered steps, bold labels and one table.

## Superseded when

- Plans need text outside Latin-1 in exports (for example Persian or Cyrillic issue titles): embed a Unicode font or move PDF writing to the server.
- Exports must be produced without a browser, for example a weekly PDF e-mailed by the scheduler.
