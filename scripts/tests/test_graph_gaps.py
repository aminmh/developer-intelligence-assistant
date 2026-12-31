"""`just graph-gaps` on recorded output of both tools (.archcore/graph-gaps/graph-gaps.spec.md, part C). No container runs."""
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("graph_gaps", ROOT / "scripts/graph-gaps.py")
gaps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gaps)

SOURCE = {
    "app/view.py": "from app.db import get_db, Store\n\n\ndef show():\n    get_db()\n    Store('x')\n    store.save(1)\n    each(get_db)\n    local()\n\n\ndef local():\n    pass\n",
    "app/db.py": "class Store:\n    def __init__(self, name): ...\n    def save(self, row): ...\n\n\ndef get_db():\n    pass\n",
    "tests/fake.py": "def fake_db():\n    pass\n",
    "app/main.py": "from app.view import show\nshow()\n",
}


def node(identity, label, file, **extra):
    return {"id": identity, "label": label, "source_file": file, "_callable": True, **extra}


def link(source, target, line, relation="calls", **extra):
    return {"source": source, "target": target, "relation": relation, "source_location": f"L{line}", "confidence": "EXTRACTED", **extra}


GRAPH = {"nodes": [node("show", "show()", "app/view.py"), node("local", "local()", "app/view.py"), node("get_db", "get_db()", "app/db.py"),
                   node("store", "Store", "app/db.py", _callable_class=True), node("init", ".__init__()", "app/db.py"), node("save", ".save()", "app/db.py"),
                   node("fake", "fake_db()", "tests/fake.py"), {"id": "main", "label": "main.py", "source_file": "app/main.py"},
                   node("readme", "Usage", "README.md")],
         "links": [link("store", "init", 2, "method"), link("store", "save", 3, "method"), link("show", "get_db", 5), link("show", "init", 6), link("show", "save", 7),
                   link("show", "get_db", 8, "indirect_call"), link("show", "local", 9), link("show", "fake", 5), link("main", "show", 2), link("show", "readme", 1),
                   link("show", "store", 1, "imports")]}


def export(calls=(), references=()):
    chunk = lambda name, file, calls=(), **extra: {"fq_symbol_name": f"{file}\\{name}", "file": f"/project/{file}", "name": name.split("::")[-1], "class": None, "calls": list(calls), **extra}  # noqa: E731
    return {"definitions": [], "references": list(references), "errors": [], "languages": {"python": {"files": 4, "chunked": 3}, "go": {"files": 2, "chunked": 0}},
            "chunks": [chunk("show", "app/view.py", calls), chunk("local", "app/view.py"), chunk("get_db", "app/db.py"),
                       chunk("Store::__init__", "app/db.py", **{"class": "app/db\\Store"})]}


class Compare(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.source = self.folder / "source"
        for name, text in SOURCE.items():
            (self.source / name).parent.mkdir(parents=True, exist_ok=True)
            (self.source / name).write_text(text)
        for name in ("SAMPLES", "REVIEW", "CACHE"):
            patch = mock.patch.object(gaps, name, self.folder / name.lower())
            patch.start()
            self.addCleanup(patch.stop)

    def compare(self, *calls, reviewed=None, project="shop", **more):
        return gaps.compare(project, self.source, GRAPH, export(calls, **more), reviewed or {})

    def test_calls_are_sorted_per_language_after_both_sides_are_aligned(self):
        row = self.compare("app/view.py\\local", "app/db.py\\Store::__init__")["languages"]["python"]
        self.assertEqual((row["graphify"], row["both"], row["graphify_only"], row["dia_only"]), (5, 2, 3, 0))      # one call per file pair and name
        self.assertEqual((row["graphify_cross_file"], row["both_cross_file"], row["share"]), (4, 1, 0.4))           # the constructor counts as its class
        self.assertEqual(row["graphify_suspect"], 1)                                                              # production code that "calls" a test file

    def test_references_of_the_symbol_graph_count_too(self):
        references = [{"kind": "new", "file": "/project/a.php", "line": 3, "to_fqn": "App\\Cart", "to_member": None},
                      {"kind": "method_call", "file": "a.php", "line": 4, "to_fqn": "App\\Cart", "to_member": "__construct"},
                      {"kind": "class_reference", "file": "a.php", "line": 1, "to_fqn": "App\\Cart", "to_member": None}]
        definitions = [{"fqn": "App\\Cart", "file": "Cart.php", "name": "Cart", "owner": None},
                       {"fqn": "App\\Cart::__construct", "file": "Cart.php", "name": "__construct", "owner": "App\\Cart"}]
        self.assertEqual(gaps.dia_calls({**export(references=references), "definitions": definitions}), {("a.php", "Cart.php", "cart")})

    def test_missing_calls_are_grouped_by_shape_with_their_source_line(self):
        missing = {item["name"]: item for item in self.compare()["languages"]["python"]["missing"]}
        self.assertEqual({name: item["shape"] for name, item in missing.items()},
                         {"get_db": "imported", "store": "constructor", "save": "receiver", "local": "same_file", "show": "outside"})
        self.assertEqual((missing["save"]["line"], missing["save"]["text"]), (7, "store.save(1)"))
        self.assertEqual(gaps.shape_of(("a.py", "b.py", "f"), {"by_name": True, "constructor": False, "outside": False}, "each(f)"), "by_name")

    def test_the_report_never_calls_a_share_accuracy(self):
        text = gaps.show(self.compare("app/view.py\\local"), most=1)
        self.assertTrue(text.startswith("language_not_read: go"))
        self.assertIn("20% of Graphify's calls that DIA has", text)
        self.assertNotRegex(text.lower(), "accuracy|recall")
        self.assertEqual(gaps.show(self.compare(), only="php"), "language_not_read: go")

    def test_a_verdict_hides_the_call_and_stays_private_unless_the_project_is_a_sample(self):
        gaps._write(gaps.SAMPLES, {"projects": {"flask": {}}})
        for project, file in (("shop", gaps.CACHE / "review.json"), ("flask", gaps.REVIEW)):
            report = {**self.compare(project=project), "commit": "c1"}
            gaps._write(gaps.CACHE / "reports" / f"{project}.json", report)
            item = report["languages"]["python"]["missing"][0]
            self.assertEqual(gaps.record_verdict(item["id"], "dia_gap", "not followed")["commit"], "c1")
            gaps.record_verdict(item["id"], "by_design", "")                                             # a second look replaces the first
            self.assertEqual([(row["project"], row["verdict"]) for row in json.loads(file.read_text())], [(project, "by_design")])
            row = self.compare(project=project, reviewed=gaps.verdicts(project))["languages"]["python"]
            self.assertEqual((len(row["missing"]), row["reviewed"], row["graphify_only"]), (4, {"by_design": 1}, 5))
        with self.assertRaises(SystemExit):
            gaps.record_verdict("0000000000", "dia_gap", "")
        with self.assertRaises(SystemExit):
            gaps.record_verdict(item["id"], "maybe", "")

    def test_samples_fail_and_name_the_calls_that_were_lost(self):
        gaps._write(gaps.SAMPLES, {"projects": {"shop": {"url": "x", "commit": "c", "languages": ["python"]}}})
        good, bad = self.compare("app/view.py\\local", "app/db.py\\get_db"), self.compare("app/view.py\\local", "app/db.py\\Store::__init__")
        run = lambda report: mock.patch.object(gaps, "analyse", lambda *_: json.loads(json.dumps(report)))  # noqa: E731
        with mock.patch.object(gaps, "fetch_sample", lambda *_: self.source), mock.patch("builtins.print") as printed:
            with run(good):
                self.assertEqual(gaps.run_samples(None, False), 1)                                       # nothing accepted yet
                self.assertEqual((gaps.run_samples(None, True), gaps.run_samples(None, False)), (0, 0))
            with run(bad):
                self.assertEqual(gaps.run_samples("shop", False), 1)
            self.assertIn("python: app/view.py:5 → app/db.py get_db", [arg for call in printed.call_args_list for arg in call.args])
        self.assertEqual(gaps.lost_calls({"languages": {}}, {"python": {"both_ids": []}}), ["python: every call"])

    def test_another_graphify_version_stops_before_comparing(self):
        done = lambda *_args, **_more: subprocess.CompletedProcess([], 0, "0.9.140\n", "")  # noqa: E731
        with mock.patch.object(gaps.subprocess, "run", done), self.assertRaises(SystemExit) as stop:
            gaps.run_graphify(self.source)
        self.assertIn("0.9.140 is installed, but 0.9.139 is pinned", str(stop.exception))

    def test_only_the_projects_own_files_are_copied(self):
        (self.source / "vendor").mkdir()
        (self.source / "vendor/lib.py").write_text("x = 1\n")
        (self.source / "link.py").symlink_to("/etc/hostname")
        target = self.folder / "copy"
        gaps.copy_source(self.source, target)
        self.assertEqual({str(path.relative_to(target)) for path in target.rglob("*") if path.is_file()}, set(SOURCE))


if __name__ == "__main__":
    unittest.main()
