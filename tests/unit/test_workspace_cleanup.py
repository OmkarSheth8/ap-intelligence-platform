"""Visitor workspaces are swept after their idle time; nothing else in the folder is touched."""

from __future__ import annotations

import time

from apfi.db.workspace import Workspace, sweep


def test_idle_workspaces_are_removed_and_recent_ones_kept(tmp_path):
    template = tmp_path / "template.db"
    template.write_bytes(b"seeded")
    base = tmp_path / "sessions"
    idle, recent = Workspace.create(template, base), Workspace.create(template, base)
    (idle.uploads / "invoice.pdf").write_bytes(b"%PDF visitor upload")
    (idle.root / ".last_used").write_text(str(time.time() - 3 * 3600), encoding="utf-8")
    (base / "public_spend.db").write_bytes(b"shared daily ledger")      # the process-wide spend ledger
    (base / "not-a-session").mkdir()
    assert sweep(base, ttl_minutes=120) == 1
    assert not idle.root.exists() and recent.root.exists()
    assert (base / "public_spend.db").read_bytes() == b"shared daily ledger" and (base / "not-a-session").is_dir()


def test_a_used_workspace_is_kept_alive(tmp_path):
    template = tmp_path / "template.db"
    template.write_bytes(b"seeded")
    ws = Workspace.create(template, tmp_path)
    (ws.root / ".last_used").write_text(str(time.time() - 3 * 3600), encoding="utf-8")
    ws.touch()
    assert sweep(tmp_path, ttl_minutes=120) == 0 and ws.root.exists()
