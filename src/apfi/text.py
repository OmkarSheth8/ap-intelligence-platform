"""Conservative, deterministic text normalization.

Normalized values are always stored *alongside* the originals, never instead of them.
Document-number normalization proposes duplicate *candidates* only; corroborating evidence decides.
"""

from __future__ import annotations

import re


def normalize_document_number(value: str) -> str:
    """Formatting-only: upper-case and drop every non-alphanumeric character.

    Letters and digits are kept in order, so "INV-1042" -> "INV1042" stays
    different from "1042". A core-number match needs corroboration and is
    decided later, never by normalization alone.
    """
    normalized = re.sub(r"[^0-9A-Z]", "", value.upper())
    if not normalized:
        raise ValueError(f"Document number has no letters or digits: {value!r}")
    return normalized


# An explicit revision or correction indicator printed after the number: REV,
# REV plus one character (REV2, REVA), REVISED, REVISION, CORRECTED, CORR, or R1..R99. It must
# follow a digit. Any other trailing letters are kept: "70001A" and "70001B" may be different
# invoices, so an ordinary alphabetical suffix is never removed.
_LEADING_LETTERS = re.compile(r"^[A-Z]+")
_REVISION_SUFFIX = re.compile(r"(?<=[0-9])(?:REVISED|REVISION|REV[0-9A-Z]?|CORRECTED|CORR|R[0-9]{1,2})$")


def core_number(normalized: str) -> str | None:
    """The core of a normalized document number, used only to find *candidate* duplicates.

    A prefix-stripped or revision-like core is never treated as equal by itself.
    Two numbers with the same core are compared on corroborating evidence
    (invoice date, amount, PO reference, service period) before anything is
    concluded.

        "INV1042" -> "1042"        "MS70001R1" -> "70001"       "70001REV2" -> "70001"
        "QF20261059" -> "20261059" "70001A" -> "70001A"         "ABC" -> None

    Returns None when no digits remain: a number without digits has no core to compare.
    """
    core = _REVISION_SUFFIX.sub("", _LEADING_LETTERS.sub("", normalized))
    return core if any(ch.isdigit() for ch in core) else None


def unpadded(core: str | None) -> str | None:
    """A core number without the zeros that pad its leading digits, used only to find *candidate* duplicates.

    The same invoice number can be recorded with or without the zeros that pad it ("070001" in the ledger,
    "70001" on the document). Only leading zeros go: "700010" stays different from "70001",
    and "70002" from "70001". As with every core match, corroborating evidence decides.

        "070001" -> "70001"   "0070001A" -> "70001A"   "700010" -> "700010"   "000" -> "000"
    """
    return re.sub(r"^0+(?=[1-9])", "", core) if core else core


_ACCOUNT_LIKE = re.compile(r"(?<![0-9A-Za-z\-])\d(?:[ \-]?\d){7,}(?![0-9A-Za-z])")


def mask_account_numbers(text: str) -> str:
    """Account-like numbers (eight or more digits, possibly grouped by spaces or hyphens) reduced to their last
    four digits: "Account No. 1234 5678 9012 3456" -> "Account No. [number ending 3456]". Dates, amounts, phone
    numbers and identifiers that begin with letters (PO-2026-0412) are left as printed: payment details are
    compared and shown masked."""
    def last4(match: re.Match) -> str:
        return f"[number ending {re.sub(r'[^0-9]', '', match.group(0))[-4:]}]"

    def iban(match: re.Match) -> str:
        return f"{match.group(1)}{match.group(2)}[number ending {re.sub(r'[^0-9A-Za-z]', '', match.group(3))[-4:]}]"

    # A date written with hyphens (2026-10-01, 10-01-2026) has eight digits too; it is kept as printed.
    kept: list[str] = []

    def keep(match: re.Match) -> str:
        kept.append(match.group(0))
        return f"\x00{len(kept) - 1}\x00"

    out = _ACCOUNT_LIKE.sub(last4, _IBAN.sub(iban, _DATE_SHAPED.sub(keep, text or "")))
    return re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], out)


_DATE_SHAPED = re.compile(r"(?<![0-9])(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}-\d{1,2}-\d{2,4})(?![0-9])")


#: An IBAN after its label: two letters, two check digits and 11 to 30 more letters or digits, grouped or not.
_IBAN = re.compile(r"(?i)\b(IBAN)(\s*(?:no\.?|number|#)?[\s:.\-]{0,3})([A-Z]{2}\d{2}(?: ?[0-9A-Z]){11,30})\b")


ELLIPSIS = "…"
_KEEP_WHOLE = re.compile(r"\[[^\]]*\]")         # a masked number, "[number ending 9930]", is one unit


def shorten(text: str, limit: int, *, ellipsis: str = ELLIPSIS) -> str:
    """At most ``limit`` characters, cut at a word boundary, so no word or identifier is ever cut into another
    one; an ellipsis marks that text was left out. Whitespace is collapsed first. A bracketed masked number is
    kept whole."""
    protected = _KEEP_WHOLE.sub(lambda m: m.group(0).replace(" ", "\x00"), " ".join(text.split()))
    if len(protected) <= limit:
        return protected.replace("\x00", " ")
    room = max(limit - len(ellipsis), 1)
    if protected[room] == " ":
        cut = protected[:room]
    else:
        space = protected.rfind(" ", 0, room)
        cut = protected[:space] if space > 0 else protected[:room]   # a single word longer than the limit
    return cut.rstrip(" ,;:-(").replace("\x00", " ") + ellipsis


def masked_quote(text: str, limit: int) -> str:
    """At most ``limit`` characters of printed text for a reason or report: account-like numbers are masked
    first, a masked number is never cut in half (it would otherwise show the wrong last four digits), and the
    quote ends at a word boundary, marked with an ellipsis when text was left out."""
    return shorten(mask_account_numbers(text), limit)


#: A spreadsheet reads a cell that begins with one of these as a formula (CSV or formula injection).
#: Text printed on a vendor's document can begin with any of them.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_PLAIN_NUMBER = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")


def formula_like(value) -> bool:
    """True for text a spreadsheet would run as a formula. A plain signed amount ("-2160.00") is not."""
    return isinstance(value, str) and value.startswith(FORMULA_PREFIXES) and not _PLAIN_NUMBER.match(value)


def normalize_name(value: str) -> str:
    """Case-fold, read '&' as 'and', drop punctuation, collapse whitespace."""
    text = value.casefold().replace("&", " and ")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def collapse_ws(text: str) -> str:
    return " ".join(text.split())
