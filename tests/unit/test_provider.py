"""The OpenAI adapter beyond extraction (no original test): generic structured output, embeddings, credentials,
the client factory, model access and the cost of a call. Every client here is a fake; nothing reaches the API."""

from __future__ import annotations

import os
from decimal import ROUND_CEILING, Decimal
from types import SimpleNamespace

import httpx2
import openai
import pytest
from pydantic import BaseModel, ConfigDict

from apfi.models.extraction import ExtractionUsage
from apfi.providers.openai_responses import (
    POSSIBLY_BILLED,
    Attempt,
    OpenAIEmbeddings,
    OpenAIResponsesProvider,
    check_model_access,
    credential_status,
    dotenv_path,
    make_client,
    strict_schema,
)
from apfi.providers.pricing import booked_cost, cost_usd, worst_case_usd
from helpers.extract import FakeClient, api_error, embedding_response, response

SECRET = "sk-" + "test1234567890abcdef"                 # built at run time: no key-like literal in the source
ENV = "OPENAI_API_KEY"


class Verdict(BaseModel):
    """A small structured answer, unrelated to extraction."""

    model_config = ConfigDict(extra="forbid")
    label: str
    score: int


CONTENT = [{"type": "input_text", "text": "Classify this note: 'please call back tomorrow'."}]


def reasoning(settings, script, sleeps=None):
    client = FakeClient(script)
    sleep = sleeps.append if sleeps is not None else (lambda s: None)
    return OpenAIResponsesProvider(settings.settings.ai, settings.settings.ai.models.reasoning, client=client,
                                   sleep=sleep), client


def ask(p):
    return p.structured(instructions="Answer with a label and a score.", content=CONTENT, output=Verdict,
                        name="verdict")


# ------------------------------------------------------------------ structured()


def test_structured_output_is_validated_into_the_requested_model(settings):
    p, client = reasoning(settings, [response({"label": "callback", "score": 3})])
    result = ask(p)
    assert result.status == "ok" and result.value == Verdict(label="callback", score=3)
    assert result.document is result.value and len(result.attempts) == 1
    request = client.requests[0]
    spec = settings.settings.ai.models.reasoning
    assert request["model"] == spec.id and request["instructions"] == "Answer with a label and a score."
    assert request["input"] == [{"role": "user", "content": CONTENT}]
    assert request["text"]["format"] == {"type": "json_schema", "name": "verdict", "schema": strict_schema(Verdict),
                                         "strict": True}
    assert request["store"] is settings.settings.ai.store_responses is False
    assert request["max_output_tokens"] == spec.max_output_tokens
    assert request["reasoning"] == {"effort": spec.reasoning_effort}
    assert "tools" not in request and "temperature" not in request                # only configured parameters


def test_a_refusal_is_reported_and_nothing_is_parsed(settings):
    p, _ = reasoning(settings, [response(refusal="I cannot help with that.")])
    result = ask(p)
    assert (result.status, result.value) == ("refused", None)
    assert result.final.status == "refused" and "cannot help" in result.detail


def test_an_incomplete_response_is_never_used(settings):
    p, _ = reasoning(settings, [response('{"label": "callb', status="incomplete", incomplete_reason="max_output_tokens")])
    result = ask(p)
    assert (result.status, result.value) == ("incomplete", None) and "max_output_tokens" in result.detail


@pytest.mark.parametrize("payload", ['{"label": "callback"}', '{"label": "x", "score": 1, "approved": true}',
                                     '{"label": "x", "score": "high"}', "not json"])
def test_output_that_does_not_match_the_model_is_invalid(settings, payload):
    p, client = reasoning(settings, [response(payload)])
    result = ask(p)
    assert (result.status, result.value) == ("invalid_output", None)
    assert "does not match the schema" in result.detail and len(client.requests) == 1   # never retried


def test_only_transient_errors_are_retried(settings):
    sleeps: list[float] = []
    p, client = reasoning(settings, [api_error("timeout"), api_error("connection"), response({"label": "a", "score": 1})],
                          sleeps)
    assert ask(p).status == "ok" and len(client.requests) == 3 and sleeps == [2.0, 4.0]
    for kind in ("bad_request", "auth", "not_found"):
        sleeps.clear()
        p, client = reasoning(settings, [api_error(kind)], sleeps)
        result = ask(p)
        assert result.status == "error" and len(client.requests) == 1 and sleeps == [], kind


def test_retry_after_is_honoured_and_capped(settings):
    request = httpx2.Request("POST", "https://api.openai.com/v1/responses")

    def limited(seconds: str):
        return openai.RateLimitError("slow down", body=None,
                                     response=httpx2.Response(429, request=request, headers={"retry-after": seconds}))

    sleeps: list[float] = []
    p, _ = reasoning(settings, [limited("7"), limited("600"), response({"label": "a", "score": 1})], sleeps)
    assert ask(p).status == "ok" and sleeps == [7.0, 30.0]


def test_retries_are_bounded_by_the_settings(settings):
    p, client = reasoning(settings, [api_error("server")] * 10)
    result = ask(p)
    assert result.status == "error" and len(client.requests) == settings.settings.ai.max_retries + 1
    assert [a.error_type for a in result.attempts] == ["InternalServerError"] * len(client.requests)


def test_without_a_client_nothing_is_sent(settings):
    p = OpenAIResponsesProvider(settings.settings.ai, settings.settings.ai.models.reasoning, client=None)
    result = ask(p)
    assert (result.status, result.value, result.attempts) == ("not_configured", None, ())


@pytest.mark.parametrize("kind", ["bad_request", "not_found", "auth", "rate_limit", "server"])
def test_error_text_never_contains_a_secret(settings, kind):
    message = f"Request failed for key {SECRET} with header Bearer {SECRET}"
    p, _ = reasoning(settings, [api_error(kind, message)] * 3)
    result = ask(p)
    text = result.detail + " ".join(str(a.as_dict()) for a in result.attempts)
    assert result.status == "error"
    assert SECRET not in text and "1234567890abcdef" not in text and "Bearer sk" not in text
    if kind in ("bad_request", "not_found"):                 # request errors keep their message, redacted
        assert "[redacted]" in text and "Request failed for key" in text


# ------------------------------------------------------------------ embeddings


def embedder(settings, script, sleeps=None):
    client = FakeClient(embeddings=script)
    sleep = sleeps.append if sleeps is not None else (lambda s: None)
    return OpenAIEmbeddings(settings.settings.ai, settings.settings.ai.models.embedding, client=client,
                            sleep=sleep), client


def test_embeddings_come_back_in_input_order(settings):
    shuffled = SimpleNamespace(model="text-embedding-3-small", usage=SimpleNamespace(prompt_tokens=42),
                               data=[SimpleNamespace(index=1, embedding=[0.5, 0.25]),
                                     SimpleNamespace(index=0, embedding=[1, 0])])
    e, client = embedder(settings, [shuffled])
    result = e.embed(["first", "second"])
    assert result.status == "ok" and result.vectors == ((1.0, 0.0), (0.5, 0.25)) and result.input_tokens == 42
    spec = settings.settings.ai.models.embedding
    assert client.embeddings.requests == [{"model": spec.id, "input": ["first", "second"],
                                           "dimensions": spec.dimensions}]
    assert result.attempts[0].usage == ExtractionUsage(input_tokens=42, output_tokens=0)


def test_embedding_errors_are_reported_and_only_transient_ones_retried(settings):
    sleeps: list[float] = []
    e, client = embedder(settings, [api_error("auth", f"bad key {SECRET}")], sleeps)
    result = e.embed(["a"])
    assert (result.status, result.vectors) == ("error", ()) and len(client.embeddings.requests) == 1
    assert SECRET not in result.detail and sleeps == []
    e, client = embedder(settings, [api_error("rate_limit"), embedding_response([[0.1, 0.2]])], sleeps)
    assert e.embed(["a"]).status == "ok" and len(client.embeddings.requests) == 2 and sleeps == [2.0]


def test_a_vector_count_mismatch_is_an_error(settings):
    e, _ = embedder(settings, [embedding_response([[0.1], [0.2]])])
    result = e.embed(["a", "b", "c"])
    assert (result.status, result.vectors) == ("error", ()) and "expected 3 vectors, received 2" in result.detail


def test_embeddings_without_a_client_send_nothing(settings):
    e = OpenAIEmbeddings(settings.settings.ai, settings.settings.ai.models.embedding, client=None)
    assert e.embed(["a"]).status == "not_configured"


# ------------------------------------------------------------------ credentials and the client


def test_credential_status_reports_presence_never_the_value(monkeypatch, tmp_path):
    missing = credential_status(ENV, tmp_path / "no.env")
    assert (missing.present, missing.source) == (False, None) and "not configured" in missing.describe()
    monkeypatch.setenv(ENV, "   ")
    assert credential_status(ENV, tmp_path / "no.env").present is False            # blank is not a key
    monkeypatch.setenv(ENV, SECRET)
    found = credential_status(ENV, tmp_path / "no.env")
    assert (found.present, found.source) == (True, "environment variable")
    assert SECRET not in repr(found) and SECRET not in found.describe() and "value not shown" in found.describe()
    monkeypatch.delenv(ENV)
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"{ENV}={SECRET}\n", encoding="utf-8")
    from_file = credential_status(ENV, dotenv)
    assert (from_file.present, from_file.source) == (True, ".env file") and SECRET not in repr(from_file)
    assert ENV not in os.environ                                                  # read by path, never exported


def test_the_test_suite_points_the_dotenv_file_away(monkeypatch, tmp_path):
    assert dotenv_path(tmp_path) != tmp_path / ".env" and not dotenv_path(tmp_path).exists()
    monkeypatch.delenv("APFI_DOTENV_PATH")
    assert dotenv_path(tmp_path) == tmp_path / ".env"


def test_make_client_needs_a_key_and_passes_it_only_to_the_client(settings, monkeypatch, tmp_path):
    ai = settings.settings.ai
    assert make_client(ai, tmp_path / "no.env") is None          # openai.OpenAI (blocked in tests) is not called
    made: list[dict] = []
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: made.append(kwargs) or "fake client")
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"{ENV}={SECRET}\n", encoding="utf-8")
    assert make_client(ai, dotenv) == "fake client"
    assert made == [{"api_key": SECRET, "timeout": ai.timeout_seconds, "max_retries": 0}]   # SDK retries off
    assert ENV not in os.environ


def test_model_access_is_a_metadata_check(settings):
    ok = check_model_access(FakeClient(), "gpt-6-luna")
    assert ok.accessible and "owned_by=system" in ok.detail
    client = FakeClient()
    client.models = SimpleNamespace(retrieve=lambda model_id: (_ for _ in ()).throw(api_error("not_found", SECRET)))
    refused = check_model_access(client, "gpt-unknown")
    assert not refused.accessible and "not available" in refused.detail and SECRET not in refused.detail


# ------------------------------------------------------------------ the cost of a call


def test_cost_comes_from_reported_tokens_and_configured_prices(settings):
    price = settings.settings.ai.price(settings.settings.ai.models.extraction.id)
    usage = ExtractionUsage(input_tokens=12000, output_tokens=3000, cached_input_tokens=2000)
    expected = (Decimal(10000) * price.input_per_million + Decimal(2000) * price.cached_input_per_million
                + Decimal(3000) * price.output_per_million) / Decimal(1_000_000)
    # rounded UP to the micro-dollar (DEC-037): the spending ledger never books a call below its cost
    assert cost_usd(price, usage) == expected.quantize(Decimal("0.000001"), rounding=ROUND_CEILING)
    assert isinstance(cost_usd(price, usage), Decimal)
    assert cost_usd(None, usage) is None                                          # no price: unknown, not zero
    assert cost_usd(price, ExtractionUsage(input_tokens=10)) is None              # no output count: unknown
    worst = worst_case_usd(price, 10000, 16000)
    assert worst == ((Decimal(10000) * price.input_per_million + Decimal(16000) * price.output_per_million)
                     / Decimal(1_000_000)).quantize(Decimal("0.000001"))


def test_booked_cost_counts_possibly_billed_failures_at_the_worst_case(settings):
    price = settings.settings.ai.price(settings.settings.ai.models.extraction.id)
    worst = Decimal("0.010000")

    def attempt(status, error=None, usage=ExtractionUsage()):
        return Attempt(1, "2026-12-01T00:00:00Z", 5, status, error, usage=usage)

    used = ExtractionUsage(input_tokens=1000, output_tokens=1000)
    attempts = [attempt("error", "APITimeoutError"), attempt("error", "InternalServerError"),
                attempt("error", "RateLimitError"), attempt("error", "AuthenticationError"), attempt("ok", usage=used)]
    assert set(POSSIBLY_BILLED) == {"APITimeoutError", "APIConnectionError", "InternalServerError"}
    assert booked_cost(price, attempts, worst, POSSIBLY_BILLED) == 2 * worst + cost_usd(price, used)
    assert booked_cost(price, [attempt("ok")], worst, POSSIBLY_BILLED) == worst   # ok without usage: worst case


def test_a_call_cheaper_than_a_micro_dollar_is_still_booked(settings):
    """A short query embedding costs a fraction of a micro-dollar; it is booked as one, never as zero."""
    price = settings.settings.ai.price(settings.settings.ai.models.embedding.id)
    usage = ExtractionUsage(input_tokens=20, output_tokens=0)
    assert Decimal("0") < (Decimal(20) * price.input_per_million) / Decimal(1_000_000) < Decimal("0.000001")
    assert cost_usd(price, usage) == Decimal("0.000001")
    assert worst_case_usd(price, 20, 0) == Decimal("0.000001")



# ------------------------------------------------------------------ the provider's own spending limit


def _billing_limit(code: str):
    request = httpx2.Request("POST", "https://api.openai.com/v1/responses")
    return openai.RateLimitError("limit reached", body={"error": {"code": code, "type": code}},
                                 response=httpx2.Response(429, request=request))


@pytest.mark.parametrize("code", ["project_spend_limit_exceeded", "insufficient_quota", "credit_balance_exhausted",
                                  "organization_spend_limit_exceeded"])
def test_a_billing_limit_is_never_retried_and_stops_every_later_request(settings, code):
    sleeps: list[float] = []
    p, client = reasoning(settings, [_billing_limit(code), response({"label": "a", "score": 1})], sleeps)
    first = ask(p)
    assert first.status == "billing_limit" and len(client.requests) == 1 and sleeps == []
    second = ask(p)                                     # nothing more is sent by this process
    assert second.status == "billing_limit" and second.attempts == () and len(client.requests) == 1


def test_an_ordinary_rate_limit_is_still_retried(settings):
    request = httpx2.Request("POST", "https://api.openai.com/v1/responses")
    slow = openai.RateLimitError("slow down", body={"error": {"code": "rate_limit_exceeded"}},
                                 response=httpx2.Response(429, request=request))
    p, client = reasoning(settings, [slow, response({"label": "a", "score": 1})])
    assert ask(p).status == "ok" and len(client.requests) == 2 and p.blocked is None


def test_embeddings_stop_at_the_billing_limit_too(settings):
    e, client = embedder(settings, [_billing_limit("insufficient_quota")])
    assert e.embed(["a"]).status == "billing_limit" and e.embed(["b"]).status == "billing_limit"
    assert e.blocked
