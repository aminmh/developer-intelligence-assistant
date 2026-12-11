"""Laravel Eloquent models from PHP facts.

Extracts per-model: table name, primary key, fillable/guarded, casts, traits,
scopes and relationship methods (belongsTo/hasMany/hasOne/belongsToMany/
morphMany/morphTo/morphToMany + target model). Reads the ``php-facts-4``
export (classes, property defaults, ``$this->hasMany(...)`` calls); no PHP is
parsed here (spec: language-fact-producers, rule 1).

Output per model (unchanged shape):
    {"name", "file", "namespace", "table", "primary_key", "fillable", "guarded",
     "casts": [(attribute, cast)], "traits", "relations": [{method, type, target,
     definition_line, source_file}], "scopes", "extends", "implements",
     "properties": [{name, type, visibility, is_static}],
     "methods": [{name, visibility, return_type, parameters, is_static,
     definition_line, source_file}]}
plus ``hidden``/``appends``/``with`` when the model declares them.
"""

from __future__ import annotations

from typing import Any

from agent.core.facts import PhpFacts, argument, literal_items, literal_str

MODELS_DIR = "app/Models/"
_RELATIONS = {
    "belongsTo", "belongsToMany", "hasMany", "hasOne", "morphMany", "morphTo", "morphToMany",
    "morphOne", "hasManyThrough", "hasOneThrough",
}
_LIST_FIELDS = ("fillable", "guarded", "hidden", "appends", "with")
_KNOWN_FIELDS = {"table", "primaryKey", "fillable", "guarded", "casts", "hidden", "appends", "with"}


def _type(text: str | None) -> str | None:
    return text.replace("?\\", "?").replace("|\\", "|").lstrip("\\") if text else None


def _parameters(params: list[dict[str, Any]]) -> str:
    return ", ".join(" ".join(p for p in (_type(param.get("type")), param.get("name")) if p) for param in params)


def parse_model(cls: dict[str, Any], file: dict[str, Any], facts: PhpFacts | None = None) -> dict[str, Any]:
    """One Eloquent model from its class facts and the facts of the file declaring it."""
    path = str(file.get("path") or "")
    namespace = str(file.get("namespace") or "")
    model: dict[str, Any] = {
        "name": cls.get("name"),
        "file": path,
        "namespace": namespace,
        "table": None,
        "primary_key": "id",
        "fillable": [],
        "guarded": [],
        "casts": [],
        "traits": list(cls.get("traits") or []),
        "relations": [],
        "scopes": [],
        "extends": list(cls.get("extends") or []),
        "implements": list(cls.get("implements") or []),
        "properties": [],
        "methods": [],
    }
    for prop in cls.get("properties") or []:
        name = str(prop.get("name") or "").lstrip("$")
        default = prop.get("default")
        if name == "table" and isinstance(literal_str(default), str):
            model["table"] = literal_str(default)
        elif name == "primaryKey" and isinstance(literal_str(default), str):
            model["primary_key"] = literal_str(default)
        elif name in _LIST_FIELDS:
            model[name] = [text for _key, value in literal_items(default) if (text := literal_str(value)) is not None]
        elif name == "casts":
            model["casts"] = [(key, text) for key, value in literal_items(default)
                              if isinstance(key, str) and (text := literal_str(value)) is not None]
        if name in _KNOWN_FIELDS:
            continue
        model["properties"].append({
            "name": name,
            "type": prop.get("type") or "unknown",
            "visibility": prop.get("visibility") or "public",
            "is_static": bool(prop.get("static")),
        })

    fqn = str(cls.get("fqn") or "")
    lines: dict[str, int] = {}
    for method in cls.get("methods") or []:
        name = str(method.get("name") or "")
        lines[name] = int(method.get("name_line") or method.get("line") or 0) or None
        model["methods"].append({
            "name": name,
            "visibility": method.get("visibility") or "public",
            "return_type": _type(method.get("return_type")) or "void",
            "parameters": _parameters(method.get("params") or []),
            "is_static": bool(method.get("static")),
            "definition_line": lines[name],
            "source_file": path,
        })
        if name.startswith("scope") and len(name) > 5 and method.get("visibility", "public") == "public":
            model["scopes"].append(name[5:])

    for call in file.get("calls") or []:
        scope = str(call.get("scope") or "")
        owner, _, method_name = scope.partition("::")
        if (owner != fqn or call.get("kind") != "method" or call.get("receiver") != "this"
                or call.get("name") not in _RELATIONS):
            continue
        target = (literal_str(argument(call.get("args") or [], 0), facts) or "").lstrip("\\")
        if target and "\\" not in target and namespace:
            target = f"{namespace}\\{target}"
        model["relations"].append({
            "method": method_name,
            "type": call["name"],
            "target": target,
            "definition_line": lines.get(method_name),
            "source_file": path,
        })
    return model


def parse_models(facts: PhpFacts, directory: str = MODELS_DIR) -> list[dict[str, Any]]:
    """Every class declared under ``app/Models`` (any depth), in path order."""
    models = []
    for file in sorted(facts.files(), key=lambda f: str(f.get("path") or "")):
        if not str(file.get("path") or "").startswith(directory):
            continue
        for cls in file.get("classes") or []:
            if cls.get("kind") == "class" and not cls.get("anonymous"):
                models.append(parse_model(cls, file, facts))
    return models
