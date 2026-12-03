from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable, Iterable

from bio_annotation.entity_proposal._shared import align_span_offsets, make_annotation
from bio_annotation.schemas.document import Document
from bio_annotation.schemas.entity import Annotation

FLAIR_INSTALL_HINT = (
    "The Flair annotator requires the optional Flair dependency. "
    "Install it with: uv sync --extra flair"
)

SpanKey = tuple[int | None, int | None, str]
LinkInfo = tuple[str | None, str | None, Any]


@dataclass(frozen=True)
class _FlairTextAlignment:
    model_text: str
    canonical_positions: list[int]


def _canonical_flair_span(
    document: Document,
    span: Any,
    text: str,
    alignment: _FlairTextAlignment | None,
) -> tuple[str, int | None, int | None]:
    try:
        start = int(span.start_position)
        end = int(span.end_position)
    except (AttributeError, TypeError, ValueError):
        return text, None, None

    canonical_text = document.text
    model_text = alignment.model_text if alignment is not None else canonical_text
    if not (0 <= start < end <= len(model_text)):
        return text, None, None
    if model_text[start:end].split() != text.split():
        return text, None, None

    if alignment is not None:
        positions = alignment.canonical_positions
        if end > len(positions):
            return text, None, None
        start, end = positions[start], positions[end - 1] + 1

    canonical_span = canonical_text[start:end].strip()
    offsets = align_span_offsets(canonical_text, canonical_span, start, end)
    if not canonical_span or offsets is None:
        return text, None, None
    return canonical_span, *offsets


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
    alignment: _FlairTextAlignment | None = None,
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
        span_text, start, end = _canonical_flair_span(document, span, text, alignment)

        annotations.append(
            make_annotation(
                document=document,
                source="flair",
                span_text=span_text,
                entity_type=label,
                start=start,
                end=end,
                infer_missing_offsets=False,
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
    alignment: _FlairTextAlignment | None = None,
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
        span_text, start, end = _canonical_flair_span(document, span, text, alignment)

        annotations.append(
            make_annotation(
                document=document,
                source="flair",
                span_text=span_text,
                entity_type=getattr(label, "value", None),
                start=start,
                end=end,
                infer_missing_offsets=False,
                canonical_id=canonical_id,
                canonical_name=canonical_name,
                confidence=getattr(label, "score", None),
                normalization_score=link_score,
            )
        )

    return annotations


def _make_flair_sentence(text: str) -> tuple[Any, _FlairTextAlignment | None]:
    from flair.data import Sentence

    class DocumentSentence(Sentence):
        def to_original_text(self) -> str:
            # Ab3P needs the verbatim text, including the title/body separator.
            return text

    sentence = DocumentSentence(text)
    # Flair 0.15.1 computes token positions after normalizing problem characters.
    normalize = Sentence._handle_problem_characters
    model_text = normalize(text)
    if model_text == text:
        return sentence, None

    normalize_character = lru_cache(maxsize=None)(normalize)
    positions: list[int] = []
    model_parts: list[str] = []
    for index, character in enumerate(text):
        part = normalize_character(character)
        positions.extend([index] * len(part))
        model_parts.append(part)
    if "".join(model_parts) != model_text:
        positions = []
    return sentence, _FlairTextAlignment(model_text, positions)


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
        text = document.text
        if not text:
            return []

        if sentence_factory is None:
            try:
                sentence, alignment = _make_flair_sentence(text)
            except ImportError:
                return []
        else:
            sentence = sentence_factory(text)
            alignment = None

        tagger.predict(sentence)
        for linker in linkers or ():
            linker.predict(sentence)
        if hasattr(sentence, "get_labels"):
            return parse_flair_labels(
                document,
                _get_sentence_labels(sentence, "ner"),
                link_labels=_get_sentence_labels(sentence, "link"),
                alignment=alignment,
            )
        if hasattr(sentence, "get_spans"):
            return parse_flair_spans(document, sentence.get_spans("ner"), alignment=alignment)
        return []

    return []
