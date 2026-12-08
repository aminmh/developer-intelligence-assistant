"""What a component takes and emits: inputs, outputs and slots.

Spec: @.archcore/frontend-assist/component-intelligence.spec.md
"""

from __future__ import annotations

import re
from typing import Any

from projects.frontend.parsing import Parsed, call_arguments, call_name, field, object_pairs, string_value, text, unwrap

_SIGNAL_INPUTS = {"input", "input.required", "model", "model.required"}
_SIGNAL_OUTPUTS = {"output", "outputFromObservable"}
_SLOT = re.compile(r"<(ng-content|slot)\b([^>]*)>", re.IGNORECASE)
_ATTRIBUTE = re.compile(r"""\b(select|name)\s*=\s*["']([^"']*)["']""")


def _type_text(node: Any, source: bytes) -> str | None:
    """`: Order` or `<Order>` -> `Order`."""
    if node is None:
        return None
    value = text(node, source).strip()
    if value.startswith(":"):
        value = value[1:]
    elif value.startswith("<") and value.endswith(">"):
        value = value[1:-1]
    value = value.strip()
    return value[:80] or None


def _entry(name: str, required: bool, kind: str | None) -> dict[str, Any]:
    return {"name": name, "required": required, "type": kind}


def angular_interface(class_node: Any, parsed: Parsed, options: dict[str, Any]) -> dict[str, Any]:
    """Inputs and outputs of an Angular component class: decorators, signal functions, and `inputs:` metadata."""
    source = parsed.source
    inputs: list[dict[str, Any]] = []
    outputs: list[str] = []
    complete = True
    body = field(class_node, "body")
    pending: list[Any] = []
    for member in body.named_children if body is not None else ():
        if member.type == "decorator":                         # a decorator of the next member, as a sibling
            pending.append(member)
            continue
        decorators = [*pending, *(child for child in member.children if child.type == "decorator")]
        pending = []
        name_node = field(member, "name")
        if name_node is None:
            continue
        name = text(name_node, source)
        kind = _type_text(field(member, "type"), source)
        if member.type == "method_definition":                 # `@Input() set value(v: T)`
            parameters = field(member, "parameters")
            first = next(iter(parameters.named_children), None) if parameters is not None else None
            kind = _type_text(field(first, "type"), source) if first is not None else None
        for decorator in decorators:
            call = next((child for child in decorator.named_children if child.type == "call_expression"), None)
            if call is None:
                continue
            _target, decorator_name = call_name(call, source)
            arguments = call_arguments(call)
            alias, required = None, False
            if arguments:
                alias = string_value(unwrap(arguments[0]), source)
                settings = object_pairs(arguments[0], source)
                if settings:
                    alias = string_value(unwrap(settings.get("alias")), source) if settings.get("alias") is not None else None
                    required = text(settings["required"], source) == "true" if settings.get("required") is not None else False
            if decorator_name == "Input":
                inputs.append(_entry(alias or name, required, kind))
            elif decorator_name == "Output":
                outputs.append(alias or name)
        value = unwrap(field(member, "value"))
        if member.type != "public_field_definition" or value is None or value.type != "call_expression":
            continue
        function = text(field(value, "function"), source)
        arguments = call_arguments(value)
        settings = object_pairs(arguments[-1], source) if arguments else {}
        alias = string_value(unwrap(settings.get("alias")), source) if settings.get("alias") is not None else None
        signal_type = _type_text(next((c for c in value.children if c.type == "type_arguments"), None), source)
        if function in _SIGNAL_INPUTS:
            inputs.append(_entry(alias or name, function.endswith(".required"), signal_type))
            if function.startswith("model"):
                outputs.append(f"{alias or name}Change")
        elif function in _SIGNAL_OUTPUTS:
            outputs.append(alias or name)
    declared = options.get("inputs")
    if declared is not None:                                   # `@Component({ inputs: ['title'] })`
        if declared.type == "array":
            for item in declared.named_children:
                value = string_value(item, source)
                if value:
                    inputs.append(_entry(value.split(":")[-1].strip(), False, None))
        else:
            complete = False
    return {"inputs": inputs, "outputs": outputs, "inputs_complete": complete}


def slots(markup: str) -> list[str]:
    """`<ng-content select="[header]">`, `<slot name="footer">`, or `default` for an unnamed one."""
    found: list[str] = []
    for match in _SLOT.finditer(markup or ""):
        attributes = dict(_ATTRIBUTE.findall(match.group(2)))
        name = attributes.get("select") if match.group(1).lower() == "ng-content" else attributes.get("name")
        name = name or "default"
        if name not in found:
            found.append(name)
    return found
