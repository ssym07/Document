import json
import re

import pytest
import yaml

from conftest import needs_pandoc, needs_typst
from reflow import cli, sources
from reflow.convert import convert
from reflow.profile import load

pytestmark = [needs_pandoc, needs_typst]


@pytest.fixture(scope="module")
def paper(paper_pdf, tmp_path_factory):
    out = tmp_path_factory.mktemp("work") / "paper"
    convert(paper_pdf, out, load("paper"))
    return out


def md(out):
    return (out / "document.md").read_text(encoding="utf-8")


def test_title_and_heading_levels(paper):
    text = md(paper)
    # 1ページ目でいちばん大きい文字はタイトルにする
    assert text.startswith("---\ntitle: A Test Paper on Page Layout\n---")
    # 大文字の見出しが上、太字の小見出しが下
    assert "# INTRODUCTION\n" in text and "# METHODS\n" in text
    assert "## Sample preparation\n" in text and "## Measurements\n" in text
    assert text.index("# METHODS") < text.index("## Sample preparation") < text.index("## Measurements")
    # 「Abstract」の見出しの下は、見出しでなく要旨の囲みにする
    assert "# ABSTRACT" not in text
    assert "# INTRODUCTION\n" in text


def test_abstract_and_keywords(paper):
    text = md(paper)
    # 要旨は ::: abstract の囲み（見出し語から推定したので、要確認の印を付ける）
    assert re.search(r'reason="abstract-inferred"\}\n::: abstract\nA short summary of the paper\.\n:::', text)
    assert text.index("A short summary") < text.index("# INTRODUCTION")
    # Keywords は本文から除いて、meta.yaml に入れる
    assert "Keywords" not in text
    meta = yaml.safe_load((paper / "meta.yaml").read_text(encoding="utf-8"))
    assert meta["keywords"] == ["page layout", "test documents", "PDF"]
    assert meta["bibliography"]["title"] == "A Test Paper on Page Layout"


def test_figure_keeps_source_label(paper):
    text = md(paper)
    # 原著の図番号（「Figure 1」）と元のページを属性に残す。名前は相互参照の @fig:1 で引ける
    assert re.search(r'\(media/fig-001\.png\)\{#fig:1 [^}]*src-page="1" src-label="Figure 1"', text)


def test_sources_json(paper):
    src = json.loads((paper / "sources.json").read_text(encoding="utf-8"))
    assert src["version"] == 1 and src["pdf_pages"] == 2
    blocks = src["blocks"]
    doc = json.loads((paper / "ast.json").read_text(encoding="utf-8"))
    assert len(blocks) == len(sources._units(doc["blocks"]))  # 本文のブロックの数と一致する
    assert all(b["pages"] for b in blocks)  # どのブロックにも元のページがある
    heads = [b for b in blocks if b["kind"] == "heading"]
    assert [b["text_head"] for b in heads[:2]] == ["INTRODUCTION", "METHODS"]
    fig = next(b for b in blocks if b["kind"] == "figure")
    assert fig["media"] == "media/fig-001.png" and fig["label"] == "Figure 1"
    assert fig["section"] == "Sample preparation"
    # 2ページ目の段落もある（段落がページをまたぐときは、始まりと終わりのページ）
    assert any(b["pages"][1] == 2 for b in blocks)
    assert any(b["pages"][0] < b["pages"][1] for b in blocks)
    # 本文のハッシュで、document.md を書き換えたあとも対応を取り直せる
    para = next(b for b in blocks if b["kind"] == "para")
    assert para["text_hash"].startswith("sha1:")


def test_running_heads_and_page_numbers_are_removed(paper):
    text = md(paper)
    assert "Journal of Layout Tests" not in text
    assert "Page 1 of 2" not in text and "Page 2 of 2" not in text


def test_paragraph_across_columns_and_pages(paper):
    text = md(paper)
    measurements = text[text.index("## Measurements"):]
    para = next(b for b in measurements.split("\n\n") if b.startswith("Phytochromes"))
    # 段とページをまたいでも1つの段落（行末のソフトハイフンでも単語をつなぐ）
    assert para.count("Phytochromes are") == 14
    assert "Phy tochromes" not in text and "\u00ad" not in text


def test_inline_formatting_and_list(paper):
    text = md(paper)
    assert "reported in 2001.^1,2^ Phytochromes" in text
    assert "- First item of a list.\n- Second item of a list." in text


def test_figure_with_caption(paper):
    text = md(paper)
    # キャプションの「Figure 1:」は外し、図表番号は組版のときに付け直す
    assert "![A red square used as a test image.](media/fig-001.png)" in text
    # 元のページで占めていた位置（左右と上下）を残す
    assert re.search(r'!\[A red square used as a test image\.\]\(media/fig-001\.png\)\{[^}]*col="(left|right)" pos="(top|middle|bottom|full)"', text)
    assert (paper / "media" / "fig-001.png").is_file()


def test_report_and_meta(paper):
    report = (paper / "report.md").read_text(encoding="utf-8")
    assert "| ページ | 2 |" in report
    assert "| 領域の判定 | PyMuPDF Layout" in report
    assert "読み順と段落" in report
    assert "`heading-inferred`" in report


def test_build_pdf_from_pdf(paper, tmp_path):
    out = tmp_path / "out.pdf"
    assert cli.main(["build", str(paper), "-o", str(out)]) == 0
    assert out.read_bytes().startswith(b"%PDF")


def test_boxed_section(paper):
    # 塗りと枠線のある区画は ::: {.box} にする。暗い背景は、読みやすい明るさにして残す
    text = md(paper)
    m = re.search(r'::: \{\.box border="true" background="(#[0-9a-f]{6})"\}\n(.*?)\n:::', text, re.S)
    assert m, text
    assert "boxed exercise" in m.group(2)
    r, g, b = (int(m.group(1)[i:i + 2], 16) / 255 for i in (1, 3, 5))
    assert 0.2126 * r + 0.7152 * g + 0.0722 * b >= 0.9
