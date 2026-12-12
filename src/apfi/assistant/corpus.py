"""The assistant's knowledge corpus: policy sections and master-data cards, each a chunk with metadata.

- Policy documents (``data/policies/*.md``) are split at their ``##`` sections; a long section is split again at
  its numbered paragraphs. Each chunk keeps its document ID, title, section and effective date, and is cited as
  ``POL-AP §4`` (or ``POL-AP §4.1–4.3`` for a part of a section).
- Vendor, purchase-order and contract cards are built from the company master data files
  (``data/company/*.csv``), as they were when the company was seeded. Current balances and statuses are never
  taken from these cards: the read-only tools answer those from the session's ledger.

The corpus is deterministic: the same files give the same chunks in the same order, and ``corpus_sha256``
identifies it (the committed embeddings are tied to it).
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from apfi.money import to_decimal

MAX_CHARS = 1400
_FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_SECTION = re.compile(r"^##\s+(\d+)\.\s+(.+)$", re.MULTILINE)
_PARAGRAPH = re.compile(r"^(\d+\.\d+)\s", re.MULTILINE)


@dataclass(frozen=True)
class Chunk:
    chunk_id: str                      # stable: POL-AP#4, POL-AP#4.1-4.3, VND-0101, PO-2026-0415, CTR-2024-011
    doc_type: str                      # policy | vendor | purchase_order | contract
    doc_id: str                        # POL-AP, or the entity ID for a card
    title: str
    citation: str                      # how an answer cites it
    text: str
    entities: tuple[str, ...] = field(default_factory=tuple)
    effective: str | None = None

    def as_dict(self) -> dict:
        return {"chunk_id": self.chunk_id, "doc_type": self.doc_type, "doc_id": self.doc_id, "title": self.title,
                "citation": self.citation, "text": self.text, "entities": list(self.entities),
                "effective": self.effective}


def _front_matter(text: str) -> tuple[dict, str]:
    match = _FRONT.match(text)
    if not match:
        return {}, text
    meta = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta, text[match.end():]


def _split_paragraphs(body: str) -> list[tuple[str, str]]:
    """A long section in groups of whole numbered paragraphs, each at most MAX_CHARS where possible."""
    starts = [m.start() for m in _PARAGRAPH.finditer(body)]
    if not starts:
        return [("", body)]
    pieces = [body[a:b].strip() for a, b in zip(starts, starts[1:] + [len(body)])]
    lead = body[:starts[0]].strip()
    groups: list[list[str]] = []
    for piece in pieces:
        if groups and len("\n\n".join(groups[-1] + [piece])) <= MAX_CHARS:
            groups[-1].append(piece)
        else:
            groups.append([piece])
    out = []
    for group in groups:
        first, last = _PARAGRAPH.match(group[0]).group(1), _PARAGRAPH.match(group[-1]).group(1)
        label = first if first == last else f"{first}-{last}"
        text = "\n\n".join(([lead] if lead and group is groups[0] else []) + group)
        out.append((label, text))
    return out


def policy_chunks(folder: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(Path(folder).glob("*.md")):
        meta, body = _front_matter(path.read_text(encoding="utf-8"))
        doc_id, title = meta.get("doc_id", path.stem), meta.get("title", path.stem)
        sections = list(_SECTION.finditer(body))
        for i, match in enumerate(sections):
            end = sections[i + 1].start() if i + 1 < len(sections) else len(body)
            number, heading = match.group(1), match.group(2).strip()
            content = body[match.end():end].strip()
            parts = [("", content)] if len(content) <= MAX_CHARS else _split_paragraphs(content)
            for label, text in parts:
                ref = label.replace("-", "–") if label else number
                chunks.append(Chunk(
                    chunk_id=f"{doc_id}#{label or number}", doc_type="policy", doc_id=doc_id, title=title,
                    citation=f"{doc_id} §{ref} ({heading})", text=f"{title}. {number}. {heading}\n\n{text}",
                    entities=(doc_id,), effective=meta.get("effective")))
    return chunks


def _rows(folder: Path, name: str) -> list[dict]:
    with (Path(folder) / name).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _money(text: str) -> str:
    return f"${to_decimal(text):,.2f}" if text not in (None, "") else "none"


def master_chunks(folder: Path) -> list[Chunk]:
    folder = Path(folder)
    company = json.loads((folder / "company.json").read_text(encoding="utf-8"))
    as_of = company.get("as_of")
    vendors = {v["vendor_id"]: v for v in _rows(folder, "vendors.csv")}
    chunks: list[Chunk] = []
    for v in vendors.values():
        aliases = ", ".join(a for a in v["aliases"].split(";") if a) or "none"
        text = (f"Vendor {v['vendor_id']}: {v['legal_name']}. Also known as: {aliases}. Status: {v['status']}. "
                f"Category: {v['category']}. Default account {v['default_account']}, department "
                f"{v['default_department']}. Payment terms: {v['terms_text']}. PO required: "
                f"{'yes' if v['po_required'] == 'True' else 'no'}. Risk rating: {v['risk']}. Verified bank account "
                f"ending {v['bank_last4']}. Charges sales tax: {'yes' if v['collects_tax'] == 'True' else 'no'}.")
        chunks.append(Chunk(v["vendor_id"], "vendor", v["vendor_id"], v["legal_name"],
                            f"Vendor master {v['vendor_id']} ({v['legal_name']})", text, (v["vendor_id"],), as_of))
    lines: dict[str, list[dict]] = {}
    for line in _rows(folder, "po_lines.csv"):
        lines.setdefault(line["po_number"], []).append(line)
    for po in _rows(folder, "purchase_orders.csv"):
        vendor = vendors.get(po["vendor_id"], {}).get("legal_name", po["vendor_id"])
        items = "; ".join(f"line {ln['line_no']}: {ln['item_code'] or ''} {ln['description']}, {ln['quantity']} "
                          f"{ln['uom']} at {_money(ln['unit_price'])}" for ln in lines.get(po["po_number"], []))
        text = (f"Purchase order {po['po_number']} to {vendor} ({po['vendor_id']}), department {po['department']}, "
                f"ordered {po['order_date']}, freight terms {po['freight_terms']}, approved by {po['approved_by']}. "
                f"Total {_money(po['total'])}. Lines: {items or 'none'}. Status when the company data was "
                f"prepared: {po['status']}.")
        chunks.append(Chunk(po["po_number"], "purchase_order", po["po_number"], f"Purchase order {po['po_number']}",
                            f"Purchase order {po['po_number']}", text, (po["po_number"], po["vendor_id"]), as_of))
    for c in _rows(folder, "contracts.csv"):
        vendor = vendors.get(c["vendor_id"], {}).get("legal_name", c["vendor_id"])
        text = (f"{c['kind'].capitalize()} {c['contract_id']} with {vendor} ({c['vendor_id']}): {c['description']}. "
                f"From {c['start_date']} to {c['end_date']}, billed {c['billing']}"
                + (f" at {_money(c['monthly_amount'])} a month" if c["monthly_amount"] else "")
                + f", not to exceed {_money(c['not_to_exceed'])}. Coded to account {c['account']}, department "
                f"{c['department']}. Status: {c['status']}.")
        chunks.append(Chunk(c["contract_id"], "contract", c["contract_id"], c["description"],
                            f"Contract {c['contract_id']}", text, (c["contract_id"], c["vendor_id"]), as_of))
    return chunks


def build_corpus(policies_dir: Path, company_dir: Path) -> list[Chunk]:
    chunks = policy_chunks(policies_dir) + master_chunks(company_dir)
    ids = [c.chunk_id for c in chunks]
    if len(ids) != len(set(ids)):
        raise ValueError("chunk IDs are not unique")
    return chunks


def corpus_sha256(chunks: list[Chunk]) -> str:
    payload = json.dumps([c.as_dict() for c in chunks], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
