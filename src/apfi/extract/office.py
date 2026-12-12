"""Word (.docx) and Excel (.xlsx) intake: the document as text the model reads and grounding verifies.

Neither format has a text layer like a PDF's, so the file's own content is read
here, deterministically, into pages of text lines laid out on a simple grid
(the same ``PageText`` a PDF produces), so the existing grounding, label,
arithmetic, signal and confidence checks apply unchanged:

- **Word:** paragraphs, tables (one line per row, cells separated by " | "),
  text boxes, headers and footers. An explicit page break, a "page break before"
  paragraph, or the page break Word last rendered starts a new page.
- **Excel:** each visible worksheet is a page and each row a line. A cell is
  shown as Excel displays it: the result a formula stored, amounts by their
  number format, dates as month/day/year.

The model is given exactly this text (``document_text``), and the extraction is
verified against it, so what is verified is what was read.

**Nothing in a file is ever executed or followed:** no macro, formula, external
link, data connection or embedded object.
- A file that carries macros, is encrypted, uses the older .doc/.xls format, is
  not the package its extension claims, declares XML entities, or expands
  beyond safe limits is refused.
- Hidden content (hidden text, white or microscopic text, hidden rows, columns
  and sheets) is left out of the text and recorded, as for a PDF.
- Unaccepted tracked changes, external links, data connections, formula results
  that were never stored, formula errors, embedded objects and content embedded in
  another format (altChunk) are recorded as content warnings.

Either makes the extraction LOW, so a person decides.
"""

from __future__ import annotations

import io
import re
import warnings
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from xml.etree import ElementTree

#: Part of the cache key of every Word and Excel extraction: change it whenever the text
#: rendering or the instructions that describe it change, so no old extraction is replayed
#: against text it was not made from.
OFFICE_TEXT_VERSION = "office-text-1"

FORMATS = {".docx": "docx", ".xlsx": "xlsx"}
KIND_LABELS = {"docx": "Word document", "xlsx": "Excel workbook"}
MAIN_CONTENT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
}
ZIP_MAGIC = b"PK\x03\x04"
CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # encrypted Office files, and the older .doc/.xls format

MAX_PARTS = 5_000
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_COMPRESSION_RATIO = 200
#: A part smaller than this cannot hurt however well it compresses (repetitive XML easily passes
#: 200:1), so the ratio is checked only above it; the total size is always checked.
RATIO_CHECKED_ABOVE_BYTES = 1024 * 1024
MAX_TEXT_CHARS = 150_000
MAX_CELLS = 200_000
MAX_COLUMNS = 200

# The grid the text lines are laid out on (see apfi.extract.labels: rows group by vertical
# centre, and a label may sit on the row directly above its value).
ROW_PITCH, ROW_HEIGHT = 20.0, 10.0
CELL_PITCH, CELL_WIDTH, FULL_WIDTH = 100.0, 90.0, 1000.0

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_PAGE = object()                                   # a page break inside a paragraph
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
EXCEL_ERRORS = {"#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#GETTING_DATA", "#SPILL!",
                "#CALC!"}


class OfficeError(ValueError):
    """The file cannot be read safely: ``status`` and ``detail`` say why, in intake terms."""

    def __init__(self, status: str, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


@dataclass
class OfficeContent:
    """What was read: pages of rows of cells, what was left out, and what makes it ambiguous."""

    pages: list[list[list[str]]] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)                 # a title per page (worksheet names)
    row_numbers: list[list[int]] = field(default_factory=list)      # Excel's row number for each row read
    hidden: list[tuple[int, str, str]] = field(default_factory=list)  # (page, text, reason)
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ the package


def _declares_entities(data: bytes) -> bool:
    """Whether an XML part declares a DTD or entities, in whichever encoding it is written. An XML part may
    be UTF-16 or UTF-32, where the declaration is not the plain bytes "<!ENTITY", so each is checked."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        return True
    for encoding in ("utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"):
        text = data.decode(encoding, errors="ignore")
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            return True
    return False


def _xml(package: zipfile.ZipFile, name: str) -> ElementTree.Element:
    data = package.read(name)
    if _declares_entities(data):
        raise OfficeError("unsupported", "the file declares XML entities, which Office files never need; refused "
                                         "for safety")
    return ElementTree.fromstring(data)


def check_package(data: bytes, kind: str) -> list[str]:
    """Refuse what cannot be read safely; return the warnings about parts that are present but not read."""
    label = KIND_LABELS[kind]
    if data.startswith(CFB_MAGIC):
        raise OfficeError("encrypted", "password protected, or the older .doc/.xls format, which is not accepted")
    if not data.startswith(ZIP_MAGIC):
        raise OfficeError("unsupported", f"not a {label}: the file is not an Office Open XML package")
    try:
        package = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError) as exc:
        raise OfficeError("corrupt", f"the file is damaged and cannot be opened ({type(exc).__name__})") from None
    with package:
        parts = package.infolist()
        if len(parts) > MAX_PARTS:
            raise OfficeError("corrupt", f"the file has more than {MAX_PARTS} parts")
        if any(p.flag_bits & 0x1 for p in parts):
            raise OfficeError("encrypted", "parts of the file are encrypted")
        total = sum(p.file_size for p in parts)
        if total > MAX_UNCOMPRESSED_BYTES or any(
                p.file_size > RATIO_CHECKED_ABOVE_BYTES and p.compress_size
                and p.file_size / p.compress_size > MAX_COMPRESSION_RATIO for p in parts):
            raise OfficeError("unsupported", "the file expands to far more data than it holds; refused for safety")
        names = [p.filename for p in parts]
        lowered = [n.lower() for n in names]
        if any(n.rsplit("/", 1)[-1] in ("vbaproject.bin", "vbaprojectsignature.bin") for n in lowered):
            raise OfficeError("unsupported", "the file contains macros (VBA). Macro-enabled files are not accepted, "
                                             "and nothing in them is run")
        if "[content_types].xml" not in lowered:
            raise OfficeError("corrupt", f"not a {label}: the package has no content types")
        try:
            types = _xml(package, names[lowered.index("[content_types].xml")])
        except ElementTree.ParseError:
            raise OfficeError("corrupt", "the file is damaged: its content types cannot be read") from None
        declared = {o.get("ContentType", "") for o in types.iter(CT + "Override")} | \
                   {d.get("ContentType", "") for d in types.iter(CT + "Default")}
        if any("macroenabled" in t.lower() for t in declared):
            raise OfficeError("unsupported", "the file is macro-enabled. Macro-enabled files are not accepted, and "
                                             "nothing in them is run")
        if MAIN_CONTENT_TYPES[kind] not in declared:
            other = next((KIND_LABELS[k] for k, t in MAIN_CONTENT_TYPES.items() if k != kind and t in declared), None)
            raise OfficeError("unsupported", f"the file's contents are an {other}, not a {label}" if other else
                              f"not a {label} (a template, or another kind of file)")
        for name, low in zip(names, lowered):
            if low.endswith((".xml", ".rels")):
                data = package.read(name)
                if _declares_entities(data):   # anywhere in the package, not only where read
                    raise OfficeError("unsupported", "the file declares XML entities, which Office files never need; "
                                                     "refused for safety")
    found = []
    if any(n.startswith("xl/externallinks/") for n in lowered):
        found.append("the workbook links to other workbooks; those links were not followed, so values that come "
                     "from them cannot be verified")
    if any(n == "xl/connections.xml" or n.startswith("xl/querytables/") for n in lowered):
        found.append("the workbook has data connections or queries; they were not run, so their values cannot be "
                     "verified")
    if any(n.startswith(("word/embeddings/", "xl/embeddings/", "word/activex/", "xl/activex/")) for n in lowered):
        found.append("the file contains embedded objects or controls; they were not opened, so anything in them is "
                     "not part of what was read")
    return found


def _main_part(package: zipfile.ZipFile, kind: str) -> str:
    types = _xml(package, "[Content_Types].xml")
    for override in types.iter(CT + "Override"):
        if override.get("ContentType") == MAIN_CONTENT_TYPES[kind]:
            return override.get("PartName", "").lstrip("/")
    raise OfficeError("corrupt", f"not a {KIND_LABELS[kind]}: its main part is missing")


# ------------------------------------------------------------------ Word


def _white_hex(value: str | None) -> bool:
    """RRGGBB white or nearly (every channel at least F0), as for a PDF (``intake._is_white``)."""
    if not value or not re.fullmatch(r"[0-9A-Fa-f]{6}", value):
        return False
    return all(int(value[i:i + 2], 16) >= 0xF0 for i in (0, 2, 4))


def _paints(shd: ElementTree.Element | None) -> bool:
    """Whether a w:shd paints a background that is not white. Any such background is presumed to
    make white text readable (white on a dark header row), so that text is not taken as hidden."""
    if shd is None:
        return False
    pattern = (shd.get(W + "val") or "clear").lower()
    if pattern in ("clear", "nil"):
        fill = (shd.get(W + "fill") or "auto").lower()
        return fill != "auto" and not _white_hex(fill)
    if pattern == "solid":
        color = (shd.get(W + "color") or "auto").lower()
        return color == "auto" or not _white_hex(color)
    return True                                         # a pattern over the fill


def _style(props: ElementTree.Element | None, tag: str) -> str | None:
    found = props.find(W + tag) if props is not None else None
    return found.get(W + "val") if found is not None else None


def _painting_styles(package: zipfile.ZipFile) -> set[str]:
    """Styles that paint a background somewhere (a table style's header row, a shaded paragraph)."""
    name = next((n for n in package.namelist() if n.lower() == "word/styles.xml"), None)
    if name is None:
        return set()
    return {style.get(W + "styleId", "") for style in _xml(package, name).iter(W + "style")
            if any(_paints(shd) for shd in style.iter(W + "shd"))}


def _shape_painted(shape: ElementTree.Element) -> bool:
    """Whether a drawing or VML shape holding a text box has a fill that is not white."""
    if shape.tag == W + "txbxContent":                  # the box's own text is not its fill
        return False
    if shape.tag in (A + "gradFill", A + "pattFill", A + "blipFill"):
        return True
    if shape.tag == A + "solidFill":
        rgb, scheme = shape.find(A + "srgbClr"), shape.find(A + "schemeClr")
        if (rgb is not None and not _white_hex(rgb.get("val"))) or (
                scheme is not None and scheme.get("val") not in ("bg1", "lt1")):
            return True
    fill = shape.get("fillcolor")                       # VML (older Word)
    if fill is not None and (shape.get("filled") or "t").lower() not in ("f", "false"):
        value = (fill.strip().lower().split() or [""])[0].lstrip("#")
        if value not in ("white", "fff") and not _white_hex(value):
            return True
    return any(_shape_painted(child) for child in shape)


def _on(props: ElementTree.Element | None, name: str) -> bool:
    """A Word on/off property (w:vanish, w:pageBreakBefore): present and not switched off."""
    found = props.find(W + name) if props is not None else None
    return found is not None and (found.get(W + "val") or "true").lower() not in ("0", "false", "off", "none")


def _choice(alternate: ElementTree.Element) -> list[ElementTree.Element]:
    """The one branch of an mc:AlternateContent that is read (its fallback repeats the same content)."""
    for tag in (MC + "Choice", MC + "Fallback"):
        found = alternate.find(tag)
        if found is not None:
            return [found]
    return []


def _clean(text: str) -> str:
    text = _CONTROL.sub("", text.replace("\t", "  ").replace(" ", " "))
    return re.sub(r" {3,}", "  ", text).strip()


def _text_boxes(element: ElementTree.Element) -> list[tuple[ElementTree.Element, bool]]:
    """The text boxes in a drawing, each with whether the drawing paints a background behind it."""
    boxes: list[tuple[ElementTree.Element, bool]] = []
    painted = _shape_painted(element)

    def walk(node: ElementTree.Element) -> None:
        if node.tag == W + "txbxContent":
            boxes.append((node, painted))
            return
        for child in (_choice(node) if node.tag == MC + "AlternateContent" else list(node)):
            walk(child)

    walk(element)
    return boxes


class _Word:
    """Reads one Word part (the body, a header or a footer) into pages of rows.

    ``painted`` holds the styles that paint a background; ``behind`` counts the painted
    backgrounds around the text being read (a shaded cell, table, paragraph or text box), so
    white text on them is readable and is not taken as hidden."""

    def __init__(self, painted: set[str] | None = None, behind: int = 0) -> None:
        self.pages: list[list[list[str]]] = [[]]
        self.hidden: list[tuple[int, str, str]] = []
        self.tracked = 0
        self.painted = painted or set()
        self.behind = behind

    def new_page(self) -> None:
        if self.pages[-1]:
            self.pages.append([])

    def row(self, cells: list[str]) -> None:
        if any(c for c in cells):
            self.pages[-1].append(cells)

    def blocks(self, parent) -> None:
        for child in parent:
            tag = child.tag
            if tag == W + "p":
                self.paragraph(child)
            elif tag == W + "tbl":
                self.table(child)
            elif tag in (W + "sdt",):
                content = child.find(W + "sdtContent")
                if content is not None:
                    self.blocks(content)
            elif tag == W + "customXml":
                self.blocks(child)
            elif tag in (W + "ins", W + "moveTo"):
                self.tracked += 1
                self.blocks(child)
            elif tag in (W + "del", W + "moveFrom"):
                self.tracked += 1
            elif tag == MC + "AlternateContent":
                for branch in _choice(child):
                    self.blocks(branch)

    def inline(self, parent, out: list, boxes: list) -> None:
        for child in parent:
            tag = child.tag
            if tag == W + "r":
                self.run(child, out, boxes)
            elif tag in (W + "hyperlink", W + "smartTag", W + "fldSimple", W + "customXml", W + "bdo", W + "dir"):
                self.inline(child, out, boxes)
            elif tag == W + "sdt":
                content = child.find(W + "sdtContent")
                if content is not None:
                    self.inline(content, out, boxes)
            elif tag in (W + "ins", W + "moveTo"):
                self.tracked += 1
                self.inline(child, out, boxes)
            elif tag in (W + "del", W + "moveFrom"):
                self.tracked += 1                       # deleted text is not shown, so it is not read
            elif tag == MC + "AlternateContent":
                for branch in _choice(child):
                    self.inline(branch, out, boxes)

    def run(self, run, out: list, boxes: list) -> None:
        props = run.find(W + "rPr")
        reason = None
        if _on(props, "vanish") or _on(props, "specVanish"):
            reason = "hidden text (Word's hidden formatting)"
        elif props is not None:
            color = props.find(W + "color")
            size = props.find(W + "sz")
            highlight = (_style(props, "highlight") or "none").lower()
            behind = (self.behind or _paints(props.find(W + "shd")) or highlight not in ("none", "white")
                      or _style(props, "rStyle") in self.painted)
            if color is not None and _white_hex(color.get(W + "val")) and not behind:
                reason = "white text on a light background"
            elif size is not None and (size.get(W + "val") or "").isdigit() and int(size.get(W + "val")) < 4:
                reason = f"font size {int(size.get(W + 'val')) / 2:.1f}pt"
        parts: list = []
        for child in run:
            tag = child.tag
            if tag == W + "t":
                parts.append(child.text or "")
            elif tag == W + "tab":
                parts.append("\t")
            elif tag in (W + "br", W + "cr"):
                parts.append(_PAGE if child.get(W + "type") == "page" else "\n")
            elif tag == W + "lastRenderedPageBreak":
                parts.append(_PAGE)
            elif tag == W + "noBreakHyphen":
                parts.append("-")
            elif tag in (W + "drawing", W + "pict", W + "object") or tag == MC + "AlternateContent":
                boxes.extend(_text_boxes(child))
            # w:delText, w:instrText (field codes), w:fldChar, references: not displayed text
        if reason:
            text = "".join(p for p in parts if p is not _PAGE).strip()
            if text:
                self.hidden.append((len(self.pages), text[:200], reason))
            return
        out.extend(parts)

    def paragraph(self, p) -> None:
        ppr = p.find(W + "pPr")
        if _on(ppr, "pageBreakBefore"):
            self.new_page()
        parts: list = []
        boxes: list = []
        shaded = ppr is not None and (_paints(ppr.find(W + "shd")) or _style(ppr, "pStyle") in self.painted)
        self.behind += shaded
        self.inline(p, parts, boxes)
        self.behind -= shaded
        line = ""
        for part in parts:
            if part is _PAGE:
                self.row([_clean(line)])
                line = ""
                self.new_page()
            elif part == "\n":
                self.row([_clean(line)])
                line = ""
            else:
                line += part
        self.row([_clean(line)])
        for box, filled in boxes:
            self.behind += filled
            self.blocks(box)
            self.behind -= filled

    def cell(self, cell) -> str:
        tcpr = cell.find(W + "tcPr")
        reader = _Word(self.painted, self.behind + (tcpr is not None and _paints(tcpr.find(W + "shd"))))
        reader.blocks(cell)
        self.hidden += [(len(self.pages), text, why) for _, text, why in reader.hidden]
        self.tracked += reader.tracked
        texts = [" ".join(c for c in row if c) for page in reader.pages for row in page]
        return " ".join(t for t in texts if t).strip()

    def table(self, table) -> None:
        tblpr = table.find(W + "tblPr")
        shaded = tblpr is not None and (_paints(tblpr.find(W + "shd")) or _style(tblpr, "tblStyle") in self.painted)
        self.behind += shaded
        for row in _table_rows(table):
            cells = [self.cell(c) for c in _row_cells(row)]
            self.row(cells if len(cells) > 1 else cells[:1])
        self.behind -= shaded


def _table_rows(table):
    for child in table:
        if child.tag == W + "tr":
            yield child
        elif child.tag in (W + "sdt", W + "customXml"):
            content = child.find(W + "sdtContent") if child.tag == W + "sdt" else child
            if content is not None:
                yield from _table_rows(content)


def _row_cells(row):
    for child in row:
        if child.tag == W + "tc":
            yield child
        elif child.tag in (W + "sdt", W + "customXml"):
            content = child.find(W + "sdtContent") if child.tag == W + "sdt" else child
            if content is not None:
                yield from _row_cells(content)


def read_docx(data: bytes) -> OfficeContent:
    content = OfficeContent()
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        root = _xml(package, _main_part(package, "docx"))
        body = root.find(W + "body")
        painted = _painting_styles(package)
        page_color = root.find(W + "background")             # a page colour other than white
        reader = _Word(painted, int(page_color is not None and not _white_hex(page_color.get(W + "color") or "FFFFFF")))
        if body is not None:
            reader.blocks(body)
        chunks = sum(1 for _ in root.iter(W + "altChunk"))       # HTML or RTF pasted in whole: not read
        extra: dict[str, list[list[str]]] = {"header": [], "footer": []}
        for name in sorted(package.namelist()):
            match = re.fullmatch(r"word/(header|footer)\d*\.xml", name)
            if not match:
                continue
            part = _Word(painted, reader.behind)
            part.blocks(_xml(package, name))
            content.hidden += [(1, text, f"{why} in a {match.group(1)}") for _, text, why in part.hidden]
            reader.tracked += part.tracked
            for row in (r for page in part.pages for r in page):
                if row not in extra[match.group(1)]:
                    extra[match.group(1)].append(row)
    pages = [page for page in reader.pages if page]
    renumber = {}
    kept = 0
    for index, page in enumerate(reader.pages, start=1):
        if page:
            kept += 1
        renumber[index] = max(kept, 1)
    if extra["header"] or extra["footer"]:
        if not pages:
            pages = [[]]
        pages[0] = extra["header"] + pages[0]
        pages[-1] = pages[-1] + extra["footer"]
    content.pages = pages
    content.hidden += [(renumber.get(page, 1), text, why) for page, text, why in reader.hidden]
    if reader.tracked:
        content.warnings.append(f"the document has {reader.tracked} tracked change(s) that were not accepted, so "
                                "which version is the invoice cannot be decided automatically")
    if chunks:
        content.warnings.append(f"{chunks} part(s) of the document are embedded in another format (altChunk) and "
                                "were not read")
    return content


# ------------------------------------------------------------------ Excel


def _number(value, number_format: str) -> str:
    """A number as Excel shows it under its number format (the common invoice formats)."""
    try:
        amount = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    except InvalidOperation:
        return str(value)
    section = (number_format or "General").split(";")[0]
    stripped = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", section)          # literal text, escapes, colours, locales
    percent = "%" in stripped
    if percent:
        amount *= 100
    if not re.search(r"[0#?]", stripped):                              # General: as stored, shortest form
        text = format(amount.normalize(), "f") if amount != amount.to_integral_value() else str(int(amount))
    else:
        decimals = len(m.group(1)) if (m := re.search(r"\.([0#?]+)", stripped)) else 0
        amount = amount.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
        text = f"{abs(amount):,.{decimals}f}" if "," in stripped else f"{abs(amount):.{decimals}f}"
        currency = "$" if "$" in section else ""
        text = f"{'-' if amount < 0 else ''}{currency}{text}"
    return text + ("%" if percent else "")


def _display(cell) -> str:
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return f"{value:%m/%d/%Y}" if value.time() == time(0) else f"{value:%m/%d/%Y %H:%M}"
    if isinstance(value, date):
        return f"{value:%m/%d/%Y}"
    if isinstance(value, (time, timedelta)):
        return str(value)
    if isinstance(value, (int, float, Decimal)):
        return _number(value, cell.number_format)
    return _clean(str(value).replace("\r\n", " ").replace("\n", " "))


def _excel_white(color) -> bool:
    """An openpyxl colour that is white or nearly: an RGB or indexed white, or the theme's "Background 1".

    openpyxl answers an attribute of the wrong kind with an error text, so the kind is read first."""
    kind = getattr(color, "type", None)
    if kind == "theme":
        return color.theme == 0 and (color.tint or 0) > -0.1          # white in every built-in theme
    if kind == "indexed":
        from openpyxl.styles.colors import COLOR_INDEX

        return isinstance(color.indexed, int) and 0 <= color.indexed < len(COLOR_INDEX) and \
            _white_hex(COLOR_INDEX[color.indexed][-6:])
    return kind == "rgb" and isinstance(color.rgb, str) and _white_hex(color.rgb[-6:])


def _hidden_by_format(value, number_format: str | None) -> bool:
    """Excel shows nothing for a value whose number-format section is empty (";;;" hides any cell)."""
    sections = (number_format or "").split(";")
    if len(sections) < 2:
        return False
    if isinstance(value, str):
        return len(sections) >= 4 and not sections[3].strip()
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return False
    index = 0 if value > 0 else (1 if value < 0 else 2)
    section = sections[index] if index < len(sections) else sections[0]
    return not re.sub(r"\[[^\]]*\]", "", section).strip()


def _concealed(cell) -> str | None:
    """Why a person reading the worksheet would not see this cell, or None."""
    if _hidden_by_format(cell.value, cell.number_format):
        return "hidden by its number format"
    font = cell.font
    size = getattr(font, "sz", None)
    if isinstance(size, (int, float)) and size < 2:
        return f"font size {size:g}pt"
    if _excel_white(getattr(font, "color", None)):
        fill = cell.fill
        # Any background that is not white is presumed to make white text readable (a dark header row).
        if fill is None or fill.fill_type in (None, "none") or (
                fill.fill_type == "solid" and _excel_white(getattr(fill, "fgColor", None))):
            return "white text"
    return None


def read_xlsx(data: bytes) -> OfficeContent:
    import openpyxl
    from openpyxl.utils import get_column_letter

    content = OfficeContent()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")                  # openpyxl notes extensions it does not read
        values = openpyxl.load_workbook(io.BytesIO(data), data_only=True, keep_vba=False, keep_links=False,
                                        rich_text=False)
        formulas = openpyxl.load_workbook(io.BytesIO(data), data_only=False, keep_vba=False, keep_links=False)
    unstored, errors = [], []
    for sheet in values.worksheets:
        cells = getattr(sheet, "_cells", {})
        if len(cells) > MAX_CELLS:
            raise OfficeError("too_large", f"worksheet {sheet.title!r} has more than {MAX_CELLS:,} cells; split the "
                                           "workbook")
        source = getattr(formulas[sheet.title], "_cells", {}) if sheet.title in formulas.sheetnames else {}
        hidden_rows = {r for r, dim in sheet.row_dimensions.items() if dim.hidden}
        hidden_columns: set[int] = set()
        for dim in sheet.column_dimensions.values():
            if dim.hidden and dim.min and dim.max:
                hidden_columns.update(range(dim.min, dim.max + 1))
        visible = sheet.sheet_state == "visible"
        page = len(content.pages) + 1
        rows: dict[int, dict[int, str]] = {}
        sheet_has_content = False
        for r, c in sorted(set(cells) | set(source)):
            reference = f"{sheet.title}!{get_column_letter(c)}{r}"
            cell, stored = cells.get((r, c)), source.get((r, c))
            if cell is None or cell.value is None:
                if stored is not None and stored.data_type == "f":
                    unstored.append(reference)          # a formula whose result was never stored
                continue
            if cell.data_type == "e" or (isinstance(cell.value, str) and cell.value.strip() in EXCEL_ERRORS):
                errors.append(f"{reference} {cell.value}")
            text = _display(cell)
            if not text:
                continue
            sheet_has_content = True
            if not visible:
                continue
            if r in hidden_rows or c in hidden_columns:
                where = "row" if r in hidden_rows else "column"
                content.hidden.append((page, text[:200], f"hidden {where}: {reference}"))
                continue
            why = _concealed(cell)
            if why == "hidden by its number format" and not isinstance(cell.value, (bool, str)) and cell.value == 0:
                continue                                    # a zero shown as a blank: an accounting convention
            if why:
                content.hidden.append((page, (text or str(cell.value))[:200], f"{why}: {reference}"))
                continue
            if c > MAX_COLUMNS:
                raise OfficeError("too_large", f"worksheet {sheet.title!r} uses more than {MAX_COLUMNS} columns")
            rows.setdefault(r, {})[c] = text
        if not visible:
            if sheet_has_content:
                content.hidden.append((1, f"worksheet {sheet.title!r}", "a hidden worksheet with content (not read)"))
            continue
        if rows:
            content.pages.append([[row.get(c, "") for c in range(1, max(row) + 1)] for _, row in sorted(rows.items())])
            content.labels.append(sheet.title)
            content.row_numbers.append(sorted(rows))
    if unstored:
        content.warnings.append(f"{len(unstored)} formula cell(s) have no stored result (e.g. {unstored[0]}), so "
                                "their values are not available")
    if errors:
        content.warnings.append(f"{len(errors)} cell(s) show a formula error (e.g. {errors[0]})")
    return content


# ------------------------------------------------------------------ text for the model and for grounding


def render_rows(rows: list[list[str]], positions: list[int] | None = None
                ) -> tuple[str, list[tuple[str, tuple[float, float, float, float]]]]:
    """A page's text and its lines with grid positions. A one-cell row spans the page; a cell keeps its column.

    ``positions`` places each row (a worksheet's row numbers), so rows that are apart in the
    workbook stay apart for label association; by default rows are consecutive."""
    texts, lines = [], []
    first_position = positions[0] if positions else 0
    for index, cells in enumerate(rows):
        y0 = ((positions[index] - first_position) if positions else index) * ROW_PITCH
        if len(cells) == 1:
            lines.append((cells[0], (0.0, y0, FULL_WIDTH, y0 + ROW_HEIGHT)))
            texts.append(cells[0])
            continue
        for column, cell in enumerate(cells):
            if cell:
                x0 = column * CELL_PITCH
                lines.append((cell, (x0, y0, x0 + CELL_WIDTH, y0 + ROW_HEIGHT)))
        first = next(i for i, cell in enumerate(cells) if cell)
        texts.append(" | ".join(cells[first:]))
    return "\n".join(texts), lines


def document_text(filename: str, kind: str, pages: list[str], labels: list[str]) -> str:
    """Exactly what the model is given: a header naming the file, then each page under its marker."""
    total = len(pages)
    out = [f"Document: {filename}", f"Format: {KIND_LABELS[kind]}, converted to text by the AP application"]
    for number, text in enumerate(pages, start=1):
        title = f': worksheet "{labels[number - 1]}"' if kind == "xlsx" and number <= len(labels) else ""
        out += [f"=== Page {number} of {total}{title} ===", text]
    return "\n".join(out) + "\n"


def read_office(data: bytes, kind: str) -> OfficeContent:
    """Check the package, then read it. Any failure is an ``OfficeError``; nothing else escapes."""
    try:
        found = check_package(data, kind)
        content = read_docx(data) if kind == "docx" else read_xlsx(data)
    except OfficeError:
        raise
    except Exception as exc:  # noqa: BLE001 - any parser or archive failure means unreadable
        raise OfficeError("corrupt", f"cannot be read as a {KIND_LABELS[kind]} ({type(exc).__name__})") from None
    content.warnings = found + content.warnings
    return content
