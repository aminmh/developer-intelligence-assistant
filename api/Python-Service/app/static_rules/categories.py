"""The categories a finding or rule belongs to (decision assessment-scores-ten-categories)."""
from __future__ import annotations

SOURCE_CATEGORIES = ("security", "clean_code", "maintainability", "reliability", "performance")
EVIDENCE_CATEGORIES = ("process", "testing", "documentation", "localization", "accessibility")
CATEGORIES = SOURCE_CATEGORIES + EVIDENCE_CATEGORIES
