# PubMed PMID Search

The `search-pmids` CLI command is implemented by `search.py`. It builds PubMed ESearch requests and writes matching PMIDs to a plain text file.

## Query Syntax

`search-pmids` does not define a BioAnnoHub-specific query language. The `--query` value and each `--filter` value are passed to PubMed ESearch syntax.

That means you can use standard PubMed Boolean operators and field tags, including:

- `[MeSH Terms]`
- `[Publication Type]`
- `[Language]`
- `[Date - Publication]`

Each repeated `--filter` value is appended to the query with `AND`.

By default, BioAnnoHub excludes retracted articles using PubMed's filter strategy: `hasretractionin OR "Retracted Publication"[Publication Type]`. The exclusion is applied to the whole query, including queries with `OR`. Use `--include-retracted` to include matching retracted articles. Separate retraction notices remain in the results because they are different citations. This relies on PubMed's current indexing, so a newly retracted article may still appear before PubMed updates its record.

## Examples

Free-text search:

```bash
docker run --rm -it -u "$(id -u):$(id -g)" -v "$PWD:/work" bioannohub \
  search-pmids \
  --query 'glioblastoma AND microRNA' \
  --output data/inputs/query_pmids.txt
```

MeSH search:

```bash
docker run --rm -it -u "$(id -u):$(id -g)" -v "$PWD:/work" bioannohub \
  search-pmids \
  --query '"Glioblastoma"[MeSH Terms] AND "MicroRNAs"[MeSH Terms]' \
  --output data/inputs/query_pmids.txt
```

Publication type filter:

```bash
docker run --rm -it -u "$(id -u):$(id -g)" -v "$PWD:/work" bioannohub \
  search-pmids \
  --query 'glioblastoma AND microRNA' \
  --filter '"Review"[Publication Type]' \
  --output data/inputs/query_pmids.txt
```

Multiple filters with date bounds:

```bash
docker run --rm -it -u "$(id -u):$(id -g)" -v "$PWD:/work" bioannohub \
  search-pmids \
  --query '"Glioblastoma"[MeSH Terms]' \
  --filter '"Review"[Publication Type]' \
  --filter 'english[Language]' \
  --date-from 2020 \
  --date-to 2024 \
  --output data/inputs/query_pmids.txt
```

Include matching retracted articles:

```bash
docker run --rm -it -u "$(id -u):$(id -g)" -v "$PWD:/work" bioannohub \
  search-pmids \
  --query 'glioblastoma AND microRNA' \
  --include-retracted \
  --output data/inputs/query_pmids.txt
```

## Output

The command writes one PMID per line to the path passed with `--output`.

It also prints a JSON summary after the search completes. Progress messages are written to stderr so stdout remains usable by scripts. During longer searches, the command reports each publication-date window, when a large window is split, and the number of PMIDs collected so far.

## Large Result Sets

PubMed ESearch returns at most 10,000 PMIDs per request. When a query is larger than that cap, BioAnnoHub splits the publication-date range into smaller windows and merges the resulting PMIDs. If `--date-to` is not provided, the search uses today's date as the upper bound.
