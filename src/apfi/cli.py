"""Command line: ``apfi doctor | seed | plan | process | record | spend``.

``record`` is the only command that can spend money. It needs ``--allow-api`` and ``--budget-usd``, and every
paid call is bounded by that budget *and* the lifetime development cap (``development.lifetime_budget_usd``)
kept in the spending ledger named by ``APFI_DEV_SPEND_LEDGER``. The API key is reported only as present or
absent.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

from apfi.accounting.journal import Actor
from apfi.money import MoneyError, spending_limit

CLI_ACTOR = Actor("ap_clerk", "Command line")
DOCUMENT_SUFFIXES = (".pdf", ".docx", ".xlsx", ".doc", ".xls", ".xlsm", ".docm", ".txt", ".exe", ".png")


def _batches(env, files: list[tuple[str, bytes]]) -> list[list[tuple[str, bytes]]]:
    """Development tools take any number of files, in batches of the configured per-batch limit."""
    size = env.loaded.settings.extraction.limits.max_documents
    return [files[i:i + size] for i in range(0, len(files), size)]


def _files(inputs: list[str]) -> list[tuple[str, bytes]]:
    paths: list[Path] = []
    for item in inputs:
        path = Path(item)
        if path.is_dir():
            # A folder contributes its documents only (a catalog or notes file beside them is not input).
            paths.extend(sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in DOCUMENT_SUFFIXES))
        elif path.is_file():
            paths.append(path)
        else:
            raise SystemExit(f"not found: {item}")
    return [(p.name, p.read_bytes()) for p in paths]


def _env():
    from apfi.services import Environment

    return Environment.load()


def _dev_guard(env):
    import os

    from apfi.security.spend import SpendGuard

    dev = env.loaded.settings.development
    ledger = os.environ.get(dev.spend_ledger_env_var)
    return SpendGuard(Path(ledger) if ledger else None, dev.lifetime_budget_usd, period="lifetime",
                      label="development lifetime spend")


# ---------------------------------------------------------------------------------- commands


def cmd_doctor(args) -> int:
    from apfi.providers.openai_responses import credential_status, dotenv_path

    env = _env()
    s = env.loaded.settings
    print(f"settings      {env.loaded.sha256[:12]}  policy {env.policy.sha256[:12]}")
    print(f"template      {env.template.name}")
    print(f"recorded      {len(env.recorded.records())} extraction(s) in {s.paths.recorded_extractions}")
    print(f"samples       {len(env.sample_paths())}")
    print(f"credential    {credential_status(s.ai.api_key_env_var, dotenv_path(env.loaded.root)).describe()}")
    status = _dev_guard(env).status()
    print(f"dev spend     {status.problem or f'USD {status.settled} settled, {status.reserved} reserved, '
                                            f'{status.remaining} remaining of {status.cap}'}")
    return 0


def cmd_seed(args) -> int:
    from apfi.db.seed import build_template

    env = _env()
    out = Path(args.out)
    if out.exists():
        raise SystemExit(f"{out} exists; choose a new path")
    print(build_template(env.loaded.path(env.loaded.settings.paths.company_dir), out))
    return 0


def _plan(env, files, mode):
    from apfi.extract.engine import intake_limits, plan_document
    from apfi.extract.intake import intake_batch

    cache = env.recorded
    return [plan_document(env.setup, intake, cache, mode=mode)
            for batch in _batches(env, files) for intake in intake_batch(batch, intake_limits(env.loaded))]


def cmd_plan(args) -> int:
    env = _env()
    entries = _plan(env, _files(args.input), args.mode)
    total_est = sum((e.est_cost_usd for e in entries), Decimal("0"))
    total_res = sum((e.reserve_usd for e in entries), Decimal("0"))
    for e in entries:
        state = "recorded" if e.cached else ("needs AI" if e.needs_api else e.intake_status)
        print(f"{e.filename:44} {e.source_format:5} pages={e.pages!s:3} {state:10} "
              f"est=USD {e.est_cost_usd:.4f} worst=USD {e.reserve_usd:.4f}")
    print(f"total: {sum(e.needs_api for e in entries)} paid call(s), estimate USD {total_est:.4f}, "
          f"worst case USD {total_res:.4f} (nothing was sent)")
    return 0


def cmd_spend(args) -> int:
    status = _dev_guard(_env()).status()
    if status.problem:
        print(status.problem)
        return 1
    print(f"settled USD {status.settled}  open reservations USD {status.reserved}  "
          f"remaining USD {status.remaining} of USD {status.cap}")
    return 0


def cmd_record(args) -> int:
    from apfi.extract.engine import extract_files
    from apfi.extract.store import RecordedExtractions
    from apfi.providers.openai_responses import (
        OpenAIResponsesProvider, check_model_access, credential_status, dotenv_path, make_client,
    )
    from apfi.security.spend import GuardChain, SpendGuard

    if not args.allow_api:
        raise SystemExit("record makes paid AI calls: pass --allow-api to authorize them")
    try:
        budget = spending_limit(args.budget_usd)
    except MoneyError as exc:
        raise SystemExit(f"--budget-usd: {exc}") from None
    env = _env()
    ai = env.loaded.settings.ai
    dotenv = dotenv_path(env.loaded.root)
    if not credential_status(ai.api_key_env_var, dotenv).present:
        raise SystemExit("no API key is configured; nothing was sent")
    files = _files(args.input)
    plan = _plan(env, files, "cache_first")
    worst = sum((e.reserve_usd for e in plan), Decimal("0"))
    dev = _dev_guard(env)
    lifetime = dev.status()
    if lifetime.problem:
        raise SystemExit(f"development spending ledger: {lifetime.problem}; nothing was sent")
    print(f"{sum(e.needs_api for e in plan)} paid call(s); worst case USD {worst:.4f}; run budget USD {budget}; "
          f"lifetime remaining USD {lifetime.remaining}")
    client = make_client(ai, dotenv)
    access = check_model_access(client, env.setup.spec.id)
    print(f"model {access.model_id}: {access.detail}")
    if not access.accessible:
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        guard = GuardChain(SpendGuard(Path(tmp) / "run.db", budget, label="this run"), dev)
        provider = OpenAIResponsesProvider(ai, env.setup.spec, client=client)
        cache = RecordedExtractions(env.loaded.path(env.loaded.settings.paths.recorded_extractions), writable=True)
        outcomes = [o for batch in _batches(env, files)
                    for o in extract_files(env.setup, batch, cache=cache, mode="cache_first", allow_api=True,
                                           provider=provider, guard=guard)]
    booked = Decimal("0")
    for o in outcomes:
        booked += o.booked_usd or Decimal("0")
        level = o.confidence.level if o.confidence else "-"
        print(f"{o.intake.filename:44} {o.outcome:18} {o.source or '-':10} confidence={level:6} "
              f"booked=USD {o.booked_usd or Decimal('0'):.6f}")
        for note in o.notes:
            print(f"    note: {note}")
    after = dev.status()
    print(f"this run booked USD {booked:.6f}; lifetime settled USD {after.settled}, remaining USD {after.remaining}")
    return 0 if all(o.extracted or o.outcome in ("intake_failed", "no_text_layer") for o in outcomes) else 1


def cmd_process(args) -> int:
    from apfi.services import Session

    env = _env()
    session = Session.start(env)
    try:
        if args.input:
            results = [r for batch in _batches(env, _files(args.input))
                       for r in session.process_files(batch, actor=CLI_ACTOR, mode="cache_only")]
        else:
            results = session.process_samples(actor=CLI_ACTOR, mode="cache_only")
        for r in results:
            print(f"{r.filename:44} {r.doc_id or '-':11} {r.extraction:14} {r.status or '-'}")
            if r.doc_id:
                ev = session.evaluation(r.doc_id) if r.status not in (None, "extraction_failed") else None
                for c in (ev.results if ev else []):
                    if c.outcome in ("fail", "review"):
                        print(f"    {c.control_id} {c.outcome}: {c.explanation}")
        for rec in session.reconciliations():
            print(f"reconciliation {rec.name}: {'OK' if rec.reconciled else 'DIFFERENCE'}")
    finally:
        if not args.keep:
            session.end()
        else:
            print(f"workspace kept: {session.workspace.root}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="apfi", description="AP Intelligence Platform tools")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="health checks (sends nothing)").set_defaults(func=cmd_doctor)
    p = sub.add_parser("seed", help="build a seeded ledger from the company data")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_seed)
    p = sub.add_parser("plan", help="intake and cost estimate (sends nothing)")
    p.add_argument("--input", nargs="+", required=True)
    p.add_argument("--mode", default="cache_first", choices=("cache_only", "cache_first", "live"))
    p.set_defaults(func=cmd_plan)
    p = sub.add_parser("process", help="process files in a temporary session (recorded extractions only)")
    p.add_argument("--input", nargs="*")
    p.add_argument("--keep", action="store_true", help="keep the temporary workspace")
    p.set_defaults(func=cmd_process)
    p = sub.add_parser("record", help="record extractions with paid AI calls (development, budgeted)")
    p.add_argument("--input", nargs="+", required=True)
    p.add_argument("--allow-api", action="store_true")
    p.add_argument("--budget-usd", required=True)
    p.set_defaults(func=cmd_record)
    sub.add_parser("spend", help="development spending status").set_defaults(func=cmd_spend)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
