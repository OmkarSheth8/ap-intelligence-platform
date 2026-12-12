"""Display formatting. These functions only produce text for the screen; they never change a stored value."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

MISSING = "—"
CENT = Decimal("0.01")


def _decimal(value) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def usd(value) -> str:
    """$154,037.56, -$2,160.00, $0.00. A value with more than two decimals is shown in full, never rounded."""
    amount = _decimal(value)
    if amount is None:
        return MISSING
    shown = f"{abs(amount.quantize(CENT)):,.2f}" if amount == amount.quantize(CENT) else f"{abs(amount):,f}"
    return f"-${shown}" if amount < 0 else f"${shown}"


def usd_cents(cents) -> str:
    return MISSING if cents is None else usd(Decimal(int(cents)) / 100)


def usd_cost(value) -> str:
    """An API cost estimate, to four decimals: $0.0023 (an estimate from reported tokens, not a bill)."""
    amount = _decimal(value)
    if amount is None:
        return "$0.0000"
    return f"-${abs(amount):,.4f}" if amount < 0 else f"${amount:,.4f}"


def count(value) -> str:
    return "0" if value in (None, "") else f"{int(value):,}"


def plural(n: int, word: str, words: str | None = None) -> str:
    return f"{count(n)} {word if n == 1 else (words or word + 's')}"


def day(value) -> str:
    """Sep 29, 2026."""
    if value in (None, ""):
        return MISSING
    if isinstance(value, (date, datetime)):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value)[:10])
        except ValueError:
            return str(value)
    return f"{moment:%b} {moment.day}, {moment.year}"


def when(value) -> str:
    """Nov 26, 2026, 4:31 AM UTC."""
    if value in (None, ""):
        return MISSING
    try:
        moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    moment = (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    hour = moment.hour % 12 or 12
    return f"{moment:%b} {moment.day}, {moment.year}, {hour}:{moment:%M} {'AM' if moment.hour < 12 else 'PM'} UTC"


def percent(value, places: int = 1) -> str:
    amount = _decimal(value)
    return MISSING if amount is None else f"{amount * 100:.{places}f}%"
