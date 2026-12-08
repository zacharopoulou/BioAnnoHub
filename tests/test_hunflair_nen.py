from __future__ import annotations

from dataclasses import dataclass, field
import sys
from types import ModuleType

import pytest

from bio_annotation.annotators.flair import annotate_with_flair
from bio_annotation.entity_types import normalization_databases
from bio_annotation.schemas.document import Document


@dataclass
class FakeLabel:
    value: str
    score: float
    data_point: object | None = None
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass
class FakeSpan:
    text: str
    start_position: int
    end_position: int


class FakeSentence:
    def __init__(self, text: str) -> None:
        self.text = text
        self.ner_labels: list[FakeLabel] = []
        self.link_labels: list[FakeLabel] = []

    def get_labels(self, label_type: str | None = None) -> list[FakeLabel]:
        if label_type == "link":
            return self.link_labels
        return self.ner_labels


class FakeTagger:
    def __init__(self, label: FakeLabel) -> None:
        self.label = label

    def predict(self, sentence: FakeSentence) -> None:
        sentence.ner_labels = [self.label]


class FakeLinker:
    def __init__(self, label: FakeLabel) -> None:
        self.label = label

    def predict(self, sentence: FakeSentence) -> None:
        sentence.link_labels = [self.label]


def test_hunflair_linker_reads_name_metadata_and_keeps_scores_separate() -> None:
    document = Document(
        document_id="doc1",
        title="PTEN study",
        abstract="",
        source="test",
    )
    span = FakeSpan(text="PTEN", start_position=0, end_position=4)
    ner_label = FakeLabel(value="Gene", score=0.99, data_point=span)
    link_label = FakeLabel(
        value="NCBIGene:5728",
        score=211.5,
        data_point=span,
        metadata={"name": "PTEN"},
    )

    annotations = annotate_with_flair(
        document,
        tagger=FakeTagger(ner_label),
        linkers=[FakeLinker(link_label)],
        sentence_factory=FakeSentence,
    )

    assert len(annotations) == 1
    annotation = annotations[0]
    assert annotation.canonical_id == "NCBIGene:5728"
    assert annotation.canonical_name == "PTEN"
    assert annotation.confidence == 0.99
    assert annotation.normalization_score == 211.5


def test_flair_preserves_text_for_cross_section_abbreviation_linking(monkeypatch) -> None:
    document = Document(
        document_id="doc1",
        title="Glioblastoma multiforme (GBM)",
        abstract="GBM remains difficult to treat.",
        source="test",
    )

    class ReconstructingSentence(FakeSentence):
        @staticmethod
        def _handle_problem_characters(text: str) -> str:
            return text

        def to_original_text(self) -> str:
            return self.text.replace("\n", " ")

    class AbbreviationLinker:
        def predict(self, sentence: ReconstructingSentence) -> None:
            text = sentence.to_original_text()
            assert text == document.text
            title, abstract = text.split("\n\n")
            if title.endswith("Glioblastoma multiforme (GBM)") and abstract.startswith("GBM"):
                span = sentence.ner_labels[0].data_point
                sentence.link_labels = [FakeLabel(value="MESH:D005909", score=1.0, data_point=span)]

    flair_data = ModuleType("flair.data")
    flair_data.Sentence = ReconstructingSentence
    monkeypatch.setitem(sys.modules, "flair.data", flair_data)
    body_offset = len(document.title) + 2
    span = FakeSpan(text="GBM", start_position=body_offset, end_position=body_offset + 3)

    annotations = annotate_with_flair(
        document,
        tagger=FakeTagger(FakeLabel(value="Disease", score=0.99, data_point=span)),
        linkers=iter([AbbreviationLinker()]),
    )

    (annotation,) = annotations
    assert annotation.canonical_id == "MESH:D005909"
    assert annotation.start == body_offset
    assert document.text[annotation.start : annotation.end] == annotation.span_text == "GBM"


@pytest.mark.parametrize(
    ("abstract", "mention", "canonical_mention"),
    [
        ("A\u200b note about PTEN.", "PTEN", "PTEN"),
        ("PTEN and P\u200bTEN.", "PTEN", "P\u200bTEN"),
        ("Breast\ncancer study.", "Breast cancer", "Breast\ncancer"),
        ("A PTEN study.", "TP53", None),
    ],
)
def test_flair_validates_offsets_against_canonical_text(
    monkeypatch, abstract, mention, canonical_mention
) -> None:
    document = Document(document_id="doc1", title="Study", abstract=abstract)

    class SanitizingSentence(FakeSentence):
        @staticmethod
        def _handle_problem_characters(text: str) -> str:
            return text.replace("\u200b", "")

    flair_data = ModuleType("flair.data")
    flair_data.Sentence = SanitizingSentence
    monkeypatch.setitem(sys.modules, "flair.data", flair_data)
    model_text = SanitizingSentence._handle_problem_characters(document.text).replace("\n", " ")
    start = model_text.rfind(mention) if canonical_mention is not None else model_text.index("PTEN")
    span = FakeSpan(mention, start, start + len(mention))
    annotation, = annotate_with_flair(
        document, tagger=FakeTagger(FakeLabel(value="Gene", score=1.0, data_point=span))
    )

    if canonical_mention is None:
        assert annotation.start is None and annotation.end is None
        assert annotation.span_text == mention
    else:
        assert annotation.start == document.text.rindex(canonical_mention)
        assert document.text[annotation.start : annotation.end] == annotation.span_text == canonical_mention


def test_hunflair_disease_ids_include_mesh_and_omim() -> None:
    assert normalization_databases("disease", "flair") == ("MeSH", "OMIM")
    assert normalization_databases("chemical", "flair") == ("MeSH",)
