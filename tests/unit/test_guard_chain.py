"""GuardChain: a paid call needs every cap's reservation; a refusal anywhere releases the others at no cost."""

from __future__ import annotations

from decimal import Decimal

import pytest

from apfi.security.spend import GuardChain, SpendGuard


def test_a_call_is_reserved_and_settled_against_every_cap(tmp_path):
    run, life = SpendGuard(tmp_path / "run.db", "1.00"), SpendGuard(tmp_path / "life.db", "3.00")
    chain = GuardChain(run, life)
    r = chain.reserve(Decimal("0.10"), "extraction")
    assert r is not None
    assert run.status().reserved == life.status().reserved == Decimal("0.1")
    assert chain.settle(r, Decimal("0.002")) == Decimal("0.002")
    assert run.status().settled == life.status().settled == Decimal("0.002")
    assert run.status().reserved == life.status().reserved == 0


def test_the_tightest_cap_refuses_and_the_other_reservation_is_released(tmp_path):
    run, life = SpendGuard(tmp_path / "run.db", "1.00"), SpendGuard(tmp_path / "life.db", "0.05")
    chain = GuardChain(run, life)
    assert chain.reserve(Decimal("0.10"), "extraction") is None
    assert run.status().reserved == 0 and run.status().settled == 0        # released, booked at zero
    assert chain.status().remaining == Decimal("0.05")


def test_a_broken_guard_in_the_chain_refuses_everything(tmp_path):
    chain = GuardChain(SpendGuard(tmp_path / "run.db", "1.00"), SpendGuard(None, "3.00"))
    assert chain.reserve(Decimal("0.01"), "x") is None
    assert chain.status().problem


def test_an_unknown_cost_settles_at_the_worst_case_in_every_guard(tmp_path):
    a, b = SpendGuard(tmp_path / "a.db", "1.00"), SpendGuard(tmp_path / "b.db", "1.00")
    chain = GuardChain(a, b)
    r = chain.reserve(Decimal("0.25"), "x")
    chain.settle(r, None)
    assert a.status().settled == b.status().settled == Decimal("0.25")
    assert chain.settle(r, None) == 0                                        # never booked twice


def test_an_empty_chain_is_refused():
    with pytest.raises(ValueError):
        GuardChain()


def test_a_local_run_naming_the_development_ledger_also_counts_against_the_lifetime_budget(settings, tmp_path):
    from apfi.services import app_guard
    public = app_guard(settings, {}, base=tmp_path / "public")
    assert isinstance(public, SpendGuard) and public.period_kind == "daily"
    dev = tmp_path / "dev_spend.db"
    chained = app_guard(settings, {settings.settings.development.spend_ledger_env_var: str(dev)},
                        base=tmp_path / "public")
    assert isinstance(chained, GuardChain)
    lifetime = SpendGuard(dev, settings.settings.development.lifetime_budget_usd)
    reservation = chained.reserve(Decimal("0.01"), "test")
    chained.settle(reservation, Decimal("0.004"))
    assert lifetime.status().settled == Decimal("0.004")
