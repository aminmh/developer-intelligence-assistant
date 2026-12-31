"""Calls between Python files (@.archcore/graph-gaps/python-calls-between-files.spec.md)."""

from __future__ import annotations

from index.producer_entries import python_ast
from projects import lang_index


def _write(root, files):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return root


def _links(root, files):
    """caller -> the definitions it calls, without the part of the name that is the caller's own folder."""
    found = {}
    for ref in python_ast(str(_write(root, files)))["symbol_index"]["references"]:
        target = f"{ref['to_fqn']}::{ref['to_member']}" if ref["to_member"] else ref["to_fqn"]
        found.setdefault(ref["scope"], set()).add(target)
    return found


def test_imports_lead_to_the_file_that_defines_the_name(tmp_path):
    found = _links(tmp_path, {
        "src/shop/__init__.py": "from .cart import Cart, total as sum_up\n",
        "src/shop/cart.py": "class Cart: ...\ndef total(): ...\ndef _hidden(): ...\n",
        "src/shop/api/__init__.py": "",
        "src/shop/api/view.py": "from ..cart import total\nfrom .. import cart\nfrom shop import sum_up\nimport shop.cart as basket\nimport shop.cart\n"
                                "def absolute(): basket.total(); shop.cart._hidden()\ndef relative(): total()\ndef module(): cart._hidden()\ndef again(): sum_up()\n",
        "tests/test_cart.py": "from shop.cart import *\ndef test_total(): total(); _hidden()\n",
    })
    cart = "src\\shop\\cart"
    view = "src\\shop\\api\\view"
    assert found[f"{view}\\absolute"] == {f"{cart}\\total", f"{cart}\\_hidden"}
    assert found[f"{view}\\relative"] == found[f"{view}\\again"] == {f"{cart}\\total"}
    assert found[f"{view}\\module"] == {f"{cart}\\_hidden"}
    assert found["tests\\test_cart\\test_total"] == {f"{cart}\\total"}                       # a star leaves out private names


def test_the_standard_library_is_never_a_file_of_the_project(tmp_path):
    found = _links(tmp_path, {"app/json/__init__.py": "import json as _json\ndef loads(text): return _json.loads(text)\n",
                              "app/json/tool.py": "import json\ndef run(): json.loads('1')\n", "app/__init__.py": ""})
    assert found == {}


def test_a_package_folder_is_an_import_root_only_with_evidence(tmp_path):
    files = {"app/__init__.py": "", "app/cache/__init__.py": "", "app/cache/redis.py": "def connect(): ...\n",
             "app/cache/base.py": "import redis\ndef run(): redis.connect()\n", "app/billing/__init__.py": "", "app/billing/pay.py": "def pay(): ...\n"}
    assert _links(tmp_path / "a", files) == {}                                                        # the installed package
    files["app/main.py"] = "from billing.pay import pay\ndef run(): pay()\n"                          # the app runs inside app/
    assert _links(tmp_path / "b", files) == {"app\\main\\run": {"app\\billing\\pay\\pay"}}


def test_an_import_inside_a_function_and_local_names_win(tmp_path):
    found = _links(tmp_path, {
        "a.py": "def run(): ...\n", "b.py": "def run(): ...\n",
        "c.py": "from a import run\ndef local():\n    from b import run\n    run()\ndef parameter(run): run()\ndef variable():\n    run = pick()\n    run()\n"
                "def inner():\n    def run(): ...\n    run()\ndef callback(): each(lambda run: run())\ndef plain(): run()\n"})
    assert found == {"c\\local": {"b\\run"}, "c\\plain": {"a\\run"}}


def test_methods_are_found_in_the_order_of_inheritance(tmp_path):
    found = _links(tmp_path, {
        "base.py": "class Base:\n    def __init__(self): ...\n    def save(self): ...\n    def load(self): ...\n",
        "child.py": "import base\nclass Mixin:\n    def load(self): ...\nclass Child(Mixin, base.Base):\n    def save(self):\n        super().save()\n        self.load()\n"
                    "    @classmethod\n    def make(cls): return cls()\n    @staticmethod\n    def tool(self): self.save()\n    def nested(self):\n        class Other:\n"
                    "            def go(self): self.save()\n        def callback(): self.save()\ndef outside(): Child.make()\n"})
    assert found["child\\Child::save"] == {"base\\Base::save", "child\\Mixin::load"}
    assert found["child\\Child::make"] == {"child\\Child", "base\\Base::__init__"}
    assert found["child\\Child::nested"] == {"child\\Child::save"} and "child\\Child::tool" not in found
    assert found["child\\outside"] == {"child\\Child::make"}


def test_simple_types_lead_to_the_method(tmp_path):
    found = _links(tmp_path, {
        "store.py": "class Store:\n    def get(self) -> 'Row': ...\n    def copy(self) -> 'Self': ...\nclass Row:\n    def show(self): ...\n    @property\n    def store(self) -> Store | None: ...\n"
                    "def open_store() -> Store: ...\nshared = Store()\n",
        "use.py": "from typing import Optional\nimport store\nfrom store import Store, Row, open_store, shared\nclass User:\n    rows: Row\n"
                  "    def __init__(self, store: Optional[Store] = None, other=None):\n        self.store = store or open_store()\n        self.mixed = Store()\n        self.other = other\n"
                  "    def change(self): self.mixed = Row()\n    def run(self):\n        self.store.get()\n        self.rows.show()\n        self.mixed.get()\n        self.other.get()\n"
                  "def parameter(s: 'store.Store'): s.get().show()\ndef created():\n    s = Store()\n    s.copy().get()\ndef opened(): open_store().get()\ndef module(): shared.get()\n"
                  "def chained(row: Row): row.store.get()\ndef changed(s: Store):\n    s = wrap(s)\n    s.get()\ndef looped(rows):\n    s = Store()\n    for s in rows: s.get()\n"
                  "def two(s: Store | Row): s.get()\ndef many(*s: Store): s.get()\ndef late():\n    s = None\n    s = Store()\n    s.get()\n"})
    get, show = "store\\Store::get", "store\\Row::show"
    assert found["use\\User::run"] == {get, show}
    assert found["use\\parameter"] == {get, show}
    assert found["use\\created"] == {"store\\Store", "store\\Store::copy", get} and found["use\\opened"] == {"store\\open_store", get}
    assert found["use\\module"] == found["use\\chained"] == {get} and found["use\\late"] == {"store\\Store", get}
    assert found["use\\looped"] == {"store\\Store"}                                                # the variable holds something else, too
    assert not {"use\\changed", "use\\two", "use\\many"} & set(found)


def test_calls_outside_functions_belong_to_the_file(tmp_path):
    found = _links(tmp_path, {
        "tool.py": "def register(item=None): ...\ndef build(): ...\nclass Tool: ...\n",
        "main.py": "from tool import register, build, Tool\n@register\ndef one(value=build()): ...\nclass Two:\n    tool = Tool()\n    @register\n    def three(self): ...\n"
                   "if __name__ == '__main__':\n    one()\n"})
    assert found == {"file:main.py": {"tool\\register", "tool\\build", "tool\\Tool", "main\\one"}}


def test_every_call_is_kept_and_linked_calls_come_first(tmp_path):
    names = [f"f{number:02d}" for number in range(40)]
    _write(tmp_path, {"all.py": "".join(f"def {name}(): ...\n" for name in names) + "def run():\n    print(1)\n" + "".join(f"    {name}()\n" for name in names)})
    [run] = [chunk for chunk in lang_index.produce_chunks(tmp_path, "python")["chunks"] if chunk["name"] == "run"]
    assert run["calls"] == [*(f"all\\{name}" for name in names), "print"]


def test_base_classes_are_relations_of_the_symbol_graph(tmp_path):
    index = python_ast(str(_write(tmp_path, {"base.py": "class Base: ...\n", "child.py": "from base import Base\nclass Child(Base, Exception): ...\n"})))["symbol_index"]
    relations = {record["fqn"]: record.get("relations") for record in index["definitions"]}
    assert relations == {"base\\Base": None, "child\\Child": [{"kind": "extends", "target": "base\\Base"}]}


def test_hard_files_do_not_stop_the_others(tmp_path):
    found = _links(tmp_path, {"broken.py": "def x(:\n", "deep.py": "x = " + "(" * 90 + "1" + ")" * 90 + "\ny = a" + ".b()" * 400 + "\n",
                              "loop_a.py": "from loop_b import thing\n", "loop_b.py": "from loop_a import thing\n",
                              "self_made.py": "class A(A): ...\nclass B:\n    def __init__(self): self.x = self.x\n    def go(self): self.x.go()\n",
                              "good.py": "from loop_a import thing\ndef f(): ...\ndef g():\n    thing()\n    f()\n"})
    assert found == {"good\\g": {"good\\f"}}
