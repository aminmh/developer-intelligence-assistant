"""Framework version support (spec: framework-version-support)."""

from __future__ import annotations

import pytest

from agent.core.versions import VersionRange, lowest_allowed, parse_version, resolve_installed


# -- rules 2-5, F3: installed version resolution ------------------------------------------------

def test_installed_version_resolution_prefers_lockfile_of_first_listed_package():
    installed = resolve_installed(["symfony/framework-bundle", "symfony/http-kernel"],
                                  locked={"symfony/http-kernel": "v7.1.0", "symfony/framework-bundle": "v7.2.3"},
                                  constraints={"symfony/framework-bundle": "^6.4"})
    assert (installed.package, installed.version, installed.source) == ("symfony/framework-bundle", "7.2.3", "lockfile")
    assert installed.label == "7.2.3 (lockfile)"


def test_installed_version_resolution_uses_any_listed_package_in_the_lockfile():
    installed = resolve_installed(["symfony/framework-bundle", "symfony/http-kernel"],
                                  locked={"symfony/http-kernel": "v7.1.0"}, constraints={})
    assert (installed.package, installed.version, installed.source) == ("symfony/http-kernel", "7.1.0", "lockfile")


@pytest.mark.parametrize("constraint, lowest", [
    ("^11.2", "11.2.0"), ("~6.4", "6.4.0"), (">=10.0 <13.0", "10.0.0"), ("11.*", "11.0.0"),
    ("^10.0|^11.0", "10.0.0"), ("^11 || ^10.48", "10.48.0"), ("v7.4.18", "7.4.18"), ("7.4.*@dev", "7.4.0"),
    ("1.2 - 2.3", "1.2.0"), ("~3.4.0", "3.4.0"), ("=19.0.1", "19.0.1"),
])
def test_installed_version_resolution_from_constraint(constraint, lowest):
    installed = resolve_installed(["laravel/framework"], locked={}, constraints={"laravel/framework": constraint})
    assert (installed.version, installed.source) == (lowest, "constraint")


@pytest.mark.parametrize("constraint", ["*", "<13.0", "dev-main", "workspace:*", "latest", ">10.0", "^10 || *", ""])
def test_installed_version_resolution_unknown_without_bounded_constraint(constraint):
    installed = resolve_installed(["laravel/framework"], locked={}, constraints={"laravel/framework": constraint})
    assert (installed.version, installed.source) == (None, "unknown")
    assert installed.label == "unknown"


def test_installed_version_resolution_never_uses_a_related_package():
    installed = resolve_installed(["symfony/framework-bundle", "symfony/symfony"],
                                  locked={"doctrine/orm": "3.2.0"}, constraints={"doctrine/orm": "^3.2"})
    assert (installed.package, installed.version, installed.source) == (None, None, "unknown")


def test_installed_version_resolution_skips_branch_aliases_in_the_lockfile():
    installed = resolve_installed(["laravel/framework"], locked={"laravel/framework": "dev-main"},
                                  constraints={"laravel/framework": "^12.0"})
    assert (installed.version, installed.source) == ("12.0.0", "constraint")


def test_installed_version_resolution_keeps_the_lockfile_reason():
    installed = resolve_installed(["laravel/framework"], locked={}, constraints={"laravel/framework": "^12.0"},
                                  lockfile_problem="composer.lock is unreadable")
    assert installed.source == "constraint"
    assert installed.reason == "composer.lock is unreadable"


# -- VersionRange --------------------------------------------------------------------------------

def test_installed_version_resolution_range_parse_and_contains():
    supported = VersionRange.parse(">=10.0 <13.0")
    assert str(supported) == ">=10.0 <13.0"
    assert supported.contains("10.0.0") and supported.contains("12.48.1") and supported.contains("v11.0")
    assert not supported.contains("13.0.0") and not supported.contains("9.52.16")
    assert not supported.contains("13.0.0-beta1")          # a pre-release counts as its release
    assert not supported.contains("dev-main") and not supported.contains(None)
    assert VersionRange.parse("6.4.3").contains("6.4.3") and not VersionRange.parse("6.4.3").contains("6.4.4")


@pytest.mark.parametrize("bad", ["", "  ", ">=ten", "~>1.0", "^"])
def test_installed_version_resolution_range_rejects_bad_text(bad):
    with pytest.raises(ValueError):
        VersionRange.parse(bad)


def test_installed_version_resolution_parse_version():
    assert parse_version("v7.4.18") == (7, 4, 18)
    assert parse_version("11") == (11, 0, 0)
    assert parse_version("19.0.0-rc.1") == (19, 0, 0)
    assert parse_version("1.2.3.4") == (1, 2, 3)
    assert parse_version("dev-main") is None
    assert lowest_allowed(None) is None
