"""Cost of AI calls from reported tokens and configured prices (Decimal, never float)."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_CEILING, Decimal

from apfi.models.extraction import ExtractionUsage
from apfi.settings import Price

MILLION = Decimal(1_000_000)
SIX_PLACES = Decimal("0.000001")


def cost_usd(price: Price | None, usage: ExtractionUsage) -> Decimal | None:
    """Estimated cost of one attempt, rounded UP to the micro-dollar (a call is never booked below what it
    cost); None when the price or the reported token counts are unknown."""
    if price is None or usage.input_tokens is None:
        return None
    output = usage.output_tokens
    if output is None:
        return None
    cached = min(usage.cached_input_tokens or 0, usage.input_tokens)
    raw = ((usage.input_tokens - cached) * price.input_per_million + cached * price.cached_input_per_million
           + output * price.output_per_million) / MILLION
    return raw.quantize(SIX_PLACES, rounding=ROUND_CEILING)


def worst_case_usd(price: Price | None, input_tokens: int, max_output_tokens: int) -> Decimal | None:
    """Upper bound for one attempt: all input uncached, every allowed output token used."""
    if price is None:
        return None
    return cost_usd(price, ExtractionUsage(input_tokens=input_tokens, output_tokens=max_output_tokens))


def booked_cost(price: Price | None, attempts: Iterable, worst_per_attempt: Decimal,
                possibly_billed: tuple[str, ...]) -> Decimal:
    """What a finished call costs for the spending ledger, conservatively.

    An attempt with reported usage counts at its estimated cost. An attempt that failed after the server may
    have processed it (timeout, dropped connection, 5xx) counts at the worst case. Any other failure was
    refused before processing and costs nothing.
    """
    total = Decimal("0")
    for attempt in attempts:
        cost = cost_usd(price, attempt.usage)
        if cost is not None:
            total += cost
        elif attempt.status == "ok" or attempt.error_type in possibly_billed:
            total += worst_per_attempt
    return total
