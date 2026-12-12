"""Journal entries, reversals and simulated payments.

Every entry is created as a draft and posted by the database's posting trigger, which refuses an unbalanced
entry, one with fewer than two lines, a closed period, a date outside the period, or an invoice that is not
approved or is on hold. The checks here run first only to give a clear message; the database is the authority.

Corrections are never edits: a posted entry is reversed by a new entry with debits and credits swapped.
Payments are simulated: no bank is contacted, and the database refuses any payment to an account other than
the vendor's verified account on file.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from apfi.db.connection import utc_now
from apfi.dates import period_of
from apfi.money import from_cents, to_cents


class AccountingError(RuntimeError):
    """A request the accounting rules refuse; the message is safe to show."""


@dataclass(frozen=True)
class Actor:
    role: str
    name: str


SYSTEM = Actor("system", "Validation")


@dataclass(frozen=True)
class EntryLine:
    account: str
    department: str | None
    debit: Decimal
    credit: Decimal
    memo: str = ""


def _next_id(conn: sqlite3.Connection, table: str, column: str, prefix: str, width: int) -> str:
    row = conn.execute(f"SELECT {column} FROM {table} WHERE {column} LIKE ? ORDER BY {column} DESC LIMIT 1",
                       (f"{prefix}%",)).fetchone()
    number = int(row[0][len(prefix):]) + 1 if row else 1
    return f"{prefix}{number:0{width}d}"


def next_je_id(conn: sqlite3.Connection) -> str:
    return _next_id(conn, "journal_entries", "je_id", "JE-S-", 6)


def audit(conn: sqlite3.Connection, actor: Actor, action: str, entity: str, entity_id: str, detail: dict) -> None:
    import json

    conn.execute("INSERT INTO audit_log (at, actor_role, actor_name, action, entity, entity_id, detail_json) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (utc_now(), actor.role, actor.name, action, entity, entity_id,
                  json.dumps(detail, sort_keys=True, default=str)))


def create_draft(conn: sqlite3.Connection, *, entry_date: date, source: str, description: str,
                 lines: list[EntryLine], reference: str = "", doc_id: str | None = None,
                 reverses: str | None = None) -> str:
    """Insert a draft entry with its lines. Refuses an unbalanced or empty proposal before the database does."""
    if len(lines) < 2:
        raise AccountingError("a journal entry needs at least two lines")
    debits = sum((ln.debit for ln in lines), Decimal("0"))
    credits = sum((ln.credit for ln in lines), Decimal("0"))
    if debits != credits or debits == 0:
        raise AccountingError(f"the entry does not balance: debits {debits:,.2f}, credits {credits:,.2f}")
    for ln in lines:
        if (ln.debit < 0 or ln.credit < 0) or (ln.debit > 0) == (ln.credit > 0):
            raise AccountingError(f"line on {ln.account} must be either a debit or a credit")
    je_id = next_je_id(conn)
    conn.execute("INSERT INTO journal_entries (je_id, entry_date, period, source, reference, description, doc_id, "
                 "reverses_je_id, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?)",
                 (je_id, entry_date.isoformat(), period_of(entry_date), source, reference, description, doc_id,
                  reverses, utc_now()))
    for n, ln in enumerate(lines, start=1):
        conn.execute("INSERT INTO journal_lines VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (je_id, n, ln.account, ln.department, to_cents(ln.debit), to_cents(ln.credit), ln.memo[:240]))
    return je_id


def post_entry(conn: sqlite3.Connection, je_id: str, actor: Actor) -> None:
    try:
        conn.execute("UPDATE journal_entries SET status = 'posted', posted_at = ?, posted_by_role = ?, "
                     "posted_by_name = ? WHERE je_id = ?", (utc_now(), actor.role, actor.name, je_id))
    except sqlite3.DatabaseError as exc:
        raise AccountingError(f"the ledger refused to post {je_id}: {exc}") from exc


def discard_draft(conn: sqlite3.Connection, je_id: str) -> None:
    conn.execute("UPDATE journal_entries SET status = 'discarded' WHERE je_id = ? AND status = 'draft'", (je_id,))


def entry_lines(conn: sqlite3.Connection, je_id: str) -> list[EntryLine]:
    return [EntryLine(r["account"], r["department"], from_cents(r["debit_cents"]), from_cents(r["credit_cents"]),
                      r["memo"])
            for r in conn.execute("SELECT * FROM journal_lines WHERE je_id = ? ORDER BY line_no", (je_id,))]


def reverse_entry(conn: sqlite3.Connection, je_id: str, *, actor: Actor, reason: str, entry_date: date) -> str:
    """Post an entry that exactly offsets ``je_id`` (debits and credits swapped), dated ``entry_date``."""
    original = conn.execute("SELECT * FROM journal_entries WHERE je_id = ?", (je_id,)).fetchone()
    if original is None or original["status"] != "posted":
        raise AccountingError(f"{je_id} is not a posted entry")
    swapped = [EntryLine(ln.account, ln.department, ln.credit, ln.debit, f"reversal: {ln.memo}"[:240])
               for ln in entry_lines(conn, je_id)]
    new_id = create_draft(conn, entry_date=entry_date, source="reversal", description=f"Reversal of {je_id}: {reason}",
                          lines=swapped, reference=je_id, doc_id=original["doc_id"], reverses=je_id)
    post_entry(conn, new_id, actor)
    return new_id


def record_payment(conn: sqlite3.Connection, *, vendor_id: str, documents: list[tuple[str, int]], payment_date: date,
                   actor: Actor, ap_account: str, cash_account: str, method: str = "ACH (simulated)") -> str:
    """One simulated payment to one vendor covering posted invoices (positive) and credit notes (negative)."""
    amount = sum(cents for _, cents in documents)
    if amount <= 0:
        raise AccountingError("the selected documents do not leave a positive amount to pay")
    vendor = conn.execute("SELECT bank_last4, status, legal_name FROM vendors WHERE vendor_id = ?",
                          (vendor_id,)).fetchone()
    if vendor is None or vendor["status"] != "active":
        raise AccountingError(f"{vendor_id} is not an active vendor")
    payment_id = _next_id(conn, "payments", "payment_id", "PAY-S-", 4)
    try:
        conn.execute("INSERT INTO payments (payment_id, payment_date, vendor_id, amount_cents, method, bank_last4, "
                     "created_by_role, created_by_name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (payment_id, payment_date.isoformat(), vendor_id, amount, method, vendor["bank_last4"],
                      actor.role, actor.name, utc_now()))
        for doc_id, cents in documents:
            conn.execute("INSERT INTO payment_allocations VALUES (?, ?, ?)", (payment_id, doc_id, cents))
    except sqlite3.DatabaseError as exc:
        raise AccountingError(f"the ledger refused the payment: {exc}") from exc
    paid = from_cents(amount)
    je_id = create_draft(conn, entry_date=payment_date, source="ap_payment",
                         description=f"Simulated payment {payment_id} to {vendor['legal_name']}", reference=payment_id,
                         lines=[EntryLine(ap_account, None, paid, Decimal("0"), f"payment {payment_id}"),
                                EntryLine(cash_account, None, Decimal("0"), paid,
                                          f"ACH to account ending {vendor['bank_last4']} (simulated)")])
    post_entry(conn, je_id, actor)
    conn.execute("UPDATE payments SET je_id = ? WHERE payment_id = ?", (je_id, payment_id))
    return payment_id
