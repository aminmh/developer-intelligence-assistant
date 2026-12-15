#!/usr/bin/env python3
"""Build a framework fixture: the official skeleton at one version, the framework's scenario, no dependencies.

Spec: .archcore/framework-version-up-to-date/framework-version-support.spec.md (fixtures, rules 15-16).
Plan: .archcore/framework-version-up-to-date/implement-framework-version-support.plan.md (T13).

Usage:
  framework-fixtures.py build <framework> <version> [--out DIR] [--keep-tmp]
  framework-fixtures.py lines <framework>

<version> is a major line (12), a minor line (6.4) or an exact release (12.77.0). A major line takes the
newest stable release of that line. The skeleton comes from the framework's own installer (Composer
create-project, create-vue, the Angular CLI, create-vite); a real lockfile is resolved for it, then the
scenario overlay (tests/fixtures/frameworks/<framework>/scenario/) is copied on top. vendor/,
node_modules/, var/ and .env files are removed, and the result must stay under MAX_FILES files.
The fixture replaces tests/fixtures/frameworks/<framework>/<major>/ and names the exact version and the
skeleton source in fixture.json.

Runs on a developer machine or in CI with Composer, PHP, Node and npm on PATH and network access to
Packagist and the npm registry. It installs official skeletons only and never runs in the product.
Standard library only, Python 3.9+.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "api" / "Python-Service" / "app" / "tests" / "fixtures" / "frameworks"
MAX_FILES = 200
STRIP_DIRS = {"vendor", "node_modules", "var", ".git", ".angular", ".idea", ".vscode"}
STABLE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
SYMFONY_PACKAGES = ("symfony/security-bundle", "symfony/twig-bundle", "symfony/translation", "symfony/yaml")
SYMFONY_DEV_PACKAGES = ("symfony/web-profiler-bundle",)


class BuildError(RuntimeError):
    pass


# -- versions ---------------------------------------------------------------------------------------

def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "framework-fixtures"})
    with urllib.request.urlopen(request, timeout=60) as response:   # noqa: S310 — fixed registry hosts
        return json.load(response)


def stable_releases(registry: str, package: str) -> list[tuple[int, int, int]]:
    """Stable releases of a Packagist or npm package, newest first."""
    if registry == "packagist":
        rows = _get_json(f"https://repo.packagist.org/p2/{package}.json")["packages"][package]
        names = [row["version"] for row in rows]
    else:
        names = list(_get_json(f"https://registry.npmjs.org/{package.replace('/', '%2F')}")["versions"])
    found = {tuple(int(part) for part in match.groups()) for name in names if (match := STABLE.match(name))}
    return sorted(found, reverse=True)


def resolve(registry: str, package: str, requested: str) -> tuple[int, int, int]:
    """The release a request names: an exact version, else the newest stable release of its line."""
    parts = [int(part) for part in requested.lstrip("v").split(".")]
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    for release in stable_releases(registry, package):
        if list(release[:len(parts)]) == parts:
            return release
    raise BuildError(f"no stable {package} release in line {requested}")


def text(version: tuple[int, int, int]) -> str:
    return ".".join(str(part) for part in version)


# -- commands ----------------------------------------------------------------------------------------

def run(command: list[str], cwd: Path, env: dict | None = None) -> str:
    import os

    shown = " ".join(command)
    print(f"  $ {shown}", file=sys.stderr)
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                            env={**os.environ, "COMPOSER_NO_INTERACTION": "1", "CI": "1", "NG_CLI_ANALYTICS": "false",
                                 **(env or {})})
    if result.returncode != 0:
        raise BuildError(f"{shown} failed ({result.returncode}):\n{(result.stderr or result.stdout)[-2000:]}")
    return result.stdout


def edit_json(path: Path, change) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, indent=4 if path.name == "composer.json" else 2) + "\n", encoding="utf-8")


# -- skeletons: each returns (app dir, package, skeleton source) --------------------------------------

def laravel(work: Path, requested: str) -> tuple[Path, str, str]:
    version = resolve("packagist", "laravel/framework", requested)
    source = f"composer create-project laravel/laravel:^{version[0]}.0 --no-install --no-scripts"
    run(["composer", "create-project", f"laravel/laravel:^{version[0]}.0", "app", "--no-install", "--no-scripts",
         "--prefer-dist", "--quiet"], work)
    app = work / "app"
    edit_json(app / "composer.json", lambda data: data["require"].__setitem__("laravel/framework", text(version)))
    run(["composer", "update", "--no-install", "--no-scripts", "--no-plugins", "--quiet"], app)
    return app, "laravel/framework", source


def symfony(work: Path, requested: str) -> tuple[Path, str, str]:
    version = resolve("packagist", "symfony/framework-bundle", requested)
    line = f"{version[0]}.{version[1]}.*"
    source = (f"composer create-project symfony/skeleton:{line}, then composer require "
              + " ".join(SYMFONY_PACKAGES) + " and --dev " + " ".join(SYMFONY_DEV_PACKAGES) + " (Flex recipes)")
    run(["composer", "create-project", f"symfony/skeleton:{line}", "app", "--quiet"], work)
    app = work / "app"
    # Flex keeps every symfony/* package on the minor line; not every package is tagged at every patch.
    exact = [f"symfony/framework-bundle:{text(version)}"] if len(requested.split(".")) == 3 else []
    run(["composer", "require", "--quiet", *exact, *SYMFONY_PACKAGES], app)
    run(["composer", "require", "--dev", "--quiet", *SYMFONY_DEV_PACKAGES], app)
    return app, "symfony/framework-bundle", source


def _npm_lock(app: Path) -> None:
    run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund", "--legacy-peer-deps"], app)


def _pin(app: Path, packages: dict[str, str]) -> None:
    def change(data: dict) -> None:
        for name, version in packages.items():
            for key in ("dependencies", "devDependencies"):
                if name in (data.get(key) or {}):
                    data[key][name] = version
    edit_json(app / "package.json", change)


def vue(work: Path, requested: str) -> tuple[Path, str, str]:
    version = resolve("npm", "vue", requested)
    run(["npm", "create", "-y", "vue@latest", "app", "--", "--default", "--router"], work)
    app = work / "app"
    _pin(app, {"vue": text(version)})
    _npm_lock(app)
    return app, "vue", "npm create vue@latest -- --default --router"


def angular(work: Path, requested: str) -> tuple[Path, str, str]:
    version = resolve("npm", "@angular/core", requested)
    cli = f"@angular/cli@{version[0]}"
    run(["npx", "-y", cli, "new", "app", "--defaults", "--skip-install", "--skip-git", "--routing", "--style=css"], work)
    app = work / "app"
    _pin(app, {name: text(version) for name in json.loads((app / "package.json").read_text())["dependencies"]
               if name.startswith("@angular/") and name != "@angular/cdk"})
    _npm_lock(app)
    return app, "@angular/core", f"npx {cli} new --defaults --skip-install --routing --style=css"


def react(work: Path, requested: str) -> tuple[Path, str, str]:
    version = resolve("npm", "react", requested)
    run(["npm", "create", "-y", "vite@latest", "app", "--", "--template", "react-ts"], work)
    app = work / "app"
    _pin(app, {"react": text(version), "react-dom": text(version)})
    _npm_lock(app)
    return app, "react", "npm create vite@latest -- --template react-ts"


SKELETONS = {"laravel": laravel, "symfony": symfony, "vue": vue, "angular": angular, "react": react}


# -- fixture ------------------------------------------------------------------------------------------

def overlay(scenario: Path, app: Path) -> list[str]:
    """Copy the scenario's files over the skeleton; return their paths."""
    copied = []
    for path in sorted(p for p in scenario.rglob("*") if p.is_file()):
        relative = path.relative_to(scenario)
        target = app / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        copied.append(relative.as_posix())
    return copied


def strip(app: Path) -> None:
    for path in sorted(app.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if path.is_dir() and path.name in STRIP_DIRS:
            shutil.rmtree(path, ignore_errors=True)
    for path in list(app.rglob("*")):
        name = path.name
        if path.is_file() and name.startswith(".env") and not name.endswith((".example", ".dist")):
            path.unlink()


def installed(app: Path, package: str) -> str | None:
    lock = app / "composer.lock"
    if lock.is_file():
        rows = json.loads(lock.read_text(encoding="utf-8"))
        for row in [*rows.get("packages", []), *rows.get("packages-dev", [])]:
            if row.get("name") == package:
                return str(row["version"]).lstrip("v")
    lock = app / "package-lock.json"
    if lock.is_file():
        row = json.loads(lock.read_text(encoding="utf-8")).get("packages", {}).get(f"node_modules/{package}")
        return row.get("version") if row else None
    return None


def drop_git_ignored(target: Path) -> int:
    """Remove files the repository ignores, so the committed fixture is the built one (inside the repository only)."""
    if REPO not in target.resolve().parents:
        return 0
    files = [str(p.resolve().relative_to(REPO)) for p in target.rglob("*") if p.is_file()]
    if not files:
        return 0
    result = subprocess.run(["git", "-C", str(REPO), "check-ignore", "--stdin"], input="\n".join(files),
                            capture_output=True, text=True)
    ignored = [line for line in result.stdout.splitlines() if line.strip()]
    for relative in ignored:
        (REPO / relative).unlink(missing_ok=True)
    return len(ignored)


def tool_versions() -> dict[str, str]:
    versions = {}
    for tool, args in (("composer", ["--version"]), ("php", ["-r", "echo PHP_VERSION;"]), ("node", ["--version"]),
                       ("npm", ["--version"])):
        try:
            versions[tool] = subprocess.run([tool, *args], capture_output=True, text=True).stdout.strip().splitlines()[0]
        except (OSError, IndexError):
            versions[tool] = "unavailable"
    return versions


def build(framework: str, requested: str, out: Path | None = None, keep_tmp: bool = False) -> Path:
    if framework not in SKELETONS:
        raise BuildError(f"unknown framework {framework}; one of {', '.join(SKELETONS)}")
    scenario = FIXTURES / framework / "scenario"
    if not scenario.is_dir():
        raise BuildError(f"{scenario} is missing: write the scenario first")
    work = Path(tempfile.mkdtemp(prefix=f"fixture-{framework}-"))
    try:
        app, package, source = SKELETONS[framework](work, requested)
        copied = overlay(scenario, app)
        strip(app)
        version = installed(app, package)
        if version is None:
            raise BuildError(f"the lockfile does not pin {package}")
        files = [p for p in app.rglob("*") if p.is_file()]
        if len(files) > MAX_FILES:
            raise BuildError(f"{len(files)} files, more than {MAX_FILES}")
        (app / "fixture.json").write_text(json.dumps({
            "schema": "framework-fixture-1", "framework": framework, "package": package, "version": version,
            "requested": requested, "skeleton": source, "scenario": copied,
            "built": datetime.date.today().isoformat(), "tools": tool_versions(),
        }, indent=2) + "\n", encoding="utf-8")
        target = out or FIXTURES / framework / version.split(".")[0]
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(app, target)
        dropped = drop_git_ignored(target)
        count = sum(1 for p in target.rglob("*") if p.is_file())
        print(f"{framework} {version}: {count} files in {target}" + (f" ({dropped} git-ignored files dropped)" if dropped else ""))
        return target
    finally:
        if not keep_tmp:
            shutil.rmtree(work, ignore_errors=True)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser("build", help="build one fixture")
    build_parser.add_argument("framework", choices=sorted(SKELETONS))
    build_parser.add_argument("version", help="major (12), minor line (6.4) or exact release (12.77.0)")
    build_parser.add_argument("--out", type=Path, help="write here instead of the fixtures folder")
    build_parser.add_argument("--keep-tmp", action="store_true")
    lines_parser = commands.add_parser("lines", help="list the committed fixture lines")
    lines_parser.add_argument("framework", choices=sorted(SKELETONS))
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            build(args.framework, args.version, args.out, args.keep_tmp)
        else:
            for fixture in sorted((FIXTURES / args.framework).glob("*/fixture.json")):
                data = json.loads(fixture.read_text())
                print(f"{fixture.parent.name}: {data['package']} {data['version']} (built {data['built']})")
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
