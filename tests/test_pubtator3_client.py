from __future__ import annotations

from urllib import parse

from bio_annotation.clients.pubtator3 import PubTator3Client


def test_pubtator3_client_uses_get_for_small_pmid_batches() -> None:
    requests: list[tuple[str, str | None]] = []

    def fake_open(http_request, timeout: int) -> bytes:
        requests.append((http_request.get_method(), http_request.full_url))
        return b'{"documents":[{"id":"123"}]}'

    client = PubTator3Client(opener=fake_open, get_batch_size=100, post_batch_size=1000)
    payload = client.fetch_publications_by_pmids(["123"], format="biocjson")

    assert payload == {"documents": [{"id": "123"}]}
    assert requests == [
        (
            "GET",
            "https://www.ncbi.nlm.nih.gov/research/pubtator3-api/publications/export/biocjson?pmids=123",
        )
    ]


def test_pubtator3_client_requests_full_text_when_enabled() -> None:
    requests: list[str] = []

    def fake_open(http_request, timeout: int) -> bytes:
        requests.append(http_request.full_url)
        return b'{"documents":[]}'

    client = PubTator3Client(opener=fake_open)
    client.fetch_publications_by_pmids(["123"], full=True)

    assert requests == [
        "https://www.ncbi.nlm.nih.gov/research/pubtator3-api/publications/export/biocjson?pmids=123&full=true"
    ]


def test_pubtator3_client_uses_post_and_merges_large_batches() -> None:
    requests: list[tuple[str, bytes | None, str | None]] = []

    def fake_open(http_request, timeout: int) -> bytes:
        requests.append((http_request.get_method(), http_request.data, http_request.full_url))
        if http_request.data:
            query = parse.parse_qs(http_request.data.decode("utf-8"))
        else:
            query = parse.parse_qs(parse.urlparse(http_request.full_url).query)
        identifiers = query["pmids"][0].split(",")
        return ('{"documents":[' + ",".join(f'{{"id":"{identifier}"}}' for identifier in identifiers) + "]}").encode("utf-8")

    client = PubTator3Client(opener=fake_open, get_batch_size=2, post_batch_size=3)
    payload = client.fetch_publications_by_pmids(["1", "2", "3", "4"], format="biocjson")

    assert payload == {"documents": [{"id": "1"}, {"id": "2"}, {"id": "3"}, {"id": "4"}]}
    assert requests == [
        ("POST", b"pmids=1%2C2%2C3", "https://www.ncbi.nlm.nih.gov/research/pubtator3-api/publications/export/biocjson"),
        ("GET", None, "https://www.ncbi.nlm.nih.gov/research/pubtator3-api/publications/export/biocjson?pmids=4"),
    ]
