"""The scale every language plugin places its runners' assertions on, and how two strengths compare.

Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 3 and 9. Runner knowledge
(which assertion is how strict) stays in the language plugins; this module only names the steps, so a
loosening is found the same way for PHPUnit, pytest or Jest.
"""

from __future__ import annotations

import hashlib

EXACT = 4      # identity or strict equality: assertSame, toBe, toStrictEqual, ==, strictEqual
EQUAL = 3      # deep or loose equality, exact status or count: assertEquals, toEqual, deepEqual, assertStatus
PARTIAL = 2    # subset, contains, pattern, approximate or type: toMatchObject, assertStringContainsString, approx
PRESENCE = 1   # truthiness, existence, "was called" or a negation: assertTrue, toBeDefined, assertNotNull
UNKNOWN = 0    # a helper the project defines itself; never compared

NAMES = {EXACT: "exact", EQUAL: "equal", PARTIAL: "partial", PRESENCE: "presence", UNKNOWN: "unknown"}
TEXT_LIMIT = 200


def loosened(before: int, after: int) -> bool:
    """True when an assertion moved down the scale; unknown strengths are never compared."""
    return before > UNKNOWN and after > UNKNOWN and after < before


def digest(value: str) -> str:
    """A short, stable digest of a normalized expression (no positions, no whitespace differences)."""
    return hashlib.sha256(" ".join(value.split()).encode("utf-8")).hexdigest()[:16] if value else ""


def cut(value: str, limit: int = TEXT_LIMIT) -> str:
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1] + "…"
