"""Synthetic Word (.docx) and Excel (.xlsx) documents for tests. Every document here is invented.

A .docx is written part by part (the standard library only, like the reader); an .xlsx with openpyxl. The
invoice builders print the same facts as ``helpers.extract.standard_invoice`` so the same scripted extraction
(``helpers.extract.invoice_output``) can be verified against each format.
"""

from __future__ import annotations

import io
import zipfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
DOCX_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


def _run(text: str, props: str = "") -> str:
    parts = []
    for i, piece in enumerate(text.split("\t")):
        if i:
            parts.append("<w:tab/>")
        if piece:
            parts.append(f'<w:t xml:space="preserve">{escape(piece)}</w:t>')
    rpr = f"<w:rPr>{props}</w:rPr>" if props else ""
    return f"<w:r>{rpr}{''.join(parts)}</w:r>"


def paragraph(text: str = "", *, props: str = "", extra: str = "", page_break_before: bool = False) -> str:
    ppr = "<w:pPr><w:pageBreakBefore/></w:pPr>" if page_break_before else ""
    return f"<w:p>{ppr}{_run(text, props) if text else ''}{extra}</w:p>"


def table(rows: list[list[str]]) -> str:
    body = "".join("<w:tr>" + "".join(f"<w:tc>{paragraph(cell)}</w:tc>" for cell in row) + "</w:tr>" for row in rows)
    return f"<w:tbl>{body}</w:tbl>"


def write_docx(path: Path, blocks: list[str], *, header: list[str] | None = None,
               extra_parts: dict[str, bytes] | None = None, content_type: str = DOCX_MAIN,
               background: str | None = None) -> Path:
    """A .docx whose body is ``blocks`` (paragraph() and table() XML), with an optional header and
    page colour (``background``, RRGGBB)."""
    overrides = f'<Override PartName="/word/document.xml" ContentType="{content_type}"/>'
    rels = ""
    if header:
        overrides += ('<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-'
                      'officedocument.wordprocessingml.header+xml"/>')
        rels = ('<Relationship Id="rIdH" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                'header" Target="header1.xml"/>')
    parts = {
        "[Content_Types].xml": ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
                                'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                                f'{overrides}</Types>'),
        "_rels/.rels": ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                        'relationships/officeDocument" Target="word/document.xml"/></Relationships>'),
        "word/document.xml": (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W_NS}">'
                              + (f'<w:background w:color="{background}"/>' if background else "")
                              + f'<w:body>{"".join(blocks)}<w:sectPr/></w:body></w:document>'),
        "word/_rels/document.xml.rels": ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                                         f'relationships">{rels}</Relationships>'),
    }
    if header:
        parts["word/header1.xml"] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:hdr '
                                     f'xmlns:w="{W_NS}">{"".join(paragraph(h) for h in header)}</w:hdr>')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        for name, content in parts.items():
            package.writestr(name, content)
        for name, content in (extra_parts or {}).items():
            package.writestr(name, content)
    return path


def write_xlsx(path: Path, rows: list[list], *, title: str = "Invoice", money_columns: tuple[int, ...] = (),
               hidden_rows: tuple[int, ...] = (), hidden_sheet: list[list] | None = None,
               formulas: dict[str, str] | None = None, extra_parts: dict[str, bytes] | None = None) -> Path:
    """An .xlsx with one visible sheet of ``rows``. ``money_columns`` (1-based) get "$#,##0.00"."""
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = title
    for r, row in enumerate(rows, start=1):
        for c, value in enumerate(row, start=1):
            if value is None or value == "":
                continue
            cell = sheet.cell(row=r, column=c, value=value)
            if c in money_columns and isinstance(value, (int, float)):
                cell.number_format = '"$"#,##0.00'
            if isinstance(value, datetime):
                cell.number_format = "mm/dd/yyyy"
    for r in hidden_rows:
        sheet.row_dimensions[r].hidden = True
    for ref, formula in (formulas or {}).items():
        sheet[ref] = formula
    if hidden_sheet is not None:
        notes = workbook.create_sheet("Notes")
        for r, row in enumerate(hidden_sheet, start=1):
            for c, value in enumerate(row, start=1):
                notes.cell(row=r, column=c, value=value)
        notes.sheet_state = "hidden"
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    if extra_parts:
        data = add_parts(data, extra_parts)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def add_parts(data: bytes, parts: dict[str, bytes | str]) -> bytes:
    """The same package with more parts added (an external link, a macro project...)."""
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            target.writestr(item, source.read(item.filename))
        for name, content in parts.items():
            target.writestr(name, content)
    return out.getvalue()


# ------------------------------------------------------------------ the synthetic invoices


def write_invoice_docx(path: Path, *, number: str = "TFS-55120", amount: str = "1,240.00") -> Path:
    """Talbrook Fastener Supply's service invoice as a Word document."""
    return write_docx(path, [
        paragraph("Talbrook Fastener Supply Co."), paragraph("INVOICE"),
        paragraph(f"Invoice No.\t{number}"), paragraph("Date\t10/01/2026"), paragraph("Terms\tNet 30"),
        paragraph("PO Number\tPO-2026-9001"), paragraph("Bill To: Orrin Test Labs, Inc."),
        paragraph("Cost Center: CC-410"),
        table([["Description", "Qty", "Unit", "Rate", "Amount"],
               ["Calibration service, quarterly", "1", "LS", f"${amount}", f"${amount}"]]),
        paragraph(f"Subtotal\t${amount}"), paragraph(f"TOTAL DUE\t${amount}")])


def write_invoice_xlsx(path: Path, *, number: str = "TFS-55120", amount: float = 1240.00, **kw) -> Path:
    """The same invoice as an Excel workbook: labels and values in adjacent cells, amounts as numbers."""
    return write_xlsx(path, [
        ["Talbrook Fastener Supply Co."], ["INVOICE"], [],
        ["Invoice No.", number], ["Date", datetime(2026, 10, 1)], ["Terms", "Net 30"],
        ["PO Number", "PO-2026-9001"], ["Bill To:", "Orrin Test Labs, Inc."],
        ["Cost Center:", "CC-410"], [],
        ["Description", "Qty", "Unit", "Rate", "Amount"],
        ["Calibration service, quarterly", 1, "LS", amount, amount], [],
        ["", "", "", "Subtotal", amount], ["", "", "", "TOTAL DUE", amount]], money_columns=(4, 5), **kw)
