"""Framework fixtures prove the verified ranges (spec framework-version-support, rules 15-16)."""

from __future__ import annotations

import json

import pytest

from agent.core.versions import VersionRange
from tests import framework_fixtures as fx

LINES = [(framework, fixture) for framework in fx.frameworks() for fixture in fx.lines(framework)]
IDS = [f"{framework}-{fixture.name}" for framework, fixture in LINES]


def test_fixture_records_match_expected_every_scenario_has_lines_and_expected_records():
    assert {"laravel", "symfony", "vue", "angular"} <= set(fx.frameworks())
    for framework in fx.frameworks():
        assert fx.lines(framework), f"{framework} has a scenario but no fixture"
        assert fx.expected(framework), f"{framework} has no expected records"


@pytest.mark.parametrize("framework, fixture", LINES, ids=IDS)
def test_fixture_records_match_expected(framework, fixture):
    """Rule 15: every advertised capability gives the scenario's expected records, in any order."""
    found = fx.differences(framework, fixture)
    assert found == {}, json.dumps(found, indent=1)[:4000]


@pytest.mark.parametrize("framework, fixture", LINES, ids=IDS)
def test_fixture_records_match_expected_detection_and_hygiene(framework, fixture):
    info = fx.fixture_info(fixture)
    assert info["schema"] == "framework-fixture-1" and info["framework"] == framework
    assert info["version"].split(".")[0] == fixture.name
    confidence, version, source = fx.detection(framework, fixture)
    assert confidence > 0 and version == info["version"] and source == "lockfile"
    files = [path for path in fixture.rglob("*") if path.is_file()]
    assert len(files) <= 200
    names = {part for path in files for part in path.relative_to(fixture).parts}
    assert not names & {"vendor", "node_modules", "var", ".env", ".env.local", ".env.dev", ".env.test"}


@pytest.mark.parametrize("framework", ["laravel", "symfony", "vue", "angular", "react"])
def test_every_allowed_line_has_a_fixture(framework):
    """Rule 16: a supported range that allows a major line without a committed fixture fails."""
    assert fx.missing_lines(framework) == []


@pytest.mark.parametrize("framework", ["laravel", "symfony", "vue", "angular", "react"])
def test_every_allowed_line_has_a_fixture_verified_names_the_newest_fixture(framework):
    """The release check compares new releases with ``verified``; it must be the newest committed fixture."""
    from agent.core.knowledge_data import knowledge_for

    knowledge = knowledge_for(fx.plugin_class(framework)())
    lines = fx.lines(framework)
    newest = fx.fixture_info(lines[-1])["version"] if lines else None
    assert knowledge.packages[0].verified == newest


def test_every_allowed_line_has_a_fixture_fails_when_a_range_is_widened():
    assert fx.missing_lines("laravel", VersionRange.parse(">=11.0 <13.0")) == [11]
    assert fx.missing_lines("laravel", VersionRange.parse(">=12.0 <15.0")) == [14]
    assert fx.missing_lines("symfony", VersionRange.parse(">=6.0 <10.0")) == [9]
    assert fx.missing_lines("laravel", VersionRange.parse(">=12.0 <14.0")) == []
    assert fx.allowed_majors(VersionRange.parse(">=6.4 <8.0")) == [6, 7]
    assert fx.allowed_majors(VersionRange.parse(">=10.0 <=12.5")) == [10, 11, 12]
    assert fx.allowed_majors(VersionRange.parse(">=3.0 <3.6")) == [3]
    with pytest.raises(ValueError):
        fx.allowed_majors(VersionRange.parse(">=12.0"))
