"""Documentation that states facts about the code: kept in step with the code it describes."""

from __future__ import annotations

from pathlib import Path

from apfi.controls.catalog import CATALOG

DOC = Path(__file__).resolve().parents[2] / "docs" / "CONTROLS.md"

EFFECT = {"posting": "Posting hold", "payment": "Payment hold only", "posting_and_payment": "Posting and payment holds",
          "routing": "Routes the approval", "none": "Informational"}
ROUTE = {"ap_clerk": "AP Clerk", "ap_manager": "AP Manager", "controller": "Controller", "purchasing": "Purchasing",
         "treasury": "Treasury", "vendor_onboarding": "Vendor onboarding"}


def _rows() -> dict[str, list[str]]:
    rows = {}
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if line.startswith("| CTL-"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows[cells[0]] = cells
    return rows


def test_the_controls_table_lists_exactly_the_catalog():
    assert list(_rows()) == list(CATALOG)


def test_each_row_matches_its_catalog_entry():
    rows = _rows()
    for control_id, spec in CATALOG.items():
        assert spec.effect in EFFECT and spec.route in ROUTE, f"{control_id}: no label for a new effect or route"
        expected = [control_id, spec.name, spec.description, EFFECT[spec.effect], spec.severity,
                    ROUTE[spec.route], spec.policy_ref]
        assert rows[control_id] == expected, control_id


def test_the_data_model_counts_match_the_schema():
    root = Path(__file__).resolve().parents[2]
    schema = (root / "src" / "apfi" / "db" / "schema.sql").read_text(encoding="utf-8").upper()
    tables, triggers = schema.count("CREATE TABLE"), schema.count("CREATE TRIGGER")
    text = (root / "docs" / "DATA_MODEL.md").read_text(encoding="utf-8")
    assert f"{tables} tables and {triggers} triggers" in text
