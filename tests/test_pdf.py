import re

import pytest

from conftest import needs_pandoc, needs_typst
from reflow import cli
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
    # 要旨や参考文献のような決まった見出しには、組版で番号を振らない
    assert "# ABSTRACT {.unnumbered}" in text
    assert "# INTRODUCTION\n" in text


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
