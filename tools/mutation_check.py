"""Mutation check: every accounting, workflow and security safeguard must be caught by the tests.

Each mutant disables one safeguard (in the raw bytes of one or more files), runs the tests that should notice,
and restores the original bytes. A mutant the tests do not catch ("SURVIVED") means a safeguard has no test.
The original bytes are restored after every mutant, and verified at the end; run this on a clean tree.

    python tools/mutation_check.py [--only ID ...]
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "src/apfi/db/schema.sql"
INVARIANTS = "tests/unit/test_ledger_invariants.py"
WORKFLOW = "tests/integration/test_workflow.py"
SERVICES = "tests/integration/test_services.py"


@dataclass(frozen=True)
class Mutant:
    id: str
    safeguard: str
    edits: tuple[tuple[str, str, str], ...]        # (file, original text, mutated text)
    tests: tuple[str, ...]


def m(id_, safeguard, edits, *tests):
    return Mutant(id_, safeguard, tuple(edits), tuple(tests))


MUTANTS = [
    # ---- the ledger's own rules (database triggers and indexes)
    m("M01", "a journal entry posts only when debits equal credits",
      [(SCHEMA, "THEN RAISE(ABORT, 'debits must equal credits')", "THEN NULL")], INVARIANTS),
    m("M24", "personas and their permissions never change at runtime",
      [(SCHEMA, "BEGIN SELECT RAISE(ABORT, 'personas and their permissions never change'); END;", "BEGIN SELECT 1; END;")],
      INVARIANTS),
    m("M02", "nothing posts into a closed period",
      [(SCHEMA, "THEN RAISE(ABORT, 'the accounting period is closed')", "THEN NULL")], INVARIANTS),
    m("M03", "only an approved invoice without a posting hold is posted",
      [(SCHEMA, "THEN RAISE(ABORT, 'only an approved invoice without a posting hold can be posted')", "THEN NULL")],
      INVARIANTS),
    m("M04", "posted journal lines are immutable",
      [(SCHEMA, "SELECT RAISE(ABORT, 'journal lines are never changed');", "SELECT 1;")], INVARIANTS),
    m("M05", "one journal entry per document (no double posting)",
      [(SCHEMA, "CREATE UNIQUE INDEX journal_entries_one_per_document", "CREATE INDEX journal_entries_one_per_document")],
      INVARIANTS),
    m("M06", "an invoice on hold is never paid (database and workflow)",
      [(SCHEMA, "THEN RAISE(ABORT, 'an invoice on hold cannot be paid')", "THEN NULL"),
       ("src/apfi/workflow/lifecycle.py", "        if hold:\n            raise WorkflowError(f\"{doc_id} has an active hold",
        "        if False:\n            raise WorkflowError(f\"{doc_id} has an active hold")],
      INVARIANTS, WORKFLOW, SERVICES),
    m("M07", "segregation of duties: a corrector never approves",
      [(SCHEMA, "SELECT RAISE(ABORT, 'segregation of duties: the person who corrected this invoice cannot approve it');",
        "SELECT 1;")], INVARIANTS, WORKFLOW),
    m("M08", "an approval never exceeds the approver's limit",
      [(SCHEMA, "SELECT RAISE(ABORT, 'the approval exceeds the approver''s limit');", "SELECT 1;")],
      INVARIANTS, WORKFLOW),
    m("M09", "only treasury releases a bank-detail payment hold",
      [(SCHEMA, "SELECT RAISE(ABORT, 'only treasury releases a bank-detail payment hold');", "SELECT 1;")],
      INVARIANTS, WORKFLOW),
    m("M10", "payments go only to the bank account on file",
      [(SCHEMA, "SELECT RAISE(ABORT, 'payments go only to an active vendor''s bank account on file');", "SELECT 1;")],
      INVARIANTS, WORKFLOW),
    # ---- the workflow
    m("M11", "a person approves only with the approval permission",
      [("src/apfi/workflow/lifecycle.py", '    _require(conn, actor, APPROVE_PERMISSIONS.get(actor.role, "approve"))\n',
        "")], WORKFLOW, SERVICES),
    m("M12", "a bank-detail change blocks payment only, not posting",
      [("src/apfi/controls/catalog.py",
        '"Treasury before payment.", "payment", "POL-VND 4"', '"Treasury before payment.", "posting_and_payment", "POL-VND 4"')],
      WORKFLOW, SERVICES),
    m("M13", "LOW confidence never posts (CTL-03 safety net)",
      [("src/apfi/controls/checks.py", '    if level == "LOW" and not others_block:', '    if False:')],
      "tests/unit/test_control_safeguards.py", WORKFLOW, SERVICES),
    m("M14", "a duplicate with the same invoice number is caught",
      [("src/apfi/controls/duplicates.py", "    if exact:\n        return found(", "    if False:\n        return found(")],
      "tests/unit/test_control_safeguards.py", WORKFLOW, SERVICES),
    m("M15", "a credit note reduces AP (negative total)",
      [("src/apfi/workflow/facts.py", "-abs(", "abs(")], "tests/unit/test_facts.py", WORKFLOW),
    # ---- AI spending and authorization
    m("M16", "a paid call needs explicit authorization",
      [("src/apfi/extract/engine.py", "    if not allow_api:\n", "    if False:\n")],
      "tests/unit/test_extract_engine.py", SERVICES),
    m("M17", "the spending cap refuses a reservation over the cap",
      [("src/apfi/security/spend.py", "if settled + reserved + micro > cap_to_micro(self.cap):", "if False:")],
      "tests/unit/test_spend_guard.py", "tests/unit/test_guard_chain.py"),
    m("M18", "a refused chain releases the reservations already granted",
      [("src/apfi/security/spend.py", '                    earlier.settle(held, Decimal("0"))', "                    pass")],
      "tests/unit/test_guard_chain.py"),
    m("M19", "a paid call is never made without a spending guard",
      [("src/apfi/extract/engine.py", "    if guard is None:\n        outcome.outcome = \"budget_refused\"",
        "    if False:\n        outcome.outcome = \"budget_refused\"")], "tests/unit/test_extract_engine.py"),
    # ---- isolation and read-only access
    m("M20", "reports and the assistant read through a read-only connection",
      [("src/apfi/db/connection.py", '"?mode=ro"', '""'),
       ("src/apfi/db/connection.py", 'conn.execute("PRAGMA query_only = ON")', 'conn.execute("PRAGMA query_only = OFF")')],
      SERVICES),
    m("M21", "a session id is never a path",
      [("src/apfi/db/workspace.py", '        if not _SESSION_ID.match(session_id or ""):\n', "        if False:\n")],
      SERVICES),
    m("M22", "the runtime never reads the evaluation answers",
      [("src/apfi/services.py", "UPLOAD_SUFFIXES = {",
        'EXPECTED = "evaluation/ground_truth/demo_invoices.json"\nUPLOAD_SUFFIXES = {')],
      "tests/unit/test_ground_truth_isolation.py"),
    m("M23", "a cached template is never reused after a schema change",
      [("src/apfi/db/workspace.py", "for part in (data_fingerprint(Path(data_dir)), schema_sql(), ",
        "for part in (data_fingerprint(Path(data_dir)), ")], SERVICES),
    # ---- the assistant, the public session and the application (Batch 4)
    m("M25", "the assistant refuses action, secret and instruction requests before reading anything",
      [("src/apfi/assistant/safety.py", "        if pattern.search(text):\n            return reason",
        "        if False:\n            return reason")],
      "tests/unit/test_assistant_safety.py", "tests/integration/test_assistant.py"),
    m("M26", "an answer's citations must name records that were actually retrieved",
      [("src/apfi/assistant/service.py", "cited = [s for s in dict.fromkeys(out.source_ids) if s in known]",
        "cited = [s for s in dict.fromkeys(out.source_ids) if s in known or s.startswith('S')]")],
      "tests/integration/test_assistant.py"),
    m("M27", "amounts in a live answer that are not in its sources are flagged",
      [("src/apfi/assistant/service.py", "unverified = unverified_amounts(text, all_amounts)", "unverified = []")],
      "tests/integration/test_assistant.py"),
    m("M28", "each session's AI request limits are enforced",
      [("src/apfi/security/limits.py", "        if self.remaining(kind) < n:\n", "        if False:\n")],
      "tests/unit/test_limits.py"),
    m("M29", "the process-wide per-minute request limit is enforced",
      [("src/apfi/security/limits.py", "if self.per_minute <= 0 or len(self._times) >= self.per_minute:",
        "if self.per_minute <= 0:")],
      "tests/unit/test_limits.py"),
    m("M30", "the session's reader (reports, pages, assistant) never opens a writable connection",
      [("src/apfi/services.py", "        conn = connect_readonly(self.workspace.ledger)\n",
        "        conn = connect(self.workspace.ledger)\n")], SERVICES),
    m("M31", "a page error never shows its details to the visitor",
      [("app/ui.py", "        except Exception:  # noqa: BLE001 - every page error is caught here\n"
                     "            reference = uuid.uuid4().hex[:8].upper()\n",
        "        except Exception as exc:  # noqa: BLE001 - every page error is caught here\n"
        "            reference = str(exc)\n")], "tests/app/test_app_pages.py::"
      "test_a_page_error_shows_a_reference_code_never_the_exception"),
    m("M32", "reset restores the seeded books",
      [("src/apfi/db/workspace.py", "        os.replace(tmp, self.ledger)\n", "        tmp.unlink()\n")],
      SERVICES, "tests/app/test_app_pages.py"),
    m("M33", "every visitor gets a new, unguessable workspace",
      [("src/apfi/db/workspace.py", "        session_id = uuid.uuid4().hex\n",
        "        session_id = '0' * 32\n")], SERVICES, "tests/app/test_app_pages.py"),
    m("M34", "an assistant answer keeps no address a browser could load or offer",
      [("src/apfi/assistant/safety.py", '    text = _URL.sub("[link removed]", text)\n', "")],
      "tests/unit/test_assistant_safety.py"),
    m("M35", "text shown through Markdown cannot form a link or an image",
      [("app/ui.py", '.replace("[", "\\\\[").replace("]", "\\\\]").replace("<", "\\\\<")', "")],
      "tests/app/test_ui_text.py"),
    m("M36", "a call's cost is rounded up, never booked below what it cost",
      [("src/apfi/providers/pricing.py", "    return raw.quantize(SIX_PLACES, rounding=ROUND_CEILING)",
        "    return raw.quantize(SIX_PLACES)")], "tests/unit/test_provider.py"),
    m("M37", "goods that require a PO are never coded before the PO is known",
      [("src/apfi/classify/coding.py", "        plan.waits_for_po = True\n", "        plan.waits_for_po = False\n"),
       ("src/apfi/classify/coding.py", "                             \"PO (coding guide 1.1, POL-AP 5.1)\")\n        return plan\n",
        "                             \"PO (coding guide 1.1, POL-AP 5.1)\")\n        plan.problems.clear()\n")],
      "tests/integration/test_workflow.py"),
    m("M38", "coding that waits for a PO blocks by itself unless CTL-02 or CTL-09 already blocks",
      [("src/apfi/controls/checks.py", "    if coding.problems and coding.waits_for_po and po_unresolved:",
        "    if coding.problems and coding.waits_for_po:")], "tests/unit/test_control_safeguards.py"),
    m("M39", "the provider's billing limit is never retried and stops every later request",
      [("src/apfi/providers/openai_responses.py", "        if self.blocked:\n            return ProviderResult(",
        "        if False:\n            return ProviderResult(")], "tests/unit/test_provider.py"),
    m("M40", "public live AI needs the operator's opt-in and a stated provider-side hard limit",
      [("src/apfi/services.py", "    if limit is None or not limit.is_finite() or limit <= 0 or limit > public.max_provider_limit_usd:",
        "    if limit is None:")], "tests/unit/test_public_opt_in.py"),
    m("M41", "a record named by its exact identifier is retrieved first",
      [("src/apfi/assistant/index.py", "        named = self._named(query, eligible)\n", "        named = []\n")],
      "tests/unit/test_assistant_retrieval.py"),
    m("M42", "a vendor registered in the session is never reported as verified",
      [("src/apfi/controls/checks.py", "    if v.risk == UNVERIFIED_VENDOR:\n        return result(\"CTL-04\"",
        "    if False:\n        return result(\"CTL-04\"")], "tests/integration/test_new_vendors.py"),
    m("M43", "a vendor with no bank account on file is paid only after Treasury verifies its bank details",
      [("src/apfi/workflow/lifecycle.py", "    if not verified and on_file is not None and on_file[0] == NO_ACCOUNT_ON_FILE:",
        "    if False:")], "tests/integration/test_new_vendors.py"),
    m("M44", "a new vendor is approved by someone with approval authority",
      [("src/apfi/workflow/lifecycle.py", "    _require(conn, approved_by, \"approve\")\n", "")],
      "tests/integration/test_new_vendors.py"),
    m("M45", "only an earlier submission makes a document a duplicate",
      [("src/apfi/reference/lookups.py", "_BEFORE = \"AND rowid < COALESCE(", "_BEFORE = \"AND rowid <> COALESCE(")],
      "tests/integration/test_new_vendors.py"),
    m("M46", "an AI-recommended account outside the eligible accounts is discarded",
      [("src/apfi/classify/recommend.py", "    if account not in accounts:\n", "    if account == \"\":\n")],
      "tests/integration/test_new_vendors.py"),
    m("M47", "switching live AI off in the secrets takes effect without a reboot",
      [("app/state.py", "    return _ai_runtime(runtime_inputs())\n", "    return _ai_runtime(\"\")\n")],
      "tests/app/test_runtime_follows_secrets.py"),
]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(mutant: Mutant) -> tuple[str, float]:
    originals: dict[Path, bytes] = {}
    try:
        for file, old, new in mutant.edits:
            path = ROOT / file
            data = originals.setdefault(path, path.read_bytes())
            current = path.read_bytes()
            old_b, new_b = old.encode("utf-8"), new.encode("utf-8")
            if current.count(old_b) != 1:
                return f"NOT APPLIED ({file}: target found {current.count(old_b)} times)", 0.0
            path.write_bytes(current.replace(old_b, new_b))
            assert data is not None
        started = time.perf_counter()
        proc = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *mutant.tests],
                              cwd=ROOT, capture_output=True, text=True)
        elapsed = time.perf_counter() - started
        return ("caught" if proc.returncode != 0 else "SURVIVED"), elapsed
    finally:
        for path, data in originals.items():
            path.write_bytes(data)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args()
    files = {ROOT / f for mu in MUTANTS for f, _, _ in mu.edits}
    before = {p: _sha(p) for p in files}
    results = []
    for mutant in MUTANTS:
        if args.only and mutant.id not in args.only:
            continue
        outcome, seconds = run(mutant)
        results.append((mutant, outcome))
        print(f"{mutant.id}  {outcome:10}  {seconds:5.1f}s  {mutant.safeguard}", flush=True)
    restored = all(_sha(p) == h for p, h in before.items())
    caught = sum(o == "caught" for _, o in results)
    print(f"\n{caught}/{len(results)} caught; source files restored: {'yes' if restored else 'NO'}")
    return 0 if caught == len(results) and restored else 1


if __name__ == "__main__":
    sys.exit(main())
