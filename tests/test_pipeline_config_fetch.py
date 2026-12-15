from __future__ import annotations

from pathlib import Path

import pytest

from bio_annotation.preprocessing.document_loader import resolve_input_description
from bio_annotation.pipeline_config import (
    SUPPORTED_FETCH_SOURCES,
    effective_pmid_fetch_sources,
    load_pipeline_config,
)


def _write_toml(tmp_path: Path, body: str) -> Path:
    config_path = tmp_path / "pipeline.toml"
    config_path.write_text(body, encoding="utf-8")
    return config_path


_BASE = """
[input]
mode = "pmids"
pmids = ["12345678"]
"""


# A. input.source

def test_source_omitted_yields_empty_list(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    config = load_pipeline_config(_write_toml(tmp_path, _BASE))
    assert config.fetch_sources == []
    assert config.include_retracted is False
    assert not caplog.records


def test_include_retracted_option_is_parsed_and_must_be_boolean(tmp_path: Path) -> None:
    config = load_pipeline_config(
        _write_toml(tmp_path, _BASE + "include_retracted = true\n")
    )
    assert config.include_retracted is True

    with pytest.raises(ValueError, match="input.include_retracted must be true or false"):
        load_pipeline_config(
            _write_toml(tmp_path, _BASE + 'include_retracted = "yes"\n')
        )


def test_source_as_string_becomes_one_element_list(tmp_path: Path) -> None:
    body = _BASE + 'source = "pubtator3"\n'
    config = load_pipeline_config(_write_toml(tmp_path, body))
    assert config.fetch_sources == ["pubtator3"]


def test_source_as_list_is_preserved(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    body = _BASE + 'source = ["pubtator3", "entrez"]\n'
    config = load_pipeline_config(_write_toml(tmp_path, body))
    assert config.fetch_sources == ["pubtator3", "entrez"]
    assert not caplog.records


@pytest.mark.parametrize(
    ("config_input", "source_setting", "expected_sources"),
    [
        (_BASE, 'source = ["entrez"]\n', ["entrez"]),
        (
            '[input]\nmode = "pmid_file"\npmid_file = "pmids.txt"\n',
            'source = "europe_pmc"\n',
            ["europe_pmc"],
        ),
    ],
)
def test_pmid_metadata_only_source_warns_about_pubtator3_text(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    config_input: str,
    source_setting: str,
    expected_sources: list[str],
) -> None:
    body = config_input + source_setting
    config = load_pipeline_config(_write_toml(tmp_path, body))
    assert config.fetch_sources == expected_sources
    assert len(caplog.records) == 1
    assert "PubTator3 will still supply all annotation text" in caplog.text
    assert "PMIDs without usable PubTator3 text will be skipped" in caplog.text


def test_source_raw_text_is_rejected(tmp_path: Path) -> None:
    body = _BASE + 'source = "raw_text"\n'
    with pytest.raises(ValueError, match="unsupported values"):
        load_pipeline_config(_write_toml(tmp_path, body))


def test_source_unknown_value_is_rejected(tmp_path: Path) -> None:
    body = _BASE + 'source = "doesnotexist"\n'
    with pytest.raises(ValueError, match="unsupported values"):
        load_pipeline_config(_write_toml(tmp_path, body))


def test_supported_fetch_sources_constant_excludes_raw_text() -> None:
    assert SUPPORTED_FETCH_SOURCES == ["pubtator3", "entrez", "europe_pmc"]


def test_effective_sources_add_both_metadata_sources_for_entrez_request() -> None:
    assert effective_pmid_fetch_sources(["entrez"], None, None) == [
        "pubtator3",
        "entrez",
        "europe_pmc",
    ]


def test_effective_sources_add_europe_pmc_for_citation_count_only() -> None:
    assert effective_pmid_fetch_sources([], ["citation_count"], None) == [
        "pubtator3",
        "europe_pmc",
    ]


# B. input.fields and input.fields_per_source

def test_fields_omitted_is_none(tmp_path: Path) -> None:
    config = load_pipeline_config(_write_toml(tmp_path, _BASE))
    assert config.fetch_fields is None


def test_fields_parsed_as_list(tmp_path: Path) -> None:
    body = _BASE + 'fields = ["title", "abstract"]\n'
    config = load_pipeline_config(_write_toml(tmp_path, body))
    assert config.fetch_fields == ["title", "abstract"]


def test_fields_per_source_parsed(tmp_path: Path) -> None:
    body = _BASE + (
        "[input.fields_per_source]\n"
        'entrez = ["mesh_terms", "authors"]\n'
    )
    config = load_pipeline_config(_write_toml(tmp_path, body))
    assert config.fetch_fields_per_source == {
        "entrez": ["mesh_terms", "authors"],
    }


def test_europe_pmc_fields_are_allowed_for_pmid_metadata(tmp_path: Path) -> None:
    body = _BASE + (
        "[input.fields_per_source]\n"
        'europe_pmc = ["citation_count"]\n'
    )
    config = load_pipeline_config(_write_toml(tmp_path, body))
    assert config.fetch_fields_per_source == {"europe_pmc": ["citation_count"]}


def test_fields_per_source_unknown_source_is_rejected(tmp_path: Path) -> None:
    body = _BASE + (
        "[input.fields_per_source]\n"
        'unknown = ["mesh_terms"]\n'
    )
    with pytest.raises(ValueError, match="not a supported source"):
        load_pipeline_config(_write_toml(tmp_path, body))


# C. [input.pubtator3].full_text

def test_pubtator3_full_text_default_false(tmp_path: Path) -> None:
    config = load_pipeline_config(_write_toml(tmp_path, _BASE))
    assert config.pubtator3_full_text is False


def test_pubtator3_full_text_true(tmp_path: Path) -> None:
    body = _BASE + (
        "[input.pubtator3]\n"
        "full_text = true\n"
    )
    config = load_pipeline_config(_write_toml(tmp_path, body))
    assert config.pubtator3_full_text is True
    assert resolve_input_description(config)["pubtator3_full_text"] is True


def test_pubtator3_full_text_non_bool_is_rejected(tmp_path: Path) -> None:
    body = _BASE + (
        "[input.pubtator3]\n"
        'full_text = "yes"\n'
    )
    with pytest.raises(ValueError, match="must be a boolean"):
        load_pipeline_config(_write_toml(tmp_path, body))


def test_pubtator3_section_not_table_is_rejected(tmp_path: Path) -> None:
    body = _BASE + 'pubtator3 = "not_a_table"\n'
    with pytest.raises(ValueError, match="must be a table"):
        load_pipeline_config(_write_toml(tmp_path, body))


# annotators.task (the task chosen in the terminal, shown in the report's Task column)

def test_task_omitted_is_none(tmp_path: Path) -> None:
    assert load_pipeline_config(_write_toml(tmp_path, _BASE)).task is None


@pytest.mark.parametrize(("value", "expected"), [("NER", "NER"), ("nen", "NEN"), ("Both", "both")])
def test_task_is_read_from_annotators(tmp_path: Path, value: str, expected: str) -> None:
    body = _BASE + f'\n[annotators]\nenabled = ["pubtator3"]\ntask = "{value}"\n'
    assert load_pipeline_config(_write_toml(tmp_path, body)).task == expected


def test_task_rejects_unknown_values(tmp_path: Path) -> None:
    body = _BASE + '\n[annotators]\nenabled = ["pubtator3"]\ntask = "linking"\n'
    with pytest.raises(ValueError, match="annotators.task"):
        load_pipeline_config(_write_toml(tmp_path, body))
