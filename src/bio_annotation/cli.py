from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from bio_annotation._cli_arg_validator import positive_int
from bio_annotation.annotators import flatten_annotations, run_all_annotators
from bio_annotation.io.search import search_pubmed_pmids, write_pmids
from bio_annotation.logging_config import DEFAULT_LOG_LEVEL, configure_logging
from bio_annotation.pipeline_config import load_pipeline_config
from bio_annotation.pipeline_runner import run_pipeline_from_config
from bio_annotation.preprocessing.document_loader import load_documents_from_config
from bio_annotation.schemas.document import Document
from bio_annotation.terminal_ui import run_terminal_annotation_ui


def build_demo_document() -> Document:
    return Document(
        document_id="PMID:12345678",
        pmid="12345678",
        title="PTEN regulates glioblastoma",
        abstract="PTEN and miR-21 are biomarkers in glioblastoma.",
        source="pubmed",
    )


def demo_payload() -> dict[str, object]:
    document = build_demo_document()
    results = run_all_annotators(
        document,
        bern2_response={
            "annotations": [
                {
                    "mention": "PTEN",
                    "span": {"begin": 0, "end": 4},
                    "type": "Gene",
                    "id": "NCBIGene:5728",
                    "normalizedName": "PTEN",
                    "probability": 0.98,
                }
            ]
        },
        flair_spans=[],
        pubtator3_response={
            "documents": [
                {
                    "passages": [
                        {
                            "annotations": [
                                {
                                    "text": "glioblastoma",
                                    "infons": {"type": "Disease", "identifier": "D005909"},
                                    "locations": [{"offset": 15, "length": 12}],
                                }
                            ]
                        }
                    ]
                }
            ]
        },
    )
    return {
        "document_id": document.document_id,
        "pmid": document.pmid,
        "sources": sorted(results),
        "annotation_count": len(flatten_annotations(results)),
        "annotations": [annotation.to_dict() for annotation in flatten_annotations(results)],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bioannohub",
        description="Build biomedical corpora, run entity annotators, and export annotation reports.",
    )
    parser.add_argument(
        "--log-level",
        default=DEFAULT_LOG_LEVEL,
        choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
        help="BioAnnoHub log level (default: INFO). DEBUG adds per-provider details.",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("info", help="Show a short project summary.")
    subparsers.add_parser("demo", help="Run a local mocked annotation demo.")
    annotate_parser = subparsers.add_parser(
        "annotate",
        help="Launch the primary terminal annotation UI.",
    )
    annotate_parser.add_argument(
        "--runs-dir",
        type=Path,
        default=Path("outputs/runs"),
        help="Directory where reproducible UI runs are saved.",
    )
    inspect_parser = subparsers.add_parser("inspect-config", help="Show parsed pipeline config values.")
    inspect_parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/pipeline.toml"),
        help="Pipeline config path.",
    )
    load_parser = subparsers.add_parser("load-documents", help="Load documents from a pipeline config and print a preview.")
    load_parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/pipeline.toml"),
        help="Pipeline config path.",
    )
    run_parser = subparsers.add_parser("run-config", help="Load documents from config and run selected annotators.")
    run_parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/pipeline.toml"),
        help="Pipeline config path.",
    )
    search_parser = subparsers.add_parser(
        "search-pmids",
        help="Search PubMed and write matching PMIDs to a file.",
        description=(
            "Search PubMed and write matching PMIDs to a file. "
            "Queries use standard PubMed syntax, including Boolean operators "
            "and field tags."
        ),
        epilog="""examples:
  Free-text search:
    bioannohub search-pmids \\
      --query 'glioblastoma AND microRNA' \\
      --output data/inputs/query_pmids.txt

  MeSH search:
    bioannohub search-pmids \\
      --query '"Glioblastoma"[MeSH Terms] AND "MicroRNAs"[MeSH Terms]' \\
      --output data/inputs/query_pmids.txt

  Publication type filter:
    bioannohub search-pmids \\
      --query 'glioblastoma AND microRNA' \\
      --filter '"Review"[Publication Type]' \\
      --output data/inputs/query_pmids.txt

  Multiple filters with dates:
    bioannohub search-pmids \\
      --query '"Glioblastoma"[MeSH Terms]' \\
      --filter '"Review"[Publication Type]' \\
      --filter 'english[Language]' \\
      --date-from 2020 \\
      --date-to 2024 \\
      --output data/inputs/query_pmids.txt

Notes:
  --query and each --filter are passed to PubMed ESearch syntax.
  Use PubMed field tags such as [MeSH Terms], [Publication Type],
  [Language], and [Date - Publication]. Each --filter is appended
  to the query with AND.
  Retracted articles are excluded by PubMed's retraction filter by default.
  Use --include-retracted to allow them when they match your query.
  Separate retraction notices are not excluded.
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    search_parser.add_argument(
        "--query",
        required=True,
        help=(
            "PubMed query string. Supports standard PubMed Boolean operators "
            "and field tags, including [MeSH Terms] and [Publication Type]."
        ),
    )
    search_parser.add_argument(
        "--max-results",
        type=positive_int,
        default=None,
        help="Optional upper bound on PMIDs returned. Default: fetch all matching PMIDs.",
    )
    search_parser.add_argument("--date-from", help="Optional publication start date.")
    search_parser.add_argument("--date-to", help="Optional publication end date.")
    search_parser.add_argument("--sort-by", default="relevance", help="PubMed sort order.")
    search_parser.add_argument(
        "--include-retracted",
        action="store_true",
        help="Include matching retracted articles, which are excluded by default.",
    )
    search_parser.add_argument(
        "--filter",
        action="append",
        default=[],
        help=(
            "Additional PubMed filter clause appended with AND. Supports the "
            "same PubMed field tags as --query and can be repeated."
        ),
    )
    search_parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Output path for the PMID file.",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level)

    if args.command in (None, "info"):
        print("BioAnnoHub")
        print("Workflow: terminal UI -> reproducible config -> annotators -> comparable outputs")
        print("Quickstart: uv sync && uv run bioannohub annotate")
        print("Demo: uv run bioannohub demo")
        print("Inspect config: uv run bioannohub inspect-config")
        print("Preview documents: uv run bioannohub load-documents")
        print("Run config: uv run bioannohub run-config")
        print("Search PMIDs: uv run bioannohub search-pmids --query '...' --output data/inputs/query_pmids.txt")
        return 0

    if args.command == "demo":
        print(json.dumps(demo_payload(), indent=2))
        return 0

    if args.command == "annotate":
        try:
            run_terminal_annotation_ui(runs_dir=args.runs_dir)
        except (RuntimeError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0

    if args.command == "inspect-config":
        try:
            config = load_pipeline_config(args.config)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(
            json.dumps(
                {
                    "input_mode": config.input_mode,
                    "pmids": config.pmids,
                    "pmid_file": str(config.pmid_file) if config.pmid_file is not None else None,
                    "text_file": str(config.text_file) if config.text_file is not None else None,
                    "text_format": config.text_format,
                    "document_id_column": config.document_id_column,
                    "title_column": config.title_column,
                    "abstract_column": config.abstract_column,
                    "corpus_path": str(config.corpus_path) if config.corpus_path is not None else None,
                    "enrichment_sources": config.enrichment_sources,
                    "annotators": config.annotators,
                    "annotator_settings": config.annotator_settings,
                    "entity_types": config.entity_types,
                    "output_path": str(config.output_path) if config.output_path is not None else None,
                    "fetch_sources": config.fetch_sources,
                    "fetch_fields": config.fetch_fields,
                    "fetch_fields_per_source": config.fetch_fields_per_source,
                    "pubtator3_full_text": config.pubtator3_full_text,
                    "include_retracted": config.include_retracted,
                    "task": config.task,
                },
                indent=2,
            )
        )
        return 0

    if args.command == "load-documents":
        try:
            config = load_pipeline_config(args.config)
            documents = load_documents_from_config(config)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(
            json.dumps(
                {
                    "input_mode": config.input_mode,
                    "document_count": len(documents),
                    "documents": [
                        {
                            "document_id": document.document_id,
                            "pmid": document.pmid,
                            "source": document.source,
                            "title": document.title,
                            "abstract": document.abstract,
                        }
                        for document in documents
                    ],
                },
                indent=2,
            )
        )
        return 0

    if args.command == "run-config":
        try:
            payload = run_pipeline_from_config(args.config)
        except (RuntimeError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print_run_config_summary(payload)
        return 0

    if args.command == "search-pmids":
        try:
            print(
                "Searching PubMed; large result sets may be split by publication date...",
                file=sys.stderr,
                flush=True,
            )
            pmids = search_pubmed_pmids(
                args.query,
                max_results=args.max_results,
                date_from=args.date_from,
                date_to=args.date_to,
                sort_by=args.sort_by,
                filters=args.filter,
                include_retracted=args.include_retracted,
                progress_callback=print_pubmed_search_progress,
            )
            write_pmids(args.output, pmids)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(
            json.dumps(
                {
                    "query": args.query,
                    "pmid_count": len(pmids),
                    "output": str(args.output),
                    "pmids_preview (First 10)": pmids[:10],
                },
                indent=2,
            )
        )
        return 0

    parser.print_help()
    return 1


def print_pubmed_search_progress(event: dict[str, object]) -> None:
    stage = event.get("stage")
    start = event.get("start")
    end = event.get("end")
    count = event.get("count")
    collected = int(event.get("collected") or 0)
    max_results = event.get("max_results")
    cap_reached = isinstance(max_results, int) and collected >= max_results
    window = f"{start} to {end}"
    if stage == "searching":
        print(f"Searching PubMed window {window}...", file=sys.stderr, flush=True)
    elif stage == "window_complete":
        print(f"PubMed window {window}: {count} result(s).", file=sys.stderr, flush=True)
    elif stage == "splitting":
        print(
            f"Window {window} is above the PubMed request cap; splitting into smaller date ranges.",
            file=sys.stderr,
            flush=True,
        )
    elif stage == "collected":
        suffix = " (output cap reached)" if cap_reached else ""
        print(f"Collected {collected} PMID(s) so far{suffix}.", file=sys.stderr, flush=True)


def print_run_config_summary(payload: dict[str, object]) -> None:
    annotation_summary = payload.get("annotation_summary")
    summary = annotation_summary if isinstance(annotation_summary, dict) else {}
    output = payload.get("output")
    actual_output_path = (
        output.get("path")
        if isinstance(output, dict)
        else None
    )

    print("Pipeline completed.")
    if isinstance(actual_output_path, str) and actual_output_path:
        print(f"Output written to: {actual_output_path}")
    else:
        print("No output path configured; no JSON file was written.")

    print(f"Documents: {payload.get('document_count', 0)}")
    print(f"Annotations: {summary.get('annotation_count', 0)}")
    print(f"Keywords: {summary.get('keyword_count', 0)}")

    input_summary = payload.get("input")
    input_summary = input_summary if isinstance(input_summary, dict) else {}
    retraction_check = input_summary.get("retraction_check")
    retraction_check = retraction_check if isinstance(retraction_check, dict) else {}
    excluded = retraction_check.get("excluded_pmids")
    included = retraction_check.get("included_pmids")
    if isinstance(excluded, list) and excluded:
        print(f"Excluded retracted PMID(s): {', '.join(str(pmid) for pmid in excluded)}")
    if isinstance(included, list) and included:
        print(f"Included retracted PMID(s): {', '.join(str(pmid) for pmid in included)}")

    annotator_summary = payload.get("annotator_summary")
    if isinstance(annotator_summary, dict):
        produced = annotator_summary.get("produced")
        not_produced = annotator_summary.get("not_produced")
        failed = annotator_summary.get("failed")
        skipped = annotator_summary.get("skipped")
        print(f"Annotators with results: {_format_name_list(produced)}")
        print(f"Annotators without results: {_format_name_list(not_produced)}")
        if failed:
            print(f"Annotators failed: {_format_name_list(failed)}")
        if skipped:
            print(f"Annotators skipped: {_format_name_list(skipped)}")


def _format_name_list(value: object) -> str:
    if isinstance(value, list) and value:
        return ", ".join(str(item) for item in value)
    return "none"
