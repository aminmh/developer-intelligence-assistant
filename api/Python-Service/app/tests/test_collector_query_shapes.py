"""The Runtime collector turns a library's normalized ``db.query.text`` into a query shape, and never stores the text.

Libraries before the one that emits ``indexer.db.shape`` still send the statement with its literals replaced by ``?``
in ``db.query.text``. The privacy transform copies it to the shape before ``keep_keys`` drops it, so the same
re-normalization and drop rules apply. Behavior was checked with a real collector (0.136.0): normalized text becomes
a shape and hash, raw literals become ``?``, an escaped quote or dollar quoting yields no shape, an SDK shape wins,
and ``db.statement`` is ignored. This test pins the order of the statements that make that true.
"""

from pathlib import Path

import pytest
import yaml

CONFIG = Path(__file__).resolve().parents[3] / "telemetry-dev" / "collector-runtime.yaml"


def _span_statements() -> list[str]:
    if not CONFIG.is_file():
        pytest.skip("Collector base configuration is not available in this checkout")
    privacy = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["processors"]["transform/runtime_privacy"]
    return next(group["statements"] for group in privacy["trace_statements"] if group["context"] == "span")


def _index(statements: list[str], text: str) -> int:
    return next(position for position, statement in enumerate(statements) if text in statement)


def test_the_shape_is_derived_before_keep_keys_and_normalized_after():
    statements = _span_statements()
    derive = _index(statements, 'set(attributes["indexer.db.shape"], attributes["db.query.text"])')
    keep = _index(statements, "keep_keys(attributes")
    first_normalizer = _index(statements, 'replace_pattern(attributes["indexer.db.shape"]')
    drop_shape = _index(statements, 'delete_key(attributes, "indexer.db.shape")')
    set_hash = _index(statements, 'set(attributes["indexer.db.shape_hash"]')
    drop_hash = _index(statements, 'delete_key(attributes, "indexer.db.shape_hash")')
    assert derive < keep < first_normalizer < drop_shape < set_hash < drop_hash


def test_only_a_missing_shape_is_derived_and_dollar_quoting_is_refused():
    derive = next(item for item in _span_statements() if 'set(attributes["indexer.db.shape"]' in item)
    assert 'attributes["indexer.db.shape"] == nil' in derive, "an SDK shape is never overwritten"
    assert "$" in derive and "IsMatch" in derive, "dollar-quoted statements are not used"


def test_raw_statement_text_is_never_kept():
    statements = _span_statements()
    keep = next(item for item in statements if item.startswith("keep_keys(attributes"))
    assert '"db.query.text"' not in keep and '"db.statement"' not in keep
    assert '"indexer.db.shape"' in keep and '"indexer.db.shape_hash"' in keep
