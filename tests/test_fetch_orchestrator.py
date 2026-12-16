from __future__ import annotations

import copy
from dataclasses import dataclass, field
from email.message import Message
import json
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from bio_annotation.clients.pubtator3 import PubTator3Client
from bio_annotation.fetch.input import (
    FetchInput,
    FetchKind,
    UnsupportedInputError,
)
from bio_annotation.fetch.orchestrator import (
    FetchOrchestrator,
    PubtatorFirstOrchestrator,
    SourceNotFoundError,
    default_fetch_orchestrator,
    unite_into,
)
from bio_annotation.fetch.pubtator3 import PubTator3Source
from bio_annotation.schemas.document import Document


# A. Stubs

@dataclass(slots=True)
class _StubSource:
    name: str
    documents: list[Document] = field(default_factory=list)
    supported_inputs: frozenset[FetchKind] = frozenset({"pmid", "pmid_list"})
    fields_provided: frozenset[str] = frozenset({"title", "abstract"})

    def fetch(self, request: FetchInput) -> list[Document]:
        return [copy.deepcopy(d) for d in self.documents]


def _doc(
    pmid: str,
    *,
    title: str = "",
    abstract: str = "",
    full_text: str | None = None,
    year: str | None = None,
    source: str = "stub",
    metadata: dict | None = None,
) -> Document:
    return Document(
        document_id=f"PMID:{pmid}",
        pmid=pmid,
        title=title,
        abstract=abstract,
        full_text=full_text,
        year=year,
        source=source,
        metadata=metadata if metadata is not None else {},
    )


# B. default_fetch_orchestrator

def test_default_orchestrator_registers_three_sources() -> None:
    orch = default_fetch_orchestrator()
    assert orch.names() == ["pubtator3", "entrez", "europe_pmc"]


def test_default_orchestrator_excludes_raw_text() -> None:
    orch = default_fetch_orchestrator()
    assert "raw_text" not in orch.names()


def test_pubtator3_full_text_preserves_abstract_and_labeled_passage_ranges() -> None:
    class _Client:
        def fetch_publications_by_pmids(self, pmids, *, format, full):
            assert pmids == ("1",)
            assert full is True
            return {
                "documents": [
                    {
                        "id": "1",
                        "passages": [
                            {"infons": {"article-id_pmid": "1", "section_type": "TITLE"}, "text": "Study title"},
                            {"infons": {"section_type": "ABSTRACT"}, "text": "Study abstract"},
                            {"infons": {"section_type": "METHODS"}, "text": "Method details"},
                            {
                                "infons": {"section_type": "FIG", "type": "fig_title_caption"},
                                "text": "Figure title",
                            },
                            {
                                "infons": {"section_type": "FIG", "type": "fig_caption"},
                                "text": "Figure caption",
                            },
                            {"infons": {"section_type": "FIG", "type": "fig"}, "text": "Figure image text"},
                            {
                                "infons": {"section_type": "TABLE", "type": "table_caption"},
                                "text": "Table caption",
                            },
                            {"infons": {"section_type": "TABLE", "type": "table"}, "text": "Table cell data"},
                            {
                                "infons": {"section_type": "TABLE", "type": "table_footnote"},
                                "text": "Table footnote",
                            },
                            {"infons": {"section_type": "RESULTS"}, "text": "Result details"},
                        ],
                    }
                ]
            }

    source = PubTator3Source(client=_Client(), full_text=True)
    (document,) = source.fetch(FetchInput.from_pmid("1"))

    assert document.text == (
        "Study title\n\nStudy abstract\n\nMethod details\n\nFigure title\n\n"
        "Figure caption\n\nTable caption\n\nResult details"
    )
    assert [
        (section.label, document.text[section.start : section.end])
        for section in document.text_sections
    ] == [
        ("title", "Study title"),
        ("abstract", "Study abstract"),
        ("METHODS", "Method details"),
        ("FIG", "Figure title"),
        ("FIG", "Figure caption"),
        ("TABLE", "Table caption"),
        ("RESULTS", "Result details"),
    ]
    stored_passages = document.metadata["pubtator3_payload"]["documents"][0]["passages"]
    assert all(
        passage["text"] not in {"Figure image text", "Table cell data", "Table footnote"}
        for passage in stored_passages
    )


def test_default_orchestrator_keeps_entrez_metadata_out_of_text(monkeypatch) -> None:
    monkeypatch.setattr(
        "bio_annotation.fetch.pubtator3.PubTator3Source.fetch",
        lambda _self, _request: [_doc("1", title="PubTator title", source="pubtator3")],
    )
    monkeypatch.setattr(
        "bio_annotation.fetch.entrez.EntrezSource.fetch",
        lambda _self, _request: [
            _doc(
                "1",
                title="Entrez title",
                abstract="Entrez abstract",
                full_text="Entrez full text",
                year="2024",
                source="entrez",
                metadata={"pubmed_record": {"pmid": "1", "authors": ["A. Author"]}},
            )
        ],
    )
    monkeypatch.setattr("bio_annotation.fetch.europe_pmc.EuropePmcSource.fetch", lambda _self, _request: [])
    orch = default_fetch_orchestrator()

    out = orch.fetch(
        FetchInput.from_pmid("1"),
        prefer=["pubtator3", "entrez"],
    )

    assert len(out) == 1
    assert out[0].title == "PubTator title"
    assert out[0].abstract == ""
    assert out[0].full_text is None
    assert out[0].metadata["pubmed_record"]["authors"] == ["A. Author"]


# C. FetchOrchestrator.fetch — single source

def test_single_source_fetch_returns_source_results() -> None:
    docs = [_doc("1", title="from a", source="a")]
    orch = FetchOrchestrator(sources=[_StubSource("a", documents=docs)])
    out = orch.fetch(FetchInput.from_pmid("1"), prefer="a")
    assert len(out) == 1
    assert out[0].title == "from a"


def test_single_source_fetch_no_prefer_picks_first_supporting() -> None:
    a = _StubSource("a", documents=[_doc("1", title="from a")])
    b = _StubSource("b", documents=[_doc("1", title="from b")])
    orch = FetchOrchestrator(sources=[a, b])
    out = orch.fetch(FetchInput.from_pmid("1"))
    assert out[0].title == "from a"


# D. FetchOrchestrator.fetch — multi-source merge

def test_multi_source_merges_into_single_document() -> None:
    a = _StubSource(
        "a",
        documents=[_doc("1", title="from a", source="a", metadata={"key_a": 1})],
    )
    b = _StubSource(
        "b",
        documents=[_doc("1", title="from b", abstract="b abstract", source="b", metadata={"key_b": 2})],
    )
    orch = FetchOrchestrator(sources=[a, b])
    out = orch.fetch(FetchInput.from_pmid("1"), prefer=["a", "b"])
    assert len(out) == 1
    merged = out[0]
    assert merged.title == "from a"            # first source wins
    assert merged.abstract == "b abstract"     # b filled the empty field
    assert merged.metadata["key_a"] == 1
    assert merged.metadata["key_b"] == 2
    assert merged.metadata["origin_sources"] == ["a", "b"]


def test_origin_sources_records_only_contributors() -> None:
    a = _StubSource("a", documents=[_doc("1")])
    b = _StubSource("b", documents=[])  # no docs returned
    orch = FetchOrchestrator(sources=[a, b])
    out = orch.fetch(FetchInput.from_pmid("1"), prefer=["a", "b"])
    assert out[0].metadata["origin_sources"] == ["a"]


def test_pubtator_first_uses_pubtator_text_and_only_entrez_metadata() -> None:
    @dataclass(slots=True)
    class _RecordingSource(_StubSource):
        requests: list[FetchInput] = field(default_factory=list)

        def fetch(self, request: FetchInput) -> list[Document]:
            self.requests.append(request)
            return _StubSource.fetch(self, request)

    pubtator = _RecordingSource(
        "pubtator3",
        documents=[
            _doc("2", title="P3 title", abstract="P3 abstract", source="pubtator3"),
            _doc("1", title="P3 title 1", abstract="P3 abstract 1", source="pubtator3"),
        ],
    )
    entrez = _RecordingSource(
        "entrez",
        documents=[
            _doc(
                "1",
                title="Entrez title",
                abstract="Entrez abstract",
                source="entrez",
                metadata={"pubmed_record": {"pmid": "1", "authors": ["A. Author"]}},
            ),
            _doc("2", title="Entrez title", abstract="Entrez abstract", source="entrez"),
        ],
    )
    orchestrator = PubtatorFirstOrchestrator(pubtator=pubtator, entrez=entrez)
    request = FetchInput.from_pmid_list(
        ["1", "2"],
        fields=frozenset({"authors"}),
        fields_per_source={"entrez": frozenset({"authors"})},
    )

    out = orchestrator.fetch(request, prefer=["pubtator3", "entrez"])

    assert [doc.pmid for doc in out] == ["1", "2"]
    assert [doc.title for doc in out] == ["P3 title 1", "P3 title"]
    assert [doc.abstract for doc in out] == ["P3 abstract 1", "P3 abstract"]
    assert out[0].metadata["pubmed_record"] == {"pmid": "1", "authors": ["A. Author"]}
    assert out[1].metadata.get("pubmed_record") is None
    assert "title" in pubtator.requests[0].fields_for("pubtator3")
    assert "abstract" in pubtator.requests[0].fields_for("pubtator3")
    assert entrez.requests[0].pmids == ("1", "2")


def test_entrez_metadata_request_also_merges_europe_pmc_metadata() -> None:
    @dataclass(slots=True)
    class _RecordingSource(_StubSource):
        requests: list[FetchInput] = field(default_factory=list)

        def fetch(self, request: FetchInput) -> list[Document]:
            self.requests.append(request)
            return _StubSource.fetch(self, request)

    pubtator = _RecordingSource(
        "pubtator3",
        documents=[_doc("1", title="PubTator title", abstract="PubTator abstract", source="pubtator3")],
    )
    entrez = _RecordingSource(
        "entrez",
        documents=[
            _doc("1", title="Entrez title", abstract="Entrez abstract", source="entrez",
                 metadata={"pubmed_record": {"pmid": "1", "authors": ["A. Author"]}})
        ],
    )
    europe_pmc = _RecordingSource(
        "europe_pmc",
        documents=[
            _doc(
                "1",
                title="Europe PMC title",
                abstract="Europe PMC abstract",
                source="europe_pmc",
                metadata={
                    "citation_count": 27,
                    "is_open_access": True,
                    "epmc_meta": {"citedByCount": 27, "title": "Europe PMC title"},
                },
            )
        ],
    )
    orchestrator = PubtatorFirstOrchestrator(
        pubtator=pubtator,
        entrez=entrez,
        europe_pmc=europe_pmc,
    )

    out = orchestrator.fetch(
        FetchInput.from_pmid_list(["1"], fields_per_source={"entrez": frozenset({"authors"})}),
        prefer=["pubtator3", "entrez"],
    )

    assert out[0].title == "PubTator title"
    assert out[0].abstract == "PubTator abstract"
    assert out[0].metadata["pubmed_record"]["authors"] == ["A. Author"]
    assert out[0].metadata["citation_count"] == 27
    assert out[0].metadata["epmc_meta"] == {"citedByCount": 27}
    assert out[0].metadata["origin_sources"] == ["pubtator3", "entrez", "europe_pmc"]


def test_pubtator_first_orchestrator_reports_fetch_progress() -> None:
    events = []
    pubtator = _StubSource(
        "pubtator3",
        documents=[_doc("1", title="Title", abstract="Abstract", source="pubtator3")],
    )
    entrez = _StubSource("entrez", documents=[_doc("1", source="entrez")])
    europe_pmc = _StubSource("europe_pmc", documents=[_doc("1", source="europe_pmc")])
    orchestrator = PubtatorFirstOrchestrator(
        pubtator=pubtator,
        entrez=entrez,
        europe_pmc=europe_pmc,
        progress=events.append,
    )

    orchestrator.fetch(FetchInput.from_pmid_list(["1"]), prefer=["pubtator3", "entrez"])

    assert [(event.source, event.event) for event in events] == [
        ("PubTator3 text", "start"),
        ("PubTator3 text", "done"),
        ("entrez metadata", "start"),
        ("entrez metadata", "done"),
        ("europe_pmc metadata", "start"),
        ("europe_pmc metadata", "done"),
    ]
    assert events[0].document_total == 1
    assert events[1].document_count == 1


def test_configured_enrichment_survives_entrez_field_filter() -> None:
    @dataclass(slots=True)
    class _EnrichedEntrezSource(_StubSource):
        enrichments: tuple[str, ...] = ("crossref",)

    pubtator = _StubSource(
        "pubtator3",
        documents=[_doc("1", title="PubTator title", source="pubtator3")],
    )
    entrez = _EnrichedEntrezSource(
        "entrez",
        documents=[
            _doc(
                "1",
                source="entrez",
                metadata={
                    "pubmed_record": {
                        "pmid": "1",
                        "authors": ["Ada Author"],
                        "elinks": {"crossref_references": [{"DOI": "10.1000/example"}]},
                    }
                },
            )
        ],
    )
    europe_pmc = _StubSource("europe_pmc")
    orchestrator = PubtatorFirstOrchestrator(pubtator, entrez, europe_pmc)

    (document,) = orchestrator.fetch(
        FetchInput.from_pmid_list(
            ["1"],
            fields_per_source={"entrez": frozenset({"authors"})},
        ),
        prefer=["pubtator3", "entrez"],
    )

    assert document.title == "PubTator title"
    assert document.metadata["pubmed_record"] == {
        "pmid": "1",
        "authors": ["Ada Author"],
        "elinks": {"crossref_references": [{"DOI": "10.1000/example"}]},
    }


def test_pubtator_first_skips_requested_pmids_without_text(caplog: pytest.LogCaptureFixture) -> None:
    pubtator = _StubSource(
        "pubtator3",
        documents=[_doc("1", title="", abstract="", source="pubtator3")],
    )
    entrez = _StubSource("entrez", documents=[_doc("2", title="Entrez title", source="entrez")])
    orchestrator = PubtatorFirstOrchestrator(pubtator=pubtator, entrez=entrez)

    out = orchestrator.fetch(
        FetchInput.from_pmid_list(["1", "2"]),
        prefer=["pubtator3", "entrez"],
    )

    assert out == []
    assert "1, 2" in caplog.text


def test_pubtator_first_splits_failed_batch_and_skips_only_unavailable_pmid(
    caplog: pytest.LogCaptureFixture,
) -> None:
    @dataclass(slots=True)
    class _FailOneBatchSource(_StubSource):
        requests: list[FetchInput] = field(default_factory=list)

        def fetch(self, request: FetchInput) -> list[Document]:
            self.requests.append(request)
            if "bad" in request.pmids:
                raise ValueError("PubTator3 rejected PMID")
            return [
                _doc(pmid, title=f"PubTator title {pmid}", source="pubtator3")
                for pmid in request.pmids
            ]

    pubtator = _FailOneBatchSource("pubtator3")
    orchestrator = PubtatorFirstOrchestrator(
        pubtator=pubtator,
        entrez=_StubSource("entrez"),
    )

    out = orchestrator.fetch(FetchInput.from_pmid_list(["1", "bad", "2"]))

    assert [document.pmid for document in out] == ["1", "2"]
    assert [request.pmids for request in pubtator.requests] == [
        ("1", "bad", "2"),
        ("1",),
        ("bad", "2"),
        ("bad",),
        ("2",),
    ]
    assert "Skipping PMID bad" in caplog.text


def test_pubtator_first_retries_transient_batch_error_without_splitting(monkeypatch) -> None:
    @dataclass(slots=True)
    class _TransientSource(_StubSource):
        attempts: int = 0

        def fetch(self, request: FetchInput) -> list[Document]:
            self.attempts += 1
            if self.attempts < 3:
                raise ValueError("PubTator3 request failed") from URLError("temporary outage")
            return [_doc(pmid, title="PubTator title", source="pubtator3") for pmid in request.pmids]

    monkeypatch.setattr("bio_annotation.fetch.orchestrator.time.sleep", lambda _delay: None)
    pubtator = _TransientSource("pubtator3")
    orchestrator = PubtatorFirstOrchestrator(pubtator=pubtator, entrez=_StubSource("entrez"))

    out = orchestrator.fetch(FetchInput.from_pmid_list(["1", "2"]))

    assert [document.pmid for document in out] == ["1", "2"]
    assert pubtator.attempts == 3


@pytest.mark.parametrize(
    ("status", "retry_after", "expected_delay"),
    [(408, None, 1.0), (429, "7", 7.0)],
)
def test_pubtator_first_retries_http_errors_and_respects_retry_after(
    monkeypatch,
    status: int,
    retry_after: str | None,
    expected_delay: float,
) -> None:
    @dataclass(slots=True)
    class _HttpErrorSource(_StubSource):
        attempts: int = 0

        def fetch(self, request: FetchInput) -> list[Document]:
            self.attempts += 1
            if self.attempts == 1:
                headers = Message()
                if retry_after is not None:
                    headers["Retry-After"] = retry_after
                error = HTTPError("https://pubtator3", status, "temporary", headers, None)
                raise ValueError("PubTator3 request failed") from error
            return [_doc(pmid, title="PubTator title", source="pubtator3") for pmid in request.pmids]

    delays: list[float] = []
    monkeypatch.setattr("bio_annotation.fetch.orchestrator.time.sleep", delays.append)
    pubtator = _HttpErrorSource("pubtator3")
    orchestrator = PubtatorFirstOrchestrator(pubtator=pubtator, entrez=_StubSource("entrez"))

    out = orchestrator.fetch(FetchInput.from_pmid_list(["1", "2"]))

    assert [document.pmid for document in out] == ["1", "2"]
    assert pubtator.attempts == 2
    assert delays == [expected_delay]


def test_pubtator_first_skips_batch_after_persistent_transient_error(monkeypatch) -> None:
    @dataclass(slots=True)
    class _UnavailableSource(_StubSource):
        attempts: int = 0

        def fetch(self, request: FetchInput) -> list[Document]:
            self.attempts += 1
            raise ValueError("PubTator3 request failed") from URLError("service unavailable")

    monkeypatch.setattr("bio_annotation.fetch.orchestrator.time.sleep", lambda _delay: None)
    pubtator = _UnavailableSource("pubtator3")
    orchestrator = PubtatorFirstOrchestrator(pubtator=pubtator, entrez=_StubSource("entrez"))

    out = orchestrator.fetch(FetchInput.from_pmid_list(["1", "2"]))

    assert out == []
    assert pubtator.attempts == 3


def test_pubtator_first_keeps_successful_http_batches_when_one_fails(monkeypatch, caplog) -> None:
    calls = []

    def open_batch(request, _timeout):
        parameters = request.data.decode() if request.data else urlsplit(request.full_url).query
        pmids = parse_qs(parameters)["pmids"][0].split(",")
        calls.append(pmids)
        if pmids == ["3", "4"]:
            raise HTTPError(request.full_url, 503, "Unavailable", None, None)
        return json.dumps({
            "documents": [
                {"id": pmid, "passages": [{"text": f"Title {pmid}", "infons": {"type": "title"}}]}
                for pmid in pmids
            ],
        }).encode()

    monkeypatch.setattr("bio_annotation.fetch.orchestrator.time.sleep", lambda _delay: None)
    client = PubTator3Client(opener=open_batch, get_batch_size=1, post_batch_size=2)
    orchestrator = PubtatorFirstOrchestrator(PubTator3Source(client=client), _StubSource("entrez"))

    documents = orchestrator.fetch(FetchInput.from_pmid_list(["1", "2", "3", "4", "5"]))

    assert [document.pmid for document in documents] == ["1", "2", "5"]
    assert calls == [["1", "2"], ["3", "4"], ["3", "4"], ["3", "4"], ["5"]]
    assert "skipping the batch (PMIDs: 3, 4)" in caplog.text


# E. Errors

def test_duplicate_source_names_raises() -> None:
    with pytest.raises(ValueError, match="Duplicate source names"):
        FetchOrchestrator(sources=[_StubSource("a"), _StubSource("a")])


def test_unknown_prefer_name_raises_source_not_found() -> None:
    orch = FetchOrchestrator(sources=[_StubSource("a")])
    with pytest.raises(SourceNotFoundError):
        orch.fetch(FetchInput.from_pmid("1"), prefer="nonexistent")


def test_wrong_kind_for_source_raises_unsupported() -> None:
    a = _StubSource("a", supported_inputs=frozenset({"pmid"}))
    orch = FetchOrchestrator(sources=[a])
    with pytest.raises(UnsupportedInputError):
        orch.fetch(FetchInput.from_pmcid("PMC1"), prefer="a")


def test_no_source_supports_kind_raises() -> None:
    a = _StubSource("a", supported_inputs=frozenset({"pmid"}))
    orch = FetchOrchestrator(sources=[a])
    with pytest.raises(UnsupportedInputError, match="No registered source"):
        orch.fetch(FetchInput.from_pmcid("PMC1"))


# F. unite_into

def test_unite_into_base_wins_on_non_empty_title() -> None:
    base = _doc("1", title="base title", source="a")
    extra = _doc("1", title="extra title", source="b")
    unite_into(base, extra)
    assert base.title == "base title"


def test_unite_into_fills_empty_fields_from_extra() -> None:
    base = _doc("1", title="", abstract="", year=None, source="a")
    extra = _doc("1", title="extra title", abstract="extra abstract", year="2024", source="b")
    unite_into(base, extra)
    assert base.title == "extra title"
    assert base.abstract == "extra abstract"
    assert base.year == "2024"


def test_unite_into_metadata_uses_setdefault() -> None:
    base = _doc("1", source="a", metadata={"shared_key": "from_base"})
    extra = _doc("1", source="b", metadata={"shared_key": "from_extra", "new_key": "added"})
    unite_into(base, extra)
    assert base.metadata["shared_key"] == "from_base"  # base wins
    assert base.metadata["new_key"] == "added"          # new key added


def test_unite_into_skips_origin_sources_metadata() -> None:
    base = _doc("1", source="a", metadata={})
    extra = _doc("1", source="b", metadata={"origin_sources": ["b"]})
    unite_into(base, extra)
    assert "origin_sources" not in base.metadata
