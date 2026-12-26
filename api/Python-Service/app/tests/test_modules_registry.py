"""The module manifest, ``config/modules.yml``, and what ``DIA_MODULES`` makes of it.

Every Python file belongs to exactly one module. ``test_module_boundaries.py`` checks the imports between those modules.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
import yaml

from modules import registry

APP = Path(__file__).resolve().parents[1]
MANIFEST = APP / "config" / "modules.yml"
CORE = "core"


def load_modules() -> dict[str, dict]:
    return yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))["modules"]


def app_files() -> dict[str, Path]:
    """Dotted name -> file for the app's packages. ``main.py`` wires every module together, so it belongs to none."""
    files = {}
    for path in sorted(APP.rglob("*.py")):
        parts = path.relative_to(APP).with_suffix("").parts
        if len(parts) == 1 or parts[0] == "tests" or not (APP / parts[0] / "__init__.py").exists():
            continue
        files[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return files


def owner(name: str, modules: dict[str, dict]) -> str | None:
    """The module that owns a dotted name: the longest listed package or file that contains it."""
    listed = {entry: module for module, spec in modules.items() for entry in spec["packages"]}
    parts = name.split(".")
    return next((listed[prefix] for end in range(len(parts), 0, -1)
                 if (prefix := ".".join(parts[:end])) in listed), None)


def test_every_package_has_one_module():
    modules, files = load_modules(), app_files()
    entries = [entry for spec in modules.values() for entry in spec["packages"]]

    assert [entry for entry, count in Counter(entries).items() if count > 1] == [], "listed under two modules"
    assert [entry for entry in entries if entry not in files] == [], "listed, but no such package or file"
    assert [name for name in files if owner(name, modules) is None] == [], "add it to config/modules.yml"


def test_requires_name_known_modules_without_a_cycle():
    modules = load_modules()
    assert modules[CORE]["requires"] == [], "the core requires no module"
    for name, spec in modules.items():
        assert spec["audience"] in {"developer", "team", "both"}, name
        assert set(spec["requires"]) <= set(modules) - {CORE, name}, name

    done: set[str] = set()
    while ready := [name for name, spec in modules.items() if name not in done and set(spec["requires"]) <= done]:
        done.update(ready)
    assert sorted(set(modules) - done) == [], "these modules require each other in a cycle"


def test_uses_names_files_of_other_optional_modules():
    """A module it requires, or the core, needs no entry; an entry is one exact file, listed under its own module."""
    modules, files = load_modules(), app_files()
    assert "uses" not in modules[CORE], "the core reads no module"
    for name, spec in modules.items():
        uses = spec.get("uses", {})
        assert set(uses) <= set(modules) - {CORE, name, *spec["requires"]}, name
        for other, targets in uses.items():
            assert targets, f"{name} lists {other} without a file"
            assert [target for target in targets if target not in files or owner(target, modules) != other] == [], (
                f"{name} lists a file that is not in {other}")


def test_resolve_and_refuse(monkeypatch):
    modules = load_modules()
    everything = tuple(modules)
    monkeypatch.delenv("DIA_MODULES", raising=False)
    assert registry.enabled() == everything
    for selection in ("", " , ", "all", "developer, team, runtime"):
        assert registry.resolve(selection, modules) == everything, selection

    monkeypatch.setenv("DIA_MODULES", "chat")
    assert registry.enabled() == ("core", "chat"), "reading business rules does not switch them on"
    assert registry.is_enabled("chat") and not registry.is_enabled("business-rules")
    assert registry.resolve("core", modules) == ("core",)
    assert registry.resolve("release-gate", modules) == ("core", "regression", "release-gate"), "with what it requires"
    assert registry.resolve("developer", modules) == (
        "core", "chat", "frontend", "schema", "data-checks", "check-ins", "handoff", "regression", "test-checks",
        "business-rules")
    assert registry.resolve("team", modules) == (
        "core", "check-ins", "handoff", "regression", "release-gate", "code-quality", "business-rules")
    assert "runtime" in registry.resolve("team, runtime", modules)

    with pytest.raises(registry.ModuleSelectionError, match="no module or bundle: chatt, devloper"):
        registry.resolve("chatt,frontend,devloper", modules)

    def requiring(**requires):
        return {"core": modules["core"], **{name: {"audience": "both", "requires": list(names)} for name, names in requires.items()}}
    with pytest.raises(registry.ModuleSelectionError, match="cycle: b -> c -> b"):
        registry.resolve("", requiring(a="b", b="c", c="b"))
    with pytest.raises(registry.ModuleSelectionError, match="a requires z"):
        registry.resolve("a", requiring(a="z"))
