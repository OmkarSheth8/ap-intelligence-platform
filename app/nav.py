"""Moving between pages: the page objects of this run, by URL path."""

from __future__ import annotations

import streamlit as st

PAGES: dict[str, object] = {}


def go(path: str, *, doc_id: str | None = None) -> None:
    if doc_id:
        st.session_state["selected_doc"] = doc_id
    st.switch_page(PAGES[path])
