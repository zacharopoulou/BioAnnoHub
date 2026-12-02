from __future__ import annotations

from email.message import Message
import logging
from urllib.error import HTTPError
from urllib.parse import parse_qs
import xml.etree.ElementTree as ET

from bio_annotation.fetch.entrez import EntrezSource
from bio_annotation.fetch.input import FetchInput
from bio_annotation.io.readers import _fetch_semantic_scholar, fetch_pubmed_records
from bio_annotation.preprocessing.document_loader import load_documents_from_pmids
from bio_annotation.schemas.document import Document


def _article(pmid: str, title: str) -> ET.Element:
    article = ET.Element("PubmedArticle")
    citation = ET.SubElement(article, "MedlineCitation")
    ET.SubElement(citation, "PMID").text = pmid
    record = ET.SubElement(citation, "Article")
    ET.SubElement(record, "ArticleTitle").text = title
    journal = ET.SubElement(record, "Journal")
    issue = ET.SubElement(journal, "JournalIssue")
    ET.SubElement(issue, "PubDate")
    return article


def _batch_xml(*articles: ET.Element) -> bytes:
    root = ET.Element("PubmedArticleSet")
    root.extend(articles)
    return ET.tostring(root)


class _Response:
    def __init__(self, payload: bytes):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return self.payload


def test_fetch_pubmed_records_posts_ids_and_parses_each_record(monkeypatch) -> None:
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return _Response(
            _batch_xml(
                _article("38123456", "First title"),
                _article("38123457", "Second title"),
            )
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    records = fetch_pubmed_records(["38123456", "38123457", "38123456"])

    assert [record["pmid"] for record in records] == ["38123456", "38123457"]
    assert [record["title"] for record in records] == ["First title", "Second title"]
    request, timeout = requests[0]
    assert request.method == "POST"
    assert parse_qs(request.data.decode())["id"] == ["38123456,38123457"]
    assert timeout == 15


def test_fetch_pubmed_records_logs_enrichment_progress(monkeypatch, caplog) -> None:
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_args, **_kwargs: _Response(
            _batch_xml(
                _article("38123456", "First title"),
                _article("38123457", "Second title"),
            )
        ),
    )
    monkeypatch.setattr(
        "bio_annotation.io.readers._fetch_crossref",
        lambda _doi, *, timeout: {"crossref_references": []},
    )

    with caplog.at_level(logging.DEBUG, logger="bio_annotation.io.readers"):
        fetch_pubmed_records(["38123456", "38123457"], enrichments=["crossref"])

    messages = [record.getMessage() for record in caplog.records]
    assert any("PMID 38123456 (1/2): enrichment 1/1 crossref started" in m for m in messages)
    assert any("PMID 38123456 (1/2): enrichment 1/1 crossref finished" in m for m in messages)
    assert any("PMID 38123457 (2/2): enrichment 1/1 crossref started" in m for m in messages)
    assert any("PMID 38123457 (2/2): enrichment 1/1 crossref finished" in m for m in messages)
    assert any("Completed enrichments for 1/2 PMID(s)" in m for m in messages)
    assert any("Completed enrichments for 2/2 PMID(s)" in m for m in messages)


def test_pmid_loading_batches_europe_pmc_metadata_and_keeps_successful_links(monkeypatch) -> None:
    pmids = ["38123456", "38123457"]
    metadata_batches = []
    link_requests = []

    def fetch_metadata(_self, batch, **_kwargs):
        metadata_batches.append(tuple(batch))
        return {"resultList": {"result": [{"pmid": pmid, "citedByCount": 7} for pmid in batch]}}

    def fetch_links(url, **_kwargs):
        link_requests.append(url)
        if url.endswith("/references"):
            return {"referenceList": {"reference": [{"id": "REF-1"}]}}
        if url.endswith("/citations"):
            raise TimeoutError("citations endpoint")
        raise AssertionError(f"Unexpected per-PMID request: {url}")

    monkeypatch.setattr(
        "bio_annotation.fetch.pubtator3.PubTator3Source.fetch",
        lambda _self, request: [
            Document(f"PMID:{pmid}", pmid=pmid, title="Title", source="pubtator3")
            for pmid in request.pmids
        ],
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_args, **_kwargs: _Response(_batch_xml(*(_article(pmid, "Title") for pmid in pmids))),
    )
    monkeypatch.setattr("bio_annotation.clients.europe_pmc.EuropePmcClient.fetch_by_pmids", fetch_metadata)
    monkeypatch.setattr("bio_annotation.io.readers._fetch_json", fetch_links)

    documents = load_documents_from_pmids(pmids, enrichment_sources=["europe_pmc"])

    assert metadata_batches == [tuple(pmids)]
    assert [url.rsplit("/", 1)[-1] for url in link_requests] == ["references", "citations"] * 2
    assert [document.pmid for document in documents] == pmids
    for document in documents:
        assert document.metadata["epmc_meta"]["citedByCount"] == 7
        assert document.metadata["pubmed_record"]["elinks"] == {"epmc_references": [{"id": "REF-1"}]}


class _FakeBatchClient:
    def __init__(self, fail_batch=None, fail_forever=False, omit_pmid=None):
        self.calls: list[list[str]] = []
        self.fail_batch = fail_batch
        self.fail_forever = fail_forever
        self.omit_pmid = omit_pmid

    def fetch_pubmed_many(self, pmids, *, enrichments=None):
        batch = list(pmids)
        self.calls.append(batch)
        if self.fail_batch is not None and batch == self.fail_batch:
            if self.fail_forever or self.calls.count(batch) == 1:
                headers = Message()
                headers["Retry-After"] = "0"
                raise HTTPError("https://eutils.ncbi.nlm.nih.gov", 429, "rate limited", headers, None)
        if "bad" in batch:
            raise ValueError("response did not contain a valid record for every PMID")
        return [
            {"pmid": pmid, "title": f"Title {pmid}", "authors": []}
            for pmid in batch
            if pmid != self.omit_pmid or len(batch) == 1
        ]


def test_entrez_source_splits_bad_batch_and_keeps_good_pmids() -> None:
    client = _FakeBatchClient()
    source = EntrezSource(client=client)

    documents = source.fetch(FetchInput.from_pmid_list(["good-1", "bad", "good-2"]))

    assert [document.pmid for document in documents] == ["good-1", "good-2"]
    assert client.calls[0] == ["good-1", "bad", "good-2"]
    assert [len(batch) for batch in client.calls[1:]] == [1, 2, 1, 1]


def test_entrez_source_enriches_valid_record_once_after_split(monkeypatch) -> None:
    requested_batches = []
    enriched_pmids = []
    valid_article = _article("38123456", "Valid title")
    malformed_article = ET.Element("PubmedArticle")
    articles = {"38123456": valid_article, "38123457": malformed_article}

    def fake_urlopen(request, timeout):
        pmids = parse_qs(request.data.decode())["id"][0].split(",")
        requested_batches.append(pmids)
        return _Response(_batch_xml(*(articles[pmid] for pmid in pmids)))

    def fake_fetch_elinks(pmid, *, timeout):
        enriched_pmids.append(pmid)
        return {"related_pmids": []}

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("bio_annotation.io.readers._fetch_elinks", fake_fetch_elinks)
    monkeypatch.setattr("bio_annotation.fetch.entrez.time.sleep", lambda _delay: None)

    source = EntrezSource(enrichments=("elinks",))
    (document,) = source.fetch(FetchInput.from_pmid_list(["38123456", "38123457"]))

    assert requested_batches == [["38123456", "38123457"], ["38123456"], ["38123457"]]
    assert enriched_pmids == ["38123456"]
    assert document.pmid == "38123456"
    assert document.metadata["pubmed_record"]["elinks"] == {"related_pmids": []}


def test_entrez_source_retries_only_pmids_omitted_from_response() -> None:
    client = _FakeBatchClient(omit_pmid="2")
    source = EntrezSource(client=client)

    documents = source.fetch(FetchInput.from_pmid_list(["1", "2", "3"]))

    assert [document.pmid for document in documents] == ["1", "3", "2"]
    assert client.calls == [["1", "2", "3"], ["2"]]


def test_entrez_source_stops_when_singleton_response_has_wrong_pmid() -> None:
    class _MismatchedClient:
        calls = 0

        def fetch_pubmed_many(self, pmids, *, enrichments=None):
            self.calls += 1
            return [{"pmid": "999", "title": "Different article"}]

    client = _MismatchedClient()
    documents = EntrezSource(client=client).fetch(FetchInput.from_pmid("1"))

    assert documents == []
    assert client.calls == 1


def test_entrez_source_splits_response_with_no_matching_pmids(monkeypatch) -> None:
    class _MismatchedBatchClient:
        def __init__(self):
            self.calls = []

        def fetch_pubmed_many(self, pmids, *, enrichments=None):
            self.calls.append(pmids)
            if len(pmids) > 1:
                assert self.calls == [["1", "2"]], "retry repeated the same batch"
                return [{"pmid": "999"}]
            return [{"pmid": pmids[0]}]

    monkeypatch.setattr("bio_annotation.fetch.entrez.time.sleep", lambda _delay: None)
    client = _MismatchedBatchClient()
    documents = EntrezSource(client=client).fetch(FetchInput.from_pmid_list(["1", "2"]))

    assert [document.pmid for document in documents] == ["1", "2"]
    assert client.calls == [["1", "2"], ["1"], ["2"]]


def test_semantic_scholar_accepts_null_reference_data(monkeypatch) -> None:
    responses = iter(
        [
            {"paperId": "paper-1"},
            {"data": None},
            {"data": [{"citingPaper": {"paperId": "citing-1"}}]},
        ]
    )
    monkeypatch.setattr(
        "bio_annotation.io.readers._fetch_json",
        lambda *_args, **_kwargs: next(responses),
    )

    result = _fetch_semantic_scholar("1", timeout=1)

    assert result == {
        "s2_paper": {"paperId": "paper-1"},
        "s2_references": [],
        "s2_citations": [{"paperId": "citing-1"}],
    }


def test_entrez_source_retries_429_then_returns_metadata(monkeypatch) -> None:
    monkeypatch.setattr("bio_annotation.fetch.entrez.time.sleep", lambda _delay: None)
    client = _FakeBatchClient(fail_batch=["38123456"])
    source = EntrezSource(client=client)

    documents = source.fetch(FetchInput.from_pmid("38123456"))

    assert [document.pmid for document in documents] == ["38123456"]
    assert len(client.calls) == 2


def test_entrez_source_keeps_prior_batch_when_later_batch_is_rate_limited(monkeypatch) -> None:
    monkeypatch.setattr("bio_annotation.fetch.entrez.time.sleep", lambda _delay: None)
    pmids = [str(index) for index in range(101)]
    client = _FakeBatchClient(fail_batch=pmids[100:], fail_forever=True)
    source = EntrezSource(client=client)

    documents = source.fetch(FetchInput.from_pmid_list(pmids))

    assert len(documents) == 100
    assert [document.pmid for document in documents] == pmids[:100]
    assert [len(batch) for batch in client.calls] == [100, 1, 1, 1, 1]


def test_entrez_source_keeps_configured_enrichment_when_fields_are_filtered() -> None:
    class _EnrichmentClient:
        def fetch_pubmed_many(self, pmids, *, enrichments=None):
            assert enrichments == ["crossref"]
            return [
                {
                    "pmid": pmid,
                    "authors": [{"name": "Ada Author"}],
                    "elinks": {"crossref_references": [{"DOI": "10.1000/example"}]},
                }
                for pmid in pmids
            ]

    source = EntrezSource(client=_EnrichmentClient(), enrichments=("crossref",))
    request = FetchInput.from_pmid(
        "1",
        fields_per_source={"entrez": frozenset({"authors"})},
    )

    (document,) = source.fetch(request)

    assert document.metadata["pubmed_record"]["authors"] == [{"name": "Ada Author"}]
    assert document.metadata["pubmed_record"]["elinks"] == {
        "crossref_references": [{"DOI": "10.1000/example"}]
    }
