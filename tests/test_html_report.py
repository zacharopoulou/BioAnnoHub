from __future__ import annotations

import json
import re
from pathlib import Path

from bio_annotation.report.common import (
    group_annotations_by_span,
    render_highlighted_text,
)
from bio_annotation.report.html_report import write_html_report


def sample_payload() -> dict:
    return {
        "document_count": 1,
        "annotation_summary": {"annotation_count": 3, "keyword_count": 2},
        "documents": [
            {
                "document_id": "PMID:1",
                "pmid": "1",
                "title": "PTEN regulates glioblastoma",
                "abstract": "PTEN and miR-21 in glioblastoma cells.",
            }
        ],
        "annotations": [
            {
                "document_id": "PMID:1",
                "source": "pubtator3",
                "span_text": "PTEN",
                "entity_type": "gene",
                "canonical_id": "5728",
                "canonical_name": "PTEN",
                "start": 0,
                "end": 4,
                "confidence": None,
            },
            {
                "document_id": "PMID:1",
                "source": "bern2",
                "span_text": "PTEN",
                "entity_type": "gene",
                "canonical_id": "NCBIGene:5728",
                "canonical_name": "PTEN",
                "start": 0,
                "end": 4,
                "confidence": 0.97,
            },
            {
                "document_id": "PMID:1",
                "source": "pubtator3",
                "span_text": "glioblastoma",
                "entity_type": "disease",
                "canonical_id": "MESH:D005909",
                "canonical_name": "Glioblastoma",
                "start": 15,
                "end": 27,
                "confidence": None,
            },
        ],
    }


def test_render_highlighted_text_emits_mark_with_data_attribute() -> None:
    text = "PTEN and others"
    annotation = {
        "source": "pubtator3",
        "span_text": "PTEN",
        "entity_type": "gene",
        "canonical_id": "5728",
        "canonical_name": "PTEN",
        "start": 0,
        "end": 4,
    }
    html = render_highlighted_text(text, [annotation])
    assert '<mark class="entity entity-gene"' in html
    assert "PTEN" in html
    assert 'data-entity="' in html


def test_render_highlighted_text_picks_pubtator_over_bern2_for_overlap() -> None:
    text = "PTEN and others"
    annotations = [
        {"source": "bern2", "span_text": "PTEN", "entity_type": "gene", "start": 0, "end": 4, "canonical_id": "NCBIGene:5728"},
        {"source": "pubtator3", "span_text": "PTEN", "entity_type": "gene", "start": 0, "end": 4, "canonical_id": "5728"},
    ]
    html = render_highlighted_text(text, annotations)
    assert html.count("<mark") == 1
    match = re.search(r'data-entity="([^"]+)"', html)
    assert match is not None
    payload = json.loads(match.group(1).replace("&quot;", '"'))
    assert payload["primary_source"] == "pubtator3"


def test_format_canonical_id_normalizes_prefix_and_bare_numbers() -> None:
    from bio_annotation.report.common import _format_canonical_id

    # Prefix casing is unified regardless of the annotator's raw output.
    assert _format_canonical_id("mesh:D009369") == "MESH:D009369"
    assert _format_canonical_id("MESH:D007249") == "MESH:D007249"
    assert _format_canonical_id("ncbigene:10397") == "NCBIGene:10397"
    # Bare numbers gain the prefix the prefixed annotators use.
    assert _format_canonical_id("9606", "species") == "NCBITaxon:9606"
    assert _format_canonical_id("5728", "gene") == "NCBIGene:5728"
    # Unknown prefixes and empty ids pass through unchanged.
    assert _format_canonical_id("CVCL:0139") == "CVCL:0139"
    assert _format_canonical_id("", "gene") == ""


def test_render_highlighted_text_handles_nan_confidence() -> None:
    # BERN2 can return a NaN confidence; the popup's data-entity must stay valid
    # JSON (NaN -> null) or the browser's JSON.parse throws and no popup opens.
    text = "PTEN cells"
    annotation = {
        "source": "bern2",
        "span_text": "PTEN",
        "entity_type": "gene",
        "canonical_id": "NCBIGene:5728",
        "start": 0,
        "end": 4,
        "confidence": float("nan"),
    }
    rendered = render_highlighted_text(text, [annotation])
    assert "NaN" not in rendered
    match = re.search(r'data-entity="([^"]+)"', rendered)
    assert match is not None
    payload = json.loads(match.group(1).replace("&quot;", '"'))
    assert payload["by_source"]["bern2"][0]["confidence"] is None


def test_group_annotations_by_span_dedupes_within_source() -> None:
    annotations = [
        {"source": "pubtator3", "span_text": "tumor", "entity_type": "disease", "canonical_id": "MESH:D009369", "canonical_name": "Neoplasms", "start": 5, "end": 10},
        {"source": "pubtator3", "span_text": "tumor", "entity_type": "disease", "canonical_id": "MESH:D009369", "canonical_name": "Neoplasms", "start": 50, "end": 55},
        {"source": "pubtator3", "span_text": "tumor", "entity_type": "disease", "canonical_id": "MESH:D009369", "canonical_name": "Neoplasms", "start": 100, "end": 105},
    ]
    rows = group_annotations_by_span(annotations)
    assert len(rows) == 1
    hits = rows[0]["by_source"]["pubtator3"]
    assert len(hits) == 1
    assert hits[0]["mentions"] == 3


def test_write_html_report_creates_self_contained_file(tmp_path: Path) -> None:
    output = tmp_path / "results.html"
    written = write_html_report(sample_payload(), output)
    assert written == output.resolve()
    html = output.read_text(encoding="utf-8")
    assert "<!--CONTENT-->" not in html
    assert "<style>" in html and "<script>" in html
    assert "regulates" in html
    assert "PTEN" in html
    assert "glioblastoma" in html
    assert "PubTator3" in html
    assert "PMID:" in html
    assert "data-entity=" in html


def test_title_is_highlighted_in_h2(tmp_path: Path) -> None:
    output = tmp_path / "results.html"
    write_html_report(sample_payload(), output)
    html = output.read_text(encoding="utf-8")
    h2_start = html.index("<h2>")
    h2_end = html.index("</h2>", h2_start)
    h2 = html[h2_start:h2_end]
    assert "<mark" in h2
    assert "PTEN" in h2


def test_compute_stats_counts_unique_positions_not_annotations() -> None:
    from bio_annotation.report.common import _compute_stats
    annotations = [
        {"source": "pubtator3", "span_text": "Glio", "entity_type": "disease", "start": 0, "end": 4},
        {"source": "bern2", "span_text": "Glio", "entity_type": "disease", "start": 0, "end": 4},
        {"source": "flair", "span_text": "Glio", "entity_type": "disease", "start": 0, "end": 4},
        {"source": "pubtator3", "span_text": "Glio", "entity_type": "disease", "start": 40, "end": 44},
    ]
    stats = _compute_stats(annotations)
    assert stats["disease"] == [("Glio", 2)]


def test_run_counts_keep_documents_separate() -> None:
    from bio_annotation.report.common import _compute_stats

    annotations = [
        {"document_id": doc, "source": source, "span_text": "cancer",
         "entity_type": "disease", "start": 0, "end": 6}
        for doc in ("D1", "D2") for source in ("pubtator3", "bern2")
    ]
    assert _compute_stats(annotations)["disease"] == [("cancer", 2)]


def test_documents_and_comparison_are_expanded(tmp_path: Path) -> None:
    html = write_html_report(sample_payload(), tmp_path / "expanded.html").read_text(encoding="utf-8")
    assert re.search(r'<details class="document"[^>]* open>', html)
    assert '<details class="comparison-section" open>' in html


def test_stats_panel_renders_per_document_and_run(tmp_path: Path) -> None:
    output = tmp_path / "results.html"
    write_html_report(sample_payload(), output)
    html = output.read_text(encoding="utf-8")
    assert "stats-run" in html
    assert "stats-doc" in html
    assert "Bioconcepts in this run" in html
    assert "Bioconcepts in this document" in html
    assert "PTEN" in html and "glioblastoma" in html


def test_write_html_report_handles_empty_documents(tmp_path: Path) -> None:
    output = tmp_path / "empty.html"
    write_html_report({"documents": [], "annotations": []}, output)
    html = output.read_text(encoding="utf-8")
    assert "No documents in this run" in html


def test_split_no_title_does_not_shift_offsets() -> None:
    # Plain-text doc: Document.text has no "title\n\n" prefix, so offsets index
    # straight into the abstract and must not be rebased.
    from bio_annotation.report.common import _split_annotations_by_region

    ann = [{"start": 3, "end": 8, "entity_type": "gene"}]
    title_anns, abstract_anns = _split_annotations_by_region(ann, 0)
    assert title_anns == []
    assert abstract_anns == [{"start": 3, "end": 8, "entity_type": "gene"}]


def test_split_with_title_rebases_abstract_by_two() -> None:
    # With a title, Document.text is "title\n\nabstract", so the abstract starts
    # at title_length + 2 and abstract offsets are rebased by that amount.
    from bio_annotation.report.common import _split_annotations_by_region

    ann = [
        {"start": 0, "end": 3, "entity_type": "gene"},       # title region
        {"start": 7, "end": 12, "entity_type": "disease"},   # abstract region (5 + 2)
    ]
    title_anns, abstract_anns = _split_annotations_by_region(ann, 5)
    assert title_anns == [{"start": 0, "end": 3, "entity_type": "gene"}]
    assert abstract_anns == [{"start": 0, "end": 5, "entity_type": "disease"}]


def _one_document_report(tmp_path: Path, abstract: str, annotations: list[dict]) -> str:
    payload = {
        "document_count": 1,
        "annotation_summary": {"annotation_count": len(annotations)},
        "documents": [{"document_id": "D1", "title": "", "abstract": abstract}],
        "annotations": [{"document_id": "D1", **a} for a in annotations],
    }
    return write_html_report(payload, tmp_path / "report.html").read_text(encoding="utf-8")


def test_every_annotator_gets_a_colour_family_and_type_label(tmp_path: Path) -> None:
    html = _one_document_report(
        tmp_path,
        "Chest pain after a chest CT.",
        [
            {"source": "clinicalbert", "span_text": "Chest pain", "entity_type": "problem", "start": 0, "end": 10},
            {"source": "d4data", "span_text": "chest CT", "entity_type": "diagnostic_procedure", "start": 19, "end": 27},
        ],
    )
    assert 'data-family="disease" data-label="problem"' in html
    assert 'data-family="procedure" data-label="diagnostic procedure"' in html
    assert 'value="clinicalbert"' in html and 'value="d4data"' in html  # annotator filters


def test_medcat_semantic_type_shows_code_and_name(tmp_path: Path) -> None:
    html = _one_document_report(
        tmp_path,
        "Breast cancer was found.",
        [{"source": "medcat", "span_text": "Breast cancer", "entity_type": "T191", "start": 0, "end": 13}],
    )
    assert 'data-family="disease" data-label="T191 · neoplastic process"' in html
    assert "T191 · Neoplastic Process" in html  # comparison table and popup title


def test_normalization_score_reaches_popup_and_comparison(tmp_path: Path) -> None:
    html = _one_document_report(
        tmp_path,
        "Fatigue was reported.",
        [{"source": "scispacy", "span_text": "Fatigue", "entity_type": "disease", "start": 0, "end": 7,
          "canonical_id": "C0015672", "normalization_score": 0.91234}],
    )
    assert "norm score 0.912" in html
    assert "&quot;normalization_score&quot;: 0.91234" in html


def test_spaces_around_a_span_are_not_highlighted(tmp_path: Path) -> None:
    html = _one_document_report(
        tmp_path,
        "The  breast  cancer  cells.",
        [
            {"source": "pubtator3", "span_text": " breast  cancer ", "entity_type": "disease", "start": 4, "end": 20},
            {"source": "bern2", "span_text": "breast cancer", "entity_type": "disease", "start": 5, "end": 18},
        ],
    )
    assert re.search(r'role="button">breast  cancer</mark>', html)
    # one comparison row: extra spaces do not make a different keyword
    assert "1 unique keyword found" in html
    assert "<code>breast cancer</code>" in html


def test_sentence_spans_split_on_sentence_ends_and_line_breaks() -> None:
    from bio_annotation.report.common import sentence_spans

    text = "BRCA1 is a gene.  It causes e.g. cancer in 2 cases. (Rare) forms exist!\nNew line"
    assert [text[a:b] for a, b in sentence_spans(text)] == [
        "BRCA1 is a gene.", "It causes e.g. cancer in 2 cases.", "(Rare) forms exist!", "New line",
    ]


def test_summary_has_annotator_table_instead_of_legend(tmp_path: Path) -> None:
    html = _one_document_report(
        tmp_path,
        "Chest pain and tamoxifen.",
        [
            {"source": "pubtator3", "span_text": "tamoxifen", "entity_type": "drug", "start": 15, "end": 24,
             "canonical_id": "MESH:D013629"},
            {"source": "clinicalbert", "span_text": "Chest pain", "entity_type": "problem", "start": 0, "end": 10},
            {"source": "clinicalbert", "span_text": "tamoxifen", "entity_type": "treatment", "start": 15, "end": 24},
        ],
    )
    table = re.search(r'<table class="annotator-table">.*?</table>', html, re.S).group(0)
    assert "<td>PubTator3</td><td>Biomedical</td><td class=\"nowrap\">NER + NEN</td>" in table
    assert "<td>ClinicalBERT</td><td>Clinical</td><td class=\"nowrap\">NER</td>" in table
    assert '<td class="num">2</td>' in table  # ClinicalBERT's annotations
    assert 'class="legend"' not in html


def test_task_column_shows_the_tasks_of_this_run() -> None:
    from bio_annotation.report.common import _run_tasks

    no_linking = {"annotator_settings": {"flair": {"linking": False}}}
    # HunFlair can link to IDs, but not with linking off
    assert _run_tasks("flair", returned_ids=False, pipeline=no_linking) == ["NER"]
    assert _run_tasks("flair", returned_ids=True, pipeline={"annotator_settings": {"flair": {"linking": True}}}) == ["NER", "NEN"]
    # the task chosen for the run limits what is shown; "both" keeps everything the annotator did
    assert _run_tasks("pubtator3", returned_ids=True, pipeline={"task": "NER"}) == ["NER"]
    assert _run_tasks("pubtator3", returned_ids=True, pipeline={"task": "NEN"}) == ["NEN"]
    assert _run_tasks("pubtator3", returned_ids=True, pipeline={"task": "both"}) == ["NER", "NEN"]
    assert _run_tasks("clinicalbert", returned_ids=False, pipeline={"task": "NEN"}) == ["NER"]
    # results without a pipeline section (older runs): what the annotator can do
    assert _run_tasks("flair", returned_ids=False, pipeline=None) == ["NER", "NEN"]


def test_filter_groups_have_all_and_none_buttons(tmp_path: Path) -> None:
    html = write_html_report(sample_payload(), tmp_path / "report.html").read_text(encoding="utf-8")
    for kind in ("source", "family"):
        assert f'data-filter-set="{kind}" data-checked="true">All</button>' in html
        assert f'data-filter-set="{kind}" data-checked="false">None</button>' in html
    assert "[data-filter-set]" in html  # the page's script handles them


def test_document_bars_use_the_page_hover_popup(tmp_path: Path) -> None:
    payload = sample_payload()
    second = {**payload["documents"][0], "document_id": "PMID:2", "pmid": "2"}
    payload["documents"].append(second)
    payload["document_count"] = 2
    html = write_html_report(payload, tmp_path / "report.html").read_text(encoding="utf-8")
    segment = re.search(r'<span class="doc-seg [^>]*>', html).group(0)
    assert 'data-tip="' in segment and "data-tip-count=" in segment
    assert "title=" not in segment  # no browser tooltip on top of the page's pop-up
    assert ".seg-tip" in html


def _status_report(tmp_path: Path, statuses: list[dict], annotations: list[dict], **pipeline) -> str:
    payload = sample_payload()
    payload["annotations"] = annotations
    payload["annotator_summary"] = {"annotators": statuses}
    payload["pipeline"] = {"annotators_enabled": sorted({s["name"] for s in statuses}), **pipeline}
    return write_html_report(payload, tmp_path / "status.html").read_text(encoding="utf-8")


def test_annotator_table_shows_failed_and_empty_annotators(tmp_path: Path) -> None:
    html = _status_report(tmp_path, [
        {"name": "medcat", "status": "failed",
         "reason": "No MedCAT service at http://localhost:5555 (connection refused). Start it with: docker compose"},
        {"name": "pubtator3", "status": "no_annotations", "reason": None},
    ], [])
    assert '<tr class="annotator-failed">' in html
    assert "Failed: No MedCAT service at http://localhost:5555 (connection refused).</p>" in html
    assert 'title="No MedCAT service at http://localhost:5555 (connection refused). Start it with' in html
    assert "Ran, no entities found" in html


def test_annotator_table_notes_partial_failures_and_the_medcat_model(tmp_path: Path) -> None:
    annotation = {"document_id": "PMID:1", "source": "medcat", "span_text": "glioma",
                  "entity_type": "t191", "start": 0, "end": 6}
    html = _status_report(tmp_path, [
        {"name": "medcat", "status": "produced_annotations", "reason": None},
        {"name": "medcat", "status": "failed", "reason": "MedCAT did not answer within 120s."},
    ], [annotation], annotator_info={"medcat": {"service_model": "UMLS Small", "service_version": "2.4.0"}})
    assert "Failed on 1 of 2 documents: MedCAT did not answer within 120s." in html
    assert '<span class="annotator-model" title="medcat 2.4.0">UMLS Small</span>' in html
    assert '<tr class="annotator-failed">' not in html  # it still found entities
