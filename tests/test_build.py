import re
import shutil

import pytest

from conftest import needs_pandoc, needs_typst
from reflow import cli
from reflow.check import check
from reflow.convert import convert
from reflow.profile import load
from reflow.report import find_reviews

pytestmark = needs_pandoc

SAMPLE = """---
title: 測定系の検討
author: [山田 花子]
abstract: 概要の文。
---

# はじめに {#sec:intro}

構成を @fig:setup に示す。条件は @tbl:cond のとおり（@sec:intro）。[漢字]{.ruby rt="かんじ"}

![測定系の構成](media/fig-001.png){#fig:setup width=30%}

| 条件 | 値 |
|------|----|
| 温度 | 25℃ |

: 測定条件 {#tbl:cond}

::: warning
注意の囲み。
:::

::: {.review reason="heading-inferred"}
## 推定した見出し
:::
"""


@pytest.fixture
def workdir(fixtures, tmp_path):
    out = tmp_path / "work"
    convert(fixtures["styled"], out, load("manual"))
    return out


@pytest.fixture
def sample(workdir, tmp_path):
    d = tmp_path / "sample"
    d.mkdir()
    shutil.copytree(workdir / "media", d / "media")
    (d / "document.md").write_text(SAMPLE, encoding="utf-8")
    return d


@needs_typst
@pytest.mark.parametrize("profile", ["manual", "paper", "magazine"])
def test_build_pdf(sample, tmp_path, profile):
    out = tmp_path / f"{profile}.pdf"
    assert cli.main(["build", str(sample), "--profile", profile, "-o", str(out)]) == 0
    assert out.read_bytes().startswith(b"%PDF")
    assert not (sample / ".reflow-build.typ").exists()


@needs_typst
def test_build_pdf_from_converted(workdir, tmp_path):
    out = tmp_path / "out.pdf"
    assert cli.main(["build", str(workdir), "-o", str(out), "--show-review", "--keep-typ"]) == 0
    assert out.read_bytes().startswith(b"%PDF")
    typ = (workdir / "document.typ").read_text(encoding="utf-8")
    assert '#rbox("warning")[' in typ
    assert '#review("lost-textbox")[' in typ
    assert '#wrap-figure("right", [' in typ  # 回り込みの画像は本文と左右に並べる
    assert "#block(width: 100%)[#set align(center)" in typ  # 中央にあった画像だけ中央に置く


def test_typst_source(sample):
    from reflow.render.typst import to_typst

    typ = to_typst(sample, load("manual"))
    assert '#ref(label("fig:setup"))' in typ
    assert '#ref(label("tbl:cond"))' in typ
    assert '#ruby("かんじ")[漢字]' in typ
    assert "<fig:setup>" in typ
    assert "#review(" not in typ  # 既定では要確認の枠を付けない


@needs_typst
def test_leftover_div_fence_is_unwrapped(sample, tmp_path):
    # .review だけ消して ::: が残った場合も、大見出しの改ページで失敗しない
    md = sample / "document.md"
    md.write_text(md.read_text(encoding="utf-8").replace(
        "# はじめに {#sec:intro}", '::: { reason="heading-inferred"}\n# はじめに {#sec:intro}\n:::'), encoding="utf-8")
    out = tmp_path / "out.pdf"
    assert cli.main(["build", str(sample), "--profile", "manual", "-o", str(out)]) == 0


def test_build_docx_round_trip(sample, tmp_path):
    out = tmp_path / "out.docx"
    (sample / "meta.yaml").write_text("profile: manual\n", encoding="utf-8")
    assert cli.main(["build", str(sample), "--to", "docx", "-o", str(out)]) == 0
    back = tmp_path / "back"
    convert(out, back, load("manual"))
    text = (back / "document.md").read_text(encoding="utf-8")
    assert "構成を 図1 に示す。条件は 表1 のとおり（はじめに）。漢字（かんじ）" in text
    assert "::: warning\n注意の囲み。\n:::" in text  # 「注意」スタイルを経由して囲みに戻る
    assert "Table of Contents" not in text


def test_check(sample):
    md = sample / "document.md"
    md.write_text(md.read_text(encoding="utf-8") + "\n@fig:nothing と ![](media/none.png)\n", encoding="utf-8")
    r = check(sample)
    kinds = [i.kind for i in r.errors]
    assert kinds == ["broken-ref", "missing-image"]
    assert [i.detail for i in r.reviews] == ["heading-inferred: ## 推定した見出し"]
    assert cli.main(["check", str(sample)]) == 1
    assert cli.main(["build", str(sample), "-o", str(sample / "x.pdf")]) == 1


def test_find_reviews():
    text = 'a\n\n::: {.review reason="lost-chart"}\n（グラフ）\n:::\n\n[字]{.review reason="low-confidence"}\n```\n::: {.review reason="x"}\n```\n'
    marks = find_reviews(text)
    assert [(m.line, m.reason, m.text) for m in marks] == [(3, "lost-chart", "（グラフ）"), (7, "low-confidence", "[字]")]


def test_later_commands(sample):
    assert cli.main(["reorder", str(sample)]) == 2


@needs_typst
def test_toc_is_skipped_with_few_headings(sample, tmp_path):
    # 見出しが1つだけなら、目次だけのページを作らない
    (sample / "document.md").write_text("---\ntitle: 表題\n---\n\n# 唯一の見出し\n\n本文。\n", encoding="utf-8")
    out = tmp_path / "out.pdf"
    assert cli.main(["build", str(sample), "--profile", "manual", "-o", str(out)]) == 0
    assert len(re.findall(rb"/Type\s*/Page\b", out.read_bytes())) == 1


def test_document_can_turn_off_heading_numbers(sample):
    # 見出しに元から番号がある文書（PDFから取り込んだ教科書など）は、YAML で番号を振らないようにできる
    from reflow.render.typst import to_typst

    assert "numbered-headings: true," in to_typst(sample, load("paper"))
    md = sample / "document.md"
    md.write_text(md.read_text(encoding="utf-8").replace("---\ntitle:", "---\nnumbered-headings: false\ntitle:", 1),
                  encoding="utf-8")
    assert "numbered-headings: false," in to_typst(sample, load("paper"))


def test_figure_size_follows_columns(sample, tmp_path):
    # width="NN%" は元の本文の幅に対する割合。2段組みでは段の幅に換算し、収まらない図は段をまたぐ
    from reflow.render.typst import to_typst

    md = sample / "document.md"
    md.write_text(md.read_text(encoding="utf-8") + (
        "\n![段の幅の図](media/fig-001.png){width=48%}\n\n"
        "![ページの幅の図](media/fig-001.png){width=90%}\n\n"
        "![](media/fig-001.png){width=10%}\n"
    ), encoding="utf-8")
    typ = to_typst(sample, load("paper"))
    assert '#fit-image("media/fig-001.png", 100%)' in typ  # 段の幅いっぱい
    assert '#place(top, float: true, scope: "parent"' in typ  # 段をまたぐ
    assert '#fit-image("media/fig-001.png", 90%)' in typ
    assert '#fit-image("media/fig-001.png", 21%)' in typ  # キャプションのない小さな画像は元の大きさ
    # キャプションは左詰め、見出しはどのレベルも同じ大きさ
    assert "show figure.caption: set align(left)" in typ
    assert 'show heading: set text(font: reflow-config.sans, weight: "bold", size: 1.15em)' in typ


def test_figure_placement_follows_source_position(sample):
    # 元のページで占めていた位置（col / pos）に合わせて置く
    from reflow.render.typst import to_typst

    md = sample / "document.md"
    md.write_text(md.read_text(encoding="utf-8") + (
        '\n![上の図](media/fig-001.png){width=40% col="left" pos="top"}\n\n'
        '![下の図](media/fig-001.png){width=41% col="right" pos="bottom"}\n\n'
        '![中の図](media/fig-001.png){width=42% col="left" pos="middle"}\n\n'
        '![またぐ図](media/fig-001.png){width=43% col="span" pos="bottom"}\n'
    ), encoding="utf-8")
    typ = to_typst(sample, load("paper"))

    def before(caption):
        return typ[:typ.index(caption)][-400:]

    assert '#place(top, float: true, clearance: 1.2em)[' in before("上の図")
    assert '#place(bottom, float: true, clearance: 1.2em)[' in before("下の図")
    assert "#place(" not in before("中の図").split("下の図")[-1]  # 本文の流れの中
    assert '#place(bottom, float: true, scope: "parent", clearance: 1.2em)[' in before("またぐ図")


def test_box_is_framed_with_background(sample):
    # 文章の囲みは、枠線と（あれば）背景の色の箱にする
    from reflow.render.typst import to_typst

    md = sample / "document.md"
    md.write_text(md.read_text(encoding="utf-8") + (
        '\n::: {.box border="true" background="#dfecf2"}\n**例題**\n\n囲みの本文。\n:::\n\n'
        '::: {.box border="true"}\n枠線だけの囲み。\n:::\n'
    ), encoding="utf-8")
    typ = to_typst(sample, load("paper"))
    assert '#panel(border: true, fill: rgb("#dfecf2"))[' in typ
    assert "#panel(border: true, fill: none)[" in typ


@needs_typst
def test_checkpoints_are_printed(fixtures, tmp_path, capsys):
    # 実行中のチェックポイント（[n/m] と、できたこと ✓）を標準エラー出力に出す
    work = tmp_path / "w"
    assert cli.main(["convert", str(fixtures["styled"]), "-o", str(work)]) == 0
    err = capsys.readouterr().err
    for label in ("▶ 入力ファイルを確かめる", "▶ docx を読み取る", "▶ 構造を整える",
                  "▶ 画像を保存する", "▶ 書き出す"):
        assert label in err
    assert err.count("✓") == 5
    assert cli.main(["build", str(work), "-o", str(tmp_path / "out.pdf")]) == 0
    err = capsys.readouterr().err
    assert "▶ 原文（document.md）を確かめる" in err and "▶ PDF を組む（Typst）" in err
    assert err.count("✓") == 3


def test_checkpoint_shows_failure(tmp_path, capsys):
    # 止まったときは、どの段階で止まったかを出す
    assert cli.main(["convert", str(tmp_path / "none.docx"), "-o", str(tmp_path / "w")]) == 1
    err = capsys.readouterr().err
    assert "✗ ここで止まりました（入力ファイルを確かめる）" in err


def test_progress_bar():
    # 進み具合のバー：罫線、左から溜まる # と右端の割合、罫線
    import io

    from reflow.progress import Progress, render_bar

    top, bar, bottom = render_bar(0.25, 60)
    assert top == bottom == "-" * 60
    assert bar.endswith(" 25%") and len(bar) == 60
    assert bar.startswith("#" * 14) and bar[14] == " "
    assert render_bar(1.0, 60)[1].endswith("100%")
    from reflow.progress import _fit

    assert _fit("あいうえお", 6) == "あい…"  # 全角は2文字分の幅で数える

    class Tty(io.StringIO):
        def isatty(self):
            return True

    out = Tty()
    p = Progress(4, out=out)
    with p.step("一つめ"):
        pass
    step = p.begin("二つめ")
    step.note("半分まで", 0.5)
    assert p.fraction() == 0.375  # （終わった段階 1 + 実行中の段階の進み具合 0.5）÷ 4
    assert "38%" in out.getvalue()
