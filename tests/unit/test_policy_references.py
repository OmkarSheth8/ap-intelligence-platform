"""Every policy reference the configuration, the controls and the workflow cite exists in the policy documents.

A reference is "POL-XX" (a document), "POL-XX n" (a section heading "## n.") or "POL-XX n.m" (a paragraph
starting "n.m"). The assistant cites these documents, so a dangling reference would cite nothing.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REF = re.compile(r"\bPOL-([A-Z]+)(?:\s+(\d+(?:\.\d+)?))?")


def _documents(root: Path) -> dict[str, str]:
    docs = {}
    for path in (root / "data" / "policies").glob("*.md"):
        text = path.read_text(encoding="utf-8")
        match = re.search(r"^doc_id:\s*(POL-[A-Z]+)\s*$", text, re.MULTILINE)
        assert match, f"{path.name} has no doc_id"
        docs[match.group(1)] = text
    return docs


def _resolves(docs: dict[str, str], doc: str, section: str | None) -> bool:
    text = docs.get(doc)
    if text is None:
        return False
    if section is None:
        return True
    if "." in section:
        return re.search(rf"^{re.escape(section)}\s", text, re.MULTILINE) is not None
    return re.search(rf"^##\s+{re.escape(section)}\.\s", text, re.MULTILINE) is not None


def _cited(root: Path) -> set[tuple[str, str, str | None]]:
    sources = [root / "config" / "policy.yaml", *sorted((root / "src" / "apfi").rglob("*.py"))]
    found = set()
    for path in sources:
        for match in REF.finditer(path.read_text(encoding="utf-8")):
            found.add((path.relative_to(root).as_posix(), f"POL-{match.group(1)}", match.group(2)))
    return found


def test_the_policy_corpus_has_its_seven_documents(root):
    assert set(_documents(root)) == {"POL-AP", "POL-APM", "POL-VND", "POL-COD", "POL-TAX", "POL-CLOSE", "POL-AI"}


def test_every_cited_reference_resolves(root):
    docs = _documents(root)
    cited = _cited(root)
    assert len(cited) > 20
    dangling = sorted(f"{where}: {doc} {section or ''}".strip() for where, doc, section in cited
                      if not _resolves(docs, doc, section))
    assert dangling == []


@pytest.mark.parametrize("ref, ok", [("POL-AP 4.1", True), ("POL-AP 8", True), ("POL-AP 99.1", False),
                                     ("POL-XYZ 1", False)])
def test_the_resolver_itself(root, ref, ok):
    m = REF.search(ref)
    assert _resolves(_documents(root), f"POL-{m.group(1)}", m.group(2)) is ok
