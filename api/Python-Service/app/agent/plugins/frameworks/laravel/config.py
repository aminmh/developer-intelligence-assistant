"""Laravel config from PHP facts.

Reads the ``returns`` value the ``php-facts-4`` export records for each
``config/*.php`` file (its top-level ``return [...]`` array, spec:
language-fact-producers, rule 1) and returns a shallow key tree with value
*types* and env() references. Actual secret values are never extracted:
``env('MAIL_PASSWORD')`` appears as ``env:MAIL_PASSWORD`` so the model learns
configuration shape without exposing credentials.

Output of ``parse_config_directory(facts)``:
    {"mail": {"default": "env:MAIL_MAILER",
              "from": {"address": "env:MAIL_FROM_ADDRESS", "name": null}}}
Arrays below the depth limit, lists and empty arrays are the marker ``"array"``;
expressions that are not literals are ``"expr"``.
"""

from __future__ import annotations

from typing import Any

from agent.core.facts import PhpFacts, argument, literal_items, short_name

CONFIG_DIR = "config/"


def _env_name(value: Any) -> str | None:
    """The variable of the first ``env('NAME')`` call inside an encoded value."""
    if not isinstance(value, dict):
        return None
    call = value.get("call")
    if isinstance(call, dict):
        if call.get("name") == "env" and isinstance(argument(call.get("args") or [], 0), str):
            return argument(call.get("args") or [], 0)
        nested = [arg.get("value") for arg in call.get("args") or [] if isinstance(arg, dict)]
    else:
        nested = list(value.get("concat") or [])
    return next((name for item in nested if (name := _env_name(item))), None)


def _is_array(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("array"), list)


def _key(key: Any) -> str | None:
    if isinstance(key, dict) and isinstance(key.get("class"), str):
        return f"{short_name(key['class'])}::class"
    if isinstance(key, (str, int)) and not isinstance(key, bool):
        return str(key)
    return None


def _value(value: Any) -> Any:
    """A display value (never a real secret)."""
    env = _env_name(value)
    if env:
        return f"env:{env}"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value.strip()
    if _is_array(value):
        return "array"
    if isinstance(value, dict) and isinstance(value.get("class"), str):
        cls = value["class"]
        return cls if "\\" not in cls else "class:" + short_name(cls)
    return "expr"


def _tree(value: Any, level: int, depth: int) -> dict[str, Any] | str:
    out: dict[str, Any] = {}
    for raw_key, item in literal_items(value):
        key = _key(raw_key)
        if key is None:
            continue
        if _is_array(item):
            out[key] = _tree(item, level + 1, depth) if level < depth else "array"
        else:
            out[key] = _value(item)
    return out or "array"


def parse_config_file(file: dict[str, Any] | None, depth: int = 2) -> dict[str, Any]:
    """One config file's facts into a nested key tree (max ``depth``); {} without a returned array."""
    returned = (file or {}).get("returns")
    if not _is_array(returned):
        return {}
    tree = _tree(returned, 1, depth)
    return tree if isinstance(tree, dict) else {}


def parse_config_directory(facts: PhpFacts, directory: str = CONFIG_DIR) -> dict[str, Any]:
    """Config files directly in ``config/`` as ``{file_stem: tree}``."""
    out: dict[str, Any] = {}
    for file in sorted(facts.files(), key=lambda f: str(f.get("path") or "")):
        path = str(file.get("path") or "")
        if path.startswith(directory) and path.endswith(".php") and "/" not in path[len(directory):]:
            out[path[len(directory):-4]] = parse_config_file(file)
    return out
