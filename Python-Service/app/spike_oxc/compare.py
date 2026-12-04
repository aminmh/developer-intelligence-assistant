"""Compare the Tree-sitter UI map and the Oxc facts producer on the spike samples.

Oxc facts come from the worker image (analyzer-worker/oxc_spike/run_oxc.sh writes
``<sample>.json`` and ``broken-<sample>.json`` into the --oxc-facts folder); Tree-sitter facts
are produced here, in-process, three runs per sample with the median time reported.

    python -m spike_oxc.compare --samples angular,react,vue --oxc-facts tests/fixtures/oxc_spike/out

Prints one row per producer and sample and writes ``results-<samples>.json`` beside the Oxc facts.
Broken-file yield: facts found in the 10 truncated files as a share of the facts the same
producer finds in the intact versions of those files (AST facts = HTTP calls, components,
stores; imports are counted apart because Oxc keeps its module record on a failed parse).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

from spike_oxc.score import KINDS, score
from spike_oxc.treesitter_facts import facts as treesitter_facts

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "oxc_spike"
AST_KINDS = ("http_calls", "components", "stores")


def _broken_files(sample: str) -> set[str]:
    root = FIXTURES / "broken" / sample
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.suffix in (".ts", ".tsx", ".js", ".jsx", ".vue")}


def _count(facts: dict[str, Any], files: set[str]) -> tuple[int, int]:
    ast = sum(1 for kind in AST_KINDS for item in facts.get(kind, []) if item.get("file") in files)
    imports = sum(1 for item in facts.get("imports", []) if item.get("file") in files)
    return ast, imports


def _share(kept: int, total: int) -> float | None:
    return 100.0 * kept / total if total else None


def broken_yield(intact: dict[str, Any], broken: dict[str, Any], files: set[str]) -> dict[str, Any]:
    intact_ast, intact_imports = _count(intact, files)
    broken_ast, broken_imports = _count(broken, files)
    return {"ast_kept": broken_ast, "ast_intact": intact_ast, "ast_share": _share(broken_ast, intact_ast),
            "imports_kept": broken_imports, "imports_intact": intact_imports, "imports_share": _share(broken_imports, intact_imports)}


def _treesitter(root: Path, sample: str, runs: int = 3) -> dict[str, Any]:
    results = [treesitter_facts(root, sample) for _ in range(runs)]
    result = results[-1]
    result["runs"] = sorted(r["seconds"] for r in results)
    result["seconds"] = statistics.median(result["runs"])
    return result


def compare(samples: list[str], oxc_dir: Path) -> list[dict[str, Any]]:
    rows = []
    for sample in samples:
        gold = json.loads((FIXTURES / sample / "gold.json").read_text())
        # A held-out sample has no broken copies: it measures accuracy only.
        has_broken = (FIXTURES / "broken" / sample).is_dir()
        files = _broken_files(sample) if has_broken else set()
        oxc_path, oxc_broken_path = oxc_dir / f"{sample}.json", oxc_dir / f"broken-{sample}.json"
        if not oxc_path.is_file() or (has_broken and not oxc_broken_path.is_file()):
            raise FileNotFoundError(f"missing Oxc facts for {sample} in {oxc_dir}; run analyzer-worker/oxc_spike/run_oxc.sh")
        producers = {
            "tree-sitter": (_treesitter(FIXTURES / sample, sample),
                            _treesitter(FIXTURES / "broken" / sample, sample, 1) if has_broken else None),
            "oxc": (json.loads(oxc_path.read_text()), json.loads(oxc_broken_path.read_text()) if has_broken else None),
        }
        for producer, (intact, broken) in producers.items():
            row = score(gold, intact)
            row["producer"] = producer
            row["broken"] = broken_yield(intact, broken, files) if broken is not None else {"ast_share": None, "imports_share": None}
            row["facts_bytes"] = len(json.dumps(intact))
            row["runs"] = intact.get("runs")
            row["resolver_errors"] = intact.get("resolver_errors", [])
            rows.append(row)
    return rows


def _fmt(value: float | None) -> str:
    return "  -" if value is None else f"{value:3.0f}"


def table(rows: list[dict[str, Any]]) -> str:
    head = ("sample   producer     " + " ".join(f"{k[:6]:>9}" for k in KINDS)
            + "  imports  broken-ast  broken-imp  median-s  facts-KB")
    lines = [head, "                      " + " ".join(f"{'R  /  P':>9}" for _ in KINDS)]
    for row in rows:
        cells = " ".join(f"{_fmt(row[k]['recall'])} / {_fmt(row[k]['precision'])}" for k in KINDS)
        lines.append(f"{row['sample']:8} {row['producer']:12} {cells}  {_fmt(row['imports']['share'])}%    "
                     f"{_fmt(row['broken']['ast_share'])}%        {_fmt(row['broken']['imports_share'])}%       "
                     f"{row['seconds']:7.3f}  {row['facts_bytes'] / 1024:7.1f}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--samples", default="angular,react,vue")
    parser.add_argument("--oxc-facts", default=str(FIXTURES / "out"))
    args = parser.parse_args(argv)
    oxc_dir = Path(args.oxc_facts)
    try:
        rows = compare([s for s in args.samples.split(",") if s], oxc_dir)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(table(rows))
    for row in rows:
        for kind in KINDS:
            for item in row[kind]["missed"]:
                print(f"  {row['sample']}/{row['producer']} missed {kind}: {item}")
            for item in row[kind]["extra"]:
                print(f"  {row['sample']}/{row['producer']} extra  {kind}: {item}")
    samples = sorted({row["sample"] for row in rows})
    (oxc_dir / f"results-{'-'.join(samples)}.json").write_text(json.dumps(rows, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
