"""Name a page path by the route template of the front end's UI map (spec: RFC live-screens-without-project-setup).

The browser snippet reports the path; the template is what Live stores, so no router hook is needed in any framework.
Templates are the UI map's ``routes[].path`` values: ``/orders/:id`` (Angular, React, Vue), ``/**`` and ``*`` catch-alls,
and ``[id]`` / ``[...rest]`` / ``[[...rest]]`` file-based forms (Next, SvelteKit, Nuxt after ``_`` renames).
"""

from __future__ import annotations

import re
from typing import Iterable

UNMATCHED = "(unmatched)"
_STATIC, _PARAM, _WILD = 2, 1, 0       # a static segment beats a parameter, which beats a catch-all


def _segments(value: str) -> list[str]:
    return [part for part in value.split("?", 1)[0].split("#", 1)[0].split("/") if part]


def _kind(segment: str) -> int:
    if segment in {"*", "**"} or re.fullmatch(r"\[\[?\.\.\.[\w-]+\]?\]", segment):
        return _WILD
    if segment.startswith(":") or re.fullmatch(r"\[[\w-]+\]", segment):
        return _PARAM
    return _STATIC


def _fit(template: list[str], path: list[str]) -> tuple[int, ...] | None:
    """The segment scores when ``template`` matches ``path``, else None."""
    scores: list[int] = []
    for index, segment in enumerate(template):
        kind = _kind(segment)
        if kind == _WILD:                                    # a catch-all takes the rest, including nothing
            scores.append(_WILD)
            return tuple(scores)
        if index >= len(path):
            return None
        if kind == _STATIC and segment != path[index]:
            return None
        scores.append(kind)
    return tuple(scores) if len(template) == len(path) else None


class RouteMatcher:
    """Resolves paths against the templates of one front end; the most specific matching template wins."""

    def __init__(self, templates: Iterable[str]):
        unique = dict.fromkeys(t for t in templates if isinstance(t, str) and t.startswith("/"))
        self.templates = list(unique)
        self._parsed = [(template, _segments(template)) for template in self.templates]

    def match(self, path: str) -> str:
        """The template naming ``path``; ``(unmatched)`` when none does. A catch-all only wins when nothing else fits."""
        target = _segments(path if path.startswith("/") else "/" + path)
        best: tuple[tuple[int, tuple[int, ...]], str] | None = None
        for template, segments in self._parsed:
            scores = _fit(segments, target)
            if scores is None:
                continue
            rank = (0 if _WILD in scores else 1, scores)          # any exact-length template beats a catch-all
            if best is None or rank > best[0]:
                best = (rank, template)
        if best is None:
            return UNMATCHED
        return best[1]
