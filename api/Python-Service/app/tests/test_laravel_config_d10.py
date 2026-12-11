"""D10 regression tests for the Laravel config parser.

Shapes observed in real projects (armaiti): quoted keys (the old scanner
swallowed them as string literals → config came back empty), single-line
env() calls with a default (comma inside parens must not truncate the
value), ``::class``-keyed arrays, empty array leaves, nested siblings.
"""

import shutil
from pathlib import Path

import pytest

from agent.plugins.frameworks.laravel.config import parse_config_directory, parse_config_file


def _php_cli_available() -> bool:
    from infra.settings import settings

    return shutil.which("php") is not None and Path(settings.php_cli_root, "bin", "project-inspect").is_file()


pytestmark = pytest.mark.skipif(not _php_cli_available(), reason="PHP CLI tools are not installed here")


@pytest.fixture
def config(tmp_path):
    """``config(source)`` → the key tree of one config file, read from its PHP facts."""
    from agent.core.facts import PhpFacts
    from infra.php_cli import PhpCli

    counter = iter(range(1000))

    def parse(source: str) -> dict:
        root = tmp_path / f"project{next(counter)}"
        (root / "config").mkdir(parents=True)
        text = source if source.startswith("<?php") else "<?php\n" + source
        (root / "config" / "sample.php").write_text(text, encoding="utf-8")
        return parse_config_directory(PhpFacts(PhpCli().inspect_facts(str(root))))["sample"]

    return parse

_MAIL = """return [
    'default' => env('MAIL_MAILER', 'smtp'),
    'from' => [
        'address' => env('MAIL_FROM_ADDRESS', 'hello@example.com'),
        'name' => env('MAIL_FROM_NAME', 'Example'),
    ],
    'stream' => ['ssl' => null],
    'markdown' => ['paths' => ['resources/views/mail']],
];"""

_INSIGHTS = """return [
    'preset' => 'laravel',
    'exclude' => [],
    'add' => [
        Classes::class => [ForbiddenFinalClasses::class,],
    ],
    'config' => [
        ForbiddenPrivateMethods::class => ['title' => 'value'],
    ],
];"""

_APP = """return [
    'organization_value_size' => 15,
    'pagination' => [
        'limit' => 10,
        'perPage' => 5,
    ],
    'debug' => false,
    'enabled' => true,
    'timeout' => 3.5,
    'legacy' => null,
];"""


class TestQuotedKeys:
    def test_quoted_keys_parse(self, config):
        out = config(_MAIL)
        assert out["default"] == "env:MAIL_MAILER"

    def test_nested_assoc_preserved(self, config):
        out = config(_MAIL)
        assert out["from"] == {
            "address": "env:MAIL_FROM_ADDRESS",
            "name": "env:MAIL_FROM_NAME",
        }

    def test_siblings_after_inline_array(self, config):
        # Old slot handling dropped every sibling after a nested array.
        out = config(_MAIL)
        assert set(out) == {"default", "from", "stream", "markdown"}

    def test_scalar_array_marker(self, config):
        out = config(_MAIL)
        assert out["markdown"] == {"paths": "array"}  # list leaf → marker

    def test_no_mangling_from_nested_leaf_lists(self, config):
        out = config(_MAIL)
        assert out["stream"] == {"ssl": None}


class TestClassConstKeys:
    def test_class_key_arrays_marker(self, config):
        out = config(_INSIGHTS)
        assert out["preset"] == "laravel"
        assert out["exclude"] == "array"
        assert out["add"] == {"Classes::class": "array"}

    def test_second_class_key_after_first_list(self, config):
        out = config(_INSIGHTS)
        assert set(out) == {"preset", "exclude", "add", "config"}
        assert out["config"] == {"ForbiddenPrivateMethods::class": "array"}


class TestValueTyping:
    def test_scalar_types(self, config):
        out = config(_APP)
        assert out["organization_value_size"] == 15
        assert out["debug"] is False
        assert out["enabled"] is True
        assert out["timeout"] == 3.5
        assert out["legacy"] is None
        assert out["pagination"] == {"limit": 10, "perPage": 5}

    def test_empty_file(self, config):
        assert config("<?php return [];") == {}

    def test_no_return_no_parse(self, config):
        assert config("<?php $x = 1;") == {}
        assert parse_config_file(None) == {}


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
