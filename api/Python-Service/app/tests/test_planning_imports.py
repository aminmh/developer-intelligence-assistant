"""Roadmap files become items an operator reviews (.archcore/planning/planning.spec.md clauses 1-4 and F1)."""
from __future__ import annotations

import json
import subprocess
import zipfile

import pytest

from planning import roadmaps, values
from planning.imports import office, reader
from planning.imports.errors import UnreadableRoadmap
from planning.store import Conflict
from tests.planning_fixtures import archive, docx, item, p, seeded, xlsx


def titles(found: dict) -> list[str]:
    return [row["title"] for row in found["items"]]


# ---- each file type --------------------------------------------------------------------------------------------------

def test_a_spreadsheet_is_read_with_its_real_dates_and_saved_formula_values():
    date, custom = '<c s="1"><v>46402</v></c>', '<c s="2"><v>46433.75</v></c>'
    found = reader.read("roadmap.xlsx", xlsx([
        ["Roadmap 2027"], [],
        ["Goal", "Feature", "Start", "Due date", "Effort", "Status", "Prio", "Jira key", "Assignee"],
        ["Grow sales", '<c t="s"><v>0</v></c>', date, custom, "M", "In progress", "P1", "shop-12", "Ann"],
        ["", '<c t="str"><f>CONCAT("Pay"," later")</f><v>Pay later</v></c>', "", "Q2 2027", "3 days", "Not started", "Must have", "", ""],
        ["", "No value yet", '<c><f>TODAY()</f></c>', "", "", "", "", "", ""]], merged='<mergeCells><mergeCell ref="A4:A5"/></mergeCells>'))
    assert (found["sheets"], found["sheet"]) == (["Roadmap"], "Roadmap"), "a hidden sheet stays out"
    first, second, third = found["items"]
    assert first | {"detail": ""} == {"title": "Shared title", "detail": "", "owner": "Ann", "goal": "Grow sales", "reference": "", "section": "",
                                      "status": "in_progress", "start_on": "2027-01-15", "due_on": "2027-02-15", "size": "M", "priority": "high",
                                      "jira_key": "SHOP-12"}
    assert (second["title"], second["goal"], second["due_on"], second["size"], second["priority"], second["status"]) == (
        "Pay later", "Grow sales", "2027-06-30", "3d", "high", "todo")
    assert (third["start_on"], third["goal"]) == (None, ""), "a formula without a saved value is empty, never computed"


def test_a_column_can_be_corrected():
    data = xlsx([["Wat", "Klaar op", "Title"], ["Betalen", "2027-03-01", "x"]])
    guessed = reader.read("r.xlsx", data)
    assert titles(guessed) == ["x"]
    assert [(column["name"], column["field"], column["sample"]) for column in guessed["columns"]] == [
        ("Wat", None, "Betalen"), ("Klaar op", None, "2027-03-01"), ("Title", "title", "x")]
    corrected = reader.read("r.xlsx", data, mapping={"title": 0, "due_on": 1})
    assert [(row["title"], row["due_on"]) for row in corrected["items"]] == [("Betalen", "2027-03-01")]
    layout = {"sheet": "Roadmap", "columns": {"Wat": "title", "Klaar op": "due_on", "Title": None}}
    later = reader.read("r.xlsx", xlsx([["Nieuw", "Title", "Klaar op", "Wat"], ["", "x", "2027-04-01", "Verzenden"]]), layout=layout)
    assert [(row["title"], row["due_on"]) for row in later["items"]] == [("Verzenden", "2027-04-01")], "a newer version is read the same way"
    unknown = reader.read("r.csv", b"Wat;Klaar op\nBetalen;2027-03-01\n")
    assert unknown["items"] == [] and "Choose the column that holds the title" in unknown["warnings"][0]


def test_a_jira_export_and_european_and_american_dates():
    jira = reader.read("jira.csv", b"Issue key,Issue id,Summary,Assignee,Priority,Status,Due Date,Custom field (Story Points)\r\n"
                                   b'SHOP-1,10001,"Checkout, faster",ann,Highest,To Do,31/Jan/27 12:00 AM,5.0\r\n')
    row = jira["items"][0]
    assert (row["title"], row["jira_key"], row["priority"], row["status"], row["due_on"], row["size"]) == (
        "Checkout, faster", "SHOP-1", "highest", "todo", "2027-01-31", "5p")
    european = reader.read("a.csv", "Titel\tTitle\tDue\nx\tÉén\t03/04/2027\ny\tTwee\t25/04/2027".encode("cp1252"))
    assert [row["due_on"] for row in european["items"]] == ["2027-04-03", "2027-04-25"] and european["warnings"] == []
    american = reader.read("a.csv", b"Title,Due\nOne,03/04/2027\nTwo,04/25/2027\n")
    assert [row["due_on"] for row in american["items"]] == ["2027-03-04", "2027-04-25"]
    unclear = reader.read("a.csv", b"Title,Due\nOne,03/04/2027\n")
    assert unclear["items"][0]["due_on"] == "2027-04-03" and "read as day/month/year" in unclear["warnings"][0]


def test_words_that_are_not_understood_are_named_not_guessed():
    found = reader.read("a.csv", b"Title,Status,Size,Due\nOne,Percolating,huge,someday\n")
    assert {key: found["items"][0][key] for key in ("status", "size", "due_on")} == {"status": "todo", "size": None, "due_on": None}
    assert [warning.split(" not understood")[0] for warning in found["warnings"]] == ["Status", "Size", "Due date"]
    assert "Percolating" in found["warnings"][0]


def test_markdown_lists_take_dates_from_their_section():
    found = reader.read("roadmap.md", b"""# Roadmap

Some introduction that explains the year in a sentence.

## Q1 2027
- [x] Move to the new host
- [ ] **Checkout** in one step ([SHOP-7](https://jira.example.com/browse/SHOP-7))
  - only for signed-in buyers
- Support UTF-8 names

## Later
1. Gift cards
""")
    assert [(row["title"], row["status"], row["due_on"], row["section"], row["jira_key"]) for row in found["items"]] == [
        ("Move to the new host", "done", "2027-03-31", "Q1 2027", None),
        ("Checkout in one step (SHOP-7)", "todo", "2027-03-31", "Q1 2027", "SHOP-7"),
        ("Support UTF-8 names", "todo", "2027-03-31", "Q1 2027", None), ("Gift cards", "todo", None, "Later", None)]
    assert found["items"][1]["detail"] == "only for signed-in buyers"
    assert found["passages"][0] == {"id": "p1", "text": "Some introduction that explains the year in a sentence."}


def test_markdown_tables_and_headings():
    table = reader.read("r.md", b"| Feature | Owner | Due |\n|---|---|---|\n| `Search` | Ann | 2027-05-01 |\n")
    assert [(row["title"], row["owner"], row["due_on"]) for row in table["items"]] == [("Search", "Ann", "2027-05-01")]
    headings = reader.read("r.md", b"# Plan\n\n## Search\n\nFind products by colour.\n\n## Gift cards\n\nSold in the shop.\n")
    assert [(row["title"], row["detail"]) for row in headings["items"]] == [
        ("Search", "Find products by colour."), ("Gift cards", "Sold in the shop.")]


def test_a_word_document_in_any_language():
    cells = "".join(f"<w:tc>{p(text)}</w:tc>" for text in ("Feature", "Due"))
    row = "".join(f"<w:tc>{p(text)}</w:tc>" for text in ("Returns", "1 May 2027"))
    lists = reader.read("r.docx", docx(p("Planning", "Kop1"), p("Q2 2027", "Kop2"), p("Search", level=0), p("by colour", level=1),
                                       p("Reviews", level=0), "<w:p><w:r><w:delText>Deleted</w:delText></w:r></w:p>"))
    assert [(item["title"], item["detail"], item["due_on"]) for item in lists["items"]] == [
        ("Search", "by colour", "2027-06-30"), ("Reviews", "", "2027-06-30")]
    table = reader.read("r.docx", docx(f"<w:tbl><w:tr>{cells}</w:tr><w:tr>{row}</w:tr></w:tbl>"))
    assert [(item["title"], item["due_on"]) for item in table["items"]] == [("Returns", "2027-05-01")]


def _pdf(text: str) -> bytes:
    stream = "BT /F1 12 Tf 14 TL 40 700 Td " + " ".join(f"({line}) Tj T*" for line in text.splitlines()) + " ET"
    objects = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
               "<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               f"<</Length {len(stream)}>>stream\n{stream}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    data, offsets = b"%PDF-1.4\n", []
    for number, content in enumerate(objects, start=1):
        offsets.append(len(data))
        data += f"{number} 0 obj{content}endobj\n".encode()
    return data + (f"xref\n0 6\n0000000000 65535 f \n" + "".join(f"{offset:010} 00000 n \n" for offset in offsets)
                   + f"trailer<</Size 6/Root 1 0 R>>\nstartxref\n{len(data)}\n%%EOF").encode()


def test_a_pdf_with_text_and_a_scan():
    found = reader.read("r.pdf", _pdf("Roadmap for the shop\nQ1 2027\n- Faster checkout\n- Gift cards for\nthe whole family"))
    assert [(row["title"], row["due_on"]) for row in found["items"]] == [
        ("Faster checkout", "2027-03-31"), ("Gift cards for the whole family", "2027-03-31")]
    with pytest.raises(UnreadableRoadmap, match="pictures of text"):
        reader.read("scan.pdf", _pdf(""))


# ---- files that are refused ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, data, message", [
    ("r.xls", b"x", "Save it as .xlsx"), ("r.doc", b"x", "Save it as .docx"), ("r.xlsm", b"x", "can hold macros"), ("r.pptx", b"x", "not supported"),
    ("roadmap", b"x", "not supported"), ("r.md", b"", "empty"), ("r.xlsx", b"\xd0\xcf\x11\xe0rest", "old Office format or has a password"),
    ("r.xlsx", b"no zip", "damaged"), ("r.docx", xlsx([["Title"]]), "damaged"), ("r.csv", b"\x00\x01\x02", "not plain text"),
    ("r.xlsx", xlsx([["Title"]], extra={"xl/vbaProject.bin": b"x"}), "holds macros"), ("r.pdf", b"%PDF-1.4 broken", "could not be read"),
    ("r.csv", b"\n\n", "no rows"), ("r.txt", b"  \n", "no text"),
])
def test_a_file_that_cannot_be_used_is_refused_with_what_to_do(name, data, message):
    with pytest.raises(UnreadableRoadmap, match=message):
        reader.read(name, data)


def test_a_large_file_is_refused_before_it_is_parsed(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: pytest.fail("parsed"))
    with pytest.raises(UnreadableRoadmap, match="larger than 20 MB"):
        reader.read("r.csv", b"x" * (reader.MAX_FILE_BYTES + 1))


def test_an_archive_that_unpacks_to_too_much_is_refused():
    with pytest.raises(UnreadableRoadmap, match="too large when unpacked"):
        reader.read("r.xlsx", xlsx([["Title"]], extra={"xl/media/a.bin": b"\0" * (office.MAX_UNPACKED + 1)}))
    # The size the archive declares is not trusted: the part itself is cut off.
    small = archive({"word/document.xml": b" " * 2_000})
    opened = office.Office(small, "word/document.xml")
    office_limit, office.MAX_PART = office.MAX_PART, 1_000
    try:
        with pytest.raises(UnreadableRoadmap, match="too large when unpacked"):
            opened.xml("word/document.xml")
    finally:
        office.MAX_PART = office_limit


def test_xml_entities_are_never_resolved(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("TOP-SECRET")
    for doctype in (f'<!DOCTYPE d [<!ENTITY x SYSTEM "file://{secret}">]>', '<!DOCTYPE d [<!ENTITY x "aaaa">]>'):
        body = f'{doctype}<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{p("&x;")}</w:body></w:document>'
        with pytest.raises(UnreadableRoadmap, match="damaged"):
            reader.read("r.docx", archive({"word/document.xml": body}))


def test_the_parsing_process_is_limited_and_holds_no_secret(monkeypatch):
    seen = {}

    def run(command, **options):
        seen.update(options, command=command)
        raise subprocess.TimeoutExpired(command, 1)
    monkeypatch.setenv("NEO4J_PASSWORD", "hunter2")
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(UnreadableRoadmap, match="too long or too much memory"):
        reader.read("r.csv", b"Title\nOne\n")
    assert "hunter2" not in json.dumps(seen["env"]) and set(seen["env"]) == {"PATH", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "LANG"}
    assert seen["timeout"] == reader.TIMEOUT_SECONDS and seen["preexec_fn"] is reader._limit


def test_a_file_that_needs_too_much_memory_or_time_ends_only_the_parsing(monkeypatch):
    monkeypatch.setattr(reader, "MEMORY_BYTES", 20 * 1024 * 1024)
    with pytest.raises(UnreadableRoadmap, match="too much memory"):
        reader.read("r.xlsx", xlsx([["Title", "Notes"]] + [[f"Item {number}", "x" * 500] for number in range(4_000)]))
    monkeypatch.undo()
    monkeypatch.setattr(reader, "TIMEOUT_SECONDS", 0.01)
    with pytest.raises(UnreadableRoadmap, match="too long"):
        reader.read("r.csv", b"Title\nOne\n")


@pytest.mark.parametrize("error,advice", [
    ("ImportError: /usr/lib/_struct.so: failed to map segment from shared object", "too much memory"),
    ("python: error while loading shared libraries: libc.so.6: failed to map segment from shared object", "too much memory"),
    ("ImportError: libz.so.1: cannot open shared object file: Cannot allocate memory", "too much memory"),
    ("OSError: [Errno 12] Cannot allocate memory", "too much memory"), ("MemoryError: Unable to allocate output buffer.", "too much memory"),
    ("MemoryError", "too much memory"), ("ImportError: No module named 'openpyxl'", "could not be read"), ("KeyError: 'xl/workbook.xml'", "could not be read"),
    ("", "could not be read")])
def test_running_out_of_memory_is_told_apart_from_a_broken_file(monkeypatch, error, advice):
    """At a tight limit a library may not load: which line the process ends with depends on the machine."""
    done = subprocess.CompletedProcess([], 1, b"", f"Traceback\n{error}\n".encode())
    monkeypatch.setattr(reader.subprocess, "run", lambda *_args, **_kwargs: done)
    with pytest.raises(UnreadableRoadmap, match=advice):
        reader.read("r.csv", b"Title\nOne\n")


def test_the_file_never_reaches_the_disk(monkeypatch, tmp_path):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(zipfile.ZipFile, "extract", lambda *_: pytest.fail("extracted"))
    reader.read("r.xlsx", xlsx([["Title"], ["One"]]))
    assert list(tmp_path.iterdir()) == []


# ---- values ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, first, last", [
    ("2027-01-05", "2027-01-05", "2027-01-05"), ("5 Jan 2027", "2027-01-05", "2027-01-05"), ("Jan 5th, 2027", "2027-01-05", "2027-01-05"),
    ("January 2027", "2027-01-01", "2027-01-31"), ("2027-02", "2027-02-01", "2027-02-28"), ("Q4 2027", "2027-10-01", "2027-12-31"),
    ("2027 Q1", "2027-01-01", "2027-03-31"), ("H2 2027", "2027-07-01", "2027-12-31"), ("2027", "2027-01-01", "2027-12-31"),
    ("2027-02-30", None, None), ("Phase 2", None, None), ("Release 2.1", None, None), ("May need work", None, None),
])
def test_periods(text, first, last):
    found = values.period_of(text)
    assert (found[0].isoformat(), found[1].isoformat()) == (first, last) if first else found is None


def test_sizes_statuses_and_keys():
    assert [values.size_of(text) for text in ("m", "Extra large", "2 weeks", "4h", "8", "1.5 days", "-3", "0", "tbd")] == [
        "M", "XL", "10d", "0.5d", "8p", "1.5d", None, None, None]
    assert [values.size_days(size) for size in ("S", "3d", "5p", None)] == [1.0, 3.0, None, None]
    assert [values.status_of(text) for text in ("Not started", "In Review", "Won’t do", "DONE", "On hold", "???", "")] == [
        "todo", "in_progress", "dropped", "done", "blocked", None, None]
    assert [values.jira_key_in_prose(text) for text in ("SHOP-1: Search", "[SHOP-2] Search", "Search (SHOP-3)", "Use UTF-8", "SHA-256 for files is ISO-9001")] == [
        "SHOP-1", "SHOP-2", "SHOP-3", None, "SHA-256"], "a key at the start is taken; the operator sees it in the review"


# ---- versions --------------------------------------------------------------------------------------------------------

def test_a_new_version_shows_what_changes_before_it_is_applied(tmp_path):
    store = seeded(tmp_path / "p.sqlite", item("Search", jira_key="SHOP-1", due_on="2027-01-10", goal="Grow"), item("Reviews", reference="7"), item("Old"))
    first = store.rows("planning_roadmaps", "shop")[0]
    kept = {row["title"]: row["item_id"] for row in store.rows("planning_items", "shop")}
    new = [item("Search by colour", jira_key="SHOP-1", due_on="2027-02-01", goal="Grow"), item("Product  reviews", reference="7"), item("Gift cards")]
    changes = roadmaps.compare(roadmaps.current_items(store, "shop", first["roadmap_id"]), new)
    assert changes == {"added": ["Gift cards"], "removed": ["Old"], "changed": [
        {"title": "Search by colour", "fields": {"title": ["Search", "Search by colour"], "due_on": ["2027-01-10", "2027-02-01"]}},
        {"title": "Product  reviews", "fields": {"title": ["Reviews", "Product  reviews"]}}]}
    assert len(store.rows("planning_items", "shop")) == 3 and "Old" in kept, "comparing stores nothing"
    second = roadmaps.apply(store, "shop", new, roadmap_id=first["roadmap_id"], version=1, name="x", filename="v2.csv", actor="olga")
    after = {row["title"]: row["item_id"] for row in store.rows("planning_items", "shop")}
    assert second["version"] == 2 and after["Search by colour"] == kept["Search"] and after["Product  reviews"] == kept["Reviews"]
    assert "Old" not in after
    with pytest.raises(Conflict, match="in the meantime"):
        roadmaps.apply(store, "shop", new, roadmap_id=first["roadmap_id"], version=1, name="x", filename="v2.csv", actor="olga")


def test_goals_of_a_file_are_added_once_and_linked(tmp_path):
    store = seeded(tmp_path / "p.sqlite", item("A", goal="Grow sales"), item("B", goal="grow  Sales"), item("C", goal="Fewer bugs"))
    assert [row["title"] for row in store.rows("planning_goals", "shop")] == ["Grow sales", "Fewer bugs"]
    assert roadmaps.new_goals(store, "shop", [item("D", goal="FEWER BUGS"), item("E", goal="New")]) == ["New"]


def test_an_item_listed_twice_is_read_once():
    found, repeated = roadmaps.keyed([item("Search"), item("search "), item("Other")])
    assert (len(found), repeated) == (2, ["search "])


def test_a_failed_import_changes_nothing(tmp_path, monkeypatch):
    store = seeded(tmp_path / "p.sqlite", item("A"))
    monkeypatch.setattr(roadmaps, "MAX_ITEMS_PER_PROJECT", 1)
    with pytest.raises(roadmaps.RoadmapError):
        roadmaps.apply(store, "shop", [item("B", goal="New")], roadmap_id=None, version=0, name="x", filename="x.csv", actor="olga")
    assert len(store.rows("planning_items", "shop")) == 1 and store.rows("planning_goals", "shop") == []
