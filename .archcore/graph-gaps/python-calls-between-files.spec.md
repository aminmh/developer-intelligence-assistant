---
title: "Python Calls Between Files: Follow Imports in the Parser"
status: draft
tags:
  - "agent-tools"
  - "api"
---

## Purpose & Scope

DIA's Python graph holds almost no call between two files. This spec makes the Python parser (`python-ast`) follow imports, base classes and simple types. The decision and its measurements: @.archcore/graph-gaps/python-calls-are-linked-by-following-imports.adr.md. Not built yet.

Excluded: running a Python type checker or language server at index time; installed packages; values whose type is only known at run time; functions passed or returned as values, which are not calls.

## Where the calls are lost today

Measured on 2026-12-31 with `just graph-gaps`. Read by hand: 25 calls of Flask and 25 of DIA's own API that only Graphify has. 43 are gaps of DIA, 6 are functions passed as values, and 1 is an error of Graphify.

| Cause, in @api/Python-Service/app/projects/lang_index.py | Effect |
|---|---|
| An imported name keeps the import's path (`flaskr.db.get_db`), a definition has the file's path (`examples/tutorial/flaskr/db`) | No call between files is linked |
| Relative imports and imports inside functions are skipped | The same |
| `_MAX_PY_FILES` is 400 | 639 of DIA's 1,039 Python files are not read |
| `_MAX_CALLS` keeps 16 calls of a function, in alphabetical order | Long functions lose calls, also within one file |
| Nested functions are skipped | Calls inside decorators and callbacks are lost |
| `self.method()` is linked to the class itself, also when a parent class has the method | Inherited calls are lost |

## Normative Behavior

1. WHEN the parser resolves an absolute import, it MUST look for the module below each folder above the importing file, nearest first, and in that folder's `src/` and `lib/`. Folders without an `__init__.py` come before folders with one.
2. IF the first part of an absolute import is a module of Python's standard library, THEN the parser MUST NOT look for it in a folder that has an `__init__.py`. Rationale: in `flask/json/`, `import json` means the standard library.
3. WHEN an import is relative, the parser MUST resolve it from the importing file's package.
4. WHEN a name is imported from a package that imports it itself, the parser MUST follow it to its definition, at most five steps.
5. WHEN a function imports a name itself, that import MUST win inside this function.
6. WHEN a call names a class, the parser MUST link it to the class.
7. WHEN `self.method()`, `cls.method()` or `super().method()` is called, the parser MUST link the first class in the inheritance order that defines the method.
8. WHEN a method is called on a parameter with a class annotation, on a variable assigned from a constructor or from a function with a class as its return annotation, or on such an attribute of `self`, the parser MUST link the method of that class.
9. WHEN a call lies in a nested function or lambda, it MUST belong to the method or module function around it.
10. WHEN a call lies outside every function, its caller MUST be the file, as in @.archcore/graph-gaps/graph-gaps.spec.md clause 10.
11. WHEN a name cannot be resolved by these rules, the parser MUST NOT link it. It MUST NOT choose a definition by its name alone.
12. The parser MUST keep every resolved call of a function, and read up to 5,000 files [assumption: 8.5 s for 1,039 files].
13. WHEN these rules ship, `PYTHON_AST_VERSION` MUST be raised.

## Constraints & Invariants

- Standard library only, no code of the project runs, and nothing is downloaded.
- One syntax tree at a time stays in memory with what other files need from it (names, bases, imports, annotations). The prototype kept every tree and used 486 MiB for 1,039 files, too much for the API container.
- The same revision gives the same calls.

## Conformance

- Given Flask at 49943b5, When it is indexed, Then DIA has at least 180 of Graphify's 256 calls (89 today), at least 74 of the 84 between files (0 today), and no `few_cross_file_calls` warning.
- Given `flask/json/provider.py` with `import json`, When its calls are resolved, Then none of them is linked to `flask/json/__init__.py`.
- Given DIA's own API, When it is indexed, Then every Python file is read.
- `just graph-gaps --samples` is accepted again with the new counts.
