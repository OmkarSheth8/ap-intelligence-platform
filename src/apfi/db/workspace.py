"""Per-session workspaces: a private ledger and upload folder for each visitor.

A workspace is ``<base>/<session id>/`` holding ``ledger.db`` (a copy of the seeded template) and
``uploads/``. The session ID is a random UUID4 generated here; no path is ever built from user input. Two
sessions never share a ledger, so nothing one visitor does can be seen by another. Idle workspaces are
removed by ``sweep``; ``reset`` restores the template.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from apfi.db import seed
from apfi.db.connection import schema_sql
from apfi.db.seed import build_template, data_fingerprint

_SESSION_ID = re.compile(r"^[0-9a-f]{32}$")
_TEMPLATE_LOCK = threading.Lock()


def default_base() -> Path:
    return Path(tempfile.gettempdir()) / "apfi-sessions"


def template_fingerprint(data_dir: Path, *, history: bool = False) -> str:
    digest = hashlib.sha256(b"history" if history else b"reference")
    for part in (data_fingerprint(Path(data_dir)), schema_sql(), Path(seed.__file__).read_text(encoding="utf-8")):
        digest.update(hashlib.sha256(part.encode("utf-8")).digest())
    return digest.hexdigest()


def template_for(data_dir: Path, cache_dir: Path | None = None, *, history: bool = False) -> Path:
    """The template for this exact company data, schema, seeding code and kind (built once, then reused):
    reference data only by default, or with the synthetic history (a test fixture) when ``history`` is set.

    The cache key covers all four: a template built by an earlier schema or loader is never reused."""
    cache_dir = Path(cache_dir) if cache_dir else Path(tempfile.gettempdir()) / "apfi-templates"
    fingerprint = template_fingerprint(Path(data_dir), history=history)
    path = cache_dir / f"ledger-{'history' if history else 'reference'}-{fingerprint[:24]}.db"
    with _TEMPLATE_LOCK:
        if not path.exists():
            cache_dir.mkdir(parents=True, exist_ok=True)
            partial = cache_dir / f".building-{uuid.uuid4().hex}.db"
            try:
                build_template(Path(data_dir), partial, history=history)
                os.replace(partial, path)
            finally:
                partial.unlink(missing_ok=True)
    return path


@dataclass(frozen=True)
class Workspace:
    session_id: str
    root: Path

    @property
    def ledger(self) -> Path:
        return self.root / "ledger.db"

    @property
    def uploads(self) -> Path:
        return self.root / "uploads"

    @classmethod
    def create(cls, template: Path, base: Path | None = None) -> Workspace:
        base = Path(base) if base else default_base()
        session_id = uuid.uuid4().hex
        root = base / session_id
        root.mkdir(parents=True, exist_ok=False)
        (root / "uploads").mkdir()
        shutil.copyfile(template, root / "ledger.db")
        workspace = cls(session_id, root)
        workspace.touch()
        return workspace

    @classmethod
    def open(cls, session_id: str, base: Path | None = None) -> Workspace | None:
        if not _SESSION_ID.match(session_id or ""):
            return None
        root = (Path(base) if base else default_base()) / session_id
        return cls(session_id, root) if (root / "ledger.db").is_file() else None

    def touch(self) -> None:
        (self.root / ".last_used").write_text(str(time.time()), encoding="utf-8")

    def reset(self, template: Path) -> None:
        """Restore the seeded ledger and discard every upload of this session."""
        shutil.rmtree(self.uploads, ignore_errors=True)
        self.uploads.mkdir()
        tmp = self.root / f".reset-{uuid.uuid4().hex}.db"
        shutil.copyfile(template, tmp)
        for suffix in ("-wal", "-shm", "-journal"):
            Path(str(self.ledger) + suffix).unlink(missing_ok=True)
        os.replace(tmp, self.ledger)
        self.touch()

    def destroy(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def sweep(base: Path | None = None, ttl_minutes: int = 120, *, now: float | None = None) -> int:
    """Remove workspaces idle for longer than ``ttl_minutes``. Returns how many were removed."""
    base = Path(base) if base else default_base()
    if not base.is_dir():
        return 0
    now = time.time() if now is None else now
    removed = 0
    for child in base.iterdir():
        if not child.is_dir() or not _SESSION_ID.match(child.name):
            continue
        marker = child / ".last_used"
        try:
            last = float(marker.read_text(encoding="utf-8")) if marker.is_file() else child.stat().st_mtime
        except (OSError, ValueError):
            last = child.stat().st_mtime
        if now - last > ttl_minutes * 60:
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
    return removed
