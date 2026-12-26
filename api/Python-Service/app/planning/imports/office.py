"""Opens .xlsx and .docx: ZIP archives of XML. Nothing in them runs, no formula is evaluated and no entity is resolved."""
from __future__ import annotations

import io
import posixpath
import zipfile
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from planning.imports.errors import UnreadableRoadmap

MAX_UNPACKED = 100 * 1024 * 1024
MAX_PART = 40 * 1024 * 1024
MAX_PARTS = 5_000
OLD_OFFICE = b"\xd0\xcf\x11\xe0"
TOO_LARGE = "The file is too large when unpacked. Remove images and unused sheets, then upload it again."
DAMAGED = "The file is damaged or is not what its name says. Open it, save it again, then upload the new copy."


class Office:
    def __init__(self, data: bytes, main: str):
        if data.startswith(OLD_OFFICE):
            raise UnreadableRoadmap("The file is in an old Office format or has a password. Save it as .xlsx or .docx "
                                    "without a password, then upload it again.")
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, ValueError, OSError) as exc:
            raise UnreadableRoadmap(DAMAGED) from exc
        entries = self._zip.infolist()
        if len(entries) > MAX_PARTS or sum(entry.file_size for entry in entries) > MAX_UNPACKED:
            raise UnreadableRoadmap(TOO_LARGE)
        self.names = {entry.filename for entry in entries}
        if any(name.lower().endswith("vbaproject.bin") for name in self.names):
            raise UnreadableRoadmap("The file holds macros. Save a copy without macros, as .xlsx or .docx, then upload it.")
        if main not in self.names:
            raise UnreadableRoadmap(DAMAGED)

    def xml(self, name: str) -> Element | None:
        """One part, or None when the archive has none by this name. The declared size is not trusted."""
        if name not in self.names:
            return None
        try:
            with self._zip.open(name) as part:
                raw = part.read(MAX_PART + 1)
            if len(raw) > MAX_PART:
                raise UnreadableRoadmap(TOO_LARGE)
            return fromstring(raw, forbid_dtd=True)
        except (ParseError, DefusedXmlException, zipfile.BadZipFile, RuntimeError, OSError, EOFError,
                NotImplementedError) as exc:
            raise UnreadableRoadmap(DAMAGED) from exc

    def targets(self, name: str) -> dict[str, str]:
        """Relationship id -> part name, for the parts that ``name`` points to inside the archive."""
        folder, base = posixpath.split(name)
        root = self.xml(f"{folder}/_rels/{base}.rels")
        return {row.get("Id", ""): posixpath.normpath(posixpath.join(folder, row.get("Target", ""))
                                                      if not row.get("Target", "").startswith("/") else row.get("Target", "")[1:])
                for row in (root if root is not None else []) if row.get("TargetMode") != "External"}
