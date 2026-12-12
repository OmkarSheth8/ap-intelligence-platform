"""Runtime settings (config/settings.yaml): strict, validated, hashed (no original test).

Every invalid variant is written to a temporary copy; the project's own config is only read.
"""

from __future__ import annotations

import copy
import hashlib
import re
from decimal import Decimal

import pytest
import yaml
from pydantic import ValidationError

from apfi.settings import LoadedSettings, Settings, load_settings, load_yaml


@pytest.fixture
def raw(root) -> dict:
    return load_yaml(root / "config" / "settings.yaml")


def write_root(tmp_path, text: str):
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "settings.yaml").write_text(text, encoding="utf-8", newline="\n")
    return tmp_path


def test_the_real_settings_load(root):
    loaded = load_settings(root)
    assert isinstance(loaded, LoadedSettings) and loaded.root == root
    assert loaded.sha256 == hashlib.sha256((root / "config" / "settings.yaml").read_bytes()).hexdigest()
    s = loaded.settings
    for spec in (s.ai.models.extraction, s.ai.models.reasoning, s.ai.models.embedding):
        assert s.ai.price(spec.id) is not None, spec.id                       # every model is priced
    assert isinstance(s.development.lifetime_budget_usd, Decimal) and s.development.lifetime_budget_usd > 0
    assert isinstance(s.public.daily_budget_usd, Decimal)
    assert s.ai.store_responses is False and s.ai.models.extraction.max_output_tokens       # bounded output
    assert loaded.path(s.extraction.prompt_file).is_file()
    assert set(loaded.reference_patterns) == set(s.extraction.reference_formats)
    assert loaded.reference_patterns["purchase_order"].search("PO-2026-9001")


def test_settings_are_frozen(root):
    loaded = load_settings(root)
    with pytest.raises(ValidationError):
        loaded.settings.ai.max_retries = 3


def test_duplicate_yaml_keys_are_rejected(root, tmp_path):
    text = (root / "config" / "settings.yaml").read_text(encoding="utf-8")
    with pytest.raises(yaml.constructor.ConstructorError, match="duplicate key 'schema_version'"):
        load_settings(write_root(tmp_path / "top", text + "\nschema_version: 2\n"))
    nested = text.replace("  max_retries: 2", "  max_retries: 2\n  max_retries: 3", 1)
    assert nested != text
    with pytest.raises(yaml.constructor.ConstructorError, match="duplicate key 'max_retries'"):
        load_settings(write_root(tmp_path / "nested", nested))


def test_a_file_that_is_not_a_mapping_is_rejected(tmp_path):
    path = tmp_path / "list.yaml"
    path.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must hold a mapping"):
        load_yaml(path)


@pytest.mark.parametrize("where", [(), ("ai",), ("ai", "models", "extraction"), ("public", "session_limits"),
                                   ("ai", "pricing", "gpt-6-luna")])
def test_extra_keys_are_rejected(raw, where):
    data = copy.deepcopy(raw)
    target = data
    for key in where:
        target = target[key]
    target["unexpected_setting"] = 1
    with pytest.raises(ValidationError, match="unexpected_setting"):
        Settings.model_validate(data)


@pytest.mark.parametrize("role", ["extraction", "reasoning", "embedding"])
def test_a_configured_model_without_a_price_is_rejected(raw, role):
    data = copy.deepcopy(raw)
    data["ai"]["models"][role]["id"] = "model-without-a-price"
    with pytest.raises(ValueError, match="no price for the configured model 'model-without-a-price'"):
        Settings.model_validate(data)


def test_removing_a_used_price_or_every_price_is_rejected(raw):
    data = copy.deepcopy(raw)
    del data["ai"]["pricing"][data["ai"]["models"]["embedding"]["id"]]
    with pytest.raises(ValueError, match="no price"):
        Settings.model_validate(data)
    data["ai"]["pricing"] = {}
    with pytest.raises(ValueError):
        Settings.model_validate(data)


@pytest.mark.parametrize("path, value", [
    (("public", "daily_budget_usd"), 1.0),                       # a float budget: never
    (("development", "lifetime_budget_usd"), "three dollars"),
    (("ai", "pricing", "gpt-6-luna", "input_per_million"), 0.1),
    (("ai", "max_retries"), 9),                                  # retries are bounded
    (("ai", "models", "extraction", "max_output_tokens"), 10),   # below the minimum
])
def test_invalid_values_are_rejected(raw, path, value):
    data = copy.deepcopy(raw)
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError):
        Settings.model_validate(data)


def test_a_reference_format_that_does_not_compile_is_rejected(raw):
    data = copy.deepcopy(raw)
    data["extraction"]["reference_formats"]["purchase_order"] = "(unclosed"
    # Rejected as a validation error naming the field, never as the regex parser's own exception.
    with pytest.raises(ValidationError, match="purchase_order"):
        Settings.model_validate(data)


@pytest.mark.parametrize("url", ["", "https://github.com/example/ap-intelligence-platform"])
def test_the_source_link_is_empty_or_a_plain_https_address(url: str) -> None:
    from apfi.settings import AppConfig
    cfg = AppConfig(product_name="x", demo_as_of="2026-12-15", company_file="c.json", source_url=url)
    assert cfg.source_url == url


@pytest.mark.parametrize("url", ["http://github.com/x", "javascript:alert(1)", "https://x.example/a b",
                                 "https://x.example/)](https://evil.example", "ftp://x.example"])
def test_the_source_link_refuses_anything_else(url: str) -> None:
    from apfi.settings import AppConfig
    with pytest.raises(ValueError):
        AppConfig(product_name="x", demo_as_of="2026-12-15", company_file="c.json", source_url=url)
