from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Callable
from urllib import error, parse, request

from bio_annotation.entity_proposal._shared import make_annotation, pick_first
from bio_annotation.schemas.document import Document
from bio_annotation.schemas.entity import Annotation

logger = logging.getLogger(__name__)

# Default: the local service from tools/medcat (MEDCAT_API_URL or endpoint override it).
DEFAULT_MEDCAT_API_URL = "http://localhost:5555"


def _normalize_medcat_process_url(url: str) -> str:
    """CogStack MedCATservice expects POST ``/api/process``. Users often set only host:port."""

    raw = (url or "").strip()
    if not raw:
        return raw
    if raw.rstrip("/").lower().endswith("/api/process"):
        return raw.rstrip("/")
    parsed = parse.urlparse(raw)
    if not parsed.scheme or not parsed.netloc:
        return raw
    if parsed.path.rstrip("/").endswith("/api/process"):
        return raw.rstrip("/")
    return parse.urljoin(raw.rstrip("/") + "/", "api/process")


def _medcat_min_acc_threshold(explicit: float | None) -> float | None:
    """Optional 0..1 cutoff on MedCAT ``acc`` / ``context_similarity`` (see env ``MEDCAT_MIN_ACC``)."""

    if explicit is not None:
        return explicit if explicit > 0.0 else None
    raw = os.getenv("MEDCAT_MIN_ACC", "").strip()
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    return v if v > 0.0 else None


def _first_nonempty_str_list(value: Any) -> str | None:
    if not isinstance(value, list) or not value:
        return None
    first = value[0]
    if first is None:
        return None
    text = str(first).strip()
    return text or None


def _looks_like_entity_record(item: dict[str, Any]) -> bool:
    if not item:
        return False
    return bool(
        item.get("cui")
        or item.get("pretty_name")
        or item.get("source_value")
        or item.get("value")
        or item.get("mention")
    )


def _flatten_annotation_value(raw: Any) -> list[dict[str, Any]]:
    """Normalize MedCAT / MedCATservice annotation containers to flat entity dicts."""

    if raw is None:
        return []
    if isinstance(raw, list):
        out: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            vals = [v for v in item.values() if isinstance(v, dict)]
            if (
                vals
                and len(vals) == len(item)
                and any(_looks_like_entity_record(v) for v in vals)
            ):
                out.extend(vals)
            else:
                out.append(item)
        return [x for x in out if _looks_like_entity_record(x)]
    if isinstance(raw, dict):
        nested_ent = raw.get("entities")
        if isinstance(nested_ent, dict) and nested_ent:
            inner = _flatten_annotation_value(nested_ent)
            if inner:
                return inner
        vals = [v for v in raw.values() if isinstance(v, dict)]
        if vals and len(vals) == len(raw) and any(_looks_like_entity_record(v) for v in vals):
            return vals
        if _looks_like_entity_record(raw):
            return [raw]
    return []


def _extract_records(payload: Any) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict) and _looks_like_entity_record(item)]

    if not isinstance(payload, dict):
        return []

    result = payload.get("result")
    if isinstance(result, dict):
        ann = result.get("annotations")
        if isinstance(ann, dict):
            nested = ann.get("entities")
            if isinstance(nested, dict) and nested:
                records = _flatten_annotation_value(nested)
                if records:
                    return records
        for key in ("annotations", "entities"):
            records = _flatten_annotation_value(result.get(key))
            if records:
                return records

    for key in ("entities", "annotations", "results", "denotations"):
        records = _flatten_annotation_value(payload.get(key))
        if records:
            return records

    if _looks_like_entity_record(payload):
        return [payload]
    return []


def parse_medcat_response(
    document: Document,
    payload: Any,
    *,
    min_acc: float | None = None,
) -> list[Annotation]:
    """Parse MedCATservice JSON. Set ``min_acc`` or ``MEDCAT_MIN_ACC`` to drop low-confidence spans."""

    threshold = _medcat_min_acc_threshold(min_acc)
    annotations: list[Annotation] = []
    for record in _extract_records(payload):
        mention = pick_first(
            record.get("value"),
            record.get("source_value"),
            record.get("detected_name"),
            record.get("mention"),
            record.get("text"),
            record.get("pretty_name"),
        )
        if not mention:
            continue
        raw_conf = pick_first(
            record.get("acc"),
            record.get("context_similarity"),
            record.get("confidence"),
            record.get("score"),
        )
        if threshold is not None:
            try:
                conf_f = float(raw_conf) if raw_conf is not None else None
            except (TypeError, ValueError):
                conf_f = None
            if conf_f is None or conf_f < threshold:
                continue

        annotations.append(
            make_annotation(
                document=document,
                source="medcat",
                span_text=mention,
                entity_type=pick_first(
                    record.get("type"),
                    record.get("entity_type"),
                    record.get("tui"),
                    record.get("semantic_type"),
                    _first_nonempty_str_list(record.get("type_ids")),
                    _first_nonempty_str_list(record.get("types")),
                    "concept",
                ),
                start=pick_first(
                    record.get("start"),
                    record.get("start_char"),
                    record.get("begin"),
                ),
                end=pick_first(
                    record.get("end"),
                    record.get("end_char"),
                ),
                canonical_id=pick_first(
                    record.get("cui"),
                    record.get("id"),
                    record.get("concept_id"),
                ),
                canonical_name=pick_first(
                    record.get("pretty_name"),
                    record.get("name"),
                    record.get("preferred_name"),
                ),
                normalization_score=raw_conf,
            )
        )
    return annotations


def _summarize_response_body(body: str, limit: int = 120) -> str:
    text = " ".join(re.sub(r"<[^>]+>", " ", body).split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


# Seconds per document, and seconds to wait for the model pack to load.
DEFAULT_MEDCAT_TIMEOUT = 120
DEFAULT_MEDCAT_STARTUP_TIMEOUT = 600

_START_HINT = (
    "Start it with: docker compose -f tools/medcat/docker-compose.yml up -d "
    "(see tools/medcat/MEDCAT.md), or set MEDCAT_API_URL / annotators.medcat.endpoint."
)
_LOGS_HINT = "Check its logs: docker compose -f tools/medcat/docker-compose.yml logs medcat"


class MedCATServiceError(RuntimeError):
    """MedCAT could not annotate. ``fatal`` errors (no service, model not ready, wrong URL)
    would fail every document, so the run skips MedCAT after one."""

    def __init__(self, message: str, *, fatal: bool = False, status: int | None = None) -> None:
        super().__init__(message)
        self.fatal = fatal
        self.status = status


def _service_base_url(url: str) -> str:
    """Service root for an endpoint given as host:port or as the full /api/process URL."""

    base = (url or "").strip().rstrip("/")
    if base.lower().endswith("/api/process"):
        base = base[: -len("/api/process")]
    return base


def _request_json(
    http_request: request.Request | str,
    *,
    timeout: float,
    timeout_message: str,
) -> Any:
    """Send a request to MedCATservice and decode its JSON, raising MedCATServiceError on any failure."""

    url = http_request.full_url if isinstance(http_request, request.Request) else http_request
    base = _service_base_url(url.split("/api/", 1)[0])
    try:
        with request.urlopen(http_request, timeout=timeout) as response:
            body = response.read()
    except error.HTTPError as exc:
        try:
            detail = _summarize_response_body(exc.read(4096).decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            detail = ""
        detail = f" - {detail}" if detail else ""
        if exc.code == 503:
            raise MedCATServiceError(
                f"MedCAT service at {base} is running but its model is not ready (HTTP 503){detail}. {_LOGS_HINT}",
                fatal=True,
                status=exc.code,
            ) from None
        raise MedCATServiceError(
            f"MedCAT returned HTTP {exc.code} {exc.reason} for {url}{detail}",
            fatal=exc.code == 404,
            status=exc.code,
        ) from None
    except TimeoutError:
        raise MedCATServiceError(timeout_message) from None
    except error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise MedCATServiceError(timeout_message) from None
        # The OS message is localised (e.g. Greek on Windows), so name the common case in English.
        reason = "connection refused" if isinstance(exc.reason, ConnectionRefusedError) else exc.reason
        raise MedCATServiceError(
            f"No MedCAT service at {base} ({reason}). {_START_HINT}", fatal=True
        ) from None
    except OSError as exc:
        raise MedCATServiceError(f"Connection to MedCAT at {base} failed: {exc}. {_START_HINT}", fatal=True) from None
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        excerpt = _summarize_response_body(body[:4096].decode("utf-8", errors="replace"))
        raise MedCATServiceError(f"{url} did not return JSON; is it a MedCAT service? Got: {excerpt}") from None


def call_medcat(document: Document, endpoint: str | None = None, timeout: float = DEFAULT_MEDCAT_TIMEOUT) -> Any:
    """POST one document to MedCATservice and return its JSON; raises MedCATServiceError on failure."""

    target = _normalize_medcat_process_url(endpoint or os.getenv("MEDCAT_API_URL") or DEFAULT_MEDCAT_API_URL)
    text = document.get_text()
    # CogStack MedCATservice POST /api/process uses {"content": {"text": ...}}; we also send top-level "text".
    body: dict[str, Any] = {
        "text": text,
        "content": {"text": text},
    }
    http_request = request.Request(
        target,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "BioAnnoHub/medcat-client"},
        method="POST",
    )
    payload = _request_json(
        http_request,
        timeout=timeout,
        timeout_message=(
            f"MedCAT did not answer within {timeout:g}s at {target}. It may be busy or reloading its "
            "model, or the document is very long; raise annotators.medcat.timeout if needed."
        ),
    )
    # MedCATservice reports processing errors inside a 200 response.
    result = payload.get("result") if isinstance(payload, dict) else None
    if isinstance(result, dict) and result.get("success") is False:
        errors = [str(item) for item in result.get("errors") or [] if item]
        raise MedCATServiceError(
            "MedCAT could not process the document: " + ("; ".join(errors) or "no error message given")
        )
    return payload


def check_medcat_service(
    endpoint: str | None = None,
    *,
    startup_timeout: float = DEFAULT_MEDCAT_STARTUP_TIMEOUT,
) -> dict[str, Any]:
    """Wait until the service has loaded its model; return its /api/info (model name, version).

    /api/health/ready blocks while the model loads; older services lack it and use /api/info only.
    """

    base = _service_base_url(endpoint or os.getenv("MEDCAT_API_URL") or DEFAULT_MEDCAT_API_URL)
    try:
        _request_json(
            base + "/api/health/ready",
            timeout=startup_timeout,
            timeout_message=(
                f"MedCAT at {base} did not finish loading its model within {startup_timeout:g}s. "
                "'docker compose -f tools/medcat/docker-compose.yml ps' shows 'healthy' once it is ready. "
                "A MedCAT v1 pack can take up to an hour to load: convert it once with "
                "tools/medcat/convert_pack.py, or raise annotators.medcat.startup_timeout."
            ),
        )
    except MedCATServiceError as exc:
        if exc.status != 404:
            exc.fatal = True
            raise
    info = _request_json(
        base + "/api/info",
        timeout=60,
        timeout_message=f"MedCAT at {base} did not answer /api/info within 60s.",
    )
    return info if isinstance(info, dict) else {}


def annotate_with_medcat(
    document: Document,
    *,
    response: Any = None,
    request_fn: Callable[[Document], Any] | None = None,
    endpoint: str | None = None,
    min_acc: float | None = None,
    timeout: float | None = None,
) -> list[Annotation]:
    payload = response
    if payload is None and request_fn is not None:
        payload = request_fn(document)
    if payload is None:
        payload = call_medcat(document, endpoint=endpoint, timeout=timeout or DEFAULT_MEDCAT_TIMEOUT)
    return parse_medcat_response(document, payload, min_acc=min_acc)


__all__ = [
    "DEFAULT_MEDCAT_API_URL",
    "DEFAULT_MEDCAT_STARTUP_TIMEOUT",
    "DEFAULT_MEDCAT_TIMEOUT",
    "MedCATServiceError",
    "annotate_with_medcat",
    "call_medcat",
    "check_medcat_service",
    "parse_medcat_response",
]
