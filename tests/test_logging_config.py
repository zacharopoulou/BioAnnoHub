from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    ("config_args", "expected_app_levels"),
    [
        ([], ["INFO", "WARNING", "ERROR"]),
        (["DEBUG"], ["DEBUG", "INFO", "WARNING", "ERROR"]),
        (["ERROR"], ["ERROR"]),
    ],
)
def test_log_level_applies_only_to_bioannohub(
    config_args: list[str], expected_app_levels: list[str]
) -> None:
    script = """
import logging
import sys
from bio_annotation.logging_config import configure_logging

configure_logging(*sys.argv[1:])
assert logging.getLogger().level == logging.WARNING
for name in ("bio_annotation.fetch", "third_party"):
    logger = logging.getLogger(name)
    for level in (logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR):
        logger.log(level, "diagnostic")
"""
    result = subprocess.run(
        [sys.executable, "-c", script, *config_args],
        cwd=Path(__file__).resolve().parents[1] / "src",
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stderr.splitlines() == [
        *(f"{level}:bio_annotation.fetch:diagnostic" for level in expected_app_levels),
        "WARNING:third_party:diagnostic",
        "ERROR:third_party:diagnostic",
    ]
