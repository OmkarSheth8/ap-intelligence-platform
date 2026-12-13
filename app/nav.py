"""Moving between pages: the page objects of this run, by URL path."""

from __future__ import annotations

import streamlit as st

PAGES: dict[str, object] = {}


def go(path: str) -> None:
    st.switch_page(PAGES[path])
