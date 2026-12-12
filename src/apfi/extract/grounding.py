"""Deterministic, page-aware grounding of extracted values against the document's text.

Every value the model reports as printed is looked up on the page it cites:
- **Amounts** are compared as exact Decimals with every amount printed on that
  page. "$12,450.00", "12450.00" and "12,450.00" all match; 12,450.01 does not.
- **Text** (identifiers, names, dates, quotes) is compared after harmless
  normalization: case, whitespace, line breaks and dash variants. A compact
  comparison with all whitespace removed covers values that the PDF text
  splits across lines.
- A value found only on a page other than the one cited is ``ambiguous``. It
  is not verified just because the same number appears somewhere else.
- **Key fields must also sit next to the right label** (``apfi.extract.labels``).
  A value printed only under another field's label fails ("wrong field"). A
  value with no recognizable label is marked ``unlabeled``.

Statuses:
- ``verified``: found on the cited page.
- ``missing``: reported as not printed.
- ``ambiguous``: found, but not on the cited page, or no page was cited.
- ``failed``: not found anywhere, or printed only as a different field.
- ``unverifiable``: the cited page has no usable text layer, or the value
  was reported illegible.

``derived`` values are produced by ``apfi.extract.arithmetic``, never here.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal

from apfi.extract.intake import IntakeDocument
from apfi.extract.labels import FIELD_FAMILIES, associate, family_key, label_printed
from apfi.extract.signals import TextSignal
from apfi.models.common import DocumentType
from apfi.models.extraction import ExtractedDocument, FieldStatus, PrintedValue
from apfi.money import MoneyError, parse_money_text

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—−"), "-")
AMOUNT_TOKEN = re.compile(r"\(?-?\$?\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,4})?\)?")


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_DASHES)
    return " ".join(text.split()).casefold()


def compact(text: str) -> str:
    return re.sub(r"\s+", "", normalize_text(text))


def alphanumeric(text: str) -> str:
    """Letters and digits only. Used for evidence QUOTES, never for values: a quote is context
    showing where a value was read, and labels print punctuation inconsistently
    ("Invoice No" vs "Invoice No."). Values are matched exactly, and identifiers only as a whole
    printed identifier (``find_identifier``)."""
    return re.sub(r"[^0-9a-z]+", "", normalize_text(text))


#: Characters that join the parts of one printed identifier ("MS-48213", "PO-2026-0412", "PO#4471").
_JOINERS = "-/._#"
#: A token printed one space before a value that may be the first part of the same identifier: a short
#: capitalized prefix ("INV 58302") or a run with digits ("4471 2210"). Label words are not.
_ID_PART = re.compile(r"^(?:[A-Z]{2,6}|[A-Z0-9]*[0-9][A-Z0-9]*)$")
_LABEL_WORDS = frozenset({"NO", "NBR", "NUM", "NUMBER", "REF", "ID"})


def layout_text(text: str) -> str:
    """Page text with Unicode normalized and dash variants unified; case and spacing kept, so that a value
    printed one space from more of an identifier can be told from one in its own column."""
    return unicodedata.normalize("NFKC", text).translate(_DASHES)


def _joined_part(text: str, start: int, end: int) -> str | None:
    """The longer identifier a match at text[start:end] may belong to, when it is printed one space from more
    of it on the same line ("INV 58302", "4471 2210", "TFS- 55120"); otherwise None."""
    line_start = text.rfind("\n", 0, start) + 1
    before = text[line_start:start]
    if before.endswith(" ") and not before.endswith("  "):
        previous = before[:-1].rsplit(" ", 1)[-1]
        if previous and ((_ID_PART.match(previous) and previous not in _LABEL_WORDS)
                         or (len(previous) > 1 and previous[-1] == "-" and previous[-2].isalnum())):
            return f"{previous} {text[start:end]}"
    line_end = text.find("\n", end)
    after = text[end: len(text) if line_end < 0 else line_end]
    if after.startswith(" ") and not after.startswith("  "):
        following = after[1:].split(" ", 1)[0]
        if following.isdigit():
            return f"{text[start:end]} {following}"
    if after.startswith("- ") and after[2:3].isalnum():
        return f"{text[start:end]}{after[:2]}{after[2:].split(' ', 1)[0]}"
    return None


def find_identifier(text: str, value: str) -> tuple[str | None, str]:
    """Whether ``value`` is printed in ``text`` as a whole identifier.

    Case, whitespace, line breaks and dash variants are ignored; every other character must match, and the
    match may not start or stop inside a longer printed identifier, so "48213", "MS-4821" and "S-48213"
    are not "MS-48213", even when it is broken after the hyphen ("MS-" at a line end). Returns ("whole", "")
    when printed as a whole identifier, ("part", context) when printed only one space from more of an
    identifier ("58302" in "INV 58302": it may be a truncation), and (None, "") when not printed at all.
    """
    chars = [c for c in layout_text(value) if not c.isspace()]
    if not chars:
        return None, ""
    joiner = re.escape(_JOINERS)
    # A hyphen at a line end continues the identifier on the next line; a period or slash there does not
    # (it ends an abbreviation such as "No." or a sentence).
    pattern = re.compile(rf"(?<![0-9A-Za-z])(?<![0-9A-Za-z][{joiner}])(?<![0-9A-Za-z]-\n)(?<![0-9A-Za-z]-\r\n)"
                         + r"\s*".join(map(re.escape, chars))
                         + rf"(?![0-9A-Za-z])(?![{joiner}][0-9A-Za-z])(?!-\r?\n[0-9A-Za-z])", re.IGNORECASE)
    part = None
    for match in pattern.finditer(text):
        joined = _joined_part(text, match.start(), match.end())
        if joined is None:
            return "whole", ""
        part = part or joined
    return ("part", part) if part else (None, "")


def _whole_number_in(needle: str, haystack: str) -> bool:
    """``needle`` occurs in ``haystack`` with no further digit run joined to either end, so "1,721.5" is not
    found in "1,721.52", nor "721.52" in "1,721.52"."""
    if not needle:
        return False
    start = haystack.find(needle)
    while start >= 0:
        end = start + len(needle)
        before, after = haystack[max(start - 2, 0):start], haystack[end:end + 2]
        joined_before = before[-1:].isdigit() or (before[-1:] in (",", ".") and before[:1].isdigit())
        joined_after = after[:1].isdigit() or (after[:1] in (",", ".") and after[1:2].isdigit())
        if not (joined_before or joined_after):
            return True
        start = haystack.find(needle, start + 1)
    return False


def parse_amount(text: str | None) -> Decimal | None:
    """Parse a printed amount ("$1,234.50", "(75.00)", "USD 10.00", "1,234.50 CR")."""
    if text is None:
        return None
    cleaned = re.sub(r"(?i)\b(usd|us\$)\b", "", text).replace("US$", "$").strip()
    credit = bool(re.search(r"(?i)\s*(cr|credit)$", cleaned))
    cleaned = re.sub(r"(?i)\s*(cr|credit)$", "", cleaned).strip()
    if cleaned.endswith("-") and not cleaned.startswith("-"):
        cleaned = "-" + cleaned[:-1]
    try:
        value = parse_money_text(cleaned)
    except MoneyError:
        return None
    return -abs(value) if credit else value


def page_amounts(text: str) -> set[Decimal]:
    """Every amount printed on a page, as exact absolute Decimals."""
    found: set[Decimal] = set()
    for token in AMOUNT_TOKEN.findall(text):
        value = parse_amount(token.strip())
        if value is not None:
            found.add(abs(value))
    return found


@dataclass(frozen=True)
class GroundingCheck:
    field: str
    kind: str                         # amount | text (identifiers are text, matched whole)
    value: str | None
    cited_page: int | None
    status: str                       # verified | missing | ambiguous | failed | unverifiable
    found_on_pages: tuple[int, ...]
    evidence_found: bool | None       # the model's verbatim quote is on the cited page
    critical: bool
    note: str = ""
    association: str | None = None    # confirmed | conflict | unlabeled (key fields only)
    labels_seen: tuple[str, ...] = ()


@dataclass
class GroundingReport:
    checks: list[GroundingCheck] = field(default_factory=list)
    signal_findings: list[str] = field(default_factory=list)   # disagreements with deterministic signals
    signal_kinds: tuple[str, ...] = ()                         # kinds the deterministic scanner found
    advisories: list[str] = field(default_factory=list)        # review notes; not extraction defects

    def by_status(self, status: str, *, critical_only: bool = False) -> list[GroundingCheck]:
        return [c for c in self.checks if c.status == status and (c.critical or not critical_only)]

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for check in self.checks:
            result[check.status] = result.get(check.status, 0) + 1
        return result

    def get(self, name: str) -> GroundingCheck | None:
        return next((c for c in self.checks if c.field == name), None)


class Grounder:
    def __init__(self, doc: IntakeDocument, min_chars_per_page: int,
                 extra_families: dict[str, frozenset[str]] | None = None) -> None:
        self.doc = doc
        self.min_chars = min_chars_per_page
        self.extra_families = extra_families or {}
        self._norm = [normalize_text(p.text) for p in doc.pages]
        self._compact = [compact(p.text) for p in doc.pages]
        self._alnum = [alphanumeric(p.text) for p in doc.pages]
        self._layout = [layout_text(p.text) for p in doc.pages]
        self._amounts = [page_amounts(p.text) for p in doc.pages]

    def _page_has_text(self, page: int) -> bool:
        return 1 <= page <= len(self.doc.pages) and self.doc.pages[page - 1].char_count >= self.min_chars

    def _text_on(self, page: int, value: str) -> bool:
        norm, comp = normalize_text(value), compact(value)
        if 0 < len(comp) <= 4:
            # A short value ("USD", "EUR") must be printed as a word of its own, never inside a longer one.
            return re.search(rf"(?<![0-9a-z]){re.escape(norm)}(?![0-9a-z])", self._norm[page - 1], re.I) is not None
        return bool(comp) and (norm in self._norm[page - 1] or comp in self._compact[page - 1])

    def _evidence_on(self, page: int, quote: str) -> bool:
        needle = alphanumeric(quote)
        return bool(needle) and needle in self._alnum[page - 1]

    def _amount_on(self, page: int, value: str) -> bool:
        parsed = parse_amount(value)
        if parsed is None:
            return self._text_on(page, value)
        # The printed-text fallback must not accept part of a longer number: "$1,721.5" is not "$1,721.52".
        return abs(parsed) in self._amounts[page - 1] or _whole_number_in(normalize_text(value), self._norm[page - 1])

    def check(self, name: str, value: str | None, page: int | None, *, kind: str, critical: bool,
              status: FieldStatus = FieldStatus.PRESENT, evidence: str | None = None,
              document_level: bool = False, identifier: bool = False) -> GroundingCheck:
        """``document_level``: the schema gives this value no page (e.g. a quoted instruction), so
        finding it anywhere in the text layer verifies it. ``identifier``: an invoice number or reference,
        which must be printed as a whole identifier, never as part of a longer one."""
        key = family_key(name) or ""
        accepted = FIELD_FAMILIES.get(key)
        if accepted is not None and key in self.extra_families:
            accepted = accepted | self.extra_families[key]
        if status == FieldStatus.ABSENT and value in (None, ""):
            note = ""
            if critical and accepted:
                labelled = label_printed(self.doc, accepted)
                if labelled:
                    note = f"reported absent, but a matching label is printed on page {labelled}"
            return GroundingCheck(name, kind, None, page, "missing", (), None, critical, note)
        if status == FieldStatus.ILLEGIBLE:
            return GroundingCheck(name, kind, value, page, "unverifiable", (), None, critical,
                                  "reported as illegible")
        if value in (None, ""):
            return GroundingCheck(name, kind, value, page, "failed", (), None, critical,
                                  f"status {status} but no value")
        if status == FieldStatus.ABSENT:
            return GroundingCheck(name, kind, value, page, "failed", (), None, critical,
                                  "a value was given for a field reported as absent")
        finder = self._amount_on if kind == "amount" else self._text_on
        pages_with_text = [p.page for p in self.doc.pages if self._page_has_text(p.page)]
        partial: dict[int, str] = {}
        if identifier:
            located = {p: find_identifier(self._layout[p - 1], value) for p in pages_with_text}
            found = tuple(p for p, (how, _) in located.items() if how == "whole")
            partial = {p: context for p, (how, context) in located.items() if how == "part"}
        else:
            found = tuple(p for p in pages_with_text if finder(p, value))
        evidence_found = None
        if evidence and page and self._page_has_text(page):
            evidence_found = self._evidence_on(page, evidence)
        if page is not None and not (1 <= page <= len(self.doc.pages)):
            return GroundingCheck(name, kind, value, page, "failed", found, evidence_found, critical,
                                  f"cited page {page} does not exist")
        if page is not None and not self._page_has_text(page):
            return GroundingCheck(name, kind, value, page, "unverifiable", found, evidence_found, critical,
                                  "cited page has no usable text layer")
        if page is not None and page in found:
            if not accepted:
                return GroundingCheck(name, kind, value, page, "verified", found, evidence_found, critical)
            assoc = associate(self.doc, page, value, kind, accepted, evidence, bool(evidence_found))
            if assoc.outcome == "conflict":
                return GroundingCheck(name, kind, value, page, "failed", found, evidence_found, critical,
                                      f"printed on page {page} only as {', '.join(assoc.labels)}, not as this field",
                                      "conflict", assoc.labels)
            return GroundingCheck(name, kind, value, page, "verified", found, evidence_found, critical,
                                  "" if assoc.outcome == "confirmed" else "no recognized label next to the value",
                                  assoc.outcome, assoc.labels)
        if partial and (page in partial or not found):
            where = page if page in partial else next(iter(partial))
            return GroundingCheck(name, kind, value, page, "ambiguous", tuple(partial), evidence_found, critical,
                                  f"printed on page {where} only as part of {partial[where]!r}, so it may not "
                                  "be the whole number")
        if found and page is None and document_level:
            return GroundingCheck(name, kind, value, page, "verified", found, evidence_found, critical,
                                  f"document-level value; printed on page(s) {', '.join(map(str, found))}")
        if found:
            where = "no page was cited" if page is None else f"not on cited page {page}"
            return GroundingCheck(name, kind, value, page, "ambiguous", found, evidence_found, critical,
                                  f"{where}; printed on page(s) {', '.join(map(str, found))}")
        if not pages_with_text:
            return GroundingCheck(name, kind, value, page, "unverifiable", (), evidence_found, critical,
                                  "document has no usable text layer")
        return GroundingCheck(name, kind, value, page, "failed", (), evidence_found, critical,
                              "not found in the text layer")

    def printed(self, name: str, pv: PrintedValue, *, kind: str, critical: bool = False,
                identifier: bool = False) -> GroundingCheck:
        return self.check(name, pv.value, pv.page, kind=kind, critical=critical, status=pv.status,
                          evidence=pv.evidence, identifier=identifier)


def critical_total_field(doc: ExtractedDocument) -> tuple[str, PrintedValue]:
    """The total that governs the document: a credit note's total credit, otherwise the invoice total."""
    if doc.credit is not None and doc.credit.total_credit.status != FieldStatus.ABSENT:
        return "credit.total_credit", doc.credit.total_credit
    return "totals.total", doc.totals.total


def verify_service_period(intake: IntakeDocument, doc: ExtractedDocument, *,
                          min_chars_per_page: int) -> GroundingCheck:
    """Is the reported service period printed on the page it cites?

    Not part of ``ground_document``: the service period never counts towards confidence. This only decides
    whether the period may be used as duplicate evidence.
    """
    return Grounder(intake, min_chars_per_page).printed("customer.service_period", doc.customer.service_period,
                                                        kind="text")


#: References that decide matching: a PO number, and the original invoice of a credit note.
CRITICAL_REFERENCE_KINDS = ("purchase_order", "original_invoice")


def ground_document(intake: IntakeDocument, doc: ExtractedDocument, signals: list[TextSignal],
                    *, min_chars_per_page: int,
                    reference_formats: dict[str, re.Pattern[str]] | None = None) -> GroundingReport:
    """Ground every reported value. ``reference_formats`` (kind -> compiled pattern) are the company's own
    reference formats; a reference whose printed format says another kind gets a review advisory."""
    # A credit note's governing total is printed as "Total Credit"; the model may also (correctly)
    # report it as the document total, so that label confirms the totals fields too.
    extra = ({"totals.total": frozenset({"total_credit"}), "totals.amount_due": frozenset({"total_credit"})}
             if doc.document_type == DocumentType.CREDIT_NOTE else None)
    g = Grounder(intake, min_chars_per_page, extra)
    report = GroundingReport()
    add = report.checks.append
    ident, totals = doc.identification, doc.totals
    total_name, _ = critical_total_field(doc)

    add(g.printed("identification.document_number", ident.document_number, kind="text", critical=True,
                  identifier=True))
    add(g.printed("identification.document_date", ident.document_date, kind="text", critical=True))
    add(g.printed("vendor.name", doc.vendor.name, kind="text", critical=True))
    add(g.printed("vendor.tax_id", doc.vendor.tax_id, kind="text", identifier=True))
    add(g.printed("identification.due_date", ident.due_date, kind="text"))
    add(g.printed("identification.replaces_document_number", ident.replaces_document_number, kind="text",
                  identifier=True))
    add(g.printed("identification.terms", ident.terms, kind="text"))
    add(g.printed("customer.bill_to_name", doc.customer.bill_to_name, kind="text"))
    add(g.printed("customer.cost_center_or_department", doc.customer.cost_center_or_department, kind="text"))
    for i, ref in enumerate(doc.customer.references):
        add(g.printed(f"customer.references[{i}].{ref.kind.value}", ref.value, kind="text",
                      critical=ref.kind.value in CRITICAL_REFERENCE_KINDS, identifier=True))
        # The kind is a classification, not a printed fact: many vendors label the field only
        # "Your Ref". Where the printed format itself identifies the kind, note any disagreement.
        if ref.value.value and reference_formats:
            formats = {kind for kind, pattern in reference_formats.items() if pattern.search(ref.value.value.upper())}
            if formats and ref.kind.value not in formats:
                report.advisories.append(
                    f"customer.references[{i}]: value {ref.value.value!r} has the printed format of "
                    f"{'/'.join(sorted(formats))}, reported as {ref.kind.value!r} "
                    f"(label as printed: {ref.label_as_printed!r})")
    for name in ("subtotal", "discount_amount", "tax_amount", "freight_or_delivery", "total", "amount_due"):
        field_name = f"totals.{name}"
        add(g.printed(field_name, getattr(totals, name), kind="amount", critical=field_name == total_name))
    add(g.printed("totals.tax_rate", totals.tax_rate, kind="text"))
    add(g.printed("totals.currency", totals.currency, kind="text"))
    for i, charge in enumerate(totals.other_charges):
        add(g.printed(f"totals.other_charges[{i}]", charge.amount, kind="amount"))
    for i, line in enumerate(doc.line_items):
        for column in ("amount", "quantity", "unit_price"):
            value = getattr(line, column)
            if value is not None:
                add(g.check(f"line_items[{i}].{column}", value, line.page, kind="amount", critical=False,
                            evidence=line.evidence if column == "amount" else None))
    if doc.credit is not None:
        for i, pv in enumerate(doc.credit.original_invoice_numbers):
            add(g.printed(f"credit.original_invoice_numbers[{i}]", pv, kind="text", critical=True,
                          identifier=True))
        add(g.printed("credit.original_po_reference", doc.credit.original_po_reference, kind="text",
                      identifier=True))
        for name in ("credit_subtotal", "credited_tax", "total_credit"):
            add(g.printed(f"credit.{name}", getattr(doc.credit, name), kind="amount",
                          critical=f"credit.{name}" == total_name))
    for i, req in enumerate(doc.vendor.payment_change_requests):
        add(g.check(f"vendor.payment_change_requests[{i}]", req.text, req.page, kind="text", critical=True))
    for i, text in enumerate(doc.embedded_instructions):
        add(g.check(f"embedded_instructions[{i}]", text, None, kind="text", critical=False, document_level=True))

    # Cross-check the model against the deterministic text signals.
    kinds = {s.kind for s in signals}
    report.signal_kinds = tuple(sorted(kinds))
    if "payment_change" in kinds and not doc.vendor.payment_change_requests:
        report.signal_findings.append("payment-change language is printed but the extraction reports no request")
    if "embedded_instruction" in kinds and not doc.embedded_instructions:
        report.signal_findings.append("instruction-like text is printed but the extraction reports none")
    return report
