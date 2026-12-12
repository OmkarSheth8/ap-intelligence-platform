"""Reports reconcile on the seed and after a full demo flow; every figure traces to posted lines."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from apfi.reporting import statements as st
from helpers.demo import run_demo_flow

AS_OF, FY = date(2026, 12, 15), date(2026, 1, 1)


def recs(conn):
    return st.reconciliations(conn, ap_account="2000", grni_account="2050", as_of=AS_OF, fiscal_year_start=FY)


def test_the_seed_reconciles_four_ways(conn):
    for r in recs(conn):
        assert r.reconciled, (r.name, r.ledger, r.subledger)
    assert st.grni_subledger(conn) == Decimal("19515.00")
    assert sum((i.amount for i in st.open_items(conn)), Decimal("0")) == Decimal("579730.42")


def test_statements_on_the_seed(conn):
    bs = st.balance_sheet(conn, AS_OF, fiscal_year_start=FY)
    assert bs.balanced and bs.assets.total == Decimal("9249262.50")
    inc = st.income_statement(conn, start=FY, end=AS_OF)
    assert inc.net_income == Decimal("2585009.63")
    # The data validator counts every revenue-type account; the statement shows interest income under other income.
    interest_income = next(amount for account, _, amount in inc.other.lines if account == "7100")
    assert inc.revenue.total + interest_income == Decimal("29625467.31")
    assert inc.net_income == bs.current_earnings
    assert st.trial_balance(conn).balanced


def test_aging_buckets_add_up_to_the_open_items(conn):
    aging = st.ap_aging(conn, AS_OF)
    assert aging.total == sum((i.amount for i in st.open_items(conn)), Decimal("0"))
    assert set(aging.buckets) == {"current", "1-30", "31-60", "61-90", "over 90"}
    assert st.bucket_of(0) == "current" and st.bucket_of(-5) == "current" and st.bucket_of(31) == "31-60"
    assert st.bucket_of(400) == "over 90"


def test_everything_still_reconciles_after_the_demo_flow(conn, settings, root):
    run_demo_flow(conn, settings, root)
    for r in recs(conn):
        assert r.reconciled, (r.name, r.ledger, r.subledger)
    statuses = {row["status"]: row["documents"] for row in st.pipeline(conn)}
    assert statuses.get("paid") and statuses.get("exception") and statuses.get("duplicate")


def test_drill_down_traces_an_account_to_documents(conn):
    lines = st.drill_down(conn, "2050", limit=5)
    assert lines and all(set(("je_id", "doc_id", "source")) <= set(line) for line in lines)
