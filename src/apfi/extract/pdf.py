"""The PDF adapter: the only runtime module that uses PyMuPDF (AGPL-3.0 or Artifex commercial licence).

Keeping every PyMuPDF call here means a later licence decision (for example a permissive licence with
pdfplumber + pypdfium2) replaces one module, not the pipeline. The interface is deliberately small:

- ``read_pdf(data, max_pages)``: page text with line positions, hidden-text findings, or a refusal status;
- ``render_page_png(data, page, zoom)``: a preview image of one page.

Documents are opened read-only from bytes. Nothing in a PDF is ever executed. A PDF carrying active content
(JavaScript, launch actions, embedded files, rich media, XFA forms) is refused before its text is read.

One embedded file is not refused: a C2PA "Content Credentials" manifest, the provenance record that many
document and image generators now attach on their own. It is recognized only by its declared relationship
(``/AFRelationship /C2PA_Manifest``) and type (``application/c2pa``), never opened, and removed before the text is
read; the cleaned copy is what gets read and sent for extraction, and the cleaned copy must then pass every check.
A PDF with any other embedded file is still refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pymupdf

from apfi.extract.pages import HiddenText, PageText, TextLine

PDF_MAGIC = b"%PDF-"

#: Object keys that make a PDF more than a printed document. Benign viewer settings (/OpenAction to a page)
#: are not listed; an /OpenAction that runs JavaScript is caught by /JavaScript or /JS.
ACTIVE_CONTENT_KEYS = {
    "/JavaScript": "JavaScript",
    "/JS": "JavaScript",
    "/Launch": "a launch action",
    "/EmbeddedFile": "an embedded file",
    "/RichMedia": "rich media",
    "/XFA": "an XFA form",
    "/SubmitForm": "a form submission action",
    "/ImportData": "a data import action",
}
_KEY_PATTERN = re.compile(r"(" + "|".join(re.escape(k) for k in ACTIVE_CONTENT_KEYS) + r")(?![A-Za-z])")
#: A ceiling on how many objects are inspected; a printed invoice has a few hundred.
MAX_OBJECTS = 20_000


@dataclass
class PdfContent:
    status: str                    # ok | corrupt | encrypted | empty | too_many_pages | active_content
    detail: str = ""
    page_count: int | None = None
    pages: list[PageText] = field(default_factory=list)
    hidden: list[HiddenText] = field(default_factory=list)
    cleaned: bytes | None = field(default=None, repr=False)     # set when a provenance manifest was removed
    notes: list[str] = field(default_factory=list)


def _is_white(color: int | None) -> bool:
    if color is None:
        return False
    return all(channel >= 0xF0 for channel in ((color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF))


def _on_dark_fill(bbox, fills: list[tuple]) -> bool:
    x0, y0, x1, y1 = bbox
    for rect, fill in fills:
        if fill and sum(fill[:3]) / 3 < 0.8 and rect.x0 <= x0 + 1 and rect.y0 <= y0 + 1 \
                and rect.x1 >= x1 - 1 and rect.y1 >= y1 - 1:
            return True
    return False


def _hidden_text(page: pymupdf.Page, number: int) -> list[HiddenText]:
    """Flag text a human reader would not see: invisible render mode, zero opacity, white text not on a dark
    fill, microscopic fonts, off-page text."""
    findings: list[HiddenText] = []
    rect = page.rect
    try:
        fills = [(d["rect"], d.get("fill")) for d in page.get_drawings() if d.get("fill")]
    except Exception:  # noqa: BLE001 - drawings are only a false-positive filter
        fills = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                text = span.get("text", "").strip()
                if not text:
                    continue
                bbox = span.get("bbox", (0, 0, 0, 0))
                reason = None
                if span.get("size", 12) < 2.0:
                    reason = f"font size {span.get('size'):.1f}pt"
                elif span.get("alpha", 255) == 0:
                    reason = "fully transparent text"
                elif _is_white(span.get("color")) and not _on_dark_fill(bbox, fills):
                    reason = "white text on a light background"
                elif bbox[0] >= rect.x1 or bbox[2] <= rect.x0 or bbox[1] >= rect.y1 or bbox[3] <= rect.y0:
                    reason = "text outside the visible page"
                if reason:
                    findings.append(HiddenText(number, text[:200], reason))
    try:
        for trace in page.get_texttrace():
            if trace.get("type") == 3 or trace.get("opacity", 1) == 0:
                chars = "".join(chr(c[0]) for c in trace.get("chars", ()) if c[0] > 31).strip()
                if chars:
                    findings.append(HiddenText(number, chars[:200], "invisible text render mode"))
    except Exception:  # noqa: BLE001 - texttrace is optional evidence
        pass
    unique: dict[tuple[int, str], HiddenText] = {}
    for f in findings:
        unique.setdefault((f.page, f.text), f)
    return list(unique.values())


def _page_text(page: pymupdf.Page, number: int) -> PageText:
    text = page.get_text("text")
    lines: list[TextLine] = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            content = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
            if content:
                lines.append(TextLine(content, tuple(round(v, 1) for v in line["bbox"])))
    return PageText(number, text, tuple(lines), len(re.sub(r"\s", "", text)))


def active_content(pdf: pymupdf.Document) -> list[str]:
    """What active content the PDF carries (empty for a plain printed document)."""
    found: list[str] = []
    try:
        if pdf.embfile_count() > 0:
            found.append("an embedded file")
    except Exception:  # noqa: BLE001
        pass
    count = pdf.xref_length()
    if count > MAX_OBJECTS:
        return [f"more than {MAX_OBJECTS:,} internal objects"]
    for xref in range(1, count):
        try:
            source = pdf.xref_object(xref, compressed=True)
        except Exception:  # noqa: BLE001 - a damaged object is not active content by itself
            continue
        for match in _KEY_PATTERN.finditer(source):
            label = ACTIVE_CONTENT_KEYS[match.group(1)]
            if label not in found:
                found.append(label)
    return found


def _squash(source: str) -> str:
    return re.sub(r"\s+", "", source)


def provenance_only(pdf: pymupdf.Document) -> bool:
    """Whether every embedded file is a C2PA Content Credentials manifest, judged from the dictionaries alone
    (the embedded stream is never read). Any other file specification or embedded stream answers False."""
    try:
        if pdf.embfile_count() == 0:
            return False
    except Exception:  # noqa: BLE001
        return False
    specs = streams = 0
    for xref in range(1, min(pdf.xref_length(), MAX_OBJECTS)):
        try:
            source = _squash(pdf.xref_object(xref, compressed=True))
        except Exception:  # noqa: BLE001
            continue
        if "/Type/Filespec" in source or "/EF<<" in source:
            specs += 1
            if "/AFRelationship/C2PA_Manifest" not in source:
                return False
        if "/Type/EmbeddedFile" in source:
            streams += 1
            if "/Subtype/application#2Fc2pa" not in source:
                return False
    return specs >= 1 and streams >= 1


def strip_provenance(data: bytes) -> bytes | None:
    """The PDF without its C2PA manifest (names tree, associated-files entry and the unreferenced objects), or
    None when it is not exactly that case."""
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        if not provenance_only(pdf):
            return None
        for name in pdf.embfile_names():
            pdf.embfile_del(name)
        catalog = pdf.pdf_catalog()
        if pdf.xref_get_key(catalog, "AF")[0] != "null":
            pdf.xref_set_key(catalog, "AF", "null")
        return pdf.tobytes(garbage=4, deflate=True)


def read_pdf(data: bytes, *, max_pages: int) -> PdfContent:
    try:
        pdf = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 - any parser failure means unreadable
        return PdfContent("corrupt", f"cannot be opened: {type(exc).__name__}")
    with pdf:
        if not (pdf.needs_pass or pdf.is_encrypted) and active_content(pdf) == ["an embedded file"] \
                and provenance_only(pdf):
            try:
                cleaned = strip_provenance(data)
            except Exception:  # noqa: BLE001 - not cleanable: refused below as an embedded file
                cleaned = None
            if cleaned is not None:
                content = read_pdf(cleaned, max_pages=max_pages)       # the cleaned copy passes every check again
                if content.status == "ok":
                    content.cleaned = cleaned
                    content.notes.append("a Content Credentials (C2PA) provenance manifest was removed unopened "
                                         "before the document was read")
                return content
        if pdf.needs_pass or pdf.is_encrypted:
            return PdfContent("encrypted", "password protected or encrypted")
        content = PdfContent("ok", page_count=pdf.page_count)
        if pdf.page_count == 0:
            return PdfContent("empty", "no pages", 0)
        if pdf.page_count > max_pages:
            return PdfContent("too_many_pages", f"{pdf.page_count} pages exceeds {max_pages}", pdf.page_count)
        active = active_content(pdf)
        if active:
            return PdfContent("active_content", "the PDF contains " + ", ".join(active)
                              + "; only plain printed documents are accepted", pdf.page_count)
        try:
            for index, page in enumerate(pdf, start=1):
                content.pages.append(_page_text(page, index))
                content.hidden += _hidden_text(page, index)
        except Exception as exc:  # noqa: BLE001
            return PdfContent("corrupt", f"page text could not be read: {type(exc).__name__}", pdf.page_count)
    return content


def render_page_png(data: bytes, page: int, *, zoom: float = 1.4) -> bytes:
    """A PNG preview of one 1-based page. Raises ValueError for a page that does not exist."""
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        if not 1 <= page <= pdf.page_count:
            raise ValueError(f"page {page} does not exist")
        return pdf[page - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")


def page_count(data: bytes) -> int:
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        return pdf.page_count
