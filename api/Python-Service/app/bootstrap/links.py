"""Which tests lead to a file or a symbol by following imports (@.archcore/test-bootstrapper/test-readiness.spec.md).

Reads only ``source_links`` records, so it knows no language. Two walks start at a test file:

- through ``loads``: every file that reading the test may load. A file outside it is not tested by this test.
- through ``uses``: the functions and methods the test's code leads to. A method counts once its class is in use and
  code that was reached reads its name. A name the test replaces with a mock does not count.

Between the two DIA cannot tell: the test loads the file, and nothing shows that it runs it.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Iterable

MAX_STEPS = 1_000_000            # parts visited over all tests of one question
_RUNS_WITH_CLASS = ("constructor",)

Part = tuple[str, str]           # (file, part), as in SourceLinkRecord


@dataclass
class Reach:
    """Tests that lead to one unit (test file → the files between them), and tests that only load it."""

    tests: dict[str, list[str]] = field(default_factory=dict)
    loading: list[str] = field(default_factory=list)


def through(files: list[str], code: str = "this code") -> str:
    """Why a test counts, in words."""
    if not files:
        return f"uses {code}"
    shown = files if len(files) <= 4 else [*files[:2], "…", *files[-2:]]
    return f"reaches {code} through {' → '.join(shown)}"


def build(records: Iterable[Any], tests: list[Any], routes: list[Any], files: set[str]) -> "SourceLinks":
    """Links of one revision. A test that calls a route, by path or by name, leads to the route's handler."""
    from bootstrap.ranking import _reaches, handler_file

    by_reference: dict[str, set[tuple[str, str]]] = {}
    references = {reference for test in tests for reference in test.references if reference.startswith(("/", "name:"))}
    for route in routes if references else ():
        file, function = handler_file(route, files)
        for reference in references:
            if _reaches(route.path, reference) or route.name and reference.startswith("name:") \
                    and reference.removeprefix("name:").rsplit(":", 1)[-1] == route.name.rsplit(":", 1)[-1]:
                by_reference.setdefault(reference, set()).add((file, function or ""))
    called: dict[str, set[Part]] = {}
    for test in tests:
        for reference in test.references:
            if found := by_reference.get(reference):
                called.setdefault(test.file, set()).update(found)
    return SourceLinks(records, [test.file for test in tests], called)


class SourceLinks:
    def __init__(self, records: Iterable[Any], tests: Iterable[str], routes: dict[str, set[Part]] | None = None) -> None:
        """``routes``: per test file, the (file, function or method) that handles each route it calls."""
        self.files = {record.file: record for record in records}
        self.tests = sorted({test for test in tests if test in self.files})
        self.steps = 0
        self._parts: dict[Part, list[Part]] = {}
        self._members: dict[Part, list[str]] = {}
        self._methods: dict[Part, list[str]] = {}
        self._own: dict[str, set[str]] = {}
        self._walks: dict[str, dict[Part, Part | None] | None] = {}
        self._loaders: dict[str, set[str]] = {}
        self._gaps: dict[str, str | None] = {}
        for record in self.files.values():
            own = self._own.setdefault(record.file, {"", *record.names})
            for part, file, name in record.uses:
                self._parts.setdefault((record.file, part), []).append((file, name))
            for part, member in record.members:
                self._members.setdefault((record.file, part), []).append(member)
            for owner, method in record.methods:
                self._methods.setdefault((record.file, owner), []).append(method)
                own.add(f"{owner}.{method}")
            for file in record.loads:
                self._loaders.setdefault(file, set()).add(record.file)
        self.routes = {test: {part for file, name in handlers for part in self._handlers(file, name)}
                       for test, handlers in (routes or {}).items()}
        for test, handlers in self.routes.items():
            for file, _name in handlers:
                self._loaders.setdefault(file, set()).add(test)

    def parts(self, file: str) -> set[str]:
        """The names and methods of a file, ``""`` left out."""
        return self._own.get(file, set()) - {""}

    def lines_called(self, file: str) -> tuple[tuple[int, int], ...] | None:
        """Lines that run only when a function is called; None when the language does not say."""
        record = self.files.get(file)
        return record.called if record is not None else None

    def _handlers(self, file: str, name: str) -> list[Part]:
        own = self.parts(file)
        if name in own:
            return [(file, name)]
        methods = [part for part in own if name and part.endswith(f".{name}")]
        return [(file, part) for method in methods for part in (method, method.split(".", 1)[0])] or [(file, "")]

    def reach(self, file: str, part: str | None = None) -> Reach:
        """Tests for a whole file, or for one part of it."""
        found = Reach()
        if file not in self.files:
            return found
        loading = self._loading(file)
        for test in self.tests:
            if test == file or test not in loading:
                continue
            walk = self._walk(test)
            wanted = [(file, part)] if part is not None else [(file, name) for name in self.parts(file)]
            hit = next((target for target in sorted(wanted) if target in walk), None) if walk is not None else None
            if hit is None:
                found.loading.append(test)
            else:
                found.tests[test] = self._between(walk, hit)
        return found

    def gap(self, file: str) -> str | None:
        """Why a test that loads this file may have been missed: an import of the tests' code DIA could not follow."""
        record = self.files.get(file)
        if record is None:
            return None
        if record.language not in self._gaps:
            self._gaps[record.language] = self._unfollowed(record.language)
        return self._gaps[record.language]

    def _unfollowed(self, language: str) -> str | None:
        queue = [test for test in self.tests if self.files[test].language == language]
        queue += [file for test in queue for file, _part in self.routes.get(test, ())]
        seen = set(queue)
        while queue:
            current = self.files.get(queue.pop())
            if current is None:
                continue
            if current.unfollowed:
                return current.unfollowed
            for other in current.loads:
                if other not in seen:
                    seen.add(other)
                    queue.append(other)
        missing = sorted(other for other in seen if other not in self.files)
        return f"{missing[0]} was not read, so what it imports is not known." if missing else None

    def _loading(self, file: str) -> set[str]:
        seen, queue = {file}, [file]
        while queue:
            for other in self._loaders.get(queue.pop(), ()):
                if other not in seen:
                    seen.add(other)
                    queue.append(other)
        return seen

    def _walk(self, test: str) -> dict[Part, Part | None] | None:
        """Every part the test's code leads to, each with the part before it; None past the limit."""
        if test in self._walks:
            return self._walks[test]
        replaced = set(self.files[test].replaces)
        before: dict[Part, Part | None] = {}
        queue: deque[Part] = deque()
        read: set[str] = set()
        waiting: dict[str, list[tuple[Part, Part]]] = {}      # member → (method, its class)

        def add(part: Part, origin: Part | None) -> None:
            if part not in before and part not in replaced and (part[0], "") not in replaced:
                before[part] = origin
                queue.append(part)

        for part in sorted(self._own[test]):
            add((test, part), None)
        for handler in sorted(self.routes.get(test, ())):
            add(handler, (test, ""))
        while queue:
            self.steps += 1
            if self.steps > MAX_STEPS:
                self._walks[test] = None
                return None
            part = queue.popleft()
            for target in self._parts.get(part, ()):
                add(target, part)
            for method in self._methods.get(part, ()):
                target = (part[0], f"{part[1]}.{method}")
                if method in read or method in _RUNS_WITH_CLASS or method.startswith("__"):
                    add(target, part)
                else:
                    waiting.setdefault(method, []).append((target, part))
            for member in self._members.get(part, ()):
                if member not in read:
                    read.add(member)
                    for target, owner in waiting.pop(member, ()):
                        add(target, owner)
        self._walks[test] = before
        return before

    @staticmethod
    def _between(walk: dict[Part, Part | None], hit: Part) -> list[str]:
        """The files on the way, in order, without the test and the file itself."""
        files: list[str] = []
        step: Part | None = hit
        while step is not None:
            if step[0] not in files:
                files.append(step[0])
            step = walk[step]
        return files[-2:0:-1]
