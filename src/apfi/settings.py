"""Runtime settings (config/settings.yaml): strict, validated, hashed.

Accounting policy parameters live in config/policy.yaml (``apfi.policy``). Secrets never live in either file:
the OpenAI key is read from the environment variable named here, Streamlit secrets, or a gitignored .env.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from apfi.models.common import ExactDecimal


def project_root() -> Path:
    """The repository root: APFI_HOME when set, otherwise two levels above this package (src layout)."""
    override = os.environ.get("APFI_HOME")
    return Path(override).resolve() if override else Path(__file__).resolve().parents[2]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelSpec(_Strict):
    id: str = Field(min_length=1)
    max_output_tokens: int | None = Field(default=None, ge=256)
    reasoning_effort: str | None = None
    dimensions: int | None = None           # embedding models only


class Price(_Strict):
    input_per_million: ExactDecimal
    cached_input_per_million: ExactDecimal = Decimal("0")
    output_per_million: ExactDecimal = Decimal("0")
    source: str
    as_of: str


class AIModels(_Strict):
    extraction: ModelSpec
    reasoning: ModelSpec                    # classification suggestions, exception explanations, the assistant
    embedding: ModelSpec


class AIConfig(_Strict):
    provider: str = "openai"
    api_key_env_var: str = "OPENAI_API_KEY"
    store_responses: bool = False
    timeout_seconds: int = Field(ge=5, le=300)
    max_retries: int = Field(ge=0, le=3)
    models: AIModels
    pricing: dict[str, Price]

    @field_validator("pricing")
    @classmethod
    def _non_empty(cls, value: dict[str, Price]) -> dict[str, Price]:
        if not value:
            raise ValueError("pricing must list every configured model")
        return value

    def price(self, model_id: str) -> Price | None:
        return self.pricing.get(model_id)


class Limits(_Strict):
    max_file_mb: float = Field(gt=0, le=50)
    max_pages: int = Field(ge=1, le=100)
    max_documents: int = Field(ge=1, le=100)
    min_chars_per_page: int = Field(ge=1)


class Tolerances(_Strict):
    line_extension_tolerance: ExactDecimal
    percentage_tolerance: ExactDecimal


class Estimate(_Strict):
    request_overhead_tokens: int
    input_tokens_per_page: int
    output_tokens_base: int
    output_tokens_per_page: int


class ExtractionConfig(_Strict):
    prompt_file: str
    prompt_version: str
    schema_version: int
    limits: Limits
    arithmetic: Tolerances
    estimate: Estimate
    reference_formats: dict[str, str]

    @field_validator("reference_formats")
    @classmethod
    def _compiles(cls, value: dict[str, str]) -> dict[str, str]:
        for kind, pattern in value.items():
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"reference format {kind!r} is not a valid regular expression: {exc}") from exc
        return value


class AssistantConfig(_Strict):
    prompt_file: str
    prompt_version: str
    question_char_limit: int = Field(ge=50, le=4000)
    max_records: int = Field(ge=1, le=20)
    record_char_limit: int = Field(ge=200, le=8000)
    answer_char_limit: int = Field(ge=200, le=8000)
    knowledge_hits: int = Field(ge=1, le=10)
    retrieval_mode: Literal["lexical", "vector", "hybrid"] = "hybrid"   # lexical whenever no query vector


class SessionLimits(_Strict):
    live_extractions: int = Field(ge=0)
    assistant_questions: int = Field(ge=0)
    ai_explanations: int = Field(ge=0)
    uploads: int = Field(ge=0)


class PublicConfig(_Strict):
    live_ai_enabled: bool
    daily_budget_usd: ExactDecimal
    session_limits: SessionLimits
    workspace_ttl_minutes: int = Field(ge=5)
    min_seconds_between_ai_requests: float = Field(ge=0)
    max_ai_requests_per_minute: int = Field(ge=1, le=600)
    # Live AI also needs the operator's explicit opt-in and their statement of the provider-side hard limit
    # (environment variables, e.g. Streamlit secrets): a key alone never switches paid AI on.
    opt_in_env_var: str = "APFI_LIVE_AI"
    provider_limit_env_var: str = "APFI_PROVIDER_HARD_LIMIT_USD"
    max_provider_limit_usd: ExactDecimal = Decimal("100.00")


class AppConfig(_Strict):
    product_name: str
    demo_as_of: str
    company_file: str
    source_url: str = ""   # the public repository, offered to every visitor (AGPL-3.0 section 13); empty hides the link

    @field_validator("source_url")
    @classmethod
    def _https_only(cls, v: str) -> str:
        v = v.strip()
        if v and not re.fullmatch(r"https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~/-]*)?", v):
            raise ValueError("source_url must be empty or a plain https:// address")
        return v


class Paths(_Strict):
    data_dir: str
    prompts_dir: str
    recorded_extractions: str
    embeddings_dir: str
    policies_dir: str
    samples_dir: str
    company_dir: str


class DevelopmentConfig(_Strict):
    lifetime_budget_usd: ExactDecimal
    spend_ledger_env_var: str


class Settings(_Strict):
    schema_version: int
    app: AppConfig
    paths: Paths
    ai: AIConfig
    extraction: ExtractionConfig
    assistant: AssistantConfig
    public: PublicConfig
    development: DevelopmentConfig

    def model_post_init(self, __context) -> None:
        models = self.ai.models
        for spec in (models.extraction, models.reasoning, models.embedding):
            if spec.id not in self.ai.pricing:
                raise ValueError(f"ai.pricing has no price for the configured model {spec.id!r}")


@dataclass(frozen=True)
class LoadedSettings:
    settings: Settings
    root: Path
    sha256: str

    def path(self, relative: str) -> Path:
        return (self.root / relative).resolve()

    @cached_property
    def reference_patterns(self) -> dict[str, re.Pattern[str]]:
        return {kind: re.compile(p) for kind, p in self.settings.extraction.reference_formats.items()}


class _NoDuplicates(yaml.SafeLoader):
    pass


def _construct_mapping(loader, node, deep=False):
    keys = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in keys:
            raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
        keys.add(key)
    return loader.construct_mapping(node, deep)


_NoDuplicates.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def load_yaml(path: Path) -> dict:
    """Strict YAML: duplicate keys are an error, never silently overwritten."""
    data = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=_NoDuplicates)  # noqa: S506 - SafeLoader subclass
    if not isinstance(data, dict):
        raise ValueError(f"{path} must hold a mapping")
    return data


def load_settings(root: Path | None = None) -> LoadedSettings:
    root = Path(root) if root else project_root()
    path = root / "config" / "settings.yaml"
    raw = path.read_bytes()
    return LoadedSettings(Settings.model_validate(load_yaml(path)), root, hashlib.sha256(raw).hexdigest())
