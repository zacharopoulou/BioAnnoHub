from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class TextSection:
    label: str
    start: int
    end: int


def make_text_sections(parts: list[tuple[str, str]]) -> list[TextSection]:
    sections: list[TextSection] = []
    offset = 0
    for label, text in parts:
        cleaned = text.strip()
        if not cleaned:
            continue
        if sections:
            offset += 2
        end = offset + len(cleaned)
        sections.append(TextSection(label=label, start=offset, end=end))
        offset = end
    return sections


@dataclass(slots=True)
class Document:
    """Canonical document container shared by all annotator adapters."""

    document_id: str
    pmid: str | None = None
    title: str = ""
    abstract: str = ""
    full_text: str | None = None
    source: str = "unknown"
    year: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    text_sections: list[TextSection] = field(default_factory=list)

    def get_text(self, *, prefer_full_text: bool = True, include_title: bool = True) -> str:
        """Return the text that annotators should process."""

        parts: list[str] = []
        if include_title and self.title:
            parts.append(self.title.strip())

        if self.abstract:
            parts.append(self.abstract.strip())
        if prefer_full_text and self.full_text:
            parts.append(self.full_text.strip())

        return "\n\n".join(part for part in parts if part)

    def get_text_sections(self) -> list[TextSection]:
        """Return labeled ranges in the canonical text, deriving basic labels when absent."""

        if self.text_sections:
            return list(self.text_sections)
        parts: list[tuple[str, str]] = []
        if self.title:
            parts.append(("title", self.title.strip()))
        if self.abstract:
            parts.append(("abstract", self.abstract.strip()))
        if self.full_text:
            parts.append(("full_text", self.full_text.strip()))
        return make_text_sections(parts)

    @property
    def text(self) -> str:
        """Convenience alias for the default annotator text."""

        return self.get_text()
