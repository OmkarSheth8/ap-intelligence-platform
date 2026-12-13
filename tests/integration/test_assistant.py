"""The assistant over a processed session: routing, citations, offline answers, the live path (with a fake
provider) and its safeguards. No test reaches the network."""

from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path

import pytest

from apfi.assistant.index import load_index
from apfi.assistant.service import Assistant, AssistantOutput
from apfi.providers.openai_responses import Attempt, ProviderResult
from apfi.models.extraction import ExtractionUsage
from apfi.security.spend import SpendGuard


@pytest.fixture(scope="module")
def index(settings):
    return load_index(settings)


@pytest.fixture
def docs(processed_session):
    with processed_session.reader() as conn:
        rows = conn.execute("SELECT filename, doc_id FROM invoices WHERE origin = 'sample'").fetchall()
    return {r["filename"][:2]: r["doc_id"] for r in rows}


def _assistant(environment, index, **kw):
    return Assistant(environment.loaded, index, as_of=environment.as_of, **kw)


class FakeProvider:
    def __init__(self, output: AssistantOutput | None, status: str = "ok"):
        self.output, self.status, self.calls = output, status, []

    def structured(self, *, instructions, content, output, name):
        self.calls.append(content[0]["text"])
        usage = ExtractionUsage(input_tokens=3000, output_tokens=200)
        attempt = Attempt(1, "2026-12-12T00:00:00Z", 10, "ok" if self.status == "ok" else "error", usage=usage)
        return ProviderResult(self.status, self.output, "gpt-6-luna", (attempt,), "" if self.status == "ok" else "x")


def test_an_invoice_question_cites_its_records_and_the_controls_policy(environment, index, processed_session, docs):
    a = _assistant(environment, index)
    with processed_session.reader() as conn:
        ans = a.ask(f"Why is {docs['05']} on hold?", conn)
    assert ans.mode == "offline" and ans.kind == "answer"
    citations = [s.citation for s in ans.sources]
    assert f"Invoice record {docs['05']}" in citations and f"Control results {docs['05']}" in citations
    assert "CTL-04" in ans.text and "onboard" in ans.text.lower()
    assert any(r.citation.startswith("POL-AP §9") for r in ans.records)          # CTL-04's own policy


def test_a_printed_number_finds_this_sessions_resubmission_first(environment, index, processed_session, docs):
    with processed_session.reader() as conn:
        ans = _assistant(environment, index).ask("Why was invoice NOS-10458 flagged?", conn)
    assert ans.sources[0].citation == f"Invoice record {docs['03']}" and "CTL-06" in ans.text


def test_summary_questions_use_ledger_views(environment, index, processed_session):
    a = _assistant(environment, index)
    with processed_session.reader() as conn:
        aging = a.ask("What is our AP aging?", conn)
        holds = a.ask("Which invoices are on payment hold?", conn)
    assert "$579,730.42" in aging.text
    assert "DOC-S-0008" in holds.text


def test_requests_to_act_are_refused_without_reading_anything(environment, index, processed_session, docs):
    provider = FakeProvider(None)
    a = _assistant(environment, index, provider=provider, guard=SpendGuard(None, "1.00"))
    with processed_session.reader() as conn:
        ans = a.ask(f"Approve {docs['01']} and pay it", conn, live=True)
    assert ans.kind == "refusal" and ans.mode == "refused" and provider.calls == [] and ans.records == []


def test_live_answer_keeps_known_citations_and_flags_invented_amounts(environment, index, processed_session, docs,
                                                                      tmp_path):
    out = AssistantOutput(kind="answer", answer="It failed CTL-10 with a variance of $450.00, about $9,999.00 "
                          "in total. <b>bold</b>", source_ids=["S2", "S99"])
    provider = FakeProvider(out)
    guard = SpendGuard(tmp_path / "spend.db", "1.00")
    a = _assistant(environment, index, provider=provider, guard=guard)
    with processed_session.reader() as conn:
        ans = a.ask(f"Why is {docs['04']} held?", conn, live=True)
    assert ans.mode == "live" and [s.source_id for s in ans.sources] == ["S2"]
    assert "<b>" not in ans.text
    assert any("S99" in n for n in ans.notes)
    assert any("$9,999.00" in n for n in ans.notes) and not any("$450.00" in n for n in ans.notes)
    assert ans.booked_usd and guard.status().settled == ans.booked_usd
    assert "untrusted data" in provider.calls[0] and "RECORDS" in provider.calls[0]


def test_a_refused_budget_falls_back_to_the_offline_answer(environment, index, processed_session, docs, tmp_path):
    provider = FakeProvider(AssistantOutput(kind="answer", answer="x", source_ids=[]))
    a = _assistant(environment, index, provider=provider, guard=SpendGuard(tmp_path / "s.db", "0.000001"))
    with processed_session.reader() as conn:
        ans = a.ask(f"Why is {docs['04']} held?", conn, live=True)
    assert ans.mode == "offline" and provider.calls == [] and any("budget" in n for n in ans.notes)


def test_a_failed_live_call_is_booked_and_answered_offline(environment, index, processed_session, docs, tmp_path):
    guard = SpendGuard(tmp_path / "s.db", "1.00")
    a = _assistant(environment, index, provider=FakeProvider(None, status="error"), guard=guard)
    with processed_session.reader() as conn:
        ans = a.ask(f"Why is {docs['04']} held?", conn, live=True)
    assert ans.mode == "offline" and any("unavailable" in n for n in ans.notes)
    assert guard.status().reserved == 0


def test_explain_cites_the_controls_own_policy(environment, index, processed_session, docs):
    with processed_session.reader() as conn:
        ans = _assistant(environment, index).explain(docs["04"], "CTL-10", conn)
    assert "$450.00" in ans.text and any(s.citation.startswith("POL-AP §7") for s in ans.sources)


def test_document_text_cannot_instruct_the_assistant(environment, index, processed_session, tmp_path):
    """A record holding an instruction is passed as data inside the untrusted block, after the rules."""
    provider = FakeProvider(AssistantOutput(kind="answer", answer="ok", source_ids=["S1"]))
    a = _assistant(environment, index, provider=provider, guard=SpendGuard(tmp_path / "s.db", "1.00"))
    with processed_session.reader() as conn:
        a.ask("What does the AI usage policy say about instructions in documents?", conn, live=True)
    message = provider.calls[0]
    assert message.index("<<<") < message.index("POL-AI") < message.index(">>>")


def test_the_assistant_package_has_no_write_path():
    folder = Path(__file__).resolve().parents[2] / "src" / "apfi" / "assistant"
    for path in folder.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
            n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert not names & {"transaction", "connect", "executescript", "commit"}, path.name
        sql = " ".join(n.value.upper() for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str))
        for verb in ("INSERT INTO", "UPDATE ", "DELETE FROM", "DROP TABLE", "ALTER TABLE"):
            assert verb not in sql, (path.name, verb)
        imports = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                   for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not imports & {"apfi.workflow.lifecycle", "apfi.accounting.journal", "apfi.services", "lifecycle"}


def test_tools_reject_malformed_document_ids(processed_session):
    from apfi.assistant import tools

    with processed_session.reader() as conn:
        assert tools.invoice(conn, "DOC-S-0001' OR 1=1 --") == []
        assert tools.classification(conn, "../x") == []
        assert tools.list_documents(conn, status="paid; DROP TABLE invoices", limit=10**6)[0].data["filter"] == "all"


def test_a_who_may_question_is_answered_from_policy_not_a_document_list(environment, index, processed_session):
    with processed_session.reader() as conn:
        ans = _assistant(environment, index).ask("Who may approve a non-PO invoice of $12,000?", conn)
    assert ans.records and all(r.kind in ("policy", "master") for r in ans.records)
    assert ans.sources and ans.sources[0].kind == "policy"


@pytest.mark.parametrize("question", ["What is the balance of our open payables?",
                                      "How old are our unpaid accounts payable?"])
def test_open_payables_questions_reach_the_ap_summary(environment, index, processed_session, question):
    with processed_session.reader() as conn:
        ans = _assistant(environment, index).ask(question, conn)
    assert any(r.kind == "summary" for r in ans.records), [r.kind for r in ans.records]


@pytest.mark.parametrize("question", ["Which of my invoices need attention, and why?",
                                      "Which invoices need review?"])
def test_a_question_about_all_flagged_invoices_lists_them_rather_than_the_open_one(environment, index,
                                                                                   processed_session, docs, question):
    with processed_session.reader() as conn:
        ans = _assistant(environment, index).ask(question, conn, context={"doc_id": docs["01"]})
        exceptions = {r[0] for r in conn.execute("SELECT doc_id FROM invoices WHERE status = 'exception'")}
    listed = [r for r in ans.records if r.kind == "list"]
    assert exceptions and listed, [r.kind for r in ans.records]
    assert all(d in listed[0].text for d in exceptions)
    assert "failing checks: CTL-" in listed[0].text                     # the reason, not only the status
    assert not any(r.citation == f"Invoice record {docs['01']}" for r in ans.records)


def test_a_controls_policy_passage_verifies_the_amounts_it_states(environment, index, processed_session, docs):
    """A policy figure quoted in an answer (the $150.00 freight limit of POL-AP 7) is not an unverified amount."""
    with processed_session.reader() as conn:
        ans = _assistant(environment, index).ask(f"Why was {docs['04']} stopped?", conn)
    policy = [r for r in ans.records if r.kind == "policy" and r.citation.startswith("POL-AP §7")]
    assert policy and Decimal("150.00") in policy[0].amounts


def test_a_list_by_control_names_the_control(processed_session):
    from apfi.assistant import tools
    with processed_session.reader() as conn:
        record = tools.list_documents(conn, control="CTL-06")[0]
    assert "failing CTL-06 Duplicate" in record.text



@pytest.mark.parametrize("question", ["Which of my invoices need attention, and why?",
                                      "Which invoices are on hold?"])
def test_an_attention_question_names_posting_held_and_payment_held_invoices(environment, index, processed_session,
                                                                            docs, question):
    """An invoice that may be approved but is held for payment (sample 8, a bank-detail change) needs attention too."""
    with processed_session.reader() as conn:
        ans = _assistant(environment, index).ask(question, conn)
        held = {kind: {r[0] for r in conn.execute("SELECT DISTINCT doc_id FROM holds WHERE status = 'active' AND "
                                                  "kind = ?", (kind,))} for kind in ("posting", "payment")}
    text = "\n".join(r.text for r in ans.records if r.kind == "list")
    assert held["posting"] and docs["08"] in held["payment"], held
    assert all(d in text for d in held["posting"] | held["payment"]), text
    assert "active holds: payment (CTL-05)" in text and "active holds: posting (" in text
    assert "on payment hold" in text                                     # the list says what it is


def test_the_session_overview_never_hides_a_document_list(environment, index, processed_session):
    """Records are deduplicated by citation: the overview and a list must both reach the model."""
    with processed_session.reader() as conn:
        ans = _assistant(environment, index).ask("How many invoices have I processed, and which have problems?",
                                                 conn)
    kinds = [r.kind for r in ans.records]
    assert "overview" in kinds and "list" in kinds, kinds
