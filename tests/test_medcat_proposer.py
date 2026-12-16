from __future__ import annotations

import io
import json
from urllib import error

import pytest

from bio_annotation.entity_proposal import medcat_proposer
from bio_annotation.entity_proposal.medcat_proposer import (
    MedCATServiceError,
    _extract_records,
    _normalize_medcat_process_url,
    annotate_with_medcat,
    call_medcat,
    check_medcat_service,
    parse_medcat_response,
)
from bio_annotation.schemas.document import Document


def test_normalize_medcat_process_url_appends_api_process() -> None:
    assert _normalize_medcat_process_url("http://127.0.0.1:5555") == "http://127.0.0.1:5555/api/process"
    assert _normalize_medcat_process_url("http://127.0.0.1:5555/") == "http://127.0.0.1:5555/api/process"
    assert (
        _normalize_medcat_process_url("http://127.0.0.1:5555/api/process")
        == "http://127.0.0.1:5555/api/process"
    )


def test_extract_records_medcat_annotations_entities_wrapper() -> None:
    payload = {
        "result": {
            "annotations": {
                "entities": {
                    "0": {
                        "cui": "C001",
                        "source_value": "glioblastoma",
                        "start": 10,
                        "end": 22,
                        "pretty_name": "Glioblastoma",
                    }
                },
                "tokens": [],
            },
            "success": True,
        }
    }
    records = _extract_records(payload)
    assert len(records) == 1
    assert records[0]["source_value"] == "glioblastoma"


def test_parse_medcat_response_nested_entities() -> None:
    doc = Document(
        document_id="PMID:1",
        pmid="1",
        title="T",
        abstract="x" * 30,
        source="pubmed",
    )
    payload = {
        "result": {
            "annotations": {
                "entities": {
                    "0": {
                        "cui": "C0023418",
                        "type_ids": ["T191"],
                        "types": ["Neoplastic Process"],
                        "source_value": "glioma",
                        "start": 5,
                        "end": 11,
                    }
                },
                "tokens": [],
            }
        }
    }
    anns = parse_medcat_response(doc, payload)
    assert len(anns) == 1
    assert anns[0].span_text == "glioma"
    assert anns[0].canonical_id == "C0023418"


def test_parse_medcat_response_min_acc_filters_weak_spans() -> None:
    doc = Document(
        document_id="PMID:1",
        pmid="1",
        title="Test",
        abstract="alpha beta gamma",
        source="pubmed",
    )
    payload = {
        "result": {
            "annotations": {
                "entities": {
                    "0": {
                        "cui": "C1",
                        "source_value": "alpha",
                        "acc": 0.2,
                        "start": 0,
                        "end": 5,
                    },
                    "1": {
                        "cui": "C2",
                        "source_value": "beta",
                        "acc": 0.85,
                        "start": 6,
                        "end": 10,
                    },
                },
                "tokens": [],
            }
        }
    }
    anns = parse_medcat_response(doc, payload, min_acc=0.5)
    assert len(anns) == 1
    assert anns[0].span_text == "beta"


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _http_error(url: str, code: int, body: bytes = b"") -> error.HTTPError:
    return error.HTTPError(url, code, "error", hdrs=None, fp=io.BytesIO(body))


def _document() -> Document:
    return Document(document_id="doc-1", title="Diabetes", abstract="Treated with metformin.")


def _patch_urlopen(monkeypatch, handler) -> list[str]:
    urls: list[str] = []

    def fake_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else req
        urls.append(url)
        return handler(url)

    monkeypatch.setattr(medcat_proposer.request, "urlopen", fake_urlopen)
    return urls


def _raise(exc: Exception):
    def handler(url: str):
        raise exc

    return handler


def test_call_medcat_no_service_is_a_fatal_error(monkeypatch) -> None:
    _patch_urlopen(monkeypatch, _raise(error.URLError(ConnectionRefusedError(10061, "refused"))))

    with pytest.raises(MedCATServiceError) as caught:
        call_medcat(_document(), endpoint="http://127.0.0.1:5555")

    assert caught.value.fatal
    assert "No MedCAT service at http://127.0.0.1:5555" in str(caught.value)
    assert "docker compose -f tools/medcat/docker-compose.yml up -d" in str(caught.value)


def test_call_medcat_http_503_means_model_not_ready(monkeypatch) -> None:
    _patch_urlopen(monkeypatch, lambda url: (_ for _ in ()).throw(_http_error(url, 503, b'{"status": "DOWN"}')))

    with pytest.raises(MedCATServiceError) as caught:
        call_medcat(_document(), endpoint="http://127.0.0.1:5555")

    assert caught.value.fatal and caught.value.status == 503
    assert "model is not ready (HTTP 503)" in str(caught.value)


def test_call_medcat_timeout_is_not_fatal(monkeypatch) -> None:
    _patch_urlopen(monkeypatch, _raise(TimeoutError("timed out")))

    with pytest.raises(MedCATServiceError) as caught:
        call_medcat(_document(), endpoint="http://127.0.0.1:5555", timeout=5)

    assert not caught.value.fatal
    assert "did not answer within 5s" in str(caught.value)


def test_call_medcat_reports_errors_inside_a_200_response(monkeypatch) -> None:
    body = json.dumps({"result": {"success": False, "errors": ["Text too long"]}}).encode()
    _patch_urlopen(monkeypatch, lambda url: _FakeResponse(body))

    with pytest.raises(MedCATServiceError, match="could not process the document: Text too long"):
        call_medcat(_document(), endpoint="http://127.0.0.1:5555")


def test_call_medcat_rejects_non_json(monkeypatch) -> None:
    _patch_urlopen(monkeypatch, lambda url: _FakeResponse(b"<html>Some other server</html>"))

    with pytest.raises(MedCATServiceError, match="did not return JSON"):
        call_medcat(_document(), endpoint="http://127.0.0.1:5555")


def test_call_medcat_returns_entities_from_a_real_shaped_response(monkeypatch) -> None:
    body = json.dumps(
        {
            "medcat_info": {"service_model": "umls_sm_v2"},
            "result": {
                "text": "Treated with metformin.",
                "annotations": [
                    {"0": {"cui": "C0025598", "type_ids": ["T109"], "source_value": "metformin",
                           "pretty_name": "Metformin", "start": 13, "end": 22, "acc": 1.0}}
                ],
                "success": True,
            },
        }
    ).encode()
    _patch_urlopen(monkeypatch, lambda url: _FakeResponse(body))

    annotations = annotate_with_medcat(_document(), endpoint="http://127.0.0.1:5555")

    assert [(a.span_text, a.canonical_id, a.entity_type) for a in annotations] == [("metformin", "C0025598", "t109")]


def test_check_medcat_service_waits_for_ready_then_returns_info(monkeypatch) -> None:
    info = {"service_model": "umls_sm_v2", "service_version": "2.4.0"}
    urls = _patch_urlopen(
        monkeypatch,
        lambda url: _FakeResponse(json.dumps(info if url.endswith("/api/info") else {"status": "UP"}).encode()),
    )

    assert check_medcat_service("http://127.0.0.1:5555/api/process") == info
    assert urls == ["http://127.0.0.1:5555/api/health/ready", "http://127.0.0.1:5555/api/info"]


def test_check_medcat_service_falls_back_to_info_on_older_services(monkeypatch) -> None:
    def handler(url: str):
        if url.endswith("/api/health/ready"):
            raise _http_error(url, 404)
        return _FakeResponse(b'{"service_model": "MedMen"}')

    _patch_urlopen(monkeypatch, handler)

    assert check_medcat_service("http://127.0.0.1:5555") == {"service_model": "MedMen"}


def test_check_medcat_service_still_loading_is_fatal(monkeypatch) -> None:
    _patch_urlopen(monkeypatch, _raise(TimeoutError("timed out")))

    with pytest.raises(MedCATServiceError) as caught:
        check_medcat_service("http://127.0.0.1:5555", startup_timeout=2)

    assert caught.value.fatal
    assert "did not finish loading its model within 2s" in str(caught.value)
    assert "convert_pack.py" in str(caught.value)
