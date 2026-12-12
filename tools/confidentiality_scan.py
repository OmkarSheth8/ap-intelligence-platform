"""Confidentiality and secret scan for everything this repository would publish.

Two checks over every file Git would publish (tracked, plus untracked files that are not ignored), or every
blob in the history with ``--history``:

1. **Denylist.** Text is normalized (lowercase; every character outside a-z and 0-9 becomes a space; tokens
   joined by single spaces) and every phrase of 1 to 6 consecutive tokens is hashed with SHA-256 and looked
   up in a denylist of hashes. The denylist is kept **outside** the public repository (``--denylist PATH`` or
   the ``APFI_DENYLIST`` variable): unsalted hashes of short phrases could be confirmed by guessing, so even
   the hashes are not published. Without a denylist the scan runs the secret checks only and says so;
   ``--require-denylist`` makes a missing denylist an error (the pre-publication gate). ``allowlist.sha256``
   (same format, each line with a reason after '#') exempts a phrase that was judged harmless.
2. **Secrets.** API keys, private keys and tokens by pattern. A secret's value is never printed: only its
   kind, file and line.

Text comes from the file itself and, for PDF, Word and Excel files, from their text, metadata and every XML
part (comments, hidden sheets, document properties). The file path is scanned too.

Exit status 0 when clean, 1 when anything was found, 2 on a usage error.

    python tools/confidentiality_scan.py            # files Git would publish
    python tools/confidentiality_scan.py --history  # every blob in every commit
    python tools/confidentiality_scan.py --denylist PRIVATE/denylist.sha256 --require-denylist
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DENYLIST = ROOT / "tools" / "confidentiality" / "denylist.sha256"   # used only if present; never published
DENYLIST_ENV = "APFI_DENYLIST"
ALLOWLIST = ROOT / "tools" / "confidentiality" / "allowlist.sha256"
MAX_TOKENS = 6
SKIP_SUFFIXES = {".npy", ".npz", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".ttf"}
SKIP_PATHS = {"tools/confidentiality/denylist.sha256", "tools/confidentiality/allowlist.sha256"}

SECRET_PATTERNS = [
    ("openai_api_key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    # NAME=value where NAME ends in API_KEY/SECRET/TOKEN/PASSWORD and the whole rest of the line is a key-like
    # value (so code such as ``AMOUNT_TOKEN = re.compile(...)`` is not a finding).
    ("assigned_api_key", re.compile(r"(?i)^\s*(?:export\s+)?[A-Z0-9_]*(?:API_KEY|SECRET|SECRET_KEY|TOKEN|PASSWORD)"
                                    r"\s*[=:]\s*['\"]?[A-Za-z0-9_\-./+]{16,}['\"]?\s*(?:#.*)?$")),
]


def normalize(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).split()


def phrase_hash(phrase: str) -> str:
    return hashlib.sha256(phrase.encode("utf-8")).hexdigest()


def denylist_path(arg: str | None = None) -> Path:
    """The denylist to use: the argument, else ``APFI_DENYLIST``, else the in-repository default (absent in public)."""
    if arg:
        return Path(arg)
    if os.environ.get(DENYLIST_ENV):
        return Path(os.environ[DENYLIST_ENV])
    return DENYLIST


def load_hashes(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    out = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        value = raw.split("#", 1)[0].strip()
        if re.fullmatch(r"[0-9a-f]{64}", value):
            out.add(value)
    return out


@dataclass(frozen=True)
class Finding:
    where: str          # path (and commit for history scans)
    line: int | None
    kind: str           # denylist | secret:<kind>
    detail: str         # the matched phrase for denylist hits; never a secret's value

    def render(self) -> str:
        loc = f"{self.where}:{self.line}" if self.line else self.where
        return f"{loc}: {self.kind}: {self.detail}"


# ------------------------------------------------------------------ text


def _xml_text(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    return re.sub(r"<[^>]+>", " ", text)


def office_text(data: bytes) -> str:
    """Every XML part of a .docx/.xlsx package (body, headers, comments, hidden sheets, properties)."""
    parts = []
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        for info in package.infolist():
            if info.file_size > 20 * 1024 * 1024:
                continue
            if info.filename.endswith((".xml", ".rels", ".vml")):
                parts.append(_xml_text(package.read(info)))
            parts.append(info.filename)
    return "\n".join(parts)


def pdf_text(data: bytes) -> str:
    import pymupdf

    parts = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        parts.extend(str(v) for v in (doc.metadata or {}).values() if v)
        for page in doc:
            parts.append(page.get_text())
        for name in doc.embfile_names():
            parts.append(name)
    return "\n".join(parts)


def file_text(name: str, data: bytes) -> str | None:
    suffix = Path(name).suffix.lower()
    if suffix in SKIP_SUFFIXES:
        return None
    if suffix == ".pdf" or data[:5] == b"%PDF-":
        try:
            return pdf_text(data)
        except Exception:  # noqa: BLE001 - an unreadable PDF is scanned as raw bytes
            return data.decode("latin-1")
    if suffix in (".docx", ".xlsx", ".pptx") or data[:4] == b"PK\x03\x04":
        try:
            return office_text(data)
        except zipfile.BadZipFile:
            return data.decode("latin-1")
    return data.decode("utf-8", errors="replace")


# ------------------------------------------------------------------ scan


def scan_text(where: str, text: str, deny: set[str], allow: set[str]) -> list[Finding]:
    findings: list[Finding] = []
    for number, raw_line in enumerate(text.splitlines() or [text], start=1):
        tokens = normalize(raw_line)
        seen: set[str] = set()
        for i in range(len(tokens)):
            for n in range(1, MAX_TOKENS + 1):
                if i + n > len(tokens):
                    break
                phrase = " ".join(tokens[i:i + n])
                h = phrase_hash(phrase)
                if h in deny and h not in allow and phrase not in seen:
                    seen.add(phrase)
                    findings.append(Finding(where, number, "denylist", phrase))
        for kind, pattern in SECRET_PATTERNS:
            if kind == "assigned_api_key" and _is_placeholder(raw_line):
                continue
            if pattern.search(raw_line):
                findings.append(Finding(where, number, f"secret:{kind}", "value not shown"))
    return findings


_PLACEHOLDER = re.compile(r"=\s*['\"]?(?:<[^>]*>|\$\{?[A-Z_]+\}?|your[-_ ].*|x{4,}|\.\.\.|changeme|placeholder|"
                          r"os\.environ.*|st\.secrets.*|None|null|false|true)\s*['\"]?\s*(?:#.*)?$", re.I)


def _is_placeholder(line: str) -> bool:
    return bool(_PLACEHOLDER.search(line))


def scan_blob(where: str, name: str, data: bytes, deny: set[str], allow: set[str]) -> list[Finding]:
    findings = scan_text(where, name, deny, allow)
    findings = [Finding(f.where, None, f.kind + " (path)", f.detail) for f in findings]
    text = file_text(name, data)
    if text is not None:
        findings += scan_text(where, text, deny, allow)
    return findings


def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def publishable_files() -> list[str]:
    out = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted({p for p in out.decode("utf-8").split("\0") if p})


def scan_worktree(deny: set[str], allow: set[str]) -> tuple[int, list[Finding]]:
    findings, count = [], 0
    for rel in publishable_files():
        if rel in SKIP_PATHS:
            continue
        path = ROOT / rel
        if not path.is_file():
            continue
        count += 1
        findings += scan_blob(rel, rel, path.read_bytes(), deny, allow)
    return count, findings


def scan_history(deny: set[str], allow: set[str]) -> tuple[int, list[Finding]]:
    listing = _git("rev-list", "--all", "--objects").decode("utf-8", errors="replace").splitlines()
    blobs: dict[str, str] = {}
    for row in listing:
        sha, _, name = row.partition(" ")
        if name:
            blobs.setdefault(sha, name)
    findings, count = [], 0
    for sha, name in sorted(blobs.items(), key=lambda kv: kv[1]):
        kind = _git("cat-file", "-t", sha).decode().strip()
        if kind != "blob" or name in SKIP_PATHS:
            continue
        count += 1
        findings += scan_blob(f"{name}@{sha[:10]}", name, _git("cat-file", "-p", sha), deny, allow)
    # Commit messages are published too.
    messages = _git("log", "--all", "--format=%H%n%B%n--end--").decode("utf-8", errors="replace")
    findings += scan_text("commit messages", messages, deny, allow)
    return count, findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--history", action="store_true", help="scan every blob in the Git history")
    parser.add_argument("--denylist", help=f"denylist of phrase hashes (default: ${DENYLIST_ENV}, else none)")
    parser.add_argument("--require-denylist", action="store_true", help="fail if no denylist is available")
    args = parser.parse_args(argv)
    path = denylist_path(args.denylist)
    deny = load_hashes(path)
    if not deny:
        if args.require_denylist:
            print(f"error: the denylist {path} is missing or empty", file=sys.stderr)
            return 2
        print("note: no denylist available (it is kept outside the public repository); secret checks only")
    allow = load_hashes(ALLOWLIST)
    count, findings = scan_history(deny, allow) if args.history else scan_worktree(deny, allow)
    scope = "history blobs" if args.history else "publishable files"
    for finding in findings:
        print(finding.render())
    print(f"confidentiality scan: {count} {scope}, {len(deny)} denylisted phrases, "
          f"{len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
