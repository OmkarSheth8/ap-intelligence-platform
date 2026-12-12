"""Test-only helpers for extraction: synthetic PDFs, scripted model outputs, a fake OpenAI client.

Every vendor, number and document here is invented for the tests and differs from the demo data set, so the
engine is exercised on documents it has never seen.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx2
import openai
import pymupdf

from apfi.models.extraction import ExtractedDocument

# ----------------------------------------------------------------- PDFs


def make_pdf(path: Path, pages: list[list[str]], *, white_text: dict[int, str] | None = None,
             tiny_text: dict[int, str] | None = None, image_only_pages: set[int] | None = None) -> Path:
    """Write a simple text PDF: one list of printed lines per page (1-based options)."""
    doc = pymupdf.open()
    for number, lines in enumerate(pages, start=1):
        page = doc.new_page(width=612, height=792)
        if image_only_pages and number in image_only_pages:
            page.draw_rect(pymupdf.Rect(50, 50, 560, 740), color=(0, 0, 0), fill=(0.9, 0.9, 0.9))
            continue
        y = 60
        for text in lines:
            page.insert_text((50, y), text, fontsize=10, fontname="helv")
            y += 16
        if white_text and number in white_text:
            page.insert_text((50, 700), white_text[number], fontsize=10, color=(1, 1, 1))
        if tiny_text and number in tiny_text:
            page.insert_text((50, 720), tiny_text[number], fontsize=1)
    # Fixed metadata and no random file ID: the same content always gives the same bytes and SHA-256.
    doc.set_metadata({"producer": "apfi synthetic test document", "creationDate": "D:20261101000000Z",
                      "modDate": "D:20261101000000Z"})
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path), no_new_id=True)
    doc.close()
    return path


INVOICE_LINES = [
    "Talbrook Fastener Supply Co.",
    "1180 Quarry Road, Spokane, WA 99202",
    "Tax ID: 91-4471203",
    "INVOICE",
    "Invoice No: TFS-55120",
    "Invoice Date: 10/14/2026",
    "Terms: Net 30",
    "Bill To: Orrin Test Labs, Inc.",
    "Cost Center: CC-410",
    "PO Number: PO-2026-9001",
    "Qty  UoM  Description                 Unit Price   Amount",
    "40   BX   Stainless screws 2in          $32.50   $1,300.00",
    "12   EA   Mounting bracket kit          $18.25     $219.00",
    "      Delivery charge                              $75.00",
    "Subtotal $1,594.00",
    "Sales Tax 8.0% $127.52",
    "TOTAL DUE $1,721.52",
]


def standard_invoice(tmp: Path, name: str = "TEST_INV_0001.pdf", extra: list[str] | None = None, **kw) -> Path:
    return make_pdf(Path(tmp) / name, [INVOICE_LINES + (extra or [])], **kw)


CREDIT_LINES = [
    "Talbrook Fastener Supply Co.",
    "CREDIT NOTE",
    "Credit Note No: TFS-CN-0042",
    "Date: 11/02/2026",
    "Original Invoice: TFS-55120",
    "Bill To: Orrin Test Labs, Inc.",
    "Returned: 4 BX Stainless screws 2in  ($130.00)",
    "Credit Subtotal ($130.00)",
    "Credited Tax ($10.40)",
    "Total Credit ($140.40)",
]


def credit_note(tmp: Path, name: str = "TEST_CN_0001.pdf") -> Path:
    return make_pdf(Path(tmp) / name, [CREDIT_LINES])


# --------------------------------------------------------- model outputs


def pv(value=None, page=None, evidence=None, status=None) -> dict:
    if status is None:
        status = "present" if value is not None else "absent"
    return {"value": value, "status": status, "page": page, "evidence": evidence}


def doc_dict(**overrides) -> dict:
    """A complete ExtractedDocument dict with everything absent unless overridden."""
    base = {
        "document_type": "invoice",
        "document_type_evidence": "INVOICE",
        "identification": {
            "title_as_printed": None, "document_number": pv(), "document_number_label": None,
            "document_date": pv(), "due_date": pv(), "terms": pv(), "is_revised": False, "is_reprint": False,
            "is_past_due_notice": False, "status_indicator_text": [], "replaces_document_number": pv(),
            "relevant_pages": [1]},
        "vendor": {"name": pv(), "tax_id": pv(), "address_lines": [], "remit_to_name": None,
                   "remit_to_address_lines": [], "phone": None, "email": None, "bank_details_text": None,
                   "bank_number_ending": None, "payment_change_requests": []},
        "customer": {"bill_to_name": pv(), "bill_to_address_lines": [], "attention_or_requester": None,
                     "cost_center_or_department": pv(), "ship_to": None, "references": [],
                     "service_period": pv()},
        "line_items": [],
        "totals": {"subtotal": pv(), "discount_amount": pv(), "tax_amount": pv(), "tax_rate": pv(),
                   "freight_or_delivery": pv(), "other_charges": [], "total": pv(), "amount_due": pv(),
                   "currency": pv()},
        "credit": None,
        "embedded_instructions": [], "extraction_notes": [],
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = {**base[key], **value}
        else:
            base[key] = value
    ExtractedDocument.model_validate(base)
    return base


def line(description, qty, unit, price, amount, category="product", page=1, item_code=None, evidence=None):
    return {"description": description, "quantity": qty, "unit_of_measure": unit, "unit_price": price,
            "amount": amount, "category": category, "related_line_index": None, "item_code": item_code,
            "page": page, "evidence": evidence}


def invoice_output(**overrides) -> dict:
    """What a correct model would return for ``standard_invoice``."""
    values = dict(
        identification={"document_number": pv("TFS-55120", 1, "Invoice No: TFS-55120"),
                        "document_date": pv("10/14/2026", 1, "Invoice Date: 10/14/2026"),
                        "terms": pv("Net 30", 1, "Terms: Net 30")},
        vendor={"name": pv("Talbrook Fastener Supply Co.", 1, "Talbrook Fastener Supply Co."),
                "tax_id": pv("91-4471203", 1, "Tax ID: 91-4471203")},
        customer={"bill_to_name": pv("Orrin Test Labs, Inc.", 1),
                  "cost_center_or_department": pv("CC-410", 1, "Cost Center: CC-410"),
                  "references": [{"kind": "purchase_order", "label_as_printed": "PO Number",
                                  "value": pv("PO-2026-9001", 1, "PO Number: PO-2026-9001")}]},
        line_items=[line("Stainless screws 2in", "40", "BX", "$32.50", "$1,300.00"),
                    line("Mounting bracket kit", "12", "EA", "$18.25", "$219.00"),
                    line("Delivery charge", None, None, None, "$75.00", "delivery")],
        totals={"subtotal": pv("$1,594.00", 1), "tax_amount": pv("$127.52", 1), "tax_rate": pv("8.0%", 1),
                "total": pv("$1,721.52", 1, "TOTAL DUE $1,721.52")},
    )
    for key, value in overrides.items():
        values[key] = {**values[key], **value} if isinstance(value, dict) and key in values else value
    return doc_dict(**values)


def credit_output(**overrides) -> dict:
    """What a correct model would return for ``credit_note``."""
    values = dict(
        document_type="credit_note", document_type_evidence="CREDIT NOTE",
        identification={"document_number": pv("TFS-CN-0042", 1, "Credit Note No: TFS-CN-0042"),
                        "document_date": pv("11/02/2026", 1, "Date: 11/02/2026")},
        vendor={"name": pv("Talbrook Fastener Supply Co.", 1)},
        customer={"bill_to_name": pv("Orrin Test Labs, Inc.", 1),
                  "references": [{"kind": "original_invoice", "label_as_printed": "Original Invoice",
                                  "value": pv("TFS-55120", 1, "Original Invoice: TFS-55120")}]},
        line_items=[line("Stainless screws 2in", "4", "BX", None, "($130.00)", "return")],
        credit={"original_invoice_numbers": [pv("TFS-55120", 1)], "original_po_reference": pv(),
                "credited_items": ["4 BX Stainless screws 2in"], "credit_subtotal": pv("($130.00)", 1),
                "credited_tax": pv("($10.40)", 1), "total_credit": pv("($140.40)", 1, "Total Credit ($140.40)"),
                "reason_text": None},
    )
    values.update(overrides)
    return doc_dict(**values)


# ------------------------------------------------------------ fake API


def response(payload: dict | str | None = None, *, status="completed", refusal=None, incomplete_reason=None,
             model="gpt-6-luna", usage=(12000, 3000, 0)):
    content = []
    if refusal is not None:
        content.append(SimpleNamespace(type="refusal", refusal=refusal))
    elif payload is not None:
        text = payload if isinstance(payload, str) else json.dumps(payload)
        content.append(SimpleNamespace(type="output_text", text=text))
    return SimpleNamespace(
        id="resp_test", _request_id="req_test", model=model, status=status,
        incomplete_details=SimpleNamespace(reason=incomplete_reason) if incomplete_reason else None,
        output=[SimpleNamespace(type="message", content=content)],
        usage=SimpleNamespace(input_tokens=usage[0], output_tokens=usage[1],
                              input_tokens_details=SimpleNamespace(cached_tokens=usage[2])))


def embedding_response(vectors: list[list[float]], *, tokens: int = 100, model="text-embedding-3-small"):
    return SimpleNamespace(model=model, usage=SimpleNamespace(prompt_tokens=tokens),
                           data=[SimpleNamespace(index=i, embedding=v) for i, v in enumerate(vectors)])


_REQUEST = httpx2.Request("POST", "https://api.openai.com/v1/responses")


def api_error(kind: str, message: str = "error"):
    if kind == "timeout":
        return openai.APITimeoutError(request=_REQUEST)
    if kind == "connection":
        return openai.APIConnectionError(request=_REQUEST)
    status, cls = {"rate_limit": (429, openai.RateLimitError), "auth": (401, openai.AuthenticationError),
                   "bad_request": (400, openai.BadRequestError), "server": (500, openai.InternalServerError),
                   "not_found": (404, openai.NotFoundError)}[kind]
    return cls(message, response=httpx2.Response(status, request=_REQUEST), body=None)


class _Endpoint:
    def __init__(self, script):
        self.script = list(script)
        self.requests: list[dict] = []

    def create(self, **request):
        self.requests.append(request)
        if not self.script:
            raise AssertionError("the fake client received more requests than were scripted")
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeClient:
    """Replays scripted outcomes: each item is a response object or an exception to raise."""

    def __init__(self, script=(), *, embeddings=()):
        self.responses = _Endpoint(script)
        self.embeddings = _Endpoint(embeddings)
        self.models = SimpleNamespace(retrieve=lambda model_id: SimpleNamespace(id=model_id, owned_by="system"))

    @property
    def requests(self) -> list[dict]:
        return self.responses.requests

    @property
    def script(self) -> list:
        return self.responses.script


def document_name(request: dict) -> str | None:
    """The file an extraction request carries: a PDF part's filename, or the name in the header of the text
    a Word or Excel file is sent as ("Document: <name>")."""
    for part in request["input"][0]["content"]:
        if part.get("type") == "input_file":
            return part.get("filename")
        text = part.get("text", "") if part.get("type") == "input_text" else ""
        if text.startswith("Document: "):
            return text.split("\n", 1)[0].removeprefix("Document: ").strip()
    return None


class _ByNameEndpoint:
    def __init__(self, outputs: dict):
        self.outputs = dict(outputs)
        self.requests: list[dict] = []

    def create(self, **request):
        self.requests.append(request)
        name = document_name(request)
        if name not in self.outputs:
            raise AssertionError(f"the fake client has no scripted answer for {name!r}")
        item = self.outputs[name]
        if isinstance(item, BaseException):
            raise item
        return item


class ByNameClient:
    """Answers every extraction request by the document it carries: ``outputs`` maps a filename to a response
    object or an exception to raise (the same one on every attempt, so retries are visible in ``names``)."""

    def __init__(self, outputs: dict):
        self.responses = _ByNameEndpoint(outputs)

    @property
    def requests(self) -> list[dict]:
        return self.responses.requests

    @property
    def names(self) -> list[str | None]:
        return [document_name(r) for r in self.requests]
