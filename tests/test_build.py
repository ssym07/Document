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
    assert "#block(width: 100%, align(center)[" in typ  # 中央にあった画像だけ中央に置く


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
    assert cli.main(["translate", str(sample)]) == 2
    assert cli.main(["reorder", str(sample)]) == 2


@needs_typst
def test_toc_is_skipped_with_few_headings(sample, tmp_path):
    # 見出しが1つだけなら、目次だけのページを作らない
    (sample / "document.md").write_text("---\ntitle: 表題\n---\n\n# 唯一の見出し\n\n本文。\n", encoding="utf-8")
    out = tmp_path / "out.pdf"
    assert cli.main(["build", str(sample), "--profile", "manual", "-o", str(out)]) == 0
    assert len(re.findall(rb"/Type\s*/Page\b", out.read_bytes())) == 1
