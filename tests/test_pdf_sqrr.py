"""実際の論文（Iwata & Masuda, Redox Biology 86 (2025) 103801）での確認。

要約システムとの連携のための確認の基準（Abstract、元のページ、原著の図番号、読み順、書誌情報、参考文献）。
論文の PDF はリポジトリに入れない（CC BY-NC-ND）。REFLOW_TEST_SQRR に PDF のパスを入れるか、
~/Downloads/SqrR:YgaV_文献.pdf に置いたときだけ動く。
"""

import json
import os
import random
import re
from pathlib import Path

import pytest
import yaml

from conftest import needs_pandoc
from reflow.convert import convert
from reflow.profile import load

PDF = Path(os.environ.get("REFLOW_TEST_SQRR", Path.home() / "Downloads" / "SqrR:YgaV_文献.pdf"))

pytestmark = [needs_pandoc, pytest.mark.skipif(not PDF.is_file(), reason=f"{PDF} がない")]


@pytest.fixture(scope="module")
def sqrr(tmp_path_factory):
    pytest.importorskip("pymupdf")
    out = tmp_path_factory.mktemp("work") / "sqrr"
    convert(PDF, out, load("manual"))
    return out


@pytest.fixture(scope="module")
def text(sqrr):
    return (sqrr / "document.md").read_text(encoding="utf-8")


def test_abstract_is_text(sqrr, text):
    m = re.search(r"::: abstract\n(.+?)\n:::", text, re.S)
    assert m and m.group(1).startswith("Hydrogen sulfide (H~2~S) and polysulfide are critical signaling molecules")
    assert m.group(1).rstrip().endswith("fluctuating oxygen and sulfur environments.")
    assert text.index("::: abstract") < text.index("# 1. Introduction")
    assert "A R T I C L E" not in text and "A B S T R A C T" not in text
    # Abstract の欄を画像にしない（表は1つもない）
    assert ".table" not in text


def test_keywords_and_bibliography(sqrr):
    meta = yaml.safe_load((sqrr / "meta.yaml").read_text(encoding="utf-8"))
    assert meta["keywords"] == ["Hydrogen sulfide", "Polysulfide", "Heme", "Reactive oxygen species", "ArsR family"]
    bib = meta["bibliography"]
    assert bib["doi"] == "10.1016/j.redox.2025.103801"
    assert (bib["journal"], bib["volume"], bib["year"], bib["article"]) == ("Redox Biology", 86, 2025, "103801")
    assert bib["authors"] == ["Ryoma Iwata", "Shinji Masuda"]
    assert bib["title"].startswith("Heme bound to the bacterial transcription factor SqrR/YgaV")


def test_source_figure_numbers(sqrr, text):
    for n in range(1, 8):
        assert re.search(rf'\{{#fig:{n} [^}}]*src-label="Fig\. {n}"', text), n
    # 本文の「Fig. 3」から、画像のファイルを引ける
    src = json.loads((sqrr / "sources.json").read_text(encoding="utf-8"))
    figs = {b["label"]: b["media"] for b in src["blocks"] if b.get("label")}
    assert figs["Fig. 3"].startswith("media/fig-") and len(figs) == 7


def test_sources_pages(sqrr):
    import pymupdf

    src = json.loads((sqrr / "sources.json").read_text(encoding="utf-8"))
    assert src["pdf_pages"] == 11
    blocks = src["blocks"]
    assert all(b["pages"] for b in blocks)
    doc = pymupdf.open(PDF)
    paras = [b for b in blocks if b["kind"] == "para" and len(b["text_head"]) >= 40]
    random.seed(0)
    for b in random.sample(paras, 10):
        page = doc[b["pages"][0] - 1].get_text().replace("\n", "").replace(" ", "")
        assert b["text_head"][:25].replace(" ", "") in page, b


def test_reading_order_across_columns(text):
    # 段の終わりで切れた文が、右段の先頭とつながる
    assert "Furthermore, ferrous heme binding reduces YgaV's responsiveness to RSS (Fig. 6b)" in text
    # 8ページ目の段落の順序が、原著と同じ
    order = ["4 Fe^3+^", "Although bacterial cytoplasmic", "Heme binding also affects", "Taken together, the RSS",
             "These findings highlight"]
    assert [text.index(s) for s in order] == sorted(text.index(s) for s in order)


def test_superscript_fragments(text):
    # 上付き・下付きの小さな文字片が、文の中の正しい位置に入る
    assert re.search(r"superoxide radicals \(O~2~.{0,12}\) and other ROS", text)
    assert "beyond S~2~^2−^, which may possess stronger WST-8 reducing capacity" in text


def test_small_fixes(text):
    refs = text[text.index("# References"):]
    # 参考文献は [n] ごとに1段落（行の途中で始まる [13] も分ける。2行目以降は前の項目につなぐ）
    items = re.findall(r"^\\\[(\d+)\\\]", refs, re.M)
    assert items == [str(n) for n in range(1, 52)]
    assert re.search(r"^\\\[13\\\] Koichi Hori", refs, re.M)
    # 「Proposed Reactions:」は見出しでなく太字の段落。式1〜4の間に図を挟まない
    assert "**Proposed Reactions:**" in text and "# Proposed" not in text
    eq = [text.index(f"\n{n} Fe") for n in range(1, 5)]
    assert eq == sorted(eq) and "![" not in text[eq[0]:eq[3]]
    # 見出しの全体の斜体は外す
    assert "## 2.1. Apo-SqrR and apo-YgaV respond specifically to polysulfides\n" in text
    # 語の一部のハイフンは残す
    assert "SqrR-mediated" in text and "heme-mediated" in text
