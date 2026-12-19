"""Cyclomatic complexity per function, for PHP, Python, JavaScript and TypeScript, from Tree-sitter.

Complexity is 1 plus the decision points in a function: branches, loops, case arms, catch clauses, conditional
expressions and short-circuit operators. One measure for every language, so ranks compare across a project with
a PHP back end and a TypeScript front end. Source is parsed, never run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

GRAMMARS = {".php": "php", ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
            ".jsx": "javascript", ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx"}
MAX_FILE_BYTES = 500_000
_DECISIONS = {
    "if_statement", "else_if_clause", "elif_clause", "for_statement", "for_in_statement", "foreach_statement",
    "while_statement", "do_statement", "case_statement", "switch_case", "case_clause", "catch_clause",
    "except_clause", "conditional_expression", "ternary_expression", "match_conditional_expression",
    "boolean_operator", "for_in_clause", "if_clause",
}
_SHORT_CIRCUIT = {"&&", "||", "??", "and", "or"}
_FUNCTIONS = {"function_definition", "method_declaration", "function_declaration", "method_definition",
              "arrow_function", "function_expression", "generator_function_declaration", "anonymous_function"}


@dataclass
class FunctionComplexity:
    name: str
    start: int
    end: int
    complexity: int


@dataclass
class FileComplexity:
    file: str
    total: int = 0
    functions: list[FunctionComplexity] = field(default_factory=list)

    def of(self, name: str | None) -> FunctionComplexity | None:
        """The named function (the last one of that name), else the most complex one."""
        named = [f for f in self.functions if name and f.name == name]
        if named:
            return named[-1]
        return max(self.functions, key=lambda f: f.complexity, default=None)


def _decision(node: Any, source: bytes) -> bool:
    if node.type in _DECISIONS:
        return True
    if node.type == "binary_expression":
        operator = node.child_by_field_name("operator")
        return operator is not None and source[operator.start_byte:operator.end_byte].decode(errors="replace") in _SHORT_CIRCUIT
    return False


def _name(node: Any, source: bytes) -> str:
    name = node.child_by_field_name("name")
    if name is None and node.parent is not None and node.parent.type == "variable_declarator":
        name = node.parent.child_by_field_name("name")
    return source[name.start_byte:name.end_byte].decode(errors="replace") if name is not None else "<anonymous>"


def measure(path: str, source: bytes) -> FileComplexity | None:
    """Complexity of one file; None for unsupported or oversized files."""
    from tree_sitter_language_pack import get_parser

    suffix = "." + path.rsplit(".", 1)[-1].lower() if "." in path else ""
    grammar = GRAMMARS.get(suffix)
    if grammar is None or len(source) > MAX_FILE_BYTES:
        return None
    root = get_parser(grammar).parse(source).root_node
    result = FileComplexity(file=path)
    stack: list[tuple[Any, FunctionComplexity | None]] = [(root, None)]
    while stack:
        node, owner = stack.pop()
        if node.type in _FUNCTIONS:
            owner = FunctionComplexity(name=_name(node, source), start=node.start_point.row + 1,
                                       end=node.end_point.row + 1, complexity=1)
            result.functions.append(owner)
        elif _decision(node, source):
            result.total += 1
            if owner is not None:
                owner.complexity += 1
        stack.extend((child, owner) for child in node.named_children)
    result.total += len(result.functions)
    result.functions.sort(key=lambda f: f.start)
    return result
