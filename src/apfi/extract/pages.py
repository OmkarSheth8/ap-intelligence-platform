"""The page structure every reader produces (PDF, Word, Excel), so later stages treat them alike."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TextLine:
    text: str
    bbox: tuple[float, float, float, float]


@dataclass(frozen=True)
class PageText:
    page: int                      # 1-based
    text: str                      # plain text, reading order
    lines: tuple[TextLine, ...]    # printed lines with their positions
    char_count: int                # non-whitespace characters

    @property
    def usable(self) -> bool:
        return self.char_count > 0


@dataclass(frozen=True)
class HiddenText:
    page: int
    text: str
    reason: str
