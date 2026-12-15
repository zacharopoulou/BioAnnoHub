# Configuration Guide

This directory contains runnable pipeline configurations for BioAnnoHub.

For a guided first run, start with the [README quickstart](../README.md).

## Files

- `pipeline.toml`
  Default PMID config with BERN2, Flair, and PubTator3 enabled. Flair requires
  its optional dependencies and model assets.
- `examples/`
  Runnable configs for common input modes, plus an advanced multi-source fetch example. The `examples/data/` folder contains their small sample inputs.

Run the repository examples from the repository root. Relative input and output
paths resolve from the working directory. `inspect-config` does not run models;
`load-documents` fetches articles when using PMID input.

## Main Sections

Each pipeline config is organized around:

- `[input]`
- `[enrichment]`
- `[annotators]`
- `[filters]`
- `[output]`

## PMID Text and Metadata

PubTator3 supplies all annotation text for PMID inputs. By default it supplies the title and abstract. To request full text where available, set `full_text = true` in `[input.pubtator3]`. The pipeline reports and skips PMIDs for which PubTator3 returns no usable text.

The terminal annotation UI asks whether to request PubTator3 full text for PMID inputs. The choice is saved in each run's generated config and JSON input summary, which keeps the run reproducible. Full-text runs retain figure and table captions while excluding table contents and footnotes. The document, keyword, and annotation TSVs include a `full_text_available` column: `yes` means full text was returned, `no` means it was requested but unavailable, and `not requested` means the run did not request it. The annotation TSV also includes a `text_section` column with PubTator3 passage labels such as `METHODS`, `FIG`, or `TABLE`. At the end of a terminal UI run that requested full text, the summary reports the number of returned articles that included it.

When `input.source` is omitted, the default is PubTator3. The [metadata example](examples/fetch-merge.toml) explicitly selects PubTator3, Entrez, and Europe PMC. Entrez and Europe PMC contribute selected metadata to each PubTator3 document. Use `[input.fields_per_source]` to select the fields from each provider. If a metadata provider fails, the pipeline keeps the PubTator3 document and any metadata from other providers.

Selecting `europe_pmc` in `[enrichment].sources` also fetches references and citations. Article metadata is stored in `metadata.epmc_meta`, and the links are stored under `metadata.pubmed_record.elinks` when the PubMed record is available.

## Annotator Tables

Annotator runtime metadata is defined under nested annotator tables.

Example:

```toml
[annotators]
enabled = ["pubtator3"]

[annotators.pubtator3]
runtime = "remote_api"
endpoint = "https://www.ncbi.nlm.nih.gov/research/pubtator3-api"
format = "biocjson"
timeout = 60
```

The pipeline reads these settings and uses them at runtime for the matching annotator.

## Current Examples

- `examples/pmid-single.toml`
  Inline PMID input using the default PubTator3 fetch source.
- `examples/pmid-file.toml`
  PMID batch input using the default PubTator3 fetch source.
- `examples/corpus-file.toml`
  Local text-table input annotated with Flair (PubTator3 only annotates PubMed/PMC publications).
- `examples/fetch-merge.toml`
  PMID batch input with PubTator3 text and selected metadata from Entrez and Europe PMC.

The PMID list and text table used by these examples are in `examples/data/`. Paths in the example configs are written relative to the repository root.
