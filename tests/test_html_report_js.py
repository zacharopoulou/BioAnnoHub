"""The HTML report's JavaScript helpers, run with Node (skipped when Node is not installed)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from bio_annotation.report.html_report import _TEMPLATE_PATH

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def _function(name: str) -> str:
    """The source of a top-level function of template.html."""
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    match = re.search(rf"^function {name}\(.*?^}}", template, re.MULTILINE | re.DOTALL)
    assert match, f"{name} not found in template.html"
    return match.group(0)


def _run(functions: list[str], expression: str):
    script = "\n".join(_function(name) for name in functions) + f"\nconsole.log(JSON.stringify({expression}));"
    result = subprocess.run([NODE, "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(result.stdout)


def test_offsets_after_an_emoji_cut_the_right_text() -> None:
    # Python offsets: 🧬 is one character, so PTEN is 2-6
    text = "🧬 PTEN and TP53"
    assert text[2:6] == "PTEN"
    cut = _run(["textCutter"], f"(() => {{ const cut = textCutter({json.dumps(text)}); return [cut(2, 6), cut(11), cut(0, 1)]; }})()")
    assert cut == ["PTEN", "TP53", "🧬"]


def test_text_without_emoji_is_cut_as_usual() -> None:
    assert _run(["textCutter"], 'textCutter("BRCA1 gene")(0, 5)') == "BRCA1"


def test_same_span_from_two_annotators_is_one_mention_and_different_spans_are_two() -> None:
    # [entity, document, sentence, annotator, family, start, end]
    mentions = [
        [0, 0, 1, "pubtator3", "gene", 10, 15],
        [0, 0, 1, "bern2", "gene", 10, 15],  # the same span: one mention
        [0, 0, 1, "flair", "gene", 10, 20],  # same start, different end: another mention
    ]
    count = _run(["mentionKey"], f"new Set({json.dumps(mentions)}.map(mentionKey)).size")
    assert count == 2
