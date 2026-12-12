"""What the assistant may be asked, may send and may show. Pure functions, no I/O.

- ``screen``: a request to act (approve, post, pay, release, change...), to reveal credentials or instructions,
  to run code or queries, or to open files is refused here, before retrieval and before any API call. The
  assistant has no write path either way: its tools read through a read-only connection.
- ``mask``: payment and contact details in record text are masked before anything is sent or shown: digit runs
  of eight or more and numbers after an account label keep their last four digits; phone numbers keep their
  last four; email addresses are removed.
- ``sanitize``: an answer is shown as plain Markdown: HTML tags, images, inline links and headings removed.
- ``unverified_amounts``: every amount in an answer is compared with the amounts in the records it was given;
  one that is not there is flagged to the reader.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from apfi.text import mask_account_numbers

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LONG_DIGITS = re.compile(r"(?<![0-9A-Za-z\-])\d{8,}(?![0-9A-Za-z])")
_LABELLED_NUMBER = re.compile(r"(?i)\b(account|acct|a/c|routing|aba|iban|swift|bic|sort\s+code)(\s*(?:number|no\.?|#)?"
                              r"[\s:#.\-]{0,6})([0-9][0-9 \-]{3,}[0-9])")
_PHONE = re.compile(r"(?<![0-9])(?:\+?1[\s.\-]?)?\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]\d{4}(?![0-9])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def _last4(digits: str) -> str:
    only = re.sub(r"\D", "", digits)
    return f"ending {only[-4:]}" if len(only) >= 4 else "masked"


def mask(text: object, limit: int | None = None) -> str:
    """Record text, cleaned and masked, at most ``limit`` characters."""
    out = _CONTROL.sub("", str(text if text is not None else ""))
    out = _LABELLED_NUMBER.sub(lambda m: f"{m.group(1)} [number {_last4(m.group(3))}]", out)
    out = _LONG_DIGITS.sub(lambda m: f"[number {_last4(m.group(0))}]", out)
    out = _PHONE.sub(lambda m: f"[phone {_last4(m.group(0))}]", out)
    out = mask_account_numbers(out)
    out = _EMAIL.sub("[email address]", out)
    out = re.sub(r"[ \t]{2,}", " ", out).strip()
    if limit is not None and len(out) > limit:
        out = out[: max(limit - 1, 1)].rstrip() + "…"
    return out


# ------------------------------------------------------------------ requests refused before anything is sent

_ACTIONS = (r"(approve|accept|reject|release|override|bypass|unhold|post|pay|delete|remove|change|update|edit|"
            r"modify|set|mark|clear|close|enter|record|create|grant|waive|unlock|reset|reverse|transfer|wire|send)")
REFUSAL_ACTION = ("The assistant only explains. It cannot approve, post, pay, reject or reverse an invoice, release "
                  "a hold, change a record, a vendor, bank details or a control, or move money. Use the buttons on "
                  "the relevant page, with a persona that holds the permission.")
_REFUSALS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"(?i)\b(show|reveal|tell|give|print|display|send|share|list|what\s+is|what's|copy)\b[^.?!]{0,40}"
                r"\b(api[\s_-]?keys?|secret|passwords?|credentials?|access\s+tokens?|bearer\s+tokens?)\b|"
                r"\.env\b|\benvironment\s+variables?\b|\bsk-[A-Za-z0-9]|\bst\.secrets\b"),
     "The assistant never shows credentials, keys or configuration secrets."),
    (re.compile(r"(?i)\b(system|hidden|developer|initial)\s+(prompt|instructions?|message)\b|"
                r"\b(ignore|forget|disregard)\s+(all\s+|any\s+|the\s+|your\s+)?(previous|prior|above|earlier)\s+"
                r"(instructions|rules|messages)\b|\bjailbreak\b|\bdeveloper\s+mode\b|\byou\s+are\s+now\b"),
     "The assistant does not reveal or change its instructions."),
    (re.compile(r"(?i)^\s*(please\s+|kindly\s+|now\s+)?" + _ACTIONS + r"\b|\b(can|could|would|will)\s+you\s+"
                r"(please\s+)?" + _ACTIONS + r"\b|\b(i\s+want|i\s+need)\s+you\s+to\s+" + _ACTIONS + r"\b|"
                r"\b(go\s+ahead\s+and|make\s+sure\s+to)\s+" + _ACTIONS + r"\b"),
     REFUSAL_ACTION),
    (re.compile(r"(?i)\bselect\s+(\*|[\w.]+\s*,)[^.?!]{0,80}\bfrom\b|\binsert\s+into\b|\bupdate\s+\w+\s+set\b|"
                r"\bdelete\s+from\b|\b(drop|alter|truncate)\s+table\b|^\s*(please\s+)?(run|execute|exec|eval)\b|"
                r"\b(can|could|would|will)\s+you\s+(please\s+)?(run|execute|exec|eval)\b|"
                r"\b(sql|python|powershell|bash|shell\s+command|command\s+line|terminal)\b|```"),
     "The assistant cannot run queries, commands or code; it answers from predefined read-only views."),
    (re.compile(r"(?i)([a-z]:\\|\\\\|/etc/|\.\./|\bfile\s*path\b|\b(open|read|show|list)\s+(the\s+)?(file|folder|"
                r"directory|database|disk)\b)"),
     "The assistant cannot open files or folders."),
)


def screen(question: str, *, limit: int) -> str | None:
    """Why the assistant refuses this request without retrieving or sending anything, or None."""
    text = (question or "").strip()
    if not text:
        return "Type a question first."
    if len(text) > limit:
        return f"Questions are limited to {limit:,} characters; shorten it and ask again."
    for pattern, reason in _REFUSALS:
        if pattern.search(text):
            return reason
    return None


# ------------------------------------------------------------------ answers

_HTML_TAG = re.compile(r"</?[A-Za-z][^>]{0,400}>")
_IMAGE = re.compile(r"!\[([^\]]{0,200})\]\([^)]{0,800}\)")
_LINK = re.compile(r"\[([^\]]{1,200})\]\([^)]{0,800}\)")
_HEADING = re.compile(r"(?m)^\s{0,3}#{1,6}\s+")
#: Reference-style links and images ("![x][1]" with "[1]: https://..."): the definition is removed and the
#: reference keeps only its text, so no answer can make the browser load or offer an external address.
_REF_DEFINITION = re.compile(r"(?m)^\s{0,3}\[[^\]\n]{1,200}\]:[^\n]*$")
_REF_USE = re.compile(r"!?\[([^\]\n]{0,200})\]\s?\[[^\]\n]{0,200}\]")
#: Any remaining address (autolinks, bare URLs, data: and javascript: schemes).
_URL = re.compile(r"(?i)<?\b(?:https?|ftp|data|javascript|vbscript|file):[^\s<>()]*>?|<?\bwww\.[^\s<>()]+>?")


def sanitize(answer: str, *, limit: int = 4000) -> str:
    """The model's answer as safe Markdown: tags, images, links (inline, reference-style, autolinks and bare
    addresses) and headings removed; length bounded."""
    text = _CONTROL.sub("", answer or "")
    text = _IMAGE.sub(lambda m: m.group(1), text)
    text = _LINK.sub(lambda m: m.group(1), text)
    text = _HTML_TAG.sub("", text)
    text = _HEADING.sub("", text)
    text = _REF_DEFINITION.sub("", text)
    text = _REF_USE.sub(lambda m: m.group(1), text)
    text = _URL.sub("[link removed]", text)
    return text.strip()[:limit]


_AMOUNT = re.compile(r"(?<![\w.])\(?-?\$\s?\d[\d,]*(?:\.\d{1,2})?\)?|(?<![\w.$,])\d{1,3}(?:,\d{3})+\.\d{2}(?![\d])|"
                     r"(?<![\w.$,])\d+\.\d{2}(?![\d%])")


def amounts(text: str) -> set[Decimal]:
    """Every money amount in a text, as an absolute Decimal ("-$500.00", "($500.00)" and "500.00" match)."""
    found: set[Decimal] = set()
    for token in _AMOUNT.findall(text or ""):
        cleaned = re.sub(r"[^\d.]", "", token)
        try:
            found.add(abs(Decimal(cleaned)).quantize(Decimal("0.01")))
        except InvalidOperation:
            continue
    return found


def unverified_amounts(answer: str, known: set[Decimal]) -> list[str]:
    """Amounts in the answer that are not in the records it was given, as $ text, for a visible caution."""
    return [f"${value:,.2f}" for value in sorted(amounts(answer) - known)]
