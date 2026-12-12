"""The OpenAI adapter's extraction with a fake client: parsing, refusals, truncation, invalid output, retries,
secrets."""

import json

from apfi.providers.openai_responses import OpenAIResponsesProvider, strict_schema
from helpers.extract import FakeClient, api_error, invoice_output, response

FAKE_KEY = "sk-" + "test-DO-NOT-PRINT-0123456789"     # built at run time: no key-like literal in the source


def provider(settings, script, sleeps=None):
    sleeps = sleeps if sleeps is not None else []
    client = FakeClient(script)
    p = OpenAIResponsesProvider(settings.settings.ai, settings.settings.ai.models.extraction, client=client,
                                sleep=sleeps.append)
    return p, client


def extract(p):
    return p.extract(b"%PDF-1.7 synthetic", filename="TEST.pdf", page_count=1, instructions="extract")


def test_valid_structured_output_is_parsed_with_metadata(settings):
    p, client = provider(settings, [response(invoice_output())])
    result = extract(p)
    assert result.status == "ok" and result.document.identification.document_number.value == "TFS-55120"
    final = result.final
    assert (final.request_id, final.response_id, final.model_reported) == ("req_test", "resp_test", "gpt-6-luna")
    assert final.usage.input_tokens == 12000 and final.usage.output_tokens == 3000
    request = client.requests[0]
    assert request["text"]["format"]["schema"] == strict_schema()
    assert request["input"][0]["content"][1]["file_data"].startswith("data:application/pdf;base64,")
    assert "untrusted" in request["input"][0]["content"][0]["text"]


def test_refusal_is_reported_not_parsed(settings):
    p, _ = provider(settings, [response(refusal="I can't help with that.")])
    result = extract(p)
    assert result.status == "refused" and result.document is None and len(result.attempts) == 1


def test_truncated_response_is_never_used(settings):
    partial = json.dumps(invoice_output())[:500]
    p, _ = provider(settings, [response(partial, status="incomplete", incomplete_reason="max_output_tokens")])
    result = extract(p)
    assert result.status == "incomplete" and result.document is None
    assert "max_output_tokens" in result.detail


def test_invalid_json_and_schema_violations_are_rejected(settings):
    p, _ = provider(settings, [response("{not json")])
    assert extract(p).status == "invalid_output"
    bad = invoice_output()
    bad["vendor_id"] = "VND-7731"                    # accounting field smuggled in
    p, _ = provider(settings, [response(bad)])
    result = extract(p)
    assert result.status == "invalid_output" and "schema" in result.detail


def test_transient_errors_are_retried_with_bounded_backoff(settings):
    sleeps = []
    p, client = provider(settings, [api_error("rate_limit"), api_error("timeout"), response(invoice_output())],
                         sleeps)
    result = extract(p)
    assert result.status == "ok" and [a.status for a in result.attempts] == ["error", "error", "ok"]
    assert [a.error_type for a in result.attempts[:2]] == ["RateLimitError", "APITimeoutError"]
    assert sleeps == [2.0, 4.0] and len(client.requests) == 3


def test_retries_are_bounded(settings):
    p, client = provider(settings, [api_error("server")] * 5)
    result = extract(p)
    assert result.status == "error" and len(result.attempts) == settings.settings.ai.max_retries + 1
    assert len(client.requests) == 3


def test_authentication_errors_are_not_retried_and_never_echo_the_key(settings):
    p, client = provider(settings, [api_error("auth", f"Incorrect API key provided: {FAKE_KEY}")])
    result = extract(p)
    assert result.status == "error" and len(client.requests) == 1
    text = result.detail + json.dumps([vars(a) | {"usage": None} for a in result.attempts])
    assert FAKE_KEY not in text and "0123456789" not in text
    assert "authentication failed" in result.detail


def test_bad_request_names_the_parameter_but_redacts_secrets(settings):
    p, _ = provider(settings, [api_error("bad_request", f"Unsupported parameter: 'temperature'. key={FAKE_KEY}")])
    result = extract(p)
    assert "Unsupported parameter: 'temperature'" in result.detail
    assert FAKE_KEY not in result.detail and "[redacted]" in result.detail
