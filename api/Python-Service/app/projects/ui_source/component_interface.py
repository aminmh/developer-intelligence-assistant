"""What a component takes and emits: inputs, outputs and slots.

Spec: @.archcore/frontend-assist/component-intelligence.spec.md
"""

from __future__ import annotations

import re
from typing import Any

from projects.ui_source.parsing import Parsed, call_arguments, call_name, field, object_pairs, string_value, text, unwrap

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


# ── React and Vue ────────────────────────────────────────────────────────────

_FUNCTION_KINDS = {"arrow_function", "function_expression", "function", "function_declaration"}
_EVENT_PROP = re.compile(r"^on[A-Z]")
_EMIT_CALL = re.compile(r"""\$?emit\(\s*['"]([\w:.-]+)['"]""")


def _type_properties(annotation: Any, source: bytes, lookup: Any) -> list[tuple[str, bool]] | None:
    """(name, optional) of the properties a type annotation names: an inline object type, a project interface or
    type alias, or the argument of a generic such as `React.FC<Props>`."""
    if annotation is None:
        return None
    node = annotation
    if node.type == "type_annotation":
        node = next(iter(node.named_children), None)
    while node is not None and node.type in ("generic_type", "type_arguments"):
        arguments = next((c for c in node.named_children if c.type == "type_arguments"), None) if node.type == "generic_type" else node
        node = next(iter(arguments.named_children), None) if arguments is not None else None
    if node is None:
        return None
    if node.type == "object_type":
        found = []
        for member in node.named_children:
            name = field(member, "name")
            if member.type == "property_signature" and name is not None:
                found.append((string_value(name, source) or text(name, source), text(member, source).split(":", 1)[0].rstrip().endswith("?")))
        return found
    if node.type in ("type_identifier", "nested_type_identifier"):
        return lookup(text(node, source).rsplit(".", 1)[-1])
    return None


def _split(names: list[tuple[str, bool]], complete: bool) -> dict[str, Any]:
    inputs, outputs, slot_names = [], [], []
    for name, required in names:
        if name == "children":
            slot_names.append("default")
        elif _EVENT_PROP.match(name):
            outputs.append(name)
        else:
            inputs.append(_entry(name, required, None))
    return {"inputs": inputs, "outputs": outputs, "slots": slot_names, "inputs_complete": complete}


def react_interface(node: Any, parsed: Parsed, lookup: Any) -> dict[str, Any]:
    """Props of a React function component: its typed first parameter and the keys it destructures."""
    source = parsed.source
    declared = None
    if node.type == "variable_declarator":
        declared = field(node, "type")
        node = unwrap(field(node, "value"))
    while node is not None and node.type == "call_expression":   # memo(...), forwardRef(...), observer(...)
        arguments = call_arguments(node)
        node = unwrap(arguments[0]) if arguments else None
    if node is None or node.type not in _FUNCTION_KINDS:
        return _split([], False)
    parameter = field(node, "parameter")
    annotation = None
    if parameter is None:
        parameters = field(node, "parameters")
        first = next(iter(parameters.named_children), None) if parameters is not None else None
        if first is None:
            return _split([], True)                             # a component without props
        parameter, annotation = (field(first, "pattern"), field(first, "type")) \
            if first.type in ("required_parameter", "optional_parameter") else (first, None)
    typed = _type_properties(annotation, source, lookup) if annotation is not None else None
    if typed is None and declared is not None:
        typed = _type_properties(declared, source, lookup)
    keys: list[tuple[str, bool]] = []                            # (name, has a default)
    rest = False
    if parameter is not None and parameter.type == "object_pattern":
        for item in parameter.named_children:
            if item.type == "shorthand_property_identifier_pattern":
                keys.append((text(item, source), False))
            elif item.type == "object_assignment_pattern" and field(item, "left") is not None:
                keys.append((text(field(item, "left"), source), True))
            elif item.type == "pair_pattern" and field(item, "key") is not None:
                keys.append((text(field(item, "key"), source), field(item, "value") is not None
                             and field(item, "value").type == "assignment_pattern"))
            elif item.type == "rest_pattern":
                rest = True
    defaulted = {name for name, has_default in keys if has_default}
    names: list[tuple[str, bool]] = [(name, not optional and name not in defaulted) for name, optional in typed or []]
    names += [(name, False) for name, _default in keys if name not in {n for n, _r in names}]
    complete = not rest and (typed is not None or (parameter is not None and parameter.type == "object_pattern"))
    return _split(names, complete)


def vue_interface(blocks: list[Parsed], template: str, lookup: Any) -> dict[str, Any]:
    """Props and emits of a Vue component: `defineProps`, `defineEmits`, the options object, and `$emit` calls."""
    props: list[tuple[str, bool]] = []
    emits: list[str] = []
    complete = True

    def add_emit(name: str) -> None:
        if name and name not in emits:
            emits.append(name)

    def add_prop(name: str, required: bool) -> None:
        if name and name not in {n for n, _r in props}:
            props.append((name, required))

    def from_value(value: Any, source: bytes, kind: str) -> None:
        nonlocal complete
        value = unwrap(value)
        if value is None:
            return
        if value.type == "array":
            for item in value.named_children:
                name = string_value(item, source)
                if name:
                    add_prop(name, False) if kind == "props" else add_emit(name)
                else:
                    complete = complete and kind != "props"
        elif value.type == "object":
            for key, option in object_pairs(value, source).items():
                if kind == "emits":
                    add_emit(key)
                    continue
                settings = object_pairs(option, source) if unwrap(option) is not None and unwrap(option).type == "object" else {}
                add_prop(key, settings.get("required") is not None and text(settings["required"], source) == "true")
        elif kind == "props":
            complete = False

    for parsed in blocks:
        source = parsed.source
        for node in _walk(parsed.root):
            if node.type == "call_expression":
                _target, name = call_name(node, source)
                arguments = call_arguments(node)
                type_arguments = next((c for c in node.children if c.type == "type_arguments"), None)
                if name == "defineProps":
                    if type_arguments is not None:
                        typed = _type_properties(type_arguments, source, lookup)
                        if typed is None:
                            complete = False
                        for prop, optional in typed or []:
                            add_prop(prop, not optional)
                    elif arguments:
                        from_value(arguments[0], source, "props")
                elif name == "defineEmits":
                    if type_arguments is not None:
                        literal = text(type_arguments, source)
                        for event in re.findall(r"\(\s*\w+\s*:\s*['\"]([\w:.-]+)['\"]", literal):
                            add_emit(event)
                        for event in re.findall(r"(?:^<\{|[;,{]\s*)\s*['\"]?([\w:.-]+)['\"]?\s*:\s*\[", literal):
                            add_emit(event)
                    elif arguments:
                        from_value(arguments[0], source, "emits")
                elif name in ("emit", "$emit") and arguments:
                    add_emit(string_value(arguments[0], source) or "")
            elif node.type == "export_statement" and any(c.type == "default" for c in node.children):
                value = unwrap(field(node, "value"))
                if value is not None and value.type == "call_expression":   # defineComponent({...})
                    arguments = call_arguments(value)
                    value = unwrap(arguments[0]) if arguments else None
                if value is not None and value.type == "object":
                    options = object_pairs(value, source)
                    if "props" in options:
                        from_value(options["props"], source, "props")
                    if "emits" in options:
                        from_value(options["emits"], source, "emits")
    for event in _EMIT_CALL.findall(template or ""):
        add_emit(event)
    return {"inputs": [_entry(name, required, None) for name, required in props], "outputs": emits,
            "inputs_complete": complete}


def _walk(node: Any):
    from projects.ui_source.parsing import walk
    return walk(node)


def svelte_interface(blocks: list[Parsed], lookup: Any) -> dict[str, Any]:
    """Props and events of a Svelte component: `export let`, `$props()` destructuring, and `dispatch('name')`."""
    names: list[tuple[str, bool]] = []
    outputs: list[str] = []
    complete = True
    for parsed in blocks:
        source = parsed.source
        for node in _walk(parsed.root):
            if node.type == "export_statement":
                declaration = field(node, "declaration")
                if declaration is not None and declaration.type in ("lexical_declaration", "variable_declaration") \
                        and text(declaration, source).startswith("let"):
                    for declarator in declaration.named_children:
                        if declarator.type == "variable_declarator" and field(declarator, "name") is not None:
                            names.append((text(field(declarator, "name"), source), field(declarator, "value") is None))
            elif node.type == "variable_declarator":
                value = unwrap(field(node, "value"))
                if value is None or value.type != "call_expression" or call_name(value, source)[1] != "$props":
                    continue
                pattern = field(node, "name")
                type_node = field(node, "type") or next((c for c in value.children if c.type == "type_arguments"), None)
                typed = _type_properties(type_node, source, lookup) if type_node is not None else None
                defaults, rest = set(), False
                keys: list[str] = []
                for item in pattern.named_children if pattern is not None and pattern.type == "object_pattern" else ():
                    if item.type == "shorthand_property_identifier_pattern":
                        keys.append(text(item, source))
                    elif item.type == "object_assignment_pattern" and field(item, "left") is not None:
                        keys.append(text(field(item, "left"), source))
                        defaults.add(keys[-1])
                    elif item.type == "pair_pattern" and field(item, "key") is not None:
                        keys.append(text(field(item, "key"), source))
                    elif item.type == "rest_pattern":
                        rest = True
                if pattern is None or pattern.type != "object_pattern" or rest:
                    complete = False
                listed = {name for name, _required in names}
                for name, optional in typed or []:
                    if name not in listed:
                        names.append((name, not optional and name not in defaults))
                        listed.add(name)
                for key in keys:
                    if key not in listed:
                        names.append((key, False))                 # untyped: whether it is required is unknown
                        listed.add(key)
            elif node.type == "call_expression" and call_name(node, source)[1] == "dispatch":
                arguments = call_arguments(node)
                event = string_value(arguments[0], source) if arguments else None
                if event and event not in outputs:
                    outputs.append(event)
    shaped = _split(names, complete)
    shaped["outputs"] = [*outputs, *(name for name in shaped["outputs"] if name not in outputs)]
    return shaped
