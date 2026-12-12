"""The extraction engine: caches, the authorization and spending guards, isolation, planning (fake provider).

A paid call needs ``allow_api is True``, a provider, a mode other than ``cache_only`` and a ``SpendGuard`` that
grants the worst case of every attempt. Every client here is a fake and every ledger a temporary file.
"""

from __future__ import annotations

import dataclasses
import json
from collections import Counter
from decimal import Decimal

import pytest

import apfi.extract.office as office
from apfi.extract.engine import (
    cache_key,
    extract_document,
    extract_files,
    intake_limits,
    key_for,
    load_setup,
    plan_document,
    reservation_for,
    worst_case_per_attempt,
)
from apfi.extract.intake import intake_file
from apfi.extract.store import CacheWriteError, LayeredCache, RecordedExtractions, SessionExtractions
from apfi.providers.openai_responses import OpenAIResponsesProvider
from apfi.security.spend import SpendGuard
from apfi.settings import LoadedSettings
from helpers.extract import (
    ByNameClient,
    FakeClient,
    api_error,
    credit_note,
    credit_output,
    invoice_output,
    make_pdf,
    response,
    standard_invoice,
)
from helpers.office import write_invoice_docx

D = Decimal
FAKE_KEY = "sk-" + "test-DO-NOT-PRINT-0123456789"     # built at run time: no key-like literal in the source
INVOICE = "TEST_INV_0001.pdf"
MILLION = D(1_000_000)


@pytest.fixture
def setup(settings):
    return load_setup(settings)


@pytest.fixture
def guard(tmp_path):
    """A generous cap: paid calls always need a guard, even with a fake client."""
    return SpendGuard(tmp_path / "spend" / "ledger.db", D("5.00"))


def provider_for(setup, client):
    return OpenAIResponsesProvider(setup.loaded.settings.ai, setup.spec, client=client, sleep=lambda s: None)


def intake(setup, path):
    return intake_file(path, intake_limits(setup.loaded))


def run(setup, paths, cache, **kw):
    return extract_files(setup, [(p.name, p.read_bytes()) for p in paths], cache=cache, **kw)


def usage_cost(setup, tokens_in: int, tokens_out: int) -> Decimal:
    price = setup.price
    return ((tokens_in * price.input_per_million + tokens_out * price.output_per_million) / MILLION
            ).quantize(D("0.000001"))


def untouched(guard) -> bool:
    status = guard.status()
    return status.settled == 0 and status.reserved == 0


# ------------------------------------------------------------------ caching (ported)


def test_fresh_then_cached_replay_without_api(setup, guard, tmp_path):
    path = standard_invoice(tmp_path)
    cache = SessionExtractions()
    client = ByNameClient({INVOICE: response(invoice_output())})
    first = run(setup, [path], cache, allow_api=True, provider=provider_for(setup, client), guard=guard)[0]
    assert (first.outcome, first.source, first.confidence.level) == ("extracted", "fresh_ai", "HIGH")
    assert first.cost_usd is not None and first.cost_usd > 0
    second = run(setup, [path], cache, allow_api=False)[0]                   # no API, provider or guard needed
    assert (second.source, second.confidence.level, second.cost_usd) == ("session_cache", "HIGH", None)
    assert len(client.requests) == 1
    offline = run(setup, [path], cache, mode="cache_only")[0]
    assert offline.source == "session_cache"


def test_paid_calls_require_authorization(setup, guard, tmp_path):
    path = standard_invoice(tmp_path)
    client = ByNameClient({})
    p = provider_for(setup, client)
    assert run(setup, [path], SessionExtractions(), allow_api=False, provider=p, guard=guard)[0].outcome \
        == "not_authorized"
    assert run(setup, [path], SessionExtractions(), mode="cache_only", allow_api=True, provider=p,
               guard=guard)[0].outcome == "not_cached"
    assert client.requests == [] and untouched(guard)


def test_identical_bytes_under_another_filename_replay_the_cache(setup, guard, tmp_path):
    """Same bytes = same document: no second paid call."""
    first = standard_invoice(tmp_path, "original.pdf")
    second = standard_invoice(tmp_path / "copy", "renamed.pdf")
    assert first.read_bytes() == second.read_bytes()
    cache = SessionExtractions()
    client = ByNameClient({"original.pdf": response(invoice_output())})
    run(setup, [first], cache, allow_api=True, provider=provider_for(setup, client), guard=guard)
    again = run(setup, [second], cache, allow_api=True, provider=provider_for(setup, client), guard=guard)[0]
    assert again.source == "session_cache" and len(client.requests) == 1


def test_live_mode_forces_a_fresh_extraction(setup, guard, tmp_path):
    path = standard_invoice(tmp_path)
    cache = SessionExtractions()
    client = ByNameClient({INVOICE: response(invoice_output())})
    run(setup, [path], cache, allow_api=True, provider=provider_for(setup, client), guard=guard)
    again = run(setup, [path], cache, allow_api=True, provider=provider_for(setup, client), guard=guard,
                mode="live")[0]
    assert again.source == "fresh_ai" and len(client.requests) == 2


def test_cache_key_changes_with_every_input_that_matters():
    base = dict(document_sha256="a" * 64, model_id="m1", prompt_version="extract_v1", prompt_sha256="b" * 64,
                schema_version=2, schema_hash="c" * 64, settings={"params": {"max_output_tokens": 16000}})
    key = cache_key(**base)
    assert key == cache_key(**dict(base)) and len(key) == 64
    for change in ({"document_sha256": "d" * 64}, {"model_id": "m2"}, {"prompt_version": "extract_v2"},
                   {"prompt_sha256": "e" * 64}, {"schema_version": 3}, {"schema_hash": "f" * 64},
                   {"settings": {"params": {"max_output_tokens": 8000}}}):
        assert cache_key(**{**base, **change}) != key, change


def test_same_invoice_number_in_a_different_document_is_not_reused(setup, guard, tmp_path):
    original = standard_invoice(tmp_path, "A.pdf")
    altered = standard_invoice(tmp_path / "b", "B.pdf", extra=["Remit to: PO Box 7120, Spokane WA"])  # same number
    cache = SessionExtractions()
    client = ByNameClient({"A.pdf": response(invoice_output()), "B.pdf": response(invoice_output())})
    run(setup, [original], cache, allow_api=True, provider=provider_for(setup, client), guard=guard)
    second = run(setup, [altered], cache, allow_api=True, provider=provider_for(setup, client), guard=guard)[0]
    assert second.source == "fresh_ai" and len(client.requests) == 2


def setup_with_prompt(settings, folder, text: str):
    """The configured setup, with the prompt file replaced by ``text`` in a copy under ``folder``."""
    prompt = folder / settings.settings.extraction.prompt_file
    prompt.parent.mkdir(parents=True, exist_ok=True)
    prompt.write_text(text, encoding="utf-8", newline="\n")
    return load_setup(LoadedSettings(settings.settings, folder, settings.sha256))


def test_prompt_change_invalidates_the_cache(setup, settings, guard, tmp_path):
    path = standard_invoice(tmp_path)
    cache = SessionExtractions()
    client = ByNameClient({INVOICE: response(invoice_output())})
    run(setup, [path], cache, allow_api=True, provider=provider_for(setup, client), guard=guard)
    changed = setup_with_prompt(settings, tmp_path / "changed", setup.prompt + "\nOne more instruction.\n")
    outcome = run(changed, [path], cache, allow_api=False)[0]
    assert outcome.outcome == "not_authorized" and outcome.record is None


def test_per_document_failure_isolation(setup, guard, tmp_path):
    # Distinct content per file: identical bytes would (correctly) be served from the cache.
    standard_invoice(tmp_path, "A_ok.pdf", extra=["Copy A"])
    (tmp_path / "B_corrupt.pdf").write_bytes(b"%PDF-1.4 broken")
    standard_invoice(tmp_path, "C_refused.pdf", extra=["Copy C"])
    credit_note(tmp_path, "D_credit.pdf")
    standard_invoice(tmp_path, "E_truncated.pdf", extra=["Copy E"])
    make_pdf(tmp_path / "F_scan.pdf", [[]], image_only_pages={1})
    standard_invoice(tmp_path, "G_timeout.pdf", extra=["Copy G"])
    client = ByNameClient({
        "A_ok.pdf": response(invoice_output()), "C_refused.pdf": response(refusal="no"),
        "D_credit.pdf": response(credit_output()),
        "E_truncated.pdf": response("{", status="incomplete", incomplete_reason="max_output_tokens"),
        "G_timeout.pdf": api_error("timeout")})
    outcomes = run(setup, sorted(tmp_path.glob("*.pdf")), SessionExtractions(), allow_api=True,
                   provider=provider_for(setup, client), guard=guard)
    assert {o.intake.filename: o.outcome for o in outcomes} == {
        "A_ok.pdf": "extracted", "B_corrupt.pdf": "intake_failed", "C_refused.pdf": "extraction_failed",
        "D_credit.pdf": "extracted", "E_truncated.pdf": "extraction_failed", "F_scan.pdf": "no_text_layer",
        "G_timeout.pdf": "extraction_failed"}
    assert "F_scan.pdf" not in client.names                                     # unverifiable: never sent
    assert client.names.count("G_timeout.pdf") == 3                              # bounded retries
    attempts = Counter(a.status for o in outcomes if o.provider_result for a in o.provider_result.attempts)
    assert attempts == {"ok": 2, "refused": 1, "incomplete": 1, "error": 3}
    assert len(outcomes) == 7
    status = guard.status()                                                       # every reservation settled
    assert status.reserved == 0 and status.settled == sum(o.booked_usd for o in outcomes if o.booked_usd)


def test_budget_stops_calls_before_the_cap_would_be_exceeded(setup, tmp_path):
    a = standard_invoice(tmp_path, "A.pdf")
    b = standard_invoice(tmp_path, "B.pdf", extra=["Page reference 2"])
    reserve = reservation_for(setup, intake(setup, a))
    client = ByNameClient({"A.pdf": response(invoice_output()), "B.pdf": response(invoice_output())})
    tiny_guard = SpendGuard(tmp_path / "tiny.db", reserve / 2)
    tiny = run(setup, [a, b], SessionExtractions(), allow_api=True, provider=provider_for(setup, client),
               guard=tiny_guard)
    assert client.requests == [] and {o.outcome for o in tiny} == {"budget_refused"}
    assert "exceeds the remaining budget" in tiny[0].notes[-1] and untouched(tiny_guard)
    # Room for exactly one document's worst case: the first runs, the second is refused.
    one_guard = SpendGuard(tmp_path / "one.db", reserve)
    one = run(setup, [a, b], SessionExtractions(), allow_api=True, provider=provider_for(setup, client),
              guard=one_guard)
    assert [o.outcome for o in one] == ["extracted", "budget_refused"] and client.names == ["A.pdf"]
    assert one_guard.status().settled == one[0].booked_usd <= reserve and one_guard.status().reserved == 0


def test_timeouts_count_at_worst_case_against_the_budget(setup, tmp_path):
    a = standard_invoice(tmp_path, "A.pdf")
    b = standard_invoice(tmp_path, "B.pdf", extra=["second document"])
    reserve = reservation_for(setup, intake(setup, a))
    client = ByNameClient({"A.pdf": api_error("timeout"), "B.pdf": response(invoice_output())})
    guard = SpendGuard(tmp_path / "spend.db", reserve * D("1.5"))
    outcomes = run(setup, [a, b], SessionExtractions(), allow_api=True, provider=provider_for(setup, client),
                   guard=guard)
    assert [o.outcome for o in outcomes] == ["extraction_failed", "budget_refused"]
    # Three timed-out attempts are charged at worst case even though no usage was reported.
    assert outcomes[0].booked_usd == reserve and guard.status().settled == reserve
    assert outcomes[0].cost_usd is None                                         # nothing reported, nothing estimated


def test_secrets_never_reach_outcomes_or_the_spending_ledger(setup, guard, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    path = standard_invoice(tmp_path)
    client = ByNameClient({INVOICE: api_error("auth", f"Incorrect API key provided: {FAKE_KEY}")})
    outcome = run(setup, [path], SessionExtractions(), allow_api=True, provider=provider_for(setup, client),
                  guard=guard)[0]
    assert outcome.outcome == "extraction_failed"
    blob = (json.dumps(outcome.verification()) + " ".join(outcome.notes) + repr(outcome.provider_result)).encode()
    blob += guard.ledger.read_bytes()
    assert FAKE_KEY.encode() not in blob and b"0123456789" not in blob
    assert len(client.requests) == 1                                            # auth errors are not retried


def test_a_model_without_a_configured_price_is_never_called(setup, guard, tmp_path):
    unpriced = dataclasses.replace(setup, spec=setup.spec.model_copy(update={"id": "gpt-unpriced"}), price=None)
    client = ByNameClient({INVOICE: response(invoice_output())})
    outcome = run(unpriced, [standard_invoice(tmp_path)], SessionExtractions(), allow_api=True,
                  provider=provider_for(unpriced, client), guard=guard)[0]
    assert outcome.outcome == "budget_refused" and "no configured price for gpt-unpriced" in outcome.notes[-1]
    assert client.requests == [] and untouched(guard)


def test_planning_sends_nothing_and_shows_the_reservation(setup, guard, tmp_path):
    path = standard_invoice(tmp_path)
    doc = intake(setup, path)
    cache = SessionExtractions()
    plan = plan_document(setup, doc, cache)
    assert (plan.needs_api, plan.cached, plan.pages, plan.source_format) == (True, False, 1, "pdf")
    assert D("0") < plan.est_cost_usd < plan.reserve_usd == reservation_for(setup, doc)
    planned = setup.loaded.settings.extraction.estimate
    assert plan.est_input_tokens == planned.request_overhead_tokens + planned.input_tokens_per_page
    assert isinstance(plan.reserve_usd, Decimal)
    assert plan_document(setup, doc, cache, mode="cache_only").needs_api is False
    scan = intake(setup, make_pdf(tmp_path / "scan.pdf", [[]], image_only_pages={1}))
    assert plan_document(setup, scan, cache).needs_api is False
    client = ByNameClient({INVOICE: response(invoice_output())})
    run(setup, [path], cache, allow_api=True, provider=provider_for(setup, client), guard=guard)
    cached = plan_document(setup, doc, cache)
    assert (cached.cached, cached.needs_api, cached.reserve_usd) == (True, False, D("0"))
    assert plan_document(setup, doc, cache, mode="live").needs_api is True
    with pytest.raises(ValueError):
        plan_document(setup, doc, cache, mode="paid")


# ------------------------------------------------------------------ the guards (new)


@pytest.mark.parametrize("allow", [False, None, 1, "yes", "True", [True], object()])
def test_only_allow_api_true_authorizes_a_paid_call(setup, guard, tmp_path, allow):
    client = ByNameClient({INVOICE: response(invoice_output())})
    outcome = extract_document(setup, intake(setup, standard_invoice(tmp_path)), cache=SessionExtractions(),
                               allow_api=allow, provider=provider_for(setup, client), guard=guard)
    assert outcome.outcome == "not_authorized" and client.requests == [] and untouched(guard)


def test_cache_only_never_calls(setup, guard, tmp_path):
    client = ByNameClient({INVOICE: response(invoice_output())})
    outcome = extract_document(setup, intake(setup, standard_invoice(tmp_path)), cache=SessionExtractions(),
                               mode="cache_only", allow_api=True, provider=provider_for(setup, client), guard=guard)
    assert outcome.outcome == "not_cached" and client.requests == [] and untouched(guard)


def test_without_a_provider_or_a_guard_nothing_is_sent(setup, guard, tmp_path):
    doc = intake(setup, standard_invoice(tmp_path))
    unavailable = extract_document(setup, doc, cache=SessionExtractions(), allow_api=True, provider=None, guard=guard)
    assert unavailable.outcome == "ai_unavailable" and untouched(guard)
    client = ByNameClient({INVOICE: response(invoice_output())})
    unguarded = extract_document(setup, doc, cache=SessionExtractions(), allow_api=True,
                                 provider=provider_for(setup, client), guard=None)
    assert unguarded.outcome == "budget_refused" and client.requests == []
    assert "no spending guard" in unguarded.notes[-1]


def test_a_cap_smaller_than_the_reservation_sends_nothing(setup, tmp_path):
    doc = intake(setup, standard_invoice(tmp_path))
    reserve = reservation_for(setup, doc)
    assert reserve == worst_case_per_attempt(setup, 1) * (setup.max_retries + 1)
    guard = SpendGuard(tmp_path / "spend.db", reserve - D("0.000001"))
    client = ByNameClient({INVOICE: response(invoice_output())})
    outcome = extract_document(setup, doc, cache=SessionExtractions(), allow_api=True,
                               provider=provider_for(setup, client), guard=guard)
    assert outcome.outcome == "budget_refused" and client.requests == [] and untouched(guard)
    assert outcome.booked_usd is None and outcome.provider_result is None


def test_a_successful_call_settles_its_actual_cost_and_is_saved_to_the_writable_cache(setup, guard, tmp_path):
    path = standard_invoice(tmp_path)
    recorded, session = RecordedExtractions(tmp_path / "recorded"), SessionExtractions()   # recorded: read-only
    cache = LayeredCache(recorded, session)
    client = FakeClient([response(invoice_output(), usage=(12000, 3000, 0))])
    outcome = extract_document(setup, intake(setup, path), cache=cache, allow_api=True,
                               provider=provider_for(setup, client), guard=guard)
    expected = usage_cost(setup, 12000, 3000)
    assert (outcome.outcome, outcome.source, outcome.cost_usd, outcome.booked_usd) == (
        "extracted", "fresh_ai", expected, expected)
    status = guard.status()
    assert (status.settled, status.reserved) == (expected, D("0"))
    assert len(session) == 1 and not (tmp_path / "recorded").exists()
    record = outcome.record
    assert record.cost_usd == str(expected) and record.usage.input_tokens == 12000
    assert record.cache_key == key_for(setup, outcome.intake) and record.document_sha256 == outcome.intake.sha256
    assert cache.lookup(record.cache_key, record.document_sha256)[0] == record


def test_a_retried_call_books_each_attempt(setup, guard, tmp_path):
    doc = intake(setup, standard_invoice(tmp_path))
    worst = worst_case_per_attempt(setup, 1)
    client = FakeClient([api_error("timeout"), api_error("rate_limit"), response(invoice_output())])
    outcome = extract_document(setup, doc, cache=SessionExtractions(), allow_api=True,
                               provider=provider_for(setup, client), guard=guard)
    assert outcome.outcome == "extracted" and len(client.requests) == 3
    # The timeout may have been processed: worst case. The rate limit was refused: nothing. The answer: its usage.
    assert outcome.booked_usd == worst + usage_cost(setup, 12000, 3000) == guard.status().settled


def test_a_timeout_on_every_attempt_books_the_worst_case_of_each(setup, guard, tmp_path):
    doc = intake(setup, standard_invoice(tmp_path))
    client = FakeClient([api_error("timeout")] * 3)
    outcome = extract_document(setup, doc, cache=SessionExtractions(), allow_api=True,
                               provider=provider_for(setup, client), guard=guard)
    assert outcome.outcome == "extraction_failed" and len(client.requests) == setup.max_retries + 1
    assert outcome.booked_usd == worst_case_per_attempt(setup, 1) * 3 == reservation_for(setup, doc)
    assert guard.status().settled == outcome.booked_usd


@pytest.mark.parametrize("script, billed_tokens", [
    ([api_error("auth")], None),
    ([api_error("bad_request")], None),
    ([api_error("rate_limit")] * 3, None),
    ([response(refusal="no", usage=(9000, 20, 0))], (9000, 20)),
    ([response('{"not": "the schema"}', usage=(9000, 400, 0))], (9000, 400)),
])
def test_a_refused_request_books_only_what_its_usage_reports(setup, guard, tmp_path, script, billed_tokens):
    doc = intake(setup, standard_invoice(tmp_path))
    outcome = extract_document(setup, doc, cache=SessionExtractions(), allow_api=True,
                               provider=provider_for(setup, FakeClient(script)), guard=guard)
    expected = D("0") if billed_tokens is None else usage_cost(setup, *billed_tokens)
    assert outcome.outcome == "extraction_failed" and outcome.booked_usd == expected
    status = guard.status()
    assert (status.settled, status.reserved) == (expected, D("0"))


class _Exploding:
    def extract(self, *args, **kwargs):
        raise RuntimeError("the provider crashed")


def test_a_provider_that_raises_still_settles_at_the_reserved_amount(setup, guard, tmp_path):
    doc = intake(setup, standard_invoice(tmp_path))
    reserve = reservation_for(setup, doc)
    with pytest.raises(RuntimeError, match="crashed"):
        extract_document(setup, doc, cache=SessionExtractions(), allow_api=True, provider=_Exploding(), guard=guard)
    status = guard.status()
    assert (status.settled, status.reserved) == (reserve, D("0"))
    # In a batch, the crash stays with its document.
    second = SpendGuard(tmp_path / "second.db", D("5.00"))
    outcome = run(setup, [standard_invoice(tmp_path, "B.pdf", extra=["B"])], SessionExtractions(), allow_api=True,
                  provider=_Exploding(), guard=second)[0]
    assert outcome.outcome == "extraction_failed" and outcome.notes == ["unexpected error: RuntimeError"]
    assert second.status().settled == reserve and second.status().reserved == 0


def test_a_document_without_a_text_layer_is_never_sent(setup, guard, tmp_path):
    scan = intake(setup, make_pdf(tmp_path / "scan.pdf", [[]], image_only_pages={1}))
    client = ByNameClient({"scan.pdf": response(invoice_output())})
    outcome = extract_document(setup, scan, cache=SessionExtractions(), mode="live", allow_api=True,
                               provider=provider_for(setup, client), guard=guard)
    assert outcome.outcome == "no_text_layer" and client.requests == [] and untouched(guard)


def test_a_recorded_extraction_replays_at_no_cost(setup, guard, tmp_path):
    path = standard_invoice(tmp_path)
    folder = tmp_path / "recorded"
    client = ByNameClient({INVOICE: response(invoice_output())})
    made = extract_document(setup, intake(setup, path), cache=RecordedExtractions(folder, writable=True),
                            allow_api=True, provider=provider_for(setup, client), guard=guard)
    assert made.source == "fresh_ai" and len(list(folder.glob("*.json"))) == 1
    spent = guard.status().settled
    replay_guard = SpendGuard(tmp_path / "replay.db", D("5.00"))
    replay = extract_document(setup, intake(setup, path), cache=RecordedExtractions(folder), allow_api=True,
                              provider=provider_for(setup, client), guard=replay_guard)
    assert (replay.outcome, replay.source, replay.confidence.level) == ("extracted", "recorded", "HIGH")
    assert replay.record == made.record and replay.cost_usd is None and replay.booked_usd is None
    assert len(client.requests) == 1 and untouched(replay_guard) and guard.status().settled == spent
    offline = extract_document(setup, intake(setup, path), cache=RecordedExtractions(folder), mode="cache_only")
    assert offline.source == "recorded"


def test_recorded_extractions_are_never_overwritten_and_read_only_by_default(setup, guard, tmp_path):
    folder = tmp_path / "recorded"
    client = ByNameClient({INVOICE: response(invoice_output())})
    made = extract_document(setup, intake(setup, standard_invoice(tmp_path)), cache=SessionExtractions(),
                            allow_api=True, provider=provider_for(setup, client), guard=guard)
    record = made.record
    with pytest.raises(CacheWriteError, match="read-only"):
        RecordedExtractions(folder).save(record)
    assert not folder.exists()
    writable = RecordedExtractions(folder, writable=True)
    writable.save(record)
    stored = writable.path_for(record.cache_key)
    before = stored.read_bytes()
    changed = record.model_copy(update={"extraction_id": "another"})
    with pytest.raises(CacheWriteError, match="never overwritten"):
        writable.save(changed)
    assert stored.read_bytes() == before and [p.name for p in folder.iterdir()] == [stored.name]
    assert writable.lookup(record.cache_key, "0" * 64) == (None, "recorded: entry belongs to a different document; "
                                                                 "ignored")
    with pytest.raises(ValueError):
        writable.path_for("../../outside")                                     # a key is never a path


def test_the_cache_key_follows_the_prompt_text_the_model_parameters_and_the_office_text_version(
        setup, settings, tmp_path, monkeypatch):
    pdf = intake(setup, standard_invoice(tmp_path))
    word = intake(setup, write_invoice_docx(tmp_path / "inv.docx"))
    key, word_key = key_for(setup, pdf), key_for(setup, word)
    same = setup_with_prompt(settings, tmp_path / "same", setup.prompt)
    assert key_for(same, pdf) == key                                           # the same text, the same key
    edited = setup_with_prompt(settings, tmp_path / "edited", setup.prompt.replace("\n", "\n\n", 1))
    assert key_for(edited, pdf) != key                                         # any edit to the text
    for update in ({"max_output_tokens": setup.spec.max_output_tokens + 1000}, {"reasoning_effort": "high"},
                   {"id": "another-model"}):
        changed = dataclasses.replace(setup, spec=setup.spec.model_copy(update=update))
        assert key_for(changed, pdf) != key, update
    monkeypatch.setattr(office, "OFFICE_TEXT_VERSION", "office-text-test-only")
    assert key_for(setup, word) != word_key                                    # Word and Excel files only
    assert key_for(setup, pdf) == key


def test_a_paid_live_result_is_kept_when_the_recording_already_exists(setup, guard, tmp_path):
    """Regression: live mode over a writable recorded cache used to discard the paid result."""
    path = standard_invoice(tmp_path)
    recorded = RecordedExtractions(tmp_path / "recorded", writable=True)
    client = ByNameClient({INVOICE: response(invoice_output())})
    first = run(setup, [path], recorded, allow_api=True, provider=provider_for(setup, client), guard=guard)[0]
    assert first.outcome == "extracted"
    saved = sorted(p.read_bytes() for p in (tmp_path / "recorded").rglob("*.json"))
    again = run(setup, [path], recorded, allow_api=True, provider=provider_for(setup, client), guard=guard,
                mode="live")[0]
    assert (again.outcome, again.source) == ("extracted", "fresh_ai") and again.record is not None
    assert any("not saved" in note for note in again.notes)
    assert sorted(p.read_bytes() for p in (tmp_path / "recorded").rglob("*.json")) == saved   # never overwritten
    assert len(client.requests) == 2
