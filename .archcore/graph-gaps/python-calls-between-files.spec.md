---
title: "Python Calls Between Files: Follow Imports in the Parser"
status: draft
tags:
  - "agent-tools"
  - "api"
---

## Purpose & Scope

DIA's Python graph held no call between two files. This spec makes the Python parser (`python-ast`) follow imports, base classes and simple types, and gives its calls to the symbol graph behind impact, which had none of them. The decision and its measurements: @.archcore/graph-gaps/python-calls-are-linked-by-following-imports.adr.md. Code: @api/Python-Service/app/projects/python_links.py and @api/Python-Service/app/projects/lang_index.py.

Excluded: running a Python type checker or language server at index time; installed packages; values whose type is only known at run time; functions passed or returned as values, which are not calls.

## Where the calls were lost

Measured on 2026-12-31 with `just graph-gaps`. Read by hand: 25 calls of Flask and 25 of DIA's own API that only Graphify has. 43 are gaps of DIA, 6 are functions passed as values, and 1 is an error of Graphify.

| Cause | Effect |
|---|---|
| An imported name keeps the import's path (`flaskr.db.get_db`), a definition has the file's path (`examples/tutorial/flaskr/db`) | No call between files is linked |
| Relative imports and imports inside functions are skipped | The same |
| `_MAX_PY_FILES` is 400 | 639 of DIA's 1,039 Python files are not read |
| `_MAX_CALLS` keeps 16 calls of a function, in alphabetical order | Long functions lose calls, also within one file |
| Calls were kept for chat's graph only | Impact knew no Python caller without SCIP |
| Nested functions are skipped | Calls inside decorators and callbacks are lost |
| `self.method()` is linked to the class itself, also when a parent class has the method | Inherited calls are lost |

## Normative Behavior

1. WHEN the parser resolves an absolute import, it MUST look for the module below each folder above the importing file, nearest first, and in that folder's `src/` and `lib/`. A folder with an `__init__.py` counts only after the others, and only when a file of the project imports a dotted module (`a.b`) that no other folder has and that lies below it. Rationale: `import redis` beside a `redis.py` means the installed package.
2. IF the first part of an absolute import is a module of Python's standard library, THEN the parser MUST NOT link it to a file of the project. Rationale: in `flask/json/`, `import json` means the standard library.
3. WHEN an import is relative, the parser MUST resolve it from the importing file's package.
4. WHEN a name is imported from a package that imports it itself, the parser MUST follow it to its definition, at most five steps.
5. WHEN a function imports a name itself, that import MUST win inside this function.
6. WHEN a call names a class, the parser MUST link it to the class, and to the `__init__` that this runs when the project defines it.
7. WHEN `self.method()`, `cls.method()` or `super().method()` is called, the parser MUST link the first class in the inheritance order that defines the method.
8. WHEN a method is called on a parameter with a class annotation, on a variable assigned from a constructor or from a function with a class as its return annotation, on such an attribute of an object, or on such a variable of a module, the parser MUST link the method of that class. `None` beside the class does not count. WHERE anything else is stored in the same name, its type is unknown.
9. WHEN a call lies in a nested function or lambda, it MUST belong to the method or module function around it.
10. WHEN a call, a decorator or a default value lies outside every function, its caller MUST be the file, as in @.archcore/graph-gaps/graph-gaps.spec.md clause 10.
11. WHEN a name cannot be resolved by these rules, the parser MUST NOT link it. It MUST NOT choose a definition by its name alone.
12. The parser MUST keep every resolved call of a function, and read up to 5,000 files. Of calls that reach nothing in the project it keeps 16 names per function, for search.
13. The parser MUST give its calls and the base classes to the symbol graph, with origin `python-ast`. SCIP's edges win over them.
14. WHEN the output changes, `PYTHON_AST_VERSION` MUST be raised (3 for these rules).

## Constraints & Invariants

- Standard library only, no code of the project runs, and nothing is downloaded.
- One syntax tree at a time stays in memory with what other files need from it (names, bases, imports, annotations). Measured on DIA's 1,039 Python files: 15.5 s and 136 MiB.
- The same revision gives the same calls.

## Failure Behavior

- F1. IF a file cannot be parsed, THEN it MUST be reported as malformed, and the others MUST still be linked.
- F2. IF imports, base classes or attributes lead back to themselves, THEN the parser MUST stop there without a link.

## Conformance

- Given Flask at 49943b5, When it is indexed, Then DIA has 181 of Graphify's 256 calls (89 before), 74 of the 84 between files (0 before), and no `few_cross_file_calls` warning.
- Given DIA's repository, When it is compared, Then DIA has 6,687 of Graphify's 7,688 Python calls (2,015 before). 852 of the rest are functions passed as values.
- Given DIA's API indexed with Neo4j and Qdrant in a container of 1,536 MiB, When the impact of `graph_gaps.measure` is asked, Then its callers in the parser and the tests are named (none before). Checked on 2026-12-31: ready in 35 s.

Check map (`python -m pytest app/tests/<file>` in the API image):

- 1-12, 14, F1-F2: test_python_links.py
- 13: test_python_links.py::test_base_classes_are_relations_of_the_symbol_graph
- `just graph-gaps --samples` for the counts

## Clarifications

- 2026-12-31: the user chose this way over a language server.
- Open: an unannotated parameter has no type. In DIA's own API many callers of a store or registry stay missing for that reason.
- Open: WHERE a function imports the same name in several branches, only the first import counts.
