"""Document intake: identity, page text with locations, readability and hidden-text checks.

PDFs are read by ``apfi.extract.pdf``; Word (.docx) and Excel (.xlsx) files by ``apfi.extract.office``, into
the same page structure, so everything after intake treats them alike. Intake is deterministic and never
modifies a file: documents are read from bytes. Every document gets its own result, so one unreadable file
never stops the rest of a batch.

Limits (``config/settings.yaml`` ``extraction.limits``):
- files larger than ``max_file_mb`` are refused;
- documents with more than ``max_pages`` pages are refused;
- a batch accepts at most ``max_documents`` files.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from apfi.extract.pages import HiddenText, PageText, TextLine
from apfi.extract.pdf import PDF_MAGIC, read_pdf

__all__ = ["HiddenText", "IntakeDocument", "IntakeError", "IntakeLimits", "PageText", "TextLine",
           "intake_batch", "intake_bytes", "intake_file"]

#: Every refusal status intake can give. Anything but "ok" is never sent to a model.
STATUSES = ("ok", "unsupported", "corrupt", "encrypted", "too_large", "too_many_pages", "empty", "duplicate_id",
            "active_content")


class IntakeError(ValueError):
    """The requested inputs cannot be processed at all (e.g. too many files)."""


@dataclass(frozen=True)
class IntakeLimits:
    max_file_mb: float
    max_pages: int
    max_documents: int
    min_chars_per_page: int


@dataclass
class IntakeDocument:
    filename: str
    doc_key: str                   # the filename without its extension; unique within a batch
    size_bytes: int
    sha256: str
    status: str                    # see STATUSES
    detail: str = ""
    page_count: int | None = None
    pages: list[PageText] = field(default_factory=list)
    text_layer: str = "none"       # usable | partial | none
    hidden_text: list[HiddenText] = field(default_factory=list)
    pdf_bytes: bytes | None = field(default=None, repr=False)
    # Word and Excel only (apfi.extract.office): what the model is given, and what makes it ambiguous.
    source_format: str = "pdf"     # pdf | docx | xlsx
    content_warnings: list[str] = field(default_factory=list)
    document_text: str | None = field(default=None, repr=False)
    page_labels: list[str] = field(default_factory=list)       # worksheet names, one per page
    grids: list = field(default_factory=list, repr=False)      # each page's rows of cells, for the preview
    grid_rows: list = field(default_factory=list, repr=False)  # Excel's row numbers for those rows
    # What intake did to the file before reading it (for example a provenance manifest removed unopened).
    # Informational: unlike content_warnings, these neither lower confidence nor hold the document.
    processing_notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def page_text(self, page: int) -> str:
        return self.pages[page - 1].text if 1 <= page <= len(self.pages) else ""

    def full_text(self) -> str:
        return "\n".join(p.text for p in self.pages)

    def summary(self) -> dict:
        return {
            "filename": self.filename, "doc_key": self.doc_key, "sha256": self.sha256,
            "size_bytes": self.size_bytes, "status": self.status, "detail": self.detail,
            "page_count": self.page_count, "text_layer": self.text_layer, "source_format": self.source_format,
            "chars_per_page": [p.char_count for p in self.pages],
            "hidden_text": [{"page": h.page, "text": h.text, "reason": h.reason} for h in self.hidden_text],
            "content_warnings": list(self.content_warnings), "page_labels": list(self.page_labels),
            "processing_notes": list(self.processing_notes),
        }


def _readability(doc: IntakeDocument, limits: IntakeLimits) -> None:
    readable = [p for p in doc.pages if p.char_count >= limits.min_chars_per_page]
    doc.text_layer = "usable" if readable and len(readable) == len(doc.pages) else (
        "partial" if readable else "none")


def _intake_office(doc: IntakeDocument, data: bytes, kind: str, limits: IntakeLimits) -> IntakeDocument:
    """A Word or Excel file read into the same pages a PDF gives (apfi.extract.office)."""
    from apfi.extract.office import MAX_TEXT_CHARS, OfficeError, document_text, read_office, render_rows

    doc.source_format = kind
    try:
        content = read_office(data, kind)
    except OfficeError as exc:
        doc.status, doc.detail = exc.status, exc.detail
        return doc
    positions = content.row_numbers or [None] * len(content.pages)
    rendered = [render_rows(rows, at) for rows, at in zip(content.pages, positions)] or [("", [])]
    doc.page_count = len(rendered)
    if doc.page_count > limits.max_pages:
        doc.status, doc.detail = "too_many_pages", f"{doc.page_count} pages exceeds {limits.max_pages}"
        return doc
    if sum(len(text) for text, _ in rendered) > MAX_TEXT_CHARS:
        doc.status, doc.detail = "too_large", f"more than {MAX_TEXT_CHARS:,} characters of text; split the document"
        return doc
    doc.pages = [PageText(number, text, tuple(TextLine(t, bbox) for t, bbox in lines), len(re.sub(r"\s", "", text)))
                 for number, (text, lines) in enumerate(rendered, start=1)]
    doc.hidden_text = [HiddenText(page, text, reason) for page, text, reason in content.hidden]
    doc.content_warnings = list(content.warnings)
    doc.page_labels = list(content.labels)
    doc.grids = content.pages
    doc.grid_rows = content.row_numbers
    _readability(doc, limits)
    doc.document_text = document_text(doc.filename, kind, [p.text for p in doc.pages], doc.page_labels)
    return doc


def intake_bytes(filename: str, data: bytes, limits: IntakeLimits) -> IntakeDocument:
    """Read one document from its bytes. The filename only chooses the reader; the bytes must agree."""
    from apfi.extract.office import FORMATS

    name = Path(filename).name
    doc = IntakeDocument(filename=name, doc_key=Path(name).stem, size_bytes=len(data),
                         sha256=hashlib.sha256(data).hexdigest(), status="ok")
    if len(data) == 0:
        doc.status, doc.detail = "empty", "the file is empty"
        return doc
    if len(data) > limits.max_file_mb * 1024 * 1024:
        doc.status, doc.detail = "too_large", f"{len(data):,} bytes exceeds {limits.max_file_mb} MB"
        return doc
    kind = FORMATS.get(Path(name).suffix.lower())
    if kind is not None:
        return _intake_office(doc, data, kind, limits)
    if Path(name).suffix.lower() != ".pdf":
        doc.status, doc.detail = "unsupported", "not a supported file: PDF, Word (.docx) or Excel (.xlsx) only"
        return doc
    if not data.startswith(PDF_MAGIC):
        doc.status, doc.detail = "unsupported", "not a PDF file (the %PDF- header is missing)"
        return doc
    content = read_pdf(data, max_pages=limits.max_pages)
    doc.page_count = content.page_count
    if content.status != "ok":
        doc.status, doc.detail = content.status, content.detail
        return doc
    doc.pages, doc.hidden_text = content.pages, content.hidden
    doc.processing_notes += content.notes
    _readability(doc, limits)
    doc.pdf_bytes = content.cleaned or data              # what is read is what is sent: never the manifest
    return doc


def intake_file(path: Path, limits: IntakeLimits) -> IntakeDocument:
    path = Path(path)
    return intake_bytes(path.name, path.read_bytes(), limits)


def intake_batch(files: list[tuple[str, bytes]], limits: IntakeLimits) -> list[IntakeDocument]:
    """Intake every (filename, bytes) independently; a failure is recorded on that document only."""
    if len(files) > limits.max_documents:
        raise IntakeError(f"{len(files)} files exceed the per-batch limit of {limits.max_documents}")
    results: list[IntakeDocument] = []
    seen: set[str] = set()
    for name, data in files:
        doc = intake_bytes(name, data, limits)
        if doc.doc_key.lower() in seen:
            doc.status, doc.detail, doc.pdf_bytes = "duplicate_id", "another file in this batch has the same name", None
        seen.add(doc.doc_key.lower())
        results.append(doc)
    return results
