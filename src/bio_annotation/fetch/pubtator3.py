"""PubTator3-backed fetch: BioC export -> :class:`~bio_annotation.schemas.document.Document`."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bio_annotation.clients.pubtator3 import (
    DEFAULT_EXPORT_FORMAT,
    PubTator3Client,
)
from bio_annotation.fetch.input import FetchInput, FetchKind, check_supports
from bio_annotation.schemas.document import Document, make_text_sections

_TITLE_SECTION_TYPES = frozenset({"TITLE", "title", "Title", "front"})
_ABSTRACT_SECTION_TYPES = frozenset({"ABSTRACT", "abstract", "Abstract"})
_FIGURE_CAPTION_TYPES = frozenset({"fig_caption", "fig_title_caption"})
_TABLE_CAPTION_TYPES = frozenset({"table_caption", "table_title_caption"})


@dataclass(slots=True)
class PubTator3Source:
    """PubTator3 BioC publication export by PMID or PMCID."""

    name: str = "pubtator3"
    supported_inputs: frozenset[FetchKind] = frozenset(
        {"pmid", "pmid_list", "pmcid", "pmcid_list"}
    )
    fields_provided: frozenset[str] = frozenset(
        {"pmid", "pmcid", "title", "abstract", "full_text", "annotations"}
    )

    client: PubTator3Client = field(default_factory=PubTator3Client)
    format: str = DEFAULT_EXPORT_FORMAT
    full_text: bool = False

    def fetch(self, request: FetchInput) -> list[Document]:
        check_supports(self, request)
        fields = request.fields_for(self.name)
        effective_full_text = self.full_text or (fields is not None and "full_text" in fields)

        if request.kind in {"pmid", "pmid_list"}:
            return self._fetch_by_pmids(
                request.pmids,
                fields=fields,
                with_full_text=effective_full_text,
            )
        if request.kind in {"pmcid", "pmcid_list"}:
            return self._fetch_by_pmcids(
                request.pmcids,
                fields=fields,
                with_full_text=effective_full_text,
            )
        return []

    def _fetch_by_pmids(
        self,
        pmids: tuple[str, ...],
        *,
        fields: frozenset[str] | None,
        with_full_text: bool,
    ) -> list[Document]:
        if not pmids:
            return []
        payload = self.client.fetch_publications_by_pmids(
            pmids,
            format=self.format,
            full=with_full_text,
        )
        return _payload_to_documents(
            payload,
            with_full_text=with_full_text,
            fields=fields,
        )

    def _fetch_by_pmcids(
        self,
        pmcids: tuple[str, ...],
        *,
        fields: frozenset[str] | None,
        with_full_text: bool,
    ) -> list[Document]:
        if not pmcids:
            return []
        payload = self.client.fetch_publications_by_pmcids(
            pmcids,
            format=self.format,
            full=with_full_text,
        )
        return _payload_to_documents(
            payload,
            with_full_text=with_full_text,
            fields=fields,
        )

# A. Payload to Document

def _payload_to_documents(
    payload: Any,
    *,
    with_full_text: bool,
    fields: frozenset[str] | None = None,
) -> list[Document]:
    documents: list[Document] = []
    for raw in _extract_bioc_documents(payload):
        document = _build_document(raw, with_full_text=with_full_text, fields=fields)
        if document is not None:
            documents.append(document)
    return documents


def _extract_bioc_documents(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        for key in ("documents", "PubTator3"):
            container = payload.get(key)
            if isinstance(container, list):
                return [item for item in container if isinstance(item, dict)]
    return []


def _build_document(
    raw: dict[str, Any],
    *,
    with_full_text: bool,
    fields: frozenset[str] | None = None,
) -> Document | None:
    pmid = _extract_pmid(raw)
    if not pmid:
        return None

    raw_with_captions = _keep_figure_and_table_captions(raw)
    title, abstract, body_sections = _extract_passages(raw_with_captions)
    body_text = "\n\n".join(text for _, text in body_sections)
    pmcid = _extract_pmcid(raw)

    if fields is None:
        metadata: dict[str, Any] = {
            "pubtator3_payload": {"documents": [raw_with_captions]},
        }
        if pmcid:
            metadata["pmcid"] = pmcid
        out_title, out_abstract = title, abstract
    else:
        metadata = {}
        if pmcid and "pmcid" in fields:
            metadata["pmcid"] = pmcid
        if "annotations" in fields:
            metadata["pubtator3_payload"] = {"documents": [raw_with_captions]}
        out_title = title if "title" in fields else ""
        out_abstract = abstract if "abstract" in fields else ""

    document = Document(
        document_id=f"PMID:{pmid}",
        pmid=pmid,
        title=out_title,
        abstract=out_abstract,
        full_text=body_text if with_full_text and body_text else None,
        source="pubtator3",
        metadata=metadata,
    )
    section_parts: list[tuple[str, str]] = []
    if out_title:
        section_parts.append(("title", out_title))
    if out_abstract:
        section_parts.append(("abstract", out_abstract))
    if with_full_text and (fields is None or "full_text" in fields):
        section_parts.extend(body_sections)
    document.text_sections = make_text_sections(section_parts)
    return document


# B. BioC parsing helpers

def _iter_infons_dicts(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """BioC metadata often lives on the first passage, not on the document node."""

    out: list[dict[str, Any]] = []
    root = raw.get("infons")
    if isinstance(root, dict) and root:
        out.append(root)
    passages = raw.get("passages")
    if isinstance(passages, list):
        for passage in passages:
            if not isinstance(passage, dict):
                continue
            inf = passage.get("infons")
            if isinstance(inf, dict) and inf:
                out.append(inf)
    return out


def _extract_pmid(raw: dict[str, Any]) -> str | None:
    """Prefer explicit PMID infons; do not trust top-level ``id`` (often PMC digits in PubTator3)."""

    for infons in _iter_infons_dicts(raw):
        for key in ("article-id_pmid", "pmid"):
            value = infons.get(key)
            if value:
                return str(value).strip()

    raw_id = raw.get("id")
    if raw_id is not None:
        cleaned = str(raw_id).strip()
        if cleaned:
            return cleaned
    return None


def _extract_pmcid(raw: dict[str, Any]) -> str | None:
    for infons in _iter_infons_dicts(raw):
        for key in ("article-id_pmc", "pmcid"):
            value = infons.get(key)
            if value:
                return str(value).strip()
    return None


def is_pubtator3_caption_passage(passage: dict[str, Any]) -> bool:
    section = _passage_section(passage).strip().upper()
    if section not in {"FIG", "TABLE"}:
        return True
    infons = passage.get("infons")
    infons = infons if isinstance(infons, dict) else {}
    passage_type = str(infons.get("type") or passage.get("type") or "").strip().lower()
    caption_types = _FIGURE_CAPTION_TYPES if section == "FIG" else _TABLE_CAPTION_TYPES
    return passage_type in caption_types


def _keep_figure_and_table_captions(raw: dict[str, Any]) -> dict[str, Any]:
    passages = raw.get("passages")
    if not isinstance(passages, list):
        return raw
    kept_passages = [
        passage
        for passage in passages
        if not isinstance(passage, dict) or is_pubtator3_caption_passage(passage)
    ]
    if len(kept_passages) == len(passages):
        return raw
    filtered = dict(raw)
    filtered["passages"] = kept_passages
    return filtered


def _extract_passages(raw: dict[str, Any]) -> tuple[str, str, list[tuple[str, str]]]:
    passages = raw.get("passages")
    if not isinstance(passages, list):
        return "", "", []

    title_parts: list[str] = []
    abstract_parts: list[str] = []
    body_parts: list[tuple[str, str]] = []
    unlabeled: list[tuple[str, str]] = []

    for passage in passages:
        if not isinstance(passage, dict):
            continue
        text = str(passage.get("text") or "").strip()
        if not text:
            continue
        section = _passage_section(passage)
        if section in _TITLE_SECTION_TYPES:
            title_parts.append(text)
        elif section in _ABSTRACT_SECTION_TYPES:
            abstract_parts.append(text)
        elif section:
            body_parts.append((section, text))
        else:
            unlabeled.append(("full_text", text))

    if not title_parts and unlabeled:
        title_parts = [unlabeled[0][1]]
        unlabeled = unlabeled[1:]
    if not abstract_parts and unlabeled:
        abstract_parts = [text for _, text in unlabeled]
        unlabeled = []
    if unlabeled:
        body_parts = unlabeled + body_parts

    return (
        " ".join(title_parts),
        " ".join(abstract_parts),
        body_parts,
    )


def _passage_section(passage: dict[str, Any]) -> str:
    infons = passage.get("infons")
    if isinstance(infons, dict):
        for key in ("section_type", "type", "section"):
            value = infons.get(key)
            if value:
                return str(value)
    return ""


__all__ = ["PubTator3Source"]
