"""HTML report: entities grouped by ID, and every configured annotator in the annotator table."""
from __future__ import annotations

from pathlib import Path

from bio_annotation.report.common import _ANNOTATOR_LABELS
from bio_annotation.report.html_report import build_entity_data, write_html_report

TITLE = "Catalase study"
ABSTRACT = "CAT activity was low. The cat had CAT deficiency. CAT levels rose."
OFFSET = len(TITLE) + 2  # the abstract starts two characters after the title


def _at(text: str, nth: int = 0) -> int:
    return OFFSET + [i for i in range(len(ABSTRACT)) if ABSTRACT.startswith(text, i)][nth]


def _annotation(source: str, text: str, start: int, entity_type: str, canonical_id: str | None = None) -> dict:
    return {
        "document_id": "PMID:1",
        "source": source,
        "span_text": text,
        "entity_type": entity_type,
        "canonical_id": canonical_id,
        "canonical_name": None,
        "start": start,
        "end": start + len(text),
    }


DOCUMENTS = [{"document_id": "PMID:1", "pmid": "1", "title": TITLE, "abstract": ABSTRACT}]


def _entity_of(data: dict, mention_start: int) -> int:
    """The entity of the mention that starts at this abstract offset."""
    sentences = data["docs"][0]["sentences"]  # the title first, then the abstract's sentences
    for entity, _doc, sentence, _source, _family, start, _end in data["mentions"]:
        if sentence and ABSTRACT.index(sentences[sentence]) + start == mention_start - OFFSET:
            return entity
    raise AssertionError(f"no mention at {mention_start}")


def test_same_text_with_different_ids_stays_separate_entities() -> None:
    annotations = [
        _annotation("pubtator3", "CAT", _at("CAT", 0), "gene", "NCBIGene:847"),
        _annotation("pubtator3", "cat", _at("cat"), "species", "NCBITaxon:9685"),
        _annotation("bern2", "CAT", _at("CAT", 1), "gene", "NCBIGene:847"),
    ]
    data = build_entity_data(DOCUMENTS, annotations)
    gene, species = _entity_of(data, _at("CAT", 0)), _entity_of(data, _at("cat"))
    assert gene != species
    assert _entity_of(data, _at("CAT", 1)) == gene
    assert len(data["entities"][gene]["ids"]) == 1
    assert len(data["entities"][species]["ids"]) == 1
    assert data["entities"][gene]["ids"] != data["entities"][species]["ids"]


def test_mention_without_id_joins_only_an_unambiguous_name() -> None:
    gene_only = [
        _annotation("pubtator3", "CAT", _at("CAT", 0), "gene", "NCBIGene:847"),
        _annotation("flair", "CAT", _at("CAT", 2), "gene"),
    ]
    data = build_entity_data(DOCUMENTS, gene_only)
    assert _entity_of(data, _at("CAT", 2)) == _entity_of(data, _at("CAT", 0))

    ambiguous = gene_only + [_annotation("pubtator3", "cat", _at("cat"), "species", "NCBITaxon:9685")]
    data = build_entity_data(DOCUMENTS, ambiguous)
    without_id = _entity_of(data, _at("CAT", 2))
    assert without_id not in {_entity_of(data, _at("CAT", 0)), _entity_of(data, _at("cat"))}
    assert data["entities"][without_id]["ids"] == []


def _report(tmp_path: Path, statuses: list[dict], annotations: list[dict] | None = None) -> str:
    configured = sorted({status["name"] for status in statuses})
    payload = {
        "document_count": 2,
        "annotation_summary": {"annotation_count": len(annotations or [])},
        "documents": DOCUMENTS,
        "annotations": annotations or [],
        "annotator_summary": {"configured": configured, "annotators": statuses},
    }
    return write_html_report(payload, tmp_path / "results.html").read_text(encoding="utf-8")


def _status(name: str, status: str, reason: str | None = None) -> dict:
    return {"name": name, "status": status, "annotation_count": 0, "reason": reason}


def test_annotators_that_found_nothing_are_still_listed(tmp_path: Path) -> None:
    html = _report(tmp_path, [_status("pubtator3", "no_annotations"), _status("flair", "no_annotations")])
    assert "Annotators: none" not in html
    for name in ("pubtator3", "flair"):
        assert f"<td>{_ANNOTATOR_LABELS.get(name, name)}</td>" in html
    assert html.count("Ran, no entities found") == 2


def test_failed_partly_failed_and_skipped_annotators_show_why(tmp_path: Path) -> None:
    annotations = [_annotation("bern2", "CAT", _at("CAT", 0), "gene", "NCBIGene:847")]
    html = _report(
        tmp_path,
        [
            _status("flair", "failed", "Model not downloaded"),
            _status("bern2", "produced_annotations"),
            _status("bern2", "failed", "Timed out"),
            _status("pubtator3", "skipped", "PubTator3 requires a PMID or PMCID."),
        ],
        annotations,
    )
    assert '<tr class="annotator-failed">' in html
    assert "Failed: Model not downloaded" in html
    assert "Failed on 1 of 2 documents: Timed out" in html
    assert "Skipped: PubTator3 requires a PMID or PMCID." in html
    assert "Ran, no entities found" not in html


def test_partial_skips_are_shown_with_their_count_and_reason(tmp_path: Path) -> None:
    skip = "PubTator3 requires a PMID or PMCID."
    annotations = [_annotation("bern2", "CAT", _at("CAT", 0), "gene", "NCBIGene:847")]
    html = _report(
        tmp_path,
        [
            # skipped on one document, ran and found nothing on the other
            _status("pubtator3", "skipped", skip),
            _status("pubtator3", "no_annotations"),
            # skipped on one document, found entities on the other
            _status("bern2", "skipped", "No text."),
            _status("bern2", "produced_annotations"),
            # skipped on one document, failed on the other
            _status("flair", "skipped", "No text."),
            _status("flair", "failed", "Model not downloaded"),
        ],
        annotations,
    )
    assert f"Skipped on 1 of 2 documents: {skip} Ran, no entities found" in html
    assert "Skipped on 1 of 2 documents: No text.</p>" in html
    assert "Failed on 1 of 2 documents: Model not downloaded. Skipped on 1 of 2 documents: No text." in html


def test_report_without_configured_annotators_says_none(tmp_path: Path) -> None:
    assert "Annotators: none" in _report(tmp_path, [])
