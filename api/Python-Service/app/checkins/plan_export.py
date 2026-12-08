"""The improvement plan as a document: Markdown, and plain text made from it
(.archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md).

The web app downloads these as .md and .txt and draws its PDF from the same Markdown, so all three say the same thing.
Only a small Markdown subset is written (headings, paragraphs, bullets, numbered steps, bold labels, one table), which
the PDF writer and the text converter both understand.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

BAND_HEADINGS = {"P0": "P0 · Do first", "P1": "P1 · Next", "P2": "P2 · Later"}
STATUS_LABELS = {"proposed": "Proposed", "accepted": "Accepted", "in_progress": "In progress", "done": "Done",
                 "dropped": "Dropped"}
FORMATS = ("md", "txt")


def _day(value: str | None) -> str:
    if not value:
        return "unknown"
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime("%d %b %Y")
    except ValueError:
        return value[:10]


def _number(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:.2f}" if abs(value) < 1 else f"{value:.1f}"
    return f"{int(value):,}"


def _clean(text: Any) -> str:
    """One line, without characters that would start Markdown structure in the middle of our layout."""
    return " ".join(str(text or "").split()).replace("|", "/")


def _link_target(url: str) -> str:
    """The plain form every Markdown viewer renders; angle brackets only when the URL holds a space or parenthesis."""
    return f"<{url}>" if re.search(r"[\s()<>]", url) else url


def evidence_line(summary: dict[str, Any] | None) -> str:
    if not summary or not summary.get("total"):
        return "none cited"
    parts = []
    sentry = summary.get("sentry")
    if sentry:
        issues = sentry["issues"]
        text = f"{issues} Sentry issue{'s' if issues != 1 else ''} ({_number(sentry['events'])} events)"
        parts.append(f"[{text}]({_link_target(sentry['url'])})" if sentry.get("url") else text)
    for other in summary.get("others") or []:
        count = other["count"]
        parts.append(f"{count} {other['label']}{'s' if count != 1 else ''}")
    return "; ".join(parts) + f". {summary['closed']} of {summary['total']} resolved."


def plan_markdown(view: dict[str, Any], project_id: str) -> str:
    plan, tasks = view["plan"], [task for task in view["tasks"] if task["status"] != "dropped"]
    lines = [f"# Improvement plan: {_clean(project_id)}", "",
             f"Version {plan['version']} · evidence from {_day(plan['period']['from'])} to {_day(plan['period']['to'])}"
             f" · written {_day(plan['created_at'])}", "",
             "An AI-written hypothesis from the project's evidence. Priority bands are computed, not chosen by the model. "
             "Review before acting.", ""]
    if plan.get("summary"):
        lines += ["## Summary", "", _clean(plan["summary"]), ""]
    if plan.get("themes"):
        lines += ["**Issue types:**", ""] + [f"- {_clean(theme)}" for theme in plan["themes"]] + [""]
    summary = view.get("summary") or {}
    if summary:
        lines += ["## Progress", "",
                  f"- {summary.get('tasks_done', 0)} of {summary.get('tasks', 0)} tasks done, "
                  f"{summary.get('improved', 0)} with a measured improvement",
                  f"- {summary.get('evidence_resolved', 0)} of {summary.get('evidence_total', 0)} evidence items resolved"
                  f" ({summary.get('evidence_dismissed', 0)} dismissed)", ""]
    number = 0
    for band, heading in BAND_HEADINGS.items():
        group = [task for task in tasks if task["band"] == band]
        if not group:
            continue
        lines += [f"## {heading}", ""]
        for task in group:
            number += 1
            lines += [f"### {number}. {_clean(task['title'])}", ""]
            if task.get("why"):
                lines += [f"**Why:** {_clean(task['why'])}", ""]
            if task.get("steps"):
                lines += ["**Steps:**", ""] + [f"{index}. {_clean(step)}" for index, step in enumerate(task["steps"], 1)] + [""]
            if task.get("expected_outcome"):
                lines += [f"**Done when:** {_clean(task['expected_outcome'])}", ""]
            lines += [f"**Evidence:** {evidence_line(task.get('evidence_summary'))}", "",
                      f"**Effort:** {task['effort']} · **Owner:** {_clean(task.get('owner_sub') or task.get('suggested_owner') or 'unassigned')}"
                      f" · **Status:** {STATUS_LABELS.get(task['status'], task['status'])}", ""]
    rows = [row for row in view.get("scorecard") or [] if row["baseline"] is not None or row["now"] is not None]
    if rows:
        lines += ["## Scorecard", "", "| Metric | Baseline | Now |", "| --- | --- | --- |"]
        lines += [f"| {_clean(row['label'])} | {_number(row['baseline'])} | {_number(row['now'])} |" for row in rows]
        lines.append("")
    if plan.get("risks"):
        lines += ["## Risks", ""] + [f"- {_clean(risk)}" for risk in plan["risks"]] + [""]
    return "\n".join(lines).rstrip() + "\n"


_BOLD = re.compile(r"\*\*(.+?)\*\*")
_LINK = re.compile(r"\[([^\]]+)\]\((?:<([^>]+)>|([^)\s]+))\)")


def markdown_to_text(markdown: str) -> str:
    """Plain text: headings underlined, bold marks and table rules dropped, links as "text: url"."""
    out = []
    for line in markdown.splitlines():
        heading = re.match(r"^(#{1,3}) (.*)$", line)
        if heading:
            level, text = len(heading.group(1)), _BOLD.sub(r"\1", heading.group(2))
            if level == 1:
                out += [text.upper(), "=" * len(text)]
            elif level == 2:
                out += [text, "-" * len(text)]
            else:
                out.append(text)
            continue
        if re.match(r"^\|\s*-", line):
            continue
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            out.append("  ".join(cells))
            continue
        out.append(_LINK.sub(lambda m: f"{m.group(1)}: {m.group(2) or m.group(3)}", _BOLD.sub(r"\1", line)))
    return "\n".join(out).rstrip() + "\n"


def export(view: dict[str, Any], project_id: str, fmt: str) -> tuple[str, str]:
    """The file name and content of the plan in ``fmt`` (md or txt)."""
    markdown = plan_markdown(view, project_id)
    stem = f"improvement-plan-{re.sub(r'[^A-Za-z0-9_-]+', '-', project_id)}-v{view['plan']['version']}"
    return (f"{stem}.md", markdown) if fmt == "md" else (f"{stem}.txt", markdown_to_text(markdown))
