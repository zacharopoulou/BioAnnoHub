"""Put MedCAT runs made with different model packs into one HTML report, one annotator per model.

Run each model on the same documents first (see MEDCAT.md), then:

    uv run python tools/medcat/compare_models.py \
        outputs/medcat/umls_small/latest/results/results.json \
        outputs/medcat/medmentions/latest/results/results.json \
        --out outputs/medcat/comparison/results.json

Writes results.json and results.html in the --out folder.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from bio_annotation.report import common, write_html_report


def _model_name(payload: dict[str, Any], path: Path) -> str:
    info = (payload.get("pipeline", {}).get("annotator_info") or {}).get("medcat") or {}
    return str(info.get("service_model") or path.parent.parent.parent.name)


def _rename(payload: dict[str, Any], source: str) -> dict[str, Any]:
    """The run's MedCAT annotations and statuses, under ``source`` instead of "medcat"."""
    annotations = []
    for annotation in payload.get("annotations") or []:
        if annotation.get("source") != "medcat":
            continue
        renamed = {**annotation, "source": source}
        if isinstance(renamed.get("annotation_id"), str):
            renamed["annotation_id"] = renamed["annotation_id"].replace("medcat:", f"{source}:", 1)
        annotations.append(renamed)
    statuses = [
        {**status, "name": source}
        for status in (payload.get("annotator_summary") or {}).get("annotators") or []
        if status.get("name") == "medcat"
    ]
    return {"annotations": annotations, "statuses": statuses}


def merge(paths: list[Path]) -> dict[str, Any]:
    payloads = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    merged = json.loads(json.dumps(payloads[0]))  # documents, input and pipeline come from the first run
    merged["annotations"], statuses, sources, info = [], [], [], {}
    for path, payload in zip(paths, payloads):
        model = _model_name(payload, path)
        source = "medcat_" + re.sub(r"[^a-z0-9]+", "_", model.lower()).strip("_")
        common._ANNOTATOR_LABELS[source] = f"MedCAT · {model}"
        parts = _rename(payload, source)
        merged["annotations"] += parts["annotations"]
        statuses += parts["statuses"]
        sources.append(source)
        info[source] = (payload.get("pipeline", {}).get("annotator_info") or {}).get("medcat", {})
    # Every MedCAT model counts as clinical, like MedCAT itself.
    common._CLINICAL_ANNOTATORS = common._CLINICAL_ANNOTATORS | set(sources)
    # The labels already name the model; annotator_info is kept in results.json only.
    merged["pipeline"] = {**merged.get("pipeline", {}), "annotators_enabled": sources}
    merged["annotator_info"] = info
    merged["annotator_summary"] = {"annotators": statuses}
    merged["annotation_summary"] = {
        "annotators_enabled": sources,
        "document_count": merged.get("document_count", 0),
        "annotation_count": len(merged["annotations"]),
        "keyword_count": 0,
    }
    merged["keywords"], merged["document_annotations"] = [], []
    return merged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", nargs="+", type=Path, help="results.json of each MedCAT run")
    parser.add_argument("--out", type=Path, required=True, help="results.json to write; the reports go next to it")
    args = parser.parse_args(argv)

    documents = [
        sorted(d.get("document_id") for d in json.loads(p.read_text(encoding="utf-8")).get("documents") or [])
        for p in args.results
    ]
    if any(ids != documents[0] for ids in documents):
        print("Warning: the runs annotated different documents; the report shows the first run's documents.")

    merged = merge(args.results)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    print(write_html_report(merged, args.out.with_suffix(".html")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
