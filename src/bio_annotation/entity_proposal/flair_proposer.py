from __future__ import annotations

from functools import lru_cache
from typing import Any, Callable, Iterable

from bio_annotation.entity_proposal._shared import make_annotation
from bio_annotation.schemas.document import Document
from bio_annotation.schemas.entity import Annotation

FLAIR_INSTALL_HINT = (
    "The Flair annotator requires the optional Flair dependency. "
    "Install it with: uv sync --extra flair"
)

SpanKey = tuple[int | None, int | None, str]
LinkInfo = tuple[str | None, str | None, Any]


def _extract_flair_label(span: Any) -> tuple[Any, Any]:
    if hasattr(span, "get_label"):
        label = span.get_label("ner")
        return getattr(label, "value", None), getattr(label, "score", None)

    labels = getattr(span, "labels", None)
    if labels:
        first = labels[0]
        return getattr(first, "value", None), getattr(first, "score", None)

    return getattr(span, "tag", None), getattr(span, "score", None)


def _span_key(span: Any) -> SpanKey:
    text = getattr(span, "text", None)
    if text is None and hasattr(span, "to_original_text"):
        text = span.to_original_text()
    return (
        getattr(span, "start_position", None),
        getattr(span, "end_position", None),
        str(text or "").strip(),
    )


def _parse_link_value(value: Any) -> tuple[str | None, str | None]:
    if value is None:
        return None, None

    text = str(value).strip()
    if not text:
        return None, None

    canonical_id, separator, metadata = text.partition("/name=")
    canonical_name = metadata.strip() if separator else None
    return canonical_id.strip() or None, canonical_name or None


def _link_label_name(label: Any) -> str | None:
    metadata = getattr(label, "metadata", None)
    if isinstance(metadata, dict):
        name = metadata.get("name")
        if name is not None and str(name).strip():
            return str(name).strip()
    return None


def _flair_links_by_span(labels: Iterable[Any] | None) -> dict[SpanKey, LinkInfo]:
    links: dict[SpanKey, LinkInfo] = {}
    for label in labels or []:
        span = getattr(label, "data_point", None)
        if span is None:
            continue
        canonical_id, fallback_name = _parse_link_value(getattr(label, "value", None))
        if canonical_id is None:
            continue
        canonical_name = _link_label_name(label) or fallback_name
        links.setdefault(
            _span_key(span),
            (canonical_id, canonical_name, getattr(label, "score", None)),
        )
    return links


def _get_sentence_labels(sentence: Any, label_type: str) -> Iterable[Any]:
    try:
        return sentence.get_labels(label_type)
    except TypeError:
        if label_type == "ner":
            return sentence.get_labels()
        return []


def parse_flair_spans(
    document: Document,
    spans: Iterable[Any],
    *,
    link_labels: Iterable[Any] | None = None,
    offset_shift: int = 0,
) -> list[Annotation]:
    annotations: list[Annotation] = []
    links_by_span = _flair_links_by_span(link_labels)
    for span in spans:
        label, score = _extract_flair_label(span)
        text = getattr(span, "text", None)
        if text is None and hasattr(span, "to_original_text"):
            text = span.to_original_text()
        if not text:
            continue
        canonical_id, canonical_name, link_score = links_by_span.get(
            _span_key(span),
            (None, None, None),
        )
        start = getattr(span, "start_position", None)
        end = getattr(span, "end_position", None)

        annotations.append(
            make_annotation(
                document=document,
                source="flair",
                span_text=text,
                entity_type=label,
                start=None if start is None else int(start) + offset_shift,
                end=None if end is None else int(end) + offset_shift,
                canonical_id=canonical_id,
                canonical_name=canonical_name,
                confidence=score,
                normalization_score=link_score,
            )
        )

    return annotations


@lru_cache(maxsize=4)
def _load_flair_tagger(model: str) -> Any:
    from flair.models import SequenceTagger

    return SequenceTagger.load(model)


def parse_flair_labels(
    document: Document,
    labels: Iterable[Any],
    *,
    link_labels: Iterable[Any] | None = None,
    offset_shift: int = 0,
) -> list[Annotation]:
    annotations: list[Annotation] = []
    links_by_span = _flair_links_by_span(link_labels)
    for label in labels:
        span = getattr(label, "data_point", None)
        if span is None:
            continue
        text = getattr(span, "text", None)
        if not text:
            continue
        canonical_id, canonical_name, link_score = links_by_span.get(
            _span_key(span),
            (None, None, None),
        )
        start = getattr(span, "start_position", None)
        end = getattr(span, "end_position", None)

        annotations.append(
            make_annotation(
                document=document,
                source="flair",
                span_text=text,
                entity_type=getattr(label, "value", None),
                start=None if start is None else int(start) + offset_shift,
                end=None if end is None else int(end) + offset_shift,
                canonical_id=canonical_id,
                canonical_name=canonical_name,
                confidence=getattr(label, "score", None),
                normalization_score=link_score,
            )
        )

    return annotations


def annotate_with_flair(
    document: Document,
    *,
    spans: Iterable[Any] | None = None,
    tagger: Any = None,
    linkers: Iterable[Any] | None = None,
    model: str | None = None,
    tagger_loader: Callable[[str], Any] | None = None,
    sentence_factory: Callable[[str], Any] | None = None,
) -> list[Annotation]:
    if spans is not None:
        return parse_flair_spans(document, spans)

    if tagger is None and model:
        loader = tagger_loader or _load_flair_tagger
        tagger = loader(model)

    if tagger is not None:
        segments = _document_text_segments(document)
        if not segments:
            return []

        if sentence_factory is None:
            try:
                from flair.data import Sentence
            except ImportError:
                return []
            sentence_segments = [(Sentence(text), offset) for text, offset in segments]
        else:
            sentence_segments = [(sentence_factory(text), offset) for text, offset in segments]

        annotations: list[Annotation] = []
        active_linkers = tuple(linkers) if linkers is not None else ()
        # Keep the document's title and body as separate Flair inputs. Flair's
        # Sentence reconstruction turns the canonical paragraph separator
        # (\n\n) into spaces, which makes HunFlair's Ab3P preprocessor unable to
        # map its sentence splits back to the input text.
        for sentence, offset in sentence_segments:
            tagger.predict(sentence)
            for linker in active_linkers:
                linker.predict(sentence)

            if hasattr(sentence, "get_labels"):
                annotations.extend(
                    parse_flair_labels(
                        document,
                        _get_sentence_labels(sentence, "ner"),
                        link_labels=_get_sentence_labels(sentence, "link"),
                        offset_shift=offset,
                    )
                )
            elif hasattr(sentence, "get_spans"):
                link_labels = sentence.get_labels("link") if hasattr(sentence, "get_labels") else None
                annotations.extend(
                    parse_flair_spans(
                        document,
                        sentence.get_spans("ner"),
                        link_labels=link_labels,
                        offset_shift=offset,
                    )
                )
        return annotations

    return []


def _document_text_segments(document: Document) -> list[tuple[str, int]]:
    """Return title/body text and their offsets in the canonical document text."""

    title = document.title.strip()
    body = (document.full_text if document.full_text else document.abstract).strip()
    segments: list[tuple[str, int]] = []
    if title:
        segments.append((title, 0))
    if body:
        body_offset = len(title) + 2 if title else 0
        segments.append((body, body_offset))
    return segments
