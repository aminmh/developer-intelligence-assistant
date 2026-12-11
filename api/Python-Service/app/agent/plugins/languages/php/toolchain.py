"""PHP tooling that framework-neutral checks read as data (spec rule 38).

Spec: @.archcore/code-quality/language-fact-producers.spec.md. Process and documentation checks
read these records instead of naming Composer, PHPUnit or PHPStan themselves.
"""
from __future__ import annotations

from agent.core.records import ToolchainRecord

# Composer's own subcommands: `composer <name>` with one of these is not a project script.
COMPOSER_BUILTINS = ("install", "update", "require", "remove", "dump-autoload", "dumpautoload", "create-project",
                     "show", "outdated", "validate", "diagnose", "self-update", "global", "init", "config", "exec",
                     "audit", "run", "run-script", "bump", "why", "why-not", "depends", "licenses",
                     "check-platform-reqs", "clear-cache", "status", "search", "fund", "reinstall", "archive",
                     "browse", "help", "list", "i", "u")


def toolchain() -> list[ToolchainRecord]:
    php = "php"
    return [
        ToolchainRecord(php, "build_tool", "composer", ("composer.json", "composer.lock")),
        ToolchainRecord(php, "script_source", "composer", ("composer.json",), key="scripts", runners=("composer",),
                        builtins=COMPOSER_BUILTINS),
        *[ToolchainRecord(php, "test_runner", name, evidence) for name, evidence in (
            ("phpunit", ("phpunit.xml", "phpunit.xml.dist")), ("pest", ("tests/Pest.php",)), ("paratest", ()))],
        *[ToolchainRecord(php, "quality_tool", name, evidence) for name, evidence in (
            ("phpstan", ("phpstan.neon", "phpstan.neon.dist")), ("psalm", ("psalm.xml", "psalm.xml.dist")),
            ("phpcs", ("phpcs.xml", "phpcs.xml.dist")), ("php-cs-fixer", (".php-cs-fixer.php", ".php-cs-fixer.dist.php")),
            ("phpmd", ("phpmd.xml",)), ("rector", ("rector.php",)))],
        ToolchainRecord(php, "version_source", "php", ("composer.json",), key="require.php", aliases=("PHP",)),
        ToolchainRecord(php, "version_source", "php", ("composer.json",), key="config.platform.php", pinned=True,
                        aliases=("PHP",)),
        ToolchainRecord(php, "version_source", "php", (".php-version",), pinned=True, aliases=("PHP",)),
        ToolchainRecord(php, "version_image", "php", ("php*", "*-php*")),
        ToolchainRecord(php, "tool_dir", "vendor/bin", ("composer.lock",), key="packages[].bin,packages-dev[].bin"),
    ]
