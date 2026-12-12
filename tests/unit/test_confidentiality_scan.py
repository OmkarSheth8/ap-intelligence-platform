"""The confidentiality scanner finds denylisted phrases in every format, never prints a secret, and the
repository itself is clean."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from helpers.extract import make_pdf
from helpers.office import paragraph, write_docx, write_xlsx

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("confidentiality_scan", ROOT / "tools" / "confidentiality_scan.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module          # dataclasses look the module up while the class is created
    spec.loader.exec_module(module)
    return module


scan = _load()
SECRET_PHRASE = "zephyrine quillmark holdings"        # an invented phrase standing in for a protected term
DENY = {scan.phrase_hash(SECRET_PHRASE), scan.phrase_hash("qx 9917")}


def _kinds(findings):
    return {(f.kind, f.detail) for f in findings}


def test_normalization_matches_the_private_builder():
    assert scan.normalize("Zephyrine-Quillmark  HOLDINGS, LLC") == ["zephyrine", "quillmark", "holdings", "llc"]


def test_plain_text_phrase_across_punctuation_and_case():
    findings = scan.scan_text("a.md", "Paid to ZEPHYRINE/Quillmark Holdings; ref QX-9917.", DENY, set())
    assert ("denylist", SECRET_PHRASE) in _kinds(findings)
    assert ("denylist", "qx 9917") in _kinds(findings)


def test_allowlist_exempts_a_phrase():
    allow = {scan.phrase_hash("qx 9917")}
    findings = scan.scan_text("a.md", "ref QX-9917", DENY, allow)
    assert findings == []


def test_pdf_text_and_metadata(tmp_path):
    pdf = make_pdf(tmp_path / "x.pdf", [["Ordinary invoice text"]])
    import pymupdf

    with pymupdf.open(pdf) as doc:
        doc.set_metadata({"author": "Zephyrine Quillmark Holdings"})
        doc.save(tmp_path / "y.pdf")
    data = (tmp_path / "y.pdf").read_bytes()
    assert ("denylist", SECRET_PHRASE) in _kinds(scan.scan_blob("y.pdf", "y.pdf", data, DENY, set()))
    body = make_pdf(tmp_path / "z.pdf", [["Bill to Zephyrine Quillmark Holdings"]]).read_bytes()
    assert ("denylist", SECRET_PHRASE) in _kinds(scan.scan_blob("z.pdf", "z.pdf", body, DENY, set()))


def test_docx_header_and_xlsx_hidden_sheet(tmp_path):
    docx = write_docx(tmp_path / "a.docx", [paragraph("Plain body")], header=["Zephyrine Quillmark Holdings"])
    assert ("denylist", SECRET_PHRASE) in _kinds(scan.scan_blob("a.docx", "a.docx", docx.read_bytes(), DENY, set()))
    xlsx = write_xlsx(tmp_path / "b.xlsx", [["Plain"]], hidden_sheet=[["QX-9917"]])
    assert ("denylist", "qx 9917") in _kinds(scan.scan_blob("b.xlsx", "b.xlsx", xlsx.read_bytes(), DENY, set()))


def test_path_is_scanned():
    findings = scan.scan_blob("docs/zephyrine_quillmark_holdings.md", "docs/zephyrine_quillmark_holdings.md",
                              b"nothing", DENY, set())
    assert any(f.kind == "denylist (path)" for f in findings)


@pytest.mark.parametrize("text", [
    "OPENAI_API_KEY=sk-proj-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4",
    "key = 'sk-" + "abcdefghijklmnopqrstuvwxyz012345'",
    "-----BEGIN " + "PRIVATE KEY-----",
    "token: ghp_" + "a" * 36,
])
def test_secrets_are_found_but_never_printed(text):
    findings = scan.scan_text("cfg", text, set(), set())
    assert findings and all(f.kind.startswith("secret:") for f in findings)
    rendered = "\n".join(f.render() for f in findings)
    assert "value not shown" in rendered
    for fragment in ("a1B2c3D4", "abcdefghij", "aaaaaaaaaa"):
        assert fragment not in rendered


@pytest.mark.parametrize("text", [
    "OPENAI_API_KEY=",
    "AMOUNT_TOKEN = re.compile(r'\\d+')",
    "api_key = os.environ['OPENAI_API_KEY']",
    "OPENAI_API_KEY = \"<your key>\"",
])
def test_code_and_placeholders_are_not_secrets(text):
    assert scan.scan_text("cfg", text, set(), set()) == []


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_repository_is_clean():
    inside = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=ROOT, capture_output=True, text=True)
    if inside.returncode != 0:
        pytest.skip("not a git work tree")
    deny = scan.load_hashes(scan.denylist_path())   # the private denylist when configured; secrets always
    if scan.os.environ.get(scan.DENYLIST_ENV):
        assert len(deny) > 100, "the configured denylist must not be empty"
    count, findings = scan.scan_worktree(deny, scan.load_hashes(scan.ALLOWLIST))
    assert count > 0
    assert findings == [], "\n".join(f.render() for f in findings)


def test_a_missing_denylist_runs_the_secret_checks_or_fails_when_required(tmp_path, capsys):
    absent = tmp_path / "absent.sha256"
    assert scan.main(["--denylist", str(absent), "--require-denylist"]) == 2
    code = scan.main(["--denylist", str(absent)])
    out = capsys.readouterr().out
    assert "secret checks only" in out
    assert code in (0, 1)


def test_the_denylist_is_not_published():
    assert not scan.DENYLIST.exists(), "the denylist of hashes must stay outside the public repository"
