"""Document-number normalization (``apfi.text``).

Two separate things are tested here, and they must stay separate:
- ``normalize_document_number`` decides identity. It is formatting-only.
- ``core_number`` only proposes candidates, which then need corroborating evidence.
"""

import pytest

from apfi.text import core_number, normalize_document_number


@pytest.mark.parametrize("printed, normalized", [
    ("TFS-41877", "TFS41877"),
    ("tfs 41877", "TFS41877"),        # case and harmless whitespace
    (" TFS.41877 ", "TFS41877"),      # punctuation
    ("QX-2026-3310", "QX20263310"),
    ("31508", "31508"),
])
def test_formatting_differences_normalize_to_the_same_identity(printed, normalized):
    assert normalize_document_number(printed) == normalized


@pytest.mark.parametrize("left, right", [
    ("INV-31508", "31508"),           # a prefix is meaningful for identity
    ("TFS-80002-R1", "TFS-80002"),    # so is a revision suffix
    ("80002A", "80002"),
    ("46277", "46278"),
])
def test_identity_never_drops_meaningful_characters(left, right):
    assert normalize_document_number(left) != normalize_document_number(right)


def test_a_number_without_letters_or_digits_is_rejected():
    with pytest.raises(ValueError):
        normalize_document_number("--- / ---")


@pytest.mark.parametrize("normalized, core", [
    ("INV31508", "31508"),            # common prefix
    ("31508", "31508"),
    ("TFS80002R1", "80002"),          # explicit revision indicators
    ("TFS80002R12", "80002"),
    ("80002REV", "80002"),
    ("80002REV2", "80002"),
    ("80002REVA", "80002"),
    ("80002REVISED", "80002"),
    ("80002REVISION", "80002"),
    ("80002CORRECTED", "80002"),
    ("QX20263310", "20263310"),
    ("ORLBS715203", "715203"),
])
def test_core_number_strips_prefixes_and_explicit_revision_indicators(normalized, core):
    assert core_number(normalized) == core


@pytest.mark.parametrize("normalized, core", [
    ("80002A", "80002A"),             # an ordinary alphabetical suffix may mean another invoice
    ("80002B", "80002B"),
    ("80002AB", "80002AB"),
    ("80002R123", "80002R123"),       # not an R1..R99 indicator: left alone
    ("2025A1", "2025A1"),             # letters inside the number are part of it
    ("XY12CD34", "12CD34"),
])
def test_core_number_never_removes_meaningful_letters(normalized, core):
    """Meaningful alphabetical suffixes are never removed indiscriminately."""
    assert core_number(normalized) == core


def test_split_invoices_with_letter_suffixes_are_not_candidates_for_each_other():
    assert core_number("80002A") != core_number("80002B")


def test_a_number_without_digits_has_no_core():
    assert core_number("ABC") is None
    assert core_number("REVISED") is None
