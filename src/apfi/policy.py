"""Accounting policy parameters (config/policy.yaml): every threshold the controls and coding use.

Each parameter names the policy section it implements (``ref``), so a control result can cite it and a test
can check that the number in the policy document and the number enforced are the same.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from apfi.models.common import ExactDecimal, Money
from apfi.settings import load_yaml, project_root


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class POPolicy(_Strict):
    required_categories: tuple[str, ...]
    required_at_or_above: Money
    ref: str


class NonPOPolicy(_Strict):
    allowed_below: Money
    exempt_categories: tuple[str, ...]
    ref: str


class MatchPolicy(_Strict):
    price_tolerance_pct: ExactDecimal
    price_tolerance_amount: Money
    freight_allowance: Money
    ref: str


class DuplicatePolicy(_Strict):
    core_number_min_signals: int = Field(ge=1)
    ref: str


class TaxPolicy(_Strict):
    amount_tolerance: Money
    taxable_line_categories: tuple[str, ...]
    ref: str


class Accounts(_Strict):
    ap: str
    grni: str
    cash: str
    ppv: str
    freight_in: str
    use_tax_payable: str
    prepaid_general: str
    prepaid_software: str
    fixed_asset_equipment: str
    fixed_asset_computer: str
    inventory: tuple[str, ...]
    software_expense: tuple[str, ...]


class AccountingPolicy(_Strict):
    capitalization_threshold: Money
    capitalization_ref: str
    prepaid_threshold: Money
    prepaid_ref: str
    accounts: Accounts


class KeywordSuggestion(_Strict):
    keywords: tuple[str, ...] = Field(min_length=1)
    account: str
    department: str | None


class CodingPolicy(_Strict):
    ref: str
    keyword_suggestions: tuple[KeywordSuggestion, ...]


class ReviewPolicy(_Strict):
    stale_invoice_days: int = Field(ge=1)
    large_invoice_amount: Money
    ref: str


class Policy(_Strict):
    schema_version: int
    currency: str
    home_jurisdiction: str
    po: POPolicy
    non_po: NonPOPolicy
    match: MatchPolicy
    duplicates: DuplicatePolicy
    tax: TaxPolicy
    accounting: AccountingPolicy
    review: ReviewPolicy
    coding: CodingPolicy


@dataclass(frozen=True)
class LoadedPolicy:
    policy: Policy
    sha256: str


def load_policy(root: Path | None = None) -> LoadedPolicy:
    path = (Path(root) if root else project_root()) / "config" / "policy.yaml"
    raw = path.read_bytes()
    return LoadedPolicy(Policy.model_validate(load_yaml(path)), hashlib.sha256(raw).hexdigest())
