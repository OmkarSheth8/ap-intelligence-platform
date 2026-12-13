"""The eight sample invoices: their catalog, a ZIP to download, and processing them for this session."""

from __future__ import annotations

import io
import json
import zipfile

import streamlit as st

from app import state
from apfi.ui_support import queries

VALID = 1      # PO-backed, fully received: passes every check
PROBLEM = 4    # unit price above the purchase order


@st.cache_resource(show_spinner=False)
def catalog() -> dict[str, dict]:
    env = state.environment()
    path = env.loaded.path(env.loaded.settings.paths.samples_dir) / "catalog.json"
    return {s["file"]: s for s in json.loads(path.read_text(encoding="utf-8"))["samples"]}


def by_number(number: int) -> str:
    return next(name for name, s in catalog().items() if s["number"] == number)


def label(name: str) -> str:
    s = catalog()[name]
    return f"#{s['number']} {s['title']} ({s['format'].upper()})"


@st.cache_resource(show_spinner=False)
def zip_bytes() -> bytes:
    env = state.environment()
    folder = env.loaded.path(env.loaded.settings.paths.samples_dir)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for name in catalog():
            z.write(folder / name, arcname=name)
    return buffer.getvalue()


def download_button(key: str) -> None:
    st.download_button("Download sample invoices", zip_bytes(), file_name="sample-invoices.zip",
                       mime="application/zip", icon=":material/download:", key=key, width="stretch")


def processed() -> dict[str, str]:
    """Sample file → the first document this session made from it."""
    with state.session().reader() as conn:
        docs = [d for d in queries.session_documents(conn) if d["origin"] == "sample"]
    out: dict[str, str] = {}
    for d in docs:
        out.setdefault(d["filename"], d["doc_id"])
    return out


def run(names: list[str], *, again: bool = False, on_progress=None) -> list:
    """Process these samples (recorded extractions: no cost). Without ``again``, a sample this session already
    processed is not processed a second time."""
    done = processed()
    todo = names if again else [n for n in names if n not in done]
    if not todo:
        return []
    return state.session().process_samples(todo, actor=state.clerk(), mode="cache_only", on_progress=on_progress)
