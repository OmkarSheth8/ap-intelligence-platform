"""Label association: is a critical value printed next to a label for THAT field?

Finding a value on the cited page is not enough: "$1,594.00" may be printed on
the page as the subtotal while the model reported it as the total. For key
fields, every place the value is printed on the cited page is inspected, as
well as the model's evidence quote when that quote is verified on the page.
The label printed immediately before the value is classified into a label
family by generic accounting vocabulary. Nothing here is vendor-specific.

Where the label is read:
- **Same row:** text to the left of the value on the same printed row. The
  row is the PDF text lines whose vertical centres lie within 3 pt. The label
  is cut at the previous amount-with-cents or date, so in
  "Subtotal $1,594.00 Tax $127.52" the label of $127.52 is "Tax".
- **Line above:** when nothing but the value starts its row, the nearest
  overlapping line above it, for stacked layouts ("TOTAL" over "$9,876.50").

Outcomes:
- ``confirmed``: at least one occurrence carries a label of the field's family.
- ``conflict``: every labelled occurrence carries another field's label. The
  value is then treated as failed grounding (wrong field).
- ``unlabeled``: no recognizable label. A critical field then needs a glance
  (MEDIUM), because the vocabulary cannot cover every vendor's wording.

Families are matched case-insensitively. When several match, the one ending
closest to the value wins; ties go to the more specific family (earlier in
``FAMILIES``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from apfi.extract.intake import IntakeDocument, TextLine

_F = re.IGNORECASE
FAMILIES: list[tuple[str, re.Pattern[str]]] = [(name, re.compile(pattern, _F)) for name, pattern in [
    ("original_invoice", r"\b(original|orig\.?|replaces|replacing|supersedes|corrects)\b(\s+(invoice|inv|bill)\b)?"
                         r"(\s*(no\.?|number|#))?|\bappl(y|ies|ied)\s+to\s+(invoice|inv)\b"),
    ("due_date", r"\b(due\s+date|date\s+due|due\s+by|due\s+on|payment\s+due\s+date)\b"),
    ("other_date", r"\b(order|ship(ped|ping)?|delivery|delivered|through|thru|service|effective|start|end|po)\s+"
                   r"date\b|(?<!this )(?<!current )\b(billing\s+|service\s+)?period(\s+(from|to|ending|end))?\b|"
                   r"\bthrough\b|\b(delivered|shipped|received)\b|\bas\s+of\b"),
    ("total_credit", r"\btotal\s+credit\b|\bcredit\s+(total|amount)\b|\bamount\s+credited\b"),
    ("subtotal", r"\bsub[\s-]?total\b"),
    ("discount", r"\b(early[\s-]payment\s+|volume\s+|trade\s+|prompt[\s-]payment\s+)?discount\b|\bless\s+discount\b"),
    ("tax_id", r"\b(tax\s+(id|identification|reg(istration)?)(\s*(no\.?|number|#))?|fein|ein|tin|vat\s+(no\.?|number|reg))\b"),
    ("tax", r"\b(sales\s+|use\s+)?tax(es)?\b|\bvat\b|\bgst\b|\bhst\b"),
    ("freight", r"\b(freight|shipping|delivery|handling)\b"),
    ("total", r"(?<!sub )(?<!sub-)\b(grand\s+|invoice\s+)?total(\s+(due|amount))?\b|\b(amount|balance)\s+due\b|"
              r"\bpay\s+this\s+amount\b"),
    ("purchase_order", r"\bp\.?\s?o\.?(\s*(no\.?|number|#))?(?![a-z])|\bpurchase\s+order\b"),
    ("contract", r"\b(contract|agreement|engagement(\s+letter)?|statement\s+of\s+work|sow|master\s+services)\s*"
                 r"(no\.?|number|#|ref(erence)?)?"),
    ("document_number", r"\b(invoice|inv|bill|credit\s+memo|credit\s+note|memo|document|doc|"
                        r"statement)\b(\s*(no\.?|number|num|#|id))?"),
    ("date", r"\bdated?\b"),
    # A generic "this is the reference you gave us" label. It confirms that a value is a cited
    # reference; which kind it is comes from the printed value itself, matched as a whole identifier.
    ("customer_reference", r"\b(customer|cust\.?|your|our|client|account)\s+(ref(erence)?|no\.?|number|#|order)\b|"
                           r"\bref(erence)?\s*(no\.?|number|#)?\s*:|\bjob\s*(no\.?|number|#)\b"),
    # Labels that identify a value as belonging to some other document, so an identity field
    # claiming such a value is a wrong-field association.
    ("quote", r"\bquot(e|ation)\b|\bestimate\s*(no\.?|number|#)?\b|\bproposal\b"),
    ("ticket", r"\btickets?\b|\bdelivery\s+ticket\b|\bpacking\s+slip\b|\bbol\b|\bbill\s+of\s+lading\b"),
]]

# A date label inside these families belongs to another document, not to this one.
_DATE_FAMILIES = frozenset({"date", "due_date", "other_date"})
_RETARGETING_FAMILIES = ("original_invoice", "quote", "ticket")
_ORDER = {name: i for i, (name, _) in enumerate(FAMILIES)}

# Which label families confirm which extracted field.
FIELD_FAMILIES: dict[str, frozenset[str]] = {
    "identification.document_number": frozenset({"document_number"}),
    "identification.document_date": frozenset({"date"}),
    "identification.due_date": frozenset({"due_date"}),
    "identification.replaces_document_number": frozenset({"original_invoice"}),
    "vendor.tax_id": frozenset({"tax_id"}),
    "totals.subtotal": frozenset({"subtotal"}),
    "totals.discount_amount": frozenset({"discount"}),
    "totals.tax_amount": frozenset({"tax"}),
    "totals.freight_or_delivery": frozenset({"freight"}),
    "totals.total": frozenset({"total"}),
    "totals.amount_due": frozenset({"total"}),
    "credit.credit_subtotal": frozenset({"subtotal"}),
    "credit.credited_tax": frozenset({"tax"}),
    "credit.total_credit": frozenset({"total_credit", "total"}),
    "credit.original_invoice_numbers": frozenset({"original_invoice", "customer_reference"}),
    "credit.original_po_reference": frozenset({"purchase_order", "customer_reference"}),
    "reference.purchase_order": frozenset({"purchase_order", "customer_reference"}),
    "reference.contract_or_agreement": frozenset({"contract", "customer_reference"}),
}

_STRONG_TOKEN = re.compile(r"\(?-?\$?\s?\d[\d,]*\.\d{2}\)?|\b\d{1,2}/\d{1,2}/\d{2,4}\b")
_ROW_TOLERANCE = 3.0


def family_key(field: str) -> str | None:
    """Map a grounding field name to its FIELD_FAMILIES key (indexes and kinds removed)."""
    if field in FIELD_FAMILIES:
        return field
    match = re.fullmatch(r"customer\.references\[\d+\]\.(purchase_order|contract_or_agreement)", field)
    if match:
        return f"reference.{match.group(1)}"
    if re.fullmatch(r"credit\.original_invoice_numbers\[\d+\]", field):
        return "credit.original_invoice_numbers"
    return None


def classify(context: str) -> str | None:
    """The label family printed closest to the end of ``context``.

    A date whose context also names another document ("original invoice
    MS-40311 dated 09/09/2026", "quote Q-5512 dated ...") is that document's
    date, so the naming family wins over the bare date label.
    """
    best: tuple[tuple[int, int], str] | None = None
    matched: set[str] = set()
    for name, pattern in FAMILIES:
        for match in pattern.finditer(context):
            matched.add(name)
            key = (match.end(), -_ORDER[name])
            if best is None or key > best[0]:
                best = (key, name)
    if best is None:
        return None
    if best[1] in _DATE_FAMILIES:
        for name in _RETARGETING_FAMILIES:
            if name in matched:
                return name
    return best[1]


_RANGE_CONNECTOR = re.compile(r"^\s*(to|through|thru|until|and|-|–)\s*$", re.IGNORECASE)


def _label_before(prefix: str) -> str:
    """Text between the previous amount/date and the value. In a range such as
    "Period: 08/03/2026 to 08/28/2026" the second value inherits the range's label."""
    tokens = list(_STRONG_TOKEN.finditer(prefix))
    while tokens and _RANGE_CONNECTOR.match(prefix[tokens[-1].end():]):
        prefix = prefix[:tokens[-1].start()]
        tokens.pop()
    last = tokens[-1] if tokens else None
    return (prefix[last.end():] if last else prefix)[-60:]


@dataclass(frozen=True)
class _Row:
    text: str
    bbox: tuple[float, float, float, float]


def _rows(lines: tuple[TextLine, ...]) -> list[_Row]:
    ordered = sorted(lines, key=lambda line: ((line.bbox[1] + line.bbox[3]) / 2, line.bbox[0]))
    groups: list[list[TextLine]] = []
    for line in ordered:
        centre = (line.bbox[1] + line.bbox[3]) / 2
        if groups and abs(centre - (groups[-1][0].bbox[1] + groups[-1][0].bbox[3]) / 2) <= _ROW_TOLERANCE:
            groups[-1].append(line)
        else:
            groups.append([line])
    rows = []
    for group in groups:
        group.sort(key=lambda line: line.bbox[0])
        rows.append(_Row("  ".join(line.text for line in group),
                         (min(g.bbox[0] for g in group), min(g.bbox[1] for g in group),
                          max(g.bbox[2] for g in group), max(g.bbox[3] for g in group))))
    return rows


def _occurrences(text: str, value: str, kind: str, parse_amount, normalize) -> list[int]:
    """Start offsets of ``value`` in ``text`` (amounts by exact Decimal; text on token boundaries)."""
    from apfi.extract.grounding import AMOUNT_TOKEN

    if kind == "amount":
        target = parse_amount(value)
        if target is None:
            return []
        return [m.start() for m in AMOUNT_TOKEN.finditer(text)
                if (parsed := parse_amount(m.group(0).strip())) is not None and abs(parsed) == abs(target)]
    needle = normalize(value)
    if not needle:
        return []
    pattern = re.compile(r"(?<![0-9a-z])" + re.escape(needle) + r"(?![0-9a-z])")
    return [m.start() for m in pattern.finditer(normalize(text))]


@dataclass(frozen=True)
class Association:
    outcome: str                  # confirmed | conflict | unlabeled
    labels: tuple[str, ...]       # label families seen next to the value


def _label_text(rows: list[_Row], index: int, prefix: str) -> str:
    """The label of a value on ``rows[index]`` whose row text before it is ``prefix``: the text since the previous
    amount or date on the row or, when nothing but the value starts its row and that names no label, the nearest
    overlapping line above it (stacked layouts)."""
    label = _label_before(prefix)
    if classify(label) is None and not re.search(r"[A-Za-z]", prefix):
        row = rows[index]
        above = [r for r in rows[:index]
                 if 0 < row.bbox[1] - r.bbox[3] <= 1.5 * max(row.bbox[3] - row.bbox[1], 1.0)
                 and r.bbox[0] < row.bbox[2] and r.bbox[2] > row.bbox[0]]
        if above:
            return _label_before(above[-1].text)
    return label


def associate(intake: IntakeDocument, page: int, value: str, kind: str, accepted: frozenset[str],
              evidence: str | None, evidence_on_page: bool) -> Association:
    from apfi.extract.grounding import normalize_text, parse_amount

    seen: list[str | None] = []
    rows = _rows(intake.pages[page - 1].lines)
    for index, row in enumerate(rows):
        text = row.text if kind == "amount" else normalize_text(row.text)
        for start in _occurrences(row.text, value, kind, parse_amount, normalize_text):
            seen.append(classify(_label_text(rows, index, text[:start])))
    if evidence and evidence_on_page:
        text = evidence if kind == "amount" else normalize_text(evidence)
        for start in _occurrences(evidence, value, kind, parse_amount, normalize_text):
            seen.append(classify(_label_before(text[:start])))
    labels = tuple(dict.fromkeys(f for f in seen if f))
    if any(f in accepted for f in labels):
        return Association("confirmed", labels)
    if labels:
        return Association("conflict", labels)
    return Association("unlabeled", ())


def label_printed(intake: IntakeDocument, accepted: frozenset[str]) -> int | None:
    """First page whose text carries a label of one of ``accepted`` families followed by a value."""
    for page in intake.pages:
        for row in _rows(page.lines):
            for name, pattern in FAMILIES:
                if name in accepted:
                    for match in pattern.finditer(row.text):
                        if classify(row.text[:match.end()]) == name and re.search(r"\d", row.text[match.end():]):
                            return page.page
    return None


# ------------------------------------------------- an amount due that stands in for the total

#: Label families that print a document's total or the payment it asks for.
TOTAL_FAMILIES = frozenset({"total"})
#: The word "total" itself ("TOTAL DUE", "Invoice Total"), not "subtotal". The "total" family also covers
#: "Amount Due" and "Balance Due", which name what is owed, not what the invoice totals.
_TOTAL_WORD = re.compile(r"(?<!sub )(?<!sub-)\btotal\b", _F)
#: Printed wording that can make what is still owed differ from what an invoice totals: a payment, deposit or
#: prepayment already received, a credit or discount applied, retainage withheld, or an earlier balance
#: carried in. Deliberately broad: a false match only keeps an invoice in review.
ADJUSTMENTS = re.compile(
    r"\bpaid\b|\bpayments?\s+(received|applied|made|credited)\b|\b(down|advance|partial|progress)\s+payments?\b|"
    r"\bdeposits?\b|\bprepa(id|yments?)\b|\bpre-paid\b|"
    r"\bcredits?\s+(applied|memo|note|issued|balance)\b|\b(applied|less)\s+credits?\b|\bdiscounts?\b|"
    r"\bretain(age|ed)\b|\bretention\b|\bholdback\b|"
    r"\bprevious(ly)?\s+(paid|payments?|balance|billed|billings?|invoiced)\b|"
    r"\bbalance\s+(forward|brought\s+forward|carried\s+forward)\b|\b(opening|open|prior)\s+balance\b|"
    r"\bunapplied\b|\bwrite-?\s?offs?\b|\badjust(ment|ments|ed)\b|\brefund(s|ed)?\b|\bon\s+account\b|\bless\s*:", _F)
_MONEY = re.compile(r"\(?-?\$?\s?\d[\d,]*\.\d{2}\)?")


def names_a_total(label: str) -> bool:
    """True for a label of the total family that says "total" ("TOTAL DUE"), not only "Amount Due"."""
    return classify(label) == "total" and bool(_TOTAL_WORD.search(label))


def value_labels(intake: IntakeDocument, page: int, value: str) -> list[str]:
    """The label printed with each occurrence of the amount ``value`` on ``page``, read as ``associate`` reads it."""
    from apfi.extract.grounding import normalize_text, parse_amount

    rows = _rows(intake.pages[page - 1].lines)
    return [" ".join(_label_text(rows, index, row.text[:start]).split())
            for index, row in enumerate(rows)
            for start in _occurrences(row.text, value, "amount", parse_amount, normalize_text)]


def labelled_amounts(intake: IntakeDocument, families: frozenset[str]) -> list[tuple[int, str, str]]:
    """(page, label, amount as printed) for every amount with cents printed next to a label of ``families``."""
    found = []
    for page in intake.pages:
        rows = _rows(page.lines)
        for index, row in enumerate(rows):
            for match in _MONEY.finditer(row.text):
                label = _label_text(rows, index, row.text[:match.start()])
                if classify(label) in families:
                    found.append((page.page, " ".join(label.split()), match.group(0).strip()))
    return found


def adjustments_printed(intake: IntakeDocument) -> list[tuple[int, str]]:
    """(page, wording) for every adjustment printed anywhere in the document (``ADJUSTMENTS``)."""
    return [(page.page, match.group(0)) for page in intake.pages
            for match in ADJUSTMENTS.finditer(" ".join(page.text.split()))]
