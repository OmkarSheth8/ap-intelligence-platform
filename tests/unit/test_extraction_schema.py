"""The AI extraction schema must be strict-mode compatible and free of accounting fields."""

import pytest
from openai.lib._pydantic import to_strict_json_schema
from pydantic import ValidationError

from apfi.models.extraction import ExtractedDocument

# The AI reports what is printed; it never supplies IDs, codes or decisions.
FORBIDDEN_FIELD_NAMES = {
    "vendor_id", "project_id", "task_id", "cost_code", "cost_type", "cost_type_id", "acct_no",
    "gl_account", "location_id", "department_id", "entity_id", "exception_code", "disposition",
    "decision", "approver", "approvers", "confidence",
}
FORBIDDEN_TOKENS = {"gl", "acct", "account", "decision", "disposition", "exception", "approver", "confidence"}


def _objects(schema, path="$"):
    """Yield (path, object-schema) for every object schema, including $defs."""
    if isinstance(schema, dict):
        if schema.get("type") == "object" or "properties" in schema:
            yield path, schema
        for key, value in schema.items():
            yield from _objects(value, f"{path}.{key}")
    elif isinstance(schema, list):
        for index, value in enumerate(schema):
            yield from _objects(value, f"{path}[{index}]")


def _all_keys(schema):
    if isinstance(schema, dict):
        for key, value in schema.items():
            yield key
            yield from _all_keys(value)
    elif isinstance(schema, list):
        for value in schema:
            yield from _all_keys(value)


SCHEMA = ExtractedDocument.model_json_schema()


def test_every_object_forbids_extra_keys_and_requires_all_fields():
    objects = list(_objects(SCHEMA))
    assert len(objects) > 10
    for path, obj in objects:
        props = obj.get("properties", {})
        assert obj.get("additionalProperties") is False, f"{path} allows extra keys"
        assert set(obj.get("required", [])) == set(props), f"{path} has optional fields"


def test_no_defaults_anywhere():
    assert "default" not in set(_all_keys(SCHEMA))


def test_no_accounting_classification_fields():
    for path, obj in _objects(SCHEMA):
        for name in obj.get("properties", {}):
            assert name not in FORBIDDEN_FIELD_NAMES, f"{path}.{name}"
            assert not (set(name.split("_")) & FORBIDDEN_TOKENS), f"{path}.{name}"


INTEGER_FIELDS = {"page", "pages", "relevant_pages", "related_line_index"}


def test_amounts_and_dates_are_strings_not_numbers():
    """No float anywhere; integers only for page numbers and line indexes."""
    printed = SCHEMA["$defs"]["PrintedValue"]["properties"]["value"]
    assert {v.get("type") for v in printed.get("anyOf", [printed])} == {"string", "null"}
    for path, obj in _objects(SCHEMA):
        for name, prop in obj.get("properties", {}).items():
            variants = prop.get("anyOf", [prop])
            types = {v.get("type") for v in variants} | {v.get("items", {}).get("type") for v in variants}
            assert "number" not in types, f"{path}.{name}"
            if "integer" in types:
                assert name in INTEGER_FIELDS, f"{path}.{name} is an integer"


def test_key_facts_carry_status_page_and_evidence():
    totals = SCHEMA["$defs"]["Totals"]["properties"]
    # discount_amount and currency are new in this schema; currency is now a grounded PrintedValue.
    for name in ("subtotal", "discount_amount", "tax_amount", "total", "amount_due", "currency"):
        assert totals[name]["$ref"].endswith("/PrintedValue"), name
    assert set(SCHEMA["$defs"]["PrintedValue"]["properties"]) == {"value", "status", "page", "evidence"}
    assert set(SCHEMA["$defs"]["FieldStatus"]["enum"]) == {"present", "absent", "illegible"}


def test_extra_keys_rejected_at_validation():
    with pytest.raises(ValidationError):
        ExtractedDocument.model_validate({"vendor_id": "VND-7731"})


def test_compatible_with_openai_sdk_strict_conversion():
    """Uses the SDK's own strict-schema converter (the provider sends exactly this schema)."""
    strict = to_strict_json_schema(ExtractedDocument)
    for path, obj in _objects(strict):
        assert obj.get("additionalProperties") is False, path


# --- New: the generalized schema (no original test) ------------------------------------------------------


def test_generalized_schema_has_no_construction_fields_and_has_the_new_printed_facts():
    props = SCHEMA["properties"]
    for removed in ("pay_application", "attachments", "attachment_statements"):
        assert removed not in props, removed
    defs = SCHEMA["$defs"]
    assert "project_or_property" not in defs["CustomerDetails"]["properties"]
    assert not {"location_or_equipment", "change_order_reference"} & set(defs["LineItem"]["properties"])
    assert "retainage" not in defs["LineCategory"]["enum"]
    assert defs["VendorDetails"]["properties"]["tax_id"]["$ref"].endswith("/PrintedValue")
    customer = defs["CustomerDetails"]["properties"]
    assert customer["cost_center_or_department"]["$ref"].endswith("/PrintedValue")
    assert {v.get("type") for v in customer["attention_or_requester"]["anyOf"]} == {"string", "null"}
    assert {v.get("type") for v in defs["LineItem"]["properties"]["item_code"]["anyOf"]} == {"string", "null"}
    assert set(defs["DocumentType"]["enum"]) >= {"invoice", "credit_note"}
    assert not {"pay_application", "credit_memo", "lien_waiver"} & set(defs["DocumentType"]["enum"])
