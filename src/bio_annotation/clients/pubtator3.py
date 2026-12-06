from __future__ import annotations

import json
import socket
from dataclasses import dataclass
from typing import Any, Callable, Iterable
from urllib import error, parse, request


PUBTATOR3_API_BASE_URL = "https://www.ncbi.nlm.nih.gov/research/pubtator3-api"
DEFAULT_EXPORT_FORMAT = "biocjson"
DEFAULT_GET_BATCH_SIZE = 100
DEFAULT_POST_BATCH_SIZE = 1000

RequestOpener = Callable[[request.Request, int], bytes]


def _default_open(http_request: request.Request, timeout: int) -> bytes:
    with request.urlopen(http_request, timeout=timeout) as response:
        return response.read()


def _clean_identifiers(identifiers: Iterable[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for identifier in identifiers:
        text = str(identifier).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
    return cleaned


def _chunked(values: list[str], size: int) -> list[list[str]]:
    if size < 1:
        raise ValueError("Batch size must be at least 1.")
    return [values[index : index + size] for index in range(0, len(values), size)]


def _merge_biocjson_payloads(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    documents: list[Any] = []
    for payload in payloads:
        documents.extend(_extract_bioc_documents(payload))
    return {"documents": documents}


def _extract_bioc_documents(payload: dict[str, Any]) -> list[Any]:
    if "documents" in payload and isinstance(payload["documents"], list):
        return list(payload["documents"])
    if "PubTator3" in payload and isinstance(payload["PubTator3"], list):
        return list(payload["PubTator3"])
    return []


@dataclass(slots=True)
class PubTator3Client:
    base_url: str = PUBTATOR3_API_BASE_URL
    timeout: int = 60
    opener: RequestOpener = _default_open
    get_batch_size: int = DEFAULT_GET_BATCH_SIZE
    post_batch_size: int = DEFAULT_POST_BATCH_SIZE

    def publication_batches(self, identifiers: Iterable[str]) -> list[list[str]]:
        """Group identifiers so each batch fits one export request."""
        cleaned = _clean_identifiers(identifiers)
        if not cleaned:
            return []
        if len(cleaned) <= self.get_batch_size:
            return [cleaned]
        return _chunked(cleaned, self.post_batch_size)

    def fetch_publications_by_pmids(
        self,
        pmids: Iterable[str],
        *,
        format: str = DEFAULT_EXPORT_FORMAT,
        concepts: Iterable[str] | None = None,
        full: bool = False,
    ) -> Any:
        if full and format == "pubtator":
            raise ValueError("PubTator3 full-text export is only available in biocxml or biocjson formats.")
        return self._fetch_publications("pmids", pmids, format=format, concepts=concepts, full=full)

    def fetch_publications_by_pmcids(
        self,
        pmcids: Iterable[str],
        *,
        format: str = DEFAULT_EXPORT_FORMAT,
        concepts: Iterable[str] | None = None,
        full: bool = False,
    ) -> Any:
        if format not in {"biocxml", "biocjson"}:
            raise ValueError("PubTator3 PMCID export only supports biocxml or biocjson formats.")
        return self._fetch_publications("pmcids", pmcids, format=format, concepts=concepts, full=full)

    def _fetch_publications(
        self,
        identifier_type: str,
        identifiers: Iterable[str],
        *,
        format: str,
        concepts: Iterable[str] | None,
        full: bool = False,
    ) -> Any:
        batches = self.publication_batches(identifiers)
        if not batches:
            return {"documents": []} if format == "biocjson" else ""

        cleaned_concepts = _clean_identifiers(concepts or [])
        if format == "biocjson" and cleaned_concepts:
            raise ValueError("PubTator3 concepts filtering is not supported with biocjson export.")

        payloads = [
            self._fetch_export_batch(identifier_type, batch, format=format, concepts=cleaned_concepts, full=full)
            for batch in batches
        ]

        if format == "biocjson":
            return _merge_biocjson_payloads(payloads)
        return "\n".join(str(payload).strip() for payload in payloads if str(payload).strip())

    def _fetch_export_batch(
        self,
        identifier_type: str,
        identifiers: list[str],
        *,
        format: str,
        concepts: list[str],
        full: bool = False,
    ) -> Any:
        endpoint = f"{self.base_url.rstrip('/')}/publications/export/{format}"
        params: dict[str, str] = {identifier_type: ",".join(identifiers)}
        if concepts:
            params["concepts"] = ",".join(concepts)
        if full:
            params["full"] = "true"

        if len(identifiers) <= self.get_batch_size:
            url = f"{endpoint}?{parse.urlencode(params)}"
            http_request = request.Request(url, method="GET")
        else:
            body = parse.urlencode(params).encode("utf-8")
            http_request = request.Request(
                endpoint,
                data=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )

        if format == "biocjson":
            return self._send_json(http_request)
        return self._send_text(http_request)

    def _send_json(self, http_request: request.Request) -> dict[str, Any]:
        try:
            return json.loads(self.opener(http_request, self.timeout).decode("utf-8"))
        except (error.URLError, TimeoutError, socket.timeout, json.JSONDecodeError) as exc:
            raise ValueError(f"PubTator3 request failed: {exc}") from exc

    def _send_text(self, http_request: request.Request) -> str:
        try:
            return self.opener(http_request, self.timeout).decode("utf-8")
        except (error.URLError, TimeoutError, socket.timeout) as exc:
            raise ValueError(f"PubTator3 request failed: {exc}") from exc
