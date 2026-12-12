"""Extraction engine: one document at a time, independently of the others.

    intake (hash, pages, text layer, hidden text)
      -> deterministic text signals
      -> cache lookup (document SHA-256 + model + prompt hash + schema hash + parameters)
      -> an AI call only when needed, authorized and within budget
      -> grounding, arithmetic, confidence (deterministic)

A paid call needs all of: ``allow_api is True``, a provider with a configured key, a mode other than
``cache_only``, and a ``SpendGuard`` that grants a reservation of the worst case for every attempt. Without
any of them nothing is sent, and a document that would need a call is reported (``not_authorized``,
``budget_refused`` or ``ai_unavailable``); recorded extractions are still replayed, since they cost nothing.

A document without a usable text layer is never sent: its values could not be verified against the page, so
it goes to human review. Extraction produces facts only: never accounting decisions or postings.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal

from apfi.extract.arithmetic import ArithmeticReport, check_document
from apfi.extract.confidence import ExtractionConfidence, assess
from apfi.extract.grounding import GroundingReport, ground_document
from apfi.extract.intake import IntakeDocument, IntakeLimits, intake_batch
from apfi.extract.signals import TextSignal, scan_signals
from apfi.extract.store import CacheWriteError, ExtractionCache, LayeredCache
from apfi.models.common import EvidenceBasis
from apfi.models.extraction import EXTRACTION_SCHEMA_VERSION, ExtractionRecord
from apfi.providers.openai_responses import POSSIBLY_BILLED, ProviderResult, schema_sha256
from apfi.providers.pricing import booked_cost, cost_usd, worst_case_usd
from apfi.security.spend import SpendGuard
from apfi.settings import LoadedSettings, ModelSpec, Price

MODES = ("cache_only", "cache_first", "live")

#: Characters per input token assumed for a Word or Excel file sent as text. English text averages about
#: four; three keeps the estimate on the high side.
TEXT_CHARS_PER_TOKEN = 3

#: Output assumed when a model has no configured max_output_tokens (never the case in settings.yaml, which
#: always bounds it, but a safe upper bound if it were removed).
UNBOUNDED_OUTPUT_TOKENS = 128_000


class ExtractionConfigError(ValueError):
    """The extraction settings are inconsistent with the code (e.g. schema version)."""


# ------------------------------------------------------------------ setup


@dataclass(frozen=True)
class ExtractionSetup:
    loaded: LoadedSettings
    spec: ModelSpec
    price: Price | None
    prompt: str
    prompt_sha256: str
    schema_sha256: str

    @property
    def prompt_version(self) -> str:
        return self.loaded.settings.extraction.prompt_version

    @property
    def max_retries(self) -> int:
        return self.loaded.settings.ai.max_retries

    def fingerprint(self) -> dict:
        """The settings that change what the model returns (part of every cache key)."""
        params: dict[str, object] = {}
        if self.spec.max_output_tokens:
            params["max_output_tokens"] = self.spec.max_output_tokens
        if self.spec.reasoning_effort:
            params["reasoning"] = {"effort": self.spec.reasoning_effort}
        return {"provider": self.loaded.settings.ai.provider, "api": "responses", "params": params}


def load_setup(loaded: LoadedSettings) -> ExtractionSetup:
    ext = loaded.settings.extraction
    if ext.schema_version != EXTRACTION_SCHEMA_VERSION:
        raise ExtractionConfigError(f"settings extraction.schema_version={ext.schema_version} but the code "
                                    f"implements schema {EXTRACTION_SCHEMA_VERSION}")
    text = loaded.path(ext.prompt_file).read_text(encoding="utf-8")
    spec = loaded.settings.ai.models.extraction
    return ExtractionSetup(loaded, spec, loaded.settings.ai.price(spec.id), text,
                           hashlib.sha256(text.encode("utf-8")).hexdigest(), schema_sha256())


def intake_limits(loaded: LoadedSettings) -> IntakeLimits:
    lim = loaded.settings.extraction.limits
    return IntakeLimits(lim.max_file_mb, lim.max_pages, lim.max_documents, lim.min_chars_per_page)


def document_settings(fingerprint: dict, source_format: str) -> dict:
    """A PDF's cache-key settings are the configured ones. A Word or Excel file is sent as the text read from
    it, so its key names that input and the rendering version: a change to either never replays an
    extraction made from other text."""
    if source_format == "pdf":
        return {**fingerprint, "input": "pdf_file"}
    from apfi.extract.office import OFFICE_TEXT_VERSION

    return {**fingerprint, "input": f"{source_format}_text", "text_version": OFFICE_TEXT_VERSION}


def cache_key(document_sha256: str, model_id: str, prompt_version: str, prompt_sha256: str,
              schema_version: int, schema_hash: str, settings: dict) -> str:
    payload = {"document_sha256": document_sha256, "model": model_id, "prompt_version": prompt_version,
               "prompt_sha256": prompt_sha256, "schema_version": schema_version, "schema_sha256": schema_hash,
               "settings": settings}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def key_for(setup: ExtractionSetup, intake: IntakeDocument) -> str:
    return cache_key(intake.sha256, setup.spec.id, setup.prompt_version, setup.prompt_sha256,
                     EXTRACTION_SCHEMA_VERSION, setup.schema_sha256,
                     document_settings(setup.fingerprint(), intake.source_format))


# ------------------------------------------------------------------- cost


def _text_chars(intake: IntakeDocument) -> int | None:
    return len(intake.document_text) if intake.document_text is not None else None


def estimated_input_tokens(setup: ExtractionSetup, pages: int, text_chars: int | None) -> int:
    e = setup.loaded.settings.extraction.estimate
    if text_chars is None:                                  # a PDF: page images and text
        return e.request_overhead_tokens + pages * e.input_tokens_per_page
    return e.request_overhead_tokens + -(-text_chars // TEXT_CHARS_PER_TOKEN)


def estimate(setup: ExtractionSetup, pages: int, *, text_chars: int | None = None) -> tuple[int, int, Decimal]:
    """A planning estimate for one document (typical, not worst case)."""
    e = setup.loaded.settings.extraction.estimate
    tokens_in = estimated_input_tokens(setup, pages, text_chars)
    tokens_out = e.output_tokens_base + pages * e.output_tokens_per_page
    if setup.spec.max_output_tokens:
        tokens_out = min(tokens_out, setup.spec.max_output_tokens)
    from apfi.models.extraction import ExtractionUsage

    cost = cost_usd(setup.price, ExtractionUsage(input_tokens=tokens_in, output_tokens=tokens_out))
    return tokens_in, tokens_out, cost if cost is not None else Decimal("0")


def worst_case_per_attempt(setup: ExtractionSetup, pages: int, *, text_chars: int | None = None) -> Decimal | None:
    """Upper bound for one attempt: estimated input (doubled for safety) plus the maximum possible output."""
    tokens_in = 2 * estimated_input_tokens(setup, pages, text_chars)
    return worst_case_usd(setup.price, tokens_in, setup.spec.max_output_tokens or UNBOUNDED_OUTPUT_TOKENS)


def reservation_for(setup: ExtractionSetup, intake: IntakeDocument) -> Decimal | None:
    """Every attempt (first try plus retries) billed at its maximum."""
    worst = worst_case_per_attempt(setup, intake.page_count or 0, text_chars=_text_chars(intake))
    return None if worst is None else worst * (setup.max_retries + 1)


# ----------------------------------------------------------------- results


@dataclass
class DocumentOutcome:
    seq: int
    intake: IntakeDocument
    # extracted | intake_failed | no_text_layer | extraction_failed | not_cached | not_authorized
    # | budget_refused | ai_unavailable
    outcome: str
    source: str | None = None       # recorded | session_cache | fresh_ai
    record: ExtractionRecord | None = None
    signals: list[TextSignal] = field(default_factory=list)
    grounding: GroundingReport | None = None
    arithmetic: ArithmeticReport | None = None
    confidence: ExtractionConfidence | None = None
    provider_result: ProviderResult | None = None
    cost_usd: Decimal | None = None          # estimated from reported tokens (fresh calls only)
    booked_usd: Decimal | None = None        # what the spending ledger recorded (conservative)
    notes: list[str] = field(default_factory=list)

    @property
    def extracted(self) -> bool:
        return self.outcome == "extracted" and self.record is not None

    def verification(self) -> dict:
        return {
            "intake": self.intake.summary(),
            "signals": [vars(s) for s in self.signals],
            "grounding": [vars(c) for c in self.grounding.checks] if self.grounding else [],
            "signal_findings": self.grounding.signal_findings if self.grounding else [],
            "advisories": self.grounding.advisories if self.grounding else [],
            "arithmetic": [vars(c) for c in self.arithmetic.checks] if self.arithmetic else [],
            "confidence": {"level": self.confidence.level, "reasons": list(self.confidence.reasons),
                           "low_reasons": list(self.confidence.low_reasons)}
            if self.confidence else None,
            "attempts": [a.as_dict() for a in self.provider_result.attempts] if self.provider_result else [],
            "cost_usd": str(self.cost_usd) if self.cost_usd is not None else None,
            "booked_usd": str(self.booked_usd) if self.booked_usd is not None else None,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class PlanEntry:
    filename: str
    pages: int | None
    intake_status: str
    text_layer: str
    cached: bool
    needs_api: bool
    est_input_tokens: int
    est_output_tokens: int
    est_cost_usd: Decimal
    reserve_usd: Decimal
    source_format: str = "pdf"


# -------------------------------------------------------------------- plan


def plan_document(setup: ExtractionSetup, intake: IntakeDocument, cache: ExtractionCache, *,
                  mode: str = "cache_first") -> PlanEntry:
    """What extracting this document would do and cost. Sends nothing."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    cached = intake.ok and cache.lookup(key_for(setup, intake), intake.sha256)[0] is not None
    needs_api = intake.ok and intake.text_layer != "none" and mode != "cache_only" and (mode == "live" or not cached)
    if needs_api:
        tin, tout, cost = estimate(setup, intake.page_count or 0, text_chars=_text_chars(intake))
        reserve = reservation_for(setup, intake) or Decimal("0")
    else:
        tin, tout, cost, reserve = 0, 0, Decimal("0"), Decimal("0")
    return PlanEntry(intake.filename, intake.page_count, intake.status, intake.text_layer, cached, needs_api,
                     tin, tout, cost, reserve, intake.source_format)


# --------------------------------------------------------------------- run


def verify(outcome: DocumentOutcome, setup: ExtractionSetup) -> None:
    """Deterministic verification of an extraction; recomputed every time a record is used."""
    doc = outcome.record.document
    ext = setup.loaded.settings.extraction
    outcome.grounding = ground_document(outcome.intake, doc, outcome.signals,
                                        min_chars_per_page=ext.limits.min_chars_per_page,
                                        reference_formats=setup.loaded.reference_patterns)
    outcome.arithmetic = check_document(doc, line_tolerance=ext.arithmetic.line_extension_tolerance,
                                        percentage_tolerance=ext.arithmetic.percentage_tolerance)
    outcome.confidence = assess(outcome.intake, doc, outcome.grounding, outcome.arithmetic)


def _source_of(cache: ExtractionCache, key: str, sha: str) -> str:
    if isinstance(cache, LayeredCache):
        return cache.source_of(key, sha) or "recorded"
    from apfi.extract.store import RecordedExtractions

    return "recorded" if isinstance(cache, RecordedExtractions) else "session_cache"


def extract_document(setup: ExtractionSetup, intake: IntakeDocument, *, cache: ExtractionCache,
                     mode: str = "cache_first", allow_api: bool = False, provider=None,
                     guard: SpendGuard | None = None, seq: int = 1) -> DocumentOutcome:
    """Extract one document. Never raises for a problem with the document itself; see the module docstring
    for when a paid call is made."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    allow_api = allow_api is True                  # explicit authorization only, never a truthy stand-in
    outcome = DocumentOutcome(seq, intake, "intake_failed")
    if not intake.ok:
        outcome.notes.append(f"intake: {intake.status} ({intake.detail})")
        return outcome
    outcome.signals = scan_signals(intake)
    if intake.text_layer == "none":
        outcome.outcome = "no_text_layer"
        outcome.notes.append("no usable text layer: not sent to the AI because extracted values could not be "
                             "verified against the page; route to human review")
        return outcome
    key = key_for(setup, intake)
    if mode != "live":
        record, note = cache.lookup(key, intake.sha256)
        if note:
            outcome.notes.append(f"cache: {note}")
        if record is not None:
            outcome.record, outcome.source, outcome.outcome = record, _source_of(cache, key, intake.sha256), "extracted"
            verify(outcome, setup)
            return outcome
        if mode == "cache_only":
            outcome.outcome = "not_cached"
            outcome.notes.append("no recorded extraction for this document and configuration (offline replay)")
            return outcome
    if not allow_api:
        outcome.outcome = "not_authorized"
        outcome.notes.append("needs a paid AI call, which was not authorized for this request")
        return outcome
    if provider is None:
        outcome.outcome = "ai_unavailable"
        outcome.notes.append("live AI is not configured; recorded extractions only")
        return outcome
    if guard is None:
        outcome.outcome = "budget_refused"
        outcome.notes.append("no spending guard: a paid call is never made without one")
        return outcome
    reserve = reservation_for(setup, intake)
    if reserve is None:
        outcome.outcome = "budget_refused"
        outcome.notes.append(f"no configured price for {setup.spec.id}: the cost cannot be bounded")
        return outcome
    reservation = guard.reserve(reserve, f"extraction {intake.sha256[:12]}")
    if reservation is None:
        status = guard.status()
        outcome.outcome = "budget_refused"
        outcome.notes.append(status.problem or f"the worst case for this document (USD {reserve:.4f}, all attempts) "
                             f"exceeds the remaining budget (USD {status.remaining:.4f}); no call made")
        return outcome

    result: ProviderResult | None = None
    worst = reserve / (setup.max_retries + 1)
    try:
        result = provider.extract(intake.pdf_bytes, filename=intake.filename, page_count=intake.page_count or 0,
                                  instructions=setup.prompt, document_text=intake.document_text,
                                  source_format=intake.source_format)
    finally:
        # Settle even if the provider raised: an unknown outcome is booked at the reserved worst case.
        booked = (booked_cost(setup.price, result.attempts, worst, POSSIBLY_BILLED)
                  if result is not None else None)
        outcome.booked_usd = guard.settle(reservation, booked)
    outcome.provider_result = result
    costs = [c for c in (cost_usd(setup.price, a.usage) for a in result.attempts) if c is not None]
    outcome.cost_usd = sum(costs, Decimal("0")) if costs else None
    if result.status != "ok":
        outcome.outcome = "extraction_failed"
        outcome.notes.append(f"{setup.spec.id}: {result.status}: {result.detail}")
        return outcome
    final = result.final
    record = ExtractionRecord(
        extraction_id=uuid.uuid4().hex, cache_key=key, document_sha256=intake.sha256,
        source_filename=intake.filename, provider="openai", api="responses", model_requested=setup.spec.id,
        model_reported=final.model_reported, prompt_version=setup.prompt_version,
        prompt_sha256=setup.prompt_sha256, schema_version=EXTRACTION_SCHEMA_VERSION,
        schema_sha256=setup.schema_sha256, request_id=final.request_id, response_id=final.response_id,
        created_at=datetime.now(timezone.utc), usage=final.usage,
        latency_ms=sum(a.latency_ms for a in result.attempts),
        cost_usd=str(outcome.cost_usd) if outcome.cost_usd is not None else None,
        text_layer_available=intake.text_layer != "none", evidence_basis=EvidenceBasis.TEXT_LAYER,
        document=result.value)
    if cache.writable:
        try:
            cache.save(record)
        except CacheWriteError as exc:
            # A paid result is never thrown away because it could not be stored: it is used for this request
            # and the existing record stays untouched (recordings are never overwritten).
            outcome.notes.append(f"cache: not saved ({exc})")
    outcome.record, outcome.source, outcome.outcome = record, "fresh_ai", "extracted"
    verify(outcome, setup)
    return outcome


def extract_files(setup: ExtractionSetup, files: list[tuple[str, bytes]], *, cache: ExtractionCache,
                  mode: str = "cache_first", allow_api: bool = False, provider=None,
                  guard: SpendGuard | None = None, on_outcome=None) -> list[DocumentOutcome]:
    """Intake and extract a batch; one document's failure never stops the others."""
    outcomes = []
    docs = intake_batch(files, intake_limits(setup.loaded))
    for seq, intake in enumerate(docs, start=1):
        try:
            outcome = extract_document(setup, intake, cache=cache, mode=mode, allow_api=allow_api,
                                       provider=provider, guard=guard, seq=seq)
        except Exception as exc:  # noqa: BLE001 - one document never stops the batch
            outcome = DocumentOutcome(seq, intake, "extraction_failed", notes=[f"unexpected error: {type(exc).__name__}"])
        outcomes.append(outcome)
        if on_outcome is not None:
            on_outcome(outcome, len(docs))
    return outcomes
