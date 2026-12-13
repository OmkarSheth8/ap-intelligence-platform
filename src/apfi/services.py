"""The application facade: the one entry point the Streamlit pages and the CLI call.

A ``Session`` is one visitor's private workspace (its own ledger copied from the seeded template, its own
uploads) plus the loaded settings and policy. Every action opens its own connection, runs one lifecycle
function (which is one ``BEGIN IMMEDIATE`` transaction) and closes it again; reports read through a
``mode=ro`` connection. Pages hold no business logic: they call these methods and show the results.

Paid AI is never implicit. ``process_files`` makes a paid call only when the caller passes ``allow_api=True``,
a provider and a spending guard; the sample invoices replay recorded extractions at no cost.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from apfi.accounting.journal import Actor
from apfi.classify.recommend import recommend_account
from apfi.db.connection import connect, connect_readonly
from apfi.db.workspace import Workspace, default_base, template_for
from apfi.extract.engine import DocumentOutcome, ExtractionSetup, extract_files, load_setup
from apfi.extract.store import LayeredCache, RecordedExtractions, SessionExtractions
from apfi.policy import LoadedPolicy, load_policy
from apfi.reference.lookups import Reference
from apfi.reporting import statements as st
from apfi.security.spend import GuardChain, SpendGuard
from apfi.settings import LoadedSettings, load_settings
from apfi.workflow import lifecycle as wf

UPLOAD_SUFFIXES = {"pdf": ".pdf", "docx": ".docx", "xlsx": ".xlsx"}


@dataclass
class ProcessedDocument:
    """What happened to one file: its document id (when registered), the extraction outcome and the status."""

    filename: str
    doc_id: str | None
    extraction: str                 # the DocumentOutcome.outcome
    source: str | None              # recorded | session_cache | fresh_ai
    status: str | None              # the invoice status after validation
    booked_usd: Decimal | None = None
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Environment:
    """What every session shares and never changes: settings, policy, the extraction setup, recorded results."""

    loaded: LoadedSettings
    policy: LoadedPolicy
    setup: ExtractionSetup
    recorded: RecordedExtractions
    template: Path

    @classmethod
    def load(cls, root: Path | None = None, *, template_cache: Path | None = None,
             history: bool = False) -> Environment:
        """Sessions start from reference data only (no invoices, entries or balances). ``history`` seeds a
        year of synthetic transactions instead: a fixture for engine tests and evaluations, never for visitors."""
        loaded = load_settings(root)
        paths = loaded.settings.paths
        return cls(loaded, load_policy(loaded.root), load_setup(loaded),
                   RecordedExtractions(loaded.path(paths.recorded_extractions), writable=False),
                   template_for(loaded.path(paths.company_dir), template_cache, history=history))

    @property
    def as_of(self) -> date:
        return date.fromisoformat(self.loaded.settings.app.demo_as_of)

    @property
    def fiscal_year_start(self) -> date:
        return date(self.as_of.year, 1, 1)

    def sample_paths(self) -> list[Path]:
        folder = self.loaded.path(self.loaded.settings.paths.samples_dir)
        return sorted(p for p in folder.iterdir() if p.suffix.lower() in (".pdf", ".docx", ".xlsx"))


class Session:
    def __init__(self, env: Environment, workspace: Workspace) -> None:
        self.env = env
        self.workspace = workspace
        # Fresh paid results of this session are reused within it, and vanish with it.
        self.session_cache = SessionExtractions()

    # ------------------------------------------------------------------------------ lifecycle

    @classmethod
    def start(cls, env: Environment, *, base: Path | None = None) -> Session:
        return cls(env, Workspace.create(env.template, base))

    @classmethod
    def resume(cls, env: Environment, session_id: str, *, base: Path | None = None) -> Session | None:
        workspace = Workspace.open(session_id, base)
        return cls(env, workspace) if workspace is not None else None

    @property
    def session_id(self) -> str:
        return self.workspace.session_id

    def reset(self) -> None:
        """Back to the seeded company: every document, decision and upload of this session is discarded."""
        self.workspace.reset(self.env.template)
        self.session_cache = SessionExtractions()

    def end(self) -> None:
        self.workspace.destroy()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self.workspace.ledger)
        try:
            yield conn
        finally:
            conn.close()
        self.workspace.touch()

    @contextmanager
    def reader(self) -> Iterator[sqlite3.Connection]:
        conn = connect_readonly(self.workspace.ledger)
        try:
            yield conn
        finally:
            conn.close()

    @property
    def policy(self):
        return self.env.policy.policy

    def cache(self) -> LayeredCache:
        return LayeredCache(self.env.recorded, self.session_cache)

    # ------------------------------------------------------------------------------ processing

    def process_files(self, files: list[tuple[str, bytes]], *, actor: Actor, origin: str = "upload",
                      mode: str = "cache_only", allow_api: bool = False, provider=None,
                      guard: SpendGuard | None = None,
                      on_progress: Callable[[ProcessedDocument, int], None] | None = None) -> list[ProcessedDocument]:
        """Intake → extraction → register → record → validate, one document at a time.

        Extraction finishes before the document's write transactions open. One document's failure never
        stops the others, and each document's ledger changes are committed on their own.
        """
        results: list[ProcessedDocument] = []

        def handle(outcome: DocumentOutcome, total: int) -> None:
            data = files[outcome.seq - 1][1] if 0 < outcome.seq <= len(files) else None
            item = self._register(outcome, actor=actor, origin=origin, data=data)
            results.append(item)
            if on_progress is not None:
                on_progress(item, total)

        extract_files(self.env.setup, files, cache=self.cache(), mode=mode, allow_api=allow_api,
                      provider=provider, guard=guard, on_outcome=handle)
        return results

    def process_samples(self, names: list[str] | None = None, *, actor: Actor, **kwargs) -> list[ProcessedDocument]:
        paths = [p for p in self.env.sample_paths() if names is None or p.name in names]
        return self.process_files([(p.name, p.read_bytes()) for p in paths], actor=actor, origin="sample",
                                  **kwargs)

    def _register(self, outcome: DocumentOutcome, *, actor: Actor, origin: str,
                  data: bytes | None = None) -> ProcessedDocument:
        intake = outcome.intake
        item = ProcessedDocument(intake.filename, None, outcome.outcome, outcome.source, None,
                                 outcome.booked_usd, list(outcome.notes))
        if outcome.outcome in ("not_cached", "not_authorized", "budget_refused", "ai_unavailable"):
            return item                  # nothing was decided about the document itself; it is not registered
        with self.connection() as conn:
            doc_id = wf.register_document(conn, origin=origin, filename=intake.filename, sha256=intake.sha256,
                                          file_format=intake.source_format, actor=actor)
            item.doc_id = doc_id
            if origin == "upload" and intake.ok and data is not None:
                self._keep_upload(doc_id, intake.source_format, data)
            wf.record_extraction(conn, doc_id, outcome, actor=actor)
            if outcome.extracted:
                ev = wf.validate(conn, Reference(conn), self.policy, doc_id, trigger="processing")
                item.status = ev.status
            else:
                item.status = conn.execute("SELECT status FROM invoices WHERE doc_id = ?", (doc_id,)).fetchone()[0]
        return item

    def _keep_upload(self, doc_id: str, source_format: str, data: bytes) -> None:
        """A file that passed intake is kept in the session's own folder (for its preview) until reset or
        expiry. The name comes from the document id, never from the uploaded filename."""
        (self.workspace.uploads / f"{doc_id}{UPLOAD_SUFFIXES[source_format]}").write_bytes(data)

    def upload_path(self, doc_id: str) -> Path | None:
        for suffix in UPLOAD_SUFFIXES.values():
            path = self.workspace.uploads / f"{doc_id}{suffix}"
            if path.is_file():
                return path
        return None

    def revalidate(self, doc_id: str) -> wf.Evaluation:
        with self.connection() as conn:
            return wf.validate(conn, Reference(conn), self.policy, doc_id, trigger="revalidation")

    def evaluation(self, doc_id: str) -> wf.Evaluation:
        """The controls as they would answer now (read-only; nothing is recorded)."""
        with self.reader() as conn:
            return wf.evaluate(conn, Reference(conn), self.policy, doc_id)

    # ------------------------------------------------------------------------------ actions

    def correct(self, doc_id: str, *, field: str, value: str, reason: str, evidence: str, actor: Actor,
                department: str | None = None) -> wf.Evaluation:
        with self.connection() as conn:
            return wf.apply_correction(conn, Reference(conn), self.policy, doc_id, field=field, value=value,
                                       reason=reason, evidence=evidence, actor=actor, department=department)

    def register_vendor(self, doc_id: str, *, legal_name: str, account: str, department: str, terms_days: int,
                        reason: str, requested_by: Actor, approved_by: Actor) -> tuple[str, list[str]]:
        """Register an invoice's unknown vendor for this session (unverified until Treasury verifies its bank
        details) and validate again every invoice that printed its name."""
        with self.connection() as conn:
            return wf.register_vendor(conn, Reference(conn), self.policy, doc_id, legal_name=legal_name,
                                      account=account, department=department, terms_days=terms_days, reason=reason,
                                      requested_by=requested_by, approved_by=approved_by)

    def recommend_account(self, doc_id: str, *, provider=None, guard=None, live: bool = False):
        """An account and department to pre-fill for an invoice whose vendor has no default coding (AI when
        ``live``, otherwise keyword suggestions). A recommendation only; nothing is recorded or applied."""
        with self.reader() as conn:
            ref = Reference(conn)
            facts = wf.evaluate(conn, ref, self.policy, doc_id).analysis.facts
            return recommend_account(loaded=self.env.loaded, ref=ref, policy=self.policy, facts=facts,
                                     provider=provider, guard=guard, live=live)

    def approve(self, doc_id: str, *, actor: Actor, comment: str = "") -> None:
        with self.connection() as conn:
            wf.approve(conn, Reference(conn), self.policy, doc_id, actor=actor, comment=comment)

    def reject(self, doc_id: str, *, actor: Actor, reason: str, duplicate: bool = False) -> None:
        with self.connection() as conn:
            wf.reject(conn, doc_id, actor=actor, reason=reason, duplicate=duplicate)

    def request_review(self, doc_id: str, *, actor: Actor, note: str) -> None:
        with self.connection() as conn:
            wf.request_review(conn, doc_id, actor=actor, note=note)

    def post(self, doc_id: str, *, actor: Actor) -> str:
        with self.connection() as conn:
            return wf.post(conn, Reference(conn), self.policy, doc_id, actor=actor)

    def release_payment_hold(self, doc_id: str, *, actor: Actor, verified: bool, reason: str,
                             new_bank_last4: str | None = None) -> None:
        with self.connection() as conn:
            wf.release_payment_hold(conn, doc_id, actor=actor, verified=verified, reason=reason,
                                    new_bank_last4=new_bank_last4)

    def pay(self, doc_ids: list[str], *, actor: Actor, payment_date: date | None = None) -> list[str]:
        with self.connection() as conn:
            return wf.pay(conn, self.policy, doc_ids, actor=actor, payment_date=payment_date or self.env.as_of)

    def reverse(self, doc_id: str, *, actor: Actor, reason: str) -> str:
        with self.connection() as conn:
            return wf.reverse(conn, Reference(conn), doc_id, actor=actor, reason=reason)

    def set_period(self, period: str, *, status: str, actor: Actor, reason: str) -> None:
        with self.connection() as conn:
            wf.set_period(conn, period, status=status, actor=actor, reason=reason)

    # ------------------------------------------------------------------------------ reports

    def cash_flow(self) -> st.CashFlow:
        with self.reader() as conn:
            return st.cash_flow(conn, (self.policy.accounting.accounts.cash,), start=self.env.fiscal_year_start, end=self.env.as_of)

    def reconciliations(self) -> list[st.Reconciliation]:
        accounts = self.policy.accounting.accounts
        with self.reader() as conn:
            return st.reconciliations(conn, ap_account=accounts.ap, grni_account=accounts.grni,
                                      as_of=self.env.as_of, fiscal_year_start=self.env.fiscal_year_start)

    def trial_balance(self, through: date | None = None) -> st.TrialBalance:
        with self.reader() as conn:
            return st.trial_balance(conn, through=through)

    def balance_sheet(self, as_of: date | None = None) -> st.BalanceSheet:
        with self.reader() as conn:
            return st.balance_sheet(conn, as_of or self.env.as_of, fiscal_year_start=self.env.fiscal_year_start)

    def income_statement(self, start: date | None = None, end: date | None = None) -> st.IncomeStatement:
        with self.reader() as conn:
            return st.income_statement(conn, start=start or self.env.fiscal_year_start, end=end or self.env.as_of)

    def ap_aging(self, as_of: date | None = None) -> st.Aging:
        with self.reader() as conn:
            return st.ap_aging(conn, as_of or self.env.as_of)

    def pipeline(self) -> list[dict]:
        with self.reader() as conn:
            return st.pipeline(conn)

    def vendor_analysis(self) -> list[dict]:
        with self.reader() as conn:
            return st.vendor_analysis(conn, start=self.env.fiscal_year_start, end=self.env.as_of)

    def department_analysis(self) -> list[dict]:
        with self.reader() as conn:
            return st.department_analysis(conn, start=self.env.fiscal_year_start, end=self.env.as_of)

    def risk_summary(self) -> dict:
        with self.reader() as conn:
            return st.risk_summary(conn)

    def drill_down(self, account: str, **kwargs) -> list[dict]:
        with self.reader() as conn:
            return st.drill_down(conn, account, **kwargs)


def operator_opt_in(public, environ) -> tuple[bool, str]:
    """Whether the operator switched public live AI on and stated the provider-side hard limit behind it.

    Both are environment variables (Streamlit exports root-level secrets to the environment). The limit is
    the operator's statement of the hard spending limit set at the AI provider; the application cannot read the
    provider's settings, so it only refuses to run without one. Never contains a secret."""
    if (environ.get(public.opt_in_env_var) or "").strip().lower() != "on":
        return False, f"public live AI is not switched on ({public.opt_in_env_var} is not 'on')"
    raw = (environ.get(public.provider_limit_env_var) or "").strip()
    try:
        limit = Decimal(raw)
    except ArithmeticError:
        limit = None
    if limit is None or not limit.is_finite() or limit <= 0 or limit > public.max_provider_limit_usd:
        return False, (f"no provider-side hard limit is stated ({public.provider_limit_env_var} must be an amount "
                       f"above 0 and at most {public.max_provider_limit_usd})")
    return True, f"provider-side hard limit stated by the operator: USD {limit}"


def app_guard(loaded: LoadedSettings, environ, base: Path | None = None) -> SpendGuard | GuardChain:
    """The spending guard of the application's live AI: the public daily cap, and, when the development spend
    ledger is named in the environment (a developer's local run), the lifetime development budget as well, in the
    same ledger the development tools use, so local testing can never spend past it."""
    guard = public_guard(loaded, base)
    dev_ledger = str(environ.get(loaded.settings.development.spend_ledger_env_var, "")).strip()
    if not dev_ledger:
        return guard
    return GuardChain(guard, SpendGuard(Path(dev_ledger), loaded.settings.development.lifetime_budget_usd,
                                        period="lifetime", label="development lifetime spend"))


def public_guard(loaded: LoadedSettings, base: Path | None = None) -> SpendGuard:
    """The process-wide daily cap shared by every visitor (persisted beside the session workspaces)."""
    base = Path(base) if base else default_base()
    base.mkdir(parents=True, exist_ok=True)
    return SpendGuard(base / "public_spend.db", loaded.settings.public.daily_budget_usd, period="daily",
                      label="public daily AI spend")
