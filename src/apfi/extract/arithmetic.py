"""Deterministic Decimal checks of printed financial relationships.

Printed values are never corrected. Each check reports:
- the printed value;
- the value computed from other printed values (always labelled ``derived``);
- the difference and a status:
  - ``pass``: the relationship holds;
  - ``fail``: it does not; the discrepancy is flagged for review;
  - ``insufficient_data``: an input was not printed or could not be parsed;
  - ``not_applicable``: the relationship does not apply to this document.
- the extracted fields it relies on (``fields``), so the confidence step can
  tell an extraction error (an input failed grounding) from a genuine
  inconsistency printed on the document (every input verified as printed).

Tolerances (settings ``extraction.arithmetic``):
- ``line_extension_tolerance``: quantity x unit price may differ from the
  printed line amount by at most this much after rounding to the cent. This
  covers unit prices printed with fewer decimals than the vendor used. Signs
  are compared by magnitude, because returns and credits print negative
  amounts against positive quantities and prices.
- ``percentage_tolerance``: the allowance for rate x base checks (tax), after
  rounding to the cent.
- Every sum and difference must match exactly (tolerance 0.00).

When the printed subtotal already includes a charge that is also reported
separately (a delivery line that the model also copied into the
freight/charges fields), the total check accepts the formula without
double-counting it and says so in its note.

No PO balance, tax-rate policy, duplicate or eligibility decision is made
here: those are controls (``apfi.controls``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from apfi.extract.grounding import parse_amount
from apfi.models.common import DocumentType
from apfi.models.extraction import ExtractedDocument, LineCategory, PrintedValue
from apfi.money import quantize_cents

ZERO = Decimal("0")
EXACT = Decimal("0.00")
CHARGE_CATEGORIES = (LineCategory.FREIGHT, LineCategory.DELIVERY, LineCategory.FEE, LineCategory.OTHER)


@dataclass(frozen=True)
class ArithmeticCheck:
    name: str
    formula: str
    printed: str | None
    derived: str | None         # computed by this module from other printed values
    difference: str | None
    tolerance: str
    status: str                 # pass | fail | insufficient_data | not_applicable
    note: str = ""
    fields: tuple[str, ...] = ()   # grounding field names the check depends on


@dataclass
class ArithmeticReport:
    checks: list[ArithmeticCheck] = field(default_factory=list)
    # An invoice reported without a total: do the printed subtotal, tax and charges add up to its amount due?
    # Not one of ``checks``: it tests a reading, not a relationship the document prints, and a deposit makes it
    # fail legitimately. The confidence step uses it only to decide whether the amount due may stand in for
    # the total.
    amount_due_reconciliation: ArithmeticCheck | None = None

    def failed(self) -> list[ArithmeticCheck]:
        return [c for c in self.checks if c.status == "fail"]

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for check in self.checks:
            result[check.status] = result.get(check.status, 0) + 1
        return result


def _pv(pv: PrintedValue | None) -> Decimal | None:
    return None if pv is None else parse_amount(pv.value)


def _percent(text: str | None) -> Decimal | None:
    """A printed rate as a fraction: "7.25%" -> 0.0725, "0.5%" -> 0.005. Without a percent sign, a value
    above 1 is read as a percentage ("7.25") and one at or below 1 as a fraction ("0.0725")."""
    if not text:
        return None
    has_percent = "%" in text
    cleaned = text.replace("%", "").strip()
    try:
        value = Decimal(cleaned)
    except Exception:  # noqa: BLE001
        return None
    if not value.is_finite() or value < 0:
        return None
    return value / 100 if has_percent or value > 1 else value


def _compare(name: str, formula: str, printed: Decimal | None, derived: Decimal | None,
             tolerance: Decimal = EXACT, *, absolute: bool = False, note: str = "",
             fields: tuple[str, ...] = ()) -> ArithmeticCheck:
    if printed is None or derived is None:
        missing = "printed value" if printed is None else "inputs"
        return ArithmeticCheck(name, formula, None if printed is None else str(printed),
                               None if derived is None else str(derived), None, str(tolerance),
                               "insufficient_data", note or f"{missing} not printed or not parseable", fields)
    a, b = (abs(printed), abs(derived)) if absolute else (printed, derived)
    diff = a - b
    status = "pass" if abs(diff) <= tolerance else "fail"
    return ArithmeticCheck(name, formula, str(printed), str(derived), str(diff), str(tolerance), status, note, fields)


def _sum(values: list[Decimal | None]) -> Decimal | None:
    if not values or any(v is None for v in values):
        return None
    return sum(values, ZERO)


def _line_checks(doc: ExtractedDocument, report: ArithmeticReport, line_tolerance: Decimal) -> list[int] | None:
    """Line extensions and line sum. Returns the line indexes in the basis that matched the subtotal."""
    add = report.checks.append
    for i, line in enumerate(doc.line_items):
        qty, price, amount = (parse_amount(line.quantity), parse_amount(line.unit_price), parse_amount(line.amount))
        if qty is None or price is None:
            continue
        add(_compare(f"line_items[{i}] extension", "quantity x unit_price (by magnitude)", amount,
                     quantize_cents(qty * price), line_tolerance, absolute=True,
                     fields=(f"line_items[{i}].amount", f"line_items[{i}].quantity", f"line_items[{i}].unit_price")))

    totals = doc.totals
    subtotal, total = _pv(totals.subtotal), _pv(totals.total)
    indexed = [(i, line.category, parse_amount(line.amount)) for i, line in enumerate(doc.line_items)
               if line.amount is not None]
    if not indexed:
        return None
    bases = {
        "all lines": [i for i, _, _ in indexed],
        "lines excluding tax": [i for i, c, _ in indexed if c != LineCategory.TAX],
        "lines excluding tax and discounts": [i for i, c, _ in indexed
                                              if c not in (LineCategory.TAX, LineCategory.DISCOUNT)],
        "lines excluding tax, freight and delivery": [
            i for i, c, _ in indexed if c not in (LineCategory.TAX, LineCategory.FREIGHT, LineCategory.DELIVERY)],
    }
    amount_of = {i: a for i, _, a in indexed}
    sums = {label: _sum([amount_of[i] for i in idx]) for label, idx in bases.items() if idx}
    line_fields = tuple(f"line_items[{i}].amount" for i, _, _ in indexed)
    target, target_name = (subtotal, "totals.subtotal") if subtotal is not None else (total, "totals.total")
    if target is None:
        return None
    match = next((label for label, s in sums.items() if s is not None and abs(s) == abs(target)), None)
    label = match or ("lines excluding tax" if subtotal is not None else "all lines")
    name = "line sum = subtotal" if subtotal is not None else "line sum = total (no subtotal printed)"
    add(_compare(name, f"sum({label})", target, sums.get(label), absolute=True,
                 note=f"basis: {match}" if match else "no line basis equals the printed value",
                 fields=line_fields + (target_name,)))
    return bases[match] if match and subtotal is not None else None


def _reconcile(doc: ExtractedDocument, subtotal_basis: list[int] | None, name: str, target: Decimal,
               target_field: str) -> ArithmeticCheck:
    """Printed subtotal - discount + tax + freight + other charges against ``target``: the printed total or, for
    an invoice reported without one, its amount due. The subtotal must be printed. A totals-area discount is
    subtracted by magnitude, however its sign is printed."""
    totals = doc.totals
    subtotal, tax, freight = _pv(totals.subtotal), _pv(totals.tax_amount), _pv(totals.freight_or_delivery)
    discount = _pv(totals.discount_amount)
    charges = [("totals.freight_or_delivery", freight)] if freight is not None else []
    charges += [(f"totals.other_charges[{i}]", _pv(c.amount)) for i, c in enumerate(totals.other_charges)]
    fields = (target_field, "totals.subtotal") + (("totals.tax_amount",) if tax is not None else ()) \
        + (("totals.discount_amount",) if discount is not None else ()) + tuple(n for n, _ in charges)
    if any(v is None for _, v in charges):
        return _compare(name, "subtotal - discount + tax + charges", target, None, fields=fields)
    base = subtotal - abs(discount or ZERO) + (tax or ZERO)
    derived = base + sum((v for _, v in charges), ZERO)
    check = _compare(name, "subtotal - discount + tax + freight + other charges", target, derived,
                     absolute=target < 0 or subtotal < 0, fields=fields)
    if check.status == "fail" and charges and subtotal_basis:
        # A charge already inside the subtotal (it is one of the summed lines) is not added twice.
        in_lines = [parse_amount(doc.line_items[i].amount) for i in subtotal_basis
                    if doc.line_items[i].category in CHARGE_CATEGORIES]
        remaining = list(in_lines)
        extra = ZERO
        for _, v in charges:
            if v in remaining:
                remaining.remove(v)
            else:
                extra += v
        alt = _compare(name, "subtotal + tax + charges not already in subtotal", target, base + extra,
                       absolute=target < 0 or subtotal < 0,
                       note="a charge reported separately is already one of the subtotal's lines", fields=fields)
        if alt.status == "pass":
            check = alt
    return check


#: Line categories that are taxable goods when a document prints a tax rate without saying what it applies to.
TAXABLE_GOODS = (LineCategory.PRODUCT, LineCategory.EQUIPMENT)


def _tax_check(doc: ExtractedDocument, subtotal_basis: list[int] | None,
               tolerance: Decimal) -> ArithmeticCheck | None:
    """Printed tax rate x taxable base = printed tax amount, within ``tolerance`` after rounding to the cent.

    The taxable base is not always printed, so the plausible bases are tried in a fixed order and the one that
    reconciles is named: subtotal less discount, subtotal, then the taxable goods lines only (services are
    commonly exempt). None of them reconciling is a failure. Without a printed rate and tax there is nothing
    to check (the tax policy control decides whether tax was required).
    """
    totals = doc.totals
    rate, tax = _percent(totals.tax_rate.value), _pv(totals.tax_amount)
    if rate is None or tax is None:
        return None
    subtotal, discount = _pv(totals.subtotal), _pv(totals.discount_amount)
    fields = ("totals.tax_amount", "totals.tax_rate", "totals.subtotal")
    bases: list[tuple[str, Decimal]] = []
    if subtotal is not None:
        if discount:
            bases.append(("subtotal less discount", subtotal - abs(discount)))
        bases.append(("subtotal", subtotal))
    goods = [parse_amount(item.amount) for item in doc.line_items if item.category in TAXABLE_GOODS]
    if goods and all(v is not None for v in goods):
        bases.append(("taxable goods lines", sum(goods, ZERO)))
    if not bases:
        return _compare("tax rate x taxable base = tax", "rate x base", tax, None, tolerance,
                        note="no taxable base is printed", fields=fields)
    checks = [(label, _compare("tax rate x taxable base = tax", f"{totals.tax_rate.value} x {label}", tax,
                               quantize_cents(base * rate), tolerance, absolute=True, fields=fields))
              for label, base in bases]
    for label, check in checks:
        if check.status == "pass":
            return ArithmeticCheck(check.name, check.formula, check.printed, check.derived, check.difference,
                                   check.tolerance, "pass", f"taxable base: {label}", check.fields)
    label, check = checks[0]
    tried = "; ".join(f"{lb} gives {c.derived}" for lb, c in checks)
    return ArithmeticCheck(check.name, check.formula, check.printed, check.derived, check.difference,
                           check.tolerance, "fail", f"the printed tax does not equal the printed rate on any "
                                                    f"taxable base ({tried})", check.fields)


def check_document(doc: ExtractedDocument, *, line_tolerance: Decimal,
                   percentage_tolerance: Decimal) -> ArithmeticReport:
    report = ArithmeticReport()
    add = report.checks.append
    subtotal_basis = _line_checks(doc, report, line_tolerance)

    totals = doc.totals
    subtotal, total, amount_due = _pv(totals.subtotal), _pv(totals.total), _pv(totals.amount_due)

    # Subtotal - discount + tax + charges = total.
    if total is not None and subtotal is not None:
        add(_reconcile(doc, subtotal_basis, "subtotal - discount + tax + charges = total", total, "totals.total"))
    # The printed tax against the printed rate.
    tax_check = _tax_check(doc, subtotal_basis, percentage_tolerance)
    if tax_check is not None:
        add(tax_check)
    # An invoice reported without a total: the same sum against its amount due.
    if (doc.document_type == DocumentType.INVOICE and doc.credit is None
            and total is None and amount_due is not None):
        name = "subtotal + tax + charges = amount due (no total reported)"
        report.amount_due_reconciliation = (
            _reconcile(doc, subtotal_basis, name, amount_due, "totals.amount_due") if subtotal is not None
            else _compare(name, "subtotal + tax + charges", amount_due, None, note="no subtotal is printed",
                          fields=("totals.amount_due", "totals.subtotal")))
    if total is not None and _pv(totals.amount_due) is not None:
        check = _compare("amount due = total", "amount_due vs total", _pv(totals.amount_due), total, absolute=True,
                         fields=("totals.amount_due", "totals.total"))
        if check.status == "fail":
            check = ArithmeticCheck(check.name, check.formula, check.printed, check.derived, check.difference,
                                    check.tolerance, "fail",
                                    "amount due differs from the total (payments or credits applied?)", check.fields)
        add(check)

    # Credit note: subtotal + tax = total credit (signs as printed are compared by magnitude).
    if doc.credit is not None:
        c = doc.credit
        sub, ctax, ctotal = _pv(c.credit_subtotal), _pv(c.credited_tax), _pv(c.total_credit)
        fields = ("credit.total_credit", "credit.credit_subtotal") + (("credit.credited_tax",) if ctax is not None
                                                                       else ())
        derived = abs(sub) + abs(ctax or ZERO) if sub is not None and ctotal is not None else None
        add(_compare("credit subtotal + credited tax = total credit", "|subtotal| + |tax|", ctotal, derived,
                     absolute=True, fields=fields))

    return report
