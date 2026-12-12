"""Exact money arithmetic.

Rules:
- Money is always ``decimal.Decimal``. Floats are rejected unless a caller
  explicitly opts in (spreadsheet cells), in which case the float's shortest
  round-trip ``repr`` is used, never its binary expansion.
- Rounding is explicit. The default mode comes from config/policy.yaml.
- Allocation helpers never lose or invent a cent: parts always sum to the total.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0")

SUPPORTED_ROUNDING_MODES = {"ROUND_HALF_UP": ROUND_HALF_UP}


class MoneyError(ValueError):
    """Raised for any value that cannot be treated as exact money."""


def rounding_mode(name: str) -> str:
    """Map a policy rounding-mode name to a ``decimal`` constant."""
    try:
        return SUPPORTED_ROUNDING_MODES[name]
    except KeyError as exc:
        raise MoneyError(f"Unsupported rounding mode: {name!r}") from exc


def to_decimal(value: object, *, allow_float: bool = False) -> Decimal:
    """Convert ``value`` to an exact, finite Decimal.

    Accepts Decimal, int and plain numeric strings ("1234.56", "-0.5").
    Booleans are rejected. Floats are rejected unless ``allow_float`` is set.
    """
    if isinstance(value, bool):
        raise MoneyError("Booleans are not numeric amounts")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, float):
        if not allow_float:
            raise MoneyError(
                "Float values are not accepted for amounts; pass a string, int or Decimal"
            )
        result = Decimal(repr(value))
    elif isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)", text):
            raise MoneyError(f"Not a plain decimal number: {value!r}")
        try:
            result = Decimal(text)
        except InvalidOperation as exc:  # pragma: no cover - regex already guards
            raise MoneyError(f"Not a decimal number: {value!r}") from exc
    else:
        raise MoneyError(f"Unsupported amount type: {type(value).__name__}")
    if not result.is_finite():
        raise MoneyError(f"Amount must be finite: {value!r}")
    return result


def spending_limit(value: object, *, allow_zero: bool = False) -> Decimal:
    """A spending budget or cost ceiling in US dollars, validated before any paid request.

    Accepts a Decimal, an int or plain decimal text as typed on a command line ("1.00"). Refuses, with
    ``MoneyError``: nothing at all, empty or blank text, text that is not a plain number ("abc", "NaN",
    "Infinity", "1e3"), floats, booleans, other types, non-finite Decimals (NaN, sNaN, ±Infinity) and
    negative amounts. Zero is refused too unless ``allow_zero`` is set, where it means that nothing may
    be spent. Only exact Decimal comparisons are made; no float is ever involved.
    """
    if value is None:
        raise MoneyError("no amount was given")
    try:
        amount = to_decimal(value)
    except MoneyError:
        raise MoneyError(f"{value!r} is not a plain, finite amount in US dollars, such as 1.00") from None
    if amount < ZERO:
        raise MoneyError(f"{value!r} is negative")
    if amount == ZERO:
        if not allow_zero:
            raise MoneyError(f"{value!r} is zero; it must be greater than zero")
        return abs(amount)                       # -0 is zero
    return amount


_MONEY_TEXT = re.compile(
    r"""^\s*
        (?P<sign>[-+])?\s*
        (?P<open>\()?\s*
        (?P<sign2>-)?\s*
        \$?\s*
        (?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)
        \s*(?P<close>\))?
        \s*$""",
    re.VERBOSE,
)


def parse_money_text(text: str) -> Decimal:
    """Parse an amount as printed on a document, without rounding.

    Handles "$15,102.07", "15102.07", "($2,160.00)", "-$2,160.00".
    Malformed thousands separators and unbalanced parentheses are rejected.
    """
    if not isinstance(text, str):
        raise MoneyError("Printed amounts must be strings")
    match = _MONEY_TEXT.match(text)
    if not match:
        raise MoneyError(f"Unrecognized amount format: {text!r}")
    if bool(match.group("open")) != bool(match.group("close")):
        raise MoneyError(f"Unbalanced parentheses in amount: {text!r}")
    negatives = sum(
        1
        for flag in (
            match.group("sign") == "-",
            bool(match.group("open")),
            match.group("sign2") == "-",
        )
        if flag
    )
    if negatives > 1:
        raise MoneyError(f"Ambiguous sign in amount: {text!r}")
    value = Decimal(match.group("number").replace(",", ""))
    return -value if negatives == 1 else value


def is_cents(value: Decimal) -> bool:
    """True when ``value`` has no more than two decimal places."""
    return value == value.quantize(CENT)


def require_cents(value: Decimal) -> Decimal:
    """Return ``value`` normalized to two places; reject sub-cent precision."""
    if not is_cents(value):
        raise MoneyError(f"Amount has more than two decimal places: {value}")
    return value.quantize(CENT)


def quantize_cents(value: Decimal, mode: str = ROUND_HALF_UP) -> Decimal:
    """Round to the cent with an explicit rounding mode."""
    return value.quantize(CENT, rounding=mode)


def sum_money(values: Sequence[Decimal] | Mapping[object, Decimal]) -> Decimal:
    """Exact sum; refuses floats hidden in the input."""
    items = values.values() if isinstance(values, Mapping) else values
    total = ZERO
    for item in items:
        if not isinstance(item, Decimal):
            raise MoneyError(f"sum_money expects Decimals, got {type(item).__name__}")
        total += item
    return total


def allocate_by_shares(
    total: Decimal,
    shares: Mapping[str, Decimal],
    remainder_key: str,
    mode: str = ROUND_HALF_UP,
) -> dict[str, Decimal]:
    """Split ``total`` by percentage shares; the rounding difference goes to one key.

    Each share is rounded to the cent and any difference lands on ``remainder_key``.
    Shares must sum to exactly 1. The result preserves the order of ``shares``.
    """
    total = require_cents(total)
    if remainder_key not in shares:
        raise MoneyError(f"Remainder key {remainder_key!r} is not among the shares")
    share_sum = sum_money(list(shares.values()))
    if share_sum != Decimal("1"):
        raise MoneyError(f"Allocation shares must sum to exactly 1, got {share_sum}")
    parts: dict[str, Decimal] = {}
    for key, share in shares.items():
        if share < ZERO:
            raise MoneyError(f"Negative allocation share for {key!r}")
        if key != remainder_key:
            parts[key] = quantize_cents(total * share, mode)
    remainder = total - sum_money(parts)
    return {key: (remainder if key == remainder_key else parts[key]) for key in shares}


def allocate_proportional(
    total: Decimal,
    weights: Sequence[Decimal],
    mode: str = ROUND_HALF_UP,
) -> list[Decimal]:
    """Allocate ``total`` across lines in proportion to ``weights``.

    Each portion is rounded to the cent and any rounding difference goes to the
    line with the largest weight (the first such line on ties, for determinism).
    """
    total = require_cents(total)
    if not weights:
        raise MoneyError("Cannot allocate across zero lines")
    if any(not isinstance(w, Decimal) for w in weights):
        raise MoneyError("Weights must be Decimals")
    if any(w < ZERO for w in weights):
        raise MoneyError("Weights must be non-negative")
    weight_sum = sum_money(list(weights))
    if weight_sum == ZERO:
        raise MoneyError("Weights sum to zero")
    portions = [quantize_cents(total * w / weight_sum, mode) for w in weights]
    difference = total - sum_money(portions)
    if difference:
        largest = max(range(len(weights)), key=lambda i: (weights[i], -i))
        portions[largest] += difference
    return portions


def format_amount(value: Decimal) -> str:
    """Two-decimal fixed-point text without exponent or grouping (e.g. "-2160.00")."""
    return format(require_cents(value), "f")


def to_cents(value: Decimal) -> int:
    """Exact integer cents for storage (SQLite INTEGER). Refuses sub-cent precision."""
    return int(require_cents(value) * 100)


def from_cents(cents: int) -> Decimal:
    """Decimal dollars from stored integer cents."""
    if isinstance(cents, bool) or not isinstance(cents, int):
        raise MoneyError(f"cents must be an int, got {type(cents).__name__}")
    return (Decimal(cents) / 100).quantize(CENT)
