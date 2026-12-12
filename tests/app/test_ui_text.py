"""Text shown through Markdown can never become a link, an image or an autolink (invoice text, file names and
model answers reach these strings)."""

from __future__ import annotations

import re

import pytest

from app import ui

UNESCAPED = re.compile(r"(?<!\\)[\[\]<]")


@pytest.mark.parametrize("text", [
    "Vendor ![logo](https://collector.example/p.png?d=1)",
    "Invoice [INV-1](javascript:alert(1))",
    "See ![x][1]\n\n[1]: https://collector.example/a",
    "Remit to <https://collector.example/pay>",
    "Total $1,250.00 and $3.00",
])
def test_md_neutralizes_link_image_and_autolink_syntax(text):
    out = ui.md(text)
    assert not UNESCAPED.search(out), out
    assert "$" not in out.replace("\\$", "")


def test_md_keeps_the_application_formatting():
    assert ui.md("**Bold** · :material/info: note") == "**Bold** · :material/info: note"
