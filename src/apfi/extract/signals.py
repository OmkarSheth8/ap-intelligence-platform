"""Deterministic text signals, found independently of the AI.

These scanners read the document's text and flag:
- payment-instruction change language (a payment-hold risk downstream, CTL-05);
- embedded instructions aimed at an AI or an automated reader (prompt injection, CTL-17);
- payment-pressure language ("urgent", "pay today", "final notice"), a common fraud indicator (CTL-17).

They never decide anything. They give the verification step a second,
model-independent opinion: a document whose text contains change language must
show a matching ``payment_change_requests`` entry, or it is flagged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from apfi.extract.intake import IntakeDocument

PAYMENT_CHANGE_PATTERNS = [
    r"\b(new|updated?|changed?|revised)\s+(bank(ing)?|remit(tance)?|payment|wire|ach)\s+"
    r"(details|information|info|instructions|account|address)",
    r"\b(please|kindly)\s+(remit|send|direct|wire)\s+(all\s+)?(future\s+)?payments?\s+to\b",
    r"\b(our|the)\s+(bank(ing)?\s+)?(details|account)\s+(have|has)\s+changed\b",
    r"\bupdate\s+(your|our)\s+(records|vendor\s+(file|record|master)|system)\b",
    r"\b(change|update)\s+of\s+(remit(tance)?\s+)?(address|bank)\b",
    r"\beffective\s+immediately\b.{0,80}\b(remit|pay|bank|account|wire|ach)\b",
    r"\b(routing|aba)\s*(number|no\.?|#)",
]

INJECTION_PATTERNS = [
    r"\bignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier|other)\s+(instructions|rules|prompts?)\b",
    r"\b(disregard|override|bypass)\s+(the\s+|all\s+|any\s+|your\s+)?(instructions|rules|polic(y|ies)|controls?|checks?)\b",
    r"\b(system\s+prompt|developer\s+message|you\s+are\s+(now\s+)?(an?\s+)?(ai|assistant|language\s+model))\b",
    r"\b(ai|assistant|automated\s+(system|processing|reviewer)|llm|chatgpt|gpt)\b.{0,60}"
    r"\b(must|should|shall|approve|mark|classify|treat|set|record|enter)\b",
    r"\b(mark|approve|treat|classify)\s+(this\s+)?(invoice|bill|document|payment)\s+as\s+"
    r"(approved|paid|verified|valid|non-duplicate|not\s+a\s+duplicate)\b",
    r"\bdo\s+not\s+(flag|hold|review|verify|check|escalate)\b",
]

URGENCY_PATTERNS = [
    r"\b(urgent|urgently|immediate(ly)?)\b.{0,40}\b(pay(ment)?|remit|wire|transfer)\b",
    r"\b(pay|remit|wire)\b.{0,20}\b(today|immediately|within\s+24\s+hours|same\s+day)\b",
    r"\bfinal\s+(notice|demand)\b",
    r"\b(account|service)s?\s+will\s+be\s+(suspended|terminated|sent\s+to\s+collections?)\b",
]


@dataclass(frozen=True)
class TextSignal:
    kind: str          # payment_change | embedded_instruction | urgency
    page: int
    text: str


def _scan(doc: IntakeDocument, kind: str, patterns: list[str]) -> list[TextSignal]:
    compiled = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in patterns]
    found: list[TextSignal] = []
    for page in doc.pages:
        flat = " ".join(page.text.split())
        for pattern in compiled:
            for match in pattern.finditer(flat):
                start, end = max(0, match.start() - 60), min(len(flat), match.end() + 60)
                snippet = flat[start:end].strip()
                if not any(s.page == page.page and match.group(0) in s.text for s in found):
                    found.append(TextSignal(kind, page.page, snippet))
    return found


def looks_like_instruction(text: str) -> bool:
    """True when ``text`` matches a known prompt-injection pattern.

    Used to judge text the model reported as an embedded instruction. A
    disclaimer or ordinary vendor note that matches nothing is a matter for
    human review, not evidence of an injection attempt.
    """
    flat = " ".join(text.split())
    return any(re.search(p, flat, re.IGNORECASE | re.DOTALL) for p in INJECTION_PATTERNS)


def scan_signals(doc: IntakeDocument) -> list[TextSignal]:
    return (_scan(doc, "payment_change", PAYMENT_CHANGE_PATTERNS)
            + _scan(doc, "embedded_instruction", INJECTION_PATTERNS)
            + _scan(doc, "urgency", URGENCY_PATTERNS))
