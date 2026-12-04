"""Write 10 truncated copies of source files per sample, for the broken-file test.

Each copy ends in the middle of the file's first function body of at least 4 lines, so the
file no longer parses. Files are picked evenly over the sorted candidates; the output is
``tests/fixtures/oxc_spike/broken/<sample>/`` with the sample's config files copied beside them,
so a producer can treat that folder as an application root.

    python -m spike_oxc.make_broken
"""

from __future__ import annotations

import shutil
from pathlib import Path

from projects.frontend.parsing import parse_file, walk

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "oxc_spike"
SAMPLES = ("angular", "react", "vue")
COUNT = 10
SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".vue")
FUNCTIONS = {"function_declaration", "method_definition", "arrow_function", "function_expression", "function"}
CONFIG = ("package.json", "angular.json", "tsconfig.json", "tsconfig.app.json", "PIN")


def is_test(path: str) -> bool:
    return any(part in path for part in (".spec.", ".test.", ".cy.", ".stories.", ".d.ts", "/mocks/", "/__tests__/"))


def cut_line(path: Path) -> int | None:
    """The 1-based file line to cut at: the middle of the first function body spanning 4+ lines."""
    blocks, _template = parse_file(path.suffix, path.read_bytes())
    for parsed in blocks:
        for node in walk(parsed.root):
            if node.type in FUNCTIONS:
                body = node.child_by_field_name("body")
                if body is not None and body.end_point.row - body.start_point.row >= 4:
                    middle = (body.start_point.row + body.end_point.row) // 2
                    return middle + 1 + parsed.line_offset
    return None


def has_error(path: Path) -> bool:
    blocks, _template = parse_file(path.suffix, path.read_bytes())
    return any(parsed.root.has_error for parsed in blocks)


def make(sample: str) -> list[str]:
    root = FIXTURES / sample
    out = FIXTURES / "broken" / sample
    if out.exists():
        shutil.rmtree(out)
    candidates = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.suffix in SUFFIXES and path.is_file() and not is_test(relative):
            line = cut_line(path)
            if line is not None:
                candidates.append((relative, line))
    picked = [candidates[round(i * (len(candidates) - 1) / (COUNT - 1))] for i in range(COUNT)]
    for relative, line in picked:
        target = out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        lines = (root / relative).read_text(encoding="utf-8").splitlines(keepends=True)
        kept = lines[:line]
        if relative.endswith(".vue"):
            # Keep the closing </script> and the rest of the component, so the script block is still found.
            close = next(i for i in range(line, len(lines)) if lines[i].lstrip().startswith("</script"))
            kept += lines[close:]
        target.write_text("".join(kept), encoding="utf-8")
        if not has_error(target):
            raise RuntimeError(f"{sample}/{relative} still parses after the cut at line {line}")
    for name in CONFIG:
        if (root / name).is_file():
            shutil.copyfile(root / name, out / name)
    return [relative for relative, _line in picked]


if __name__ == "__main__":
    for sample in SAMPLES:
        print(sample, make(sample))
