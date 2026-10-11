import json

import pytest
import yaml

from conftest import needs_pandoc
from reflow.convert import ConvertError, convert
from reflow.profile import load

pytestmark = needs_pandoc


@pytest.fixture
def styled(fixtures, tmp_path):
    out = tmp_path / "work"
    convert(fixtures["styled"], out, load("manual"))
    return out


def md(out):
    return (out / "document.md").read_text(encoding="utf-8")


def test_workdir_layout(styled):
    for name in ("document.md", "meta.yaml", "report.md", "ast.json"):
        assert (styled / name).is_file()
    meta = yaml.safe_load((styled / "meta.yaml").read_text(encoding="utf-8"))
    assert meta["profile"] == "manual"
    assert meta["options"]["track_changes"] == "accept"
    assert meta["tools"]["pandoc"]
    json.loads((styled / "ast.json").read_text(encoding="utf-8"))


def test_body_elements(styled):
    text = md(styled)
    assert "title: 装置の取扱説明書" in text
    assert "# はじめに" in text and "## 準備" in text
    assert "[公式サイト](https://example.com/)" in text
    assert "$E = mc^{2}$" in text
    assert "[^1]: 旧型には対応していません。" in text
    assert "- 付属品を確認する\n- 設置場所を決める" in text  # 詰めたリスト
    assert "| 項目   | 値   |" in text  # 1行目を見出し行にして pipe table


def test_track_changes_accepted_by_default(styled):
    text = md(styled)
    assert "新しい装置" in text and "古い" not in text


@pytest.mark.parametrize("mode, expect, reject", [
    ("reject", "古い装置", "新しい"),
    ("both", "{.insertion", None),
])
def test_track_changes_modes(fixtures, tmp_path, mode, expect, reject):
    out = tmp_path / mode
    convert(fixtures["styled"], out, load("manual"), track_changes=mode)
    text = md(out)
    assert expect in text
    if reject:
        assert reject not in text


def test_style_map(styled):
    text = md(styled)
    # 続いた「注意」の2段落は、1つの囲みにまとまる
    assert "::: warning\n電源を切ってから作業すること。\n\n濡れた手で触れないこと。\n:::" in text
    assert "::: danger\n高電圧部に触れると感電します。\n:::" in text
    assert "::: steps\n1.  カバーを外す。\n2.  ネジを締める。\n3.  カバーを戻す。\n:::" in text
    assert "::: sidebar\n昔の製品について。\n:::" in text
    # 対応付けのないスタイルは普通の段落に戻し、レポートに出す
    assert "custom-style" not in text
    assert "この段落は社内メモのスタイル。" in text
    assert "「社内メモ」" in (styled / "report.md").read_text(encoding="utf-8")


def test_style_map_to_heading(fixtures, tmp_path):
    p = tmp_path / "p.yaml"
    p.write_text('name: custom\ninput:\n  docx:\n    style_map:\n      "コラム": h3\n      "社内メモ": drop\n', encoding="utf-8")
    out = tmp_path / "w"
    convert(fixtures["styled"], out, load(str(p)))
    text = md(out)
    assert "### 昔の製品について。" in text
    assert "社内メモ" not in text


def test_media_renamed_and_deduplicated(styled):
    assert sorted(f.name for f in (styled / "media").iterdir()) == ["fig-001.png", "fig-002.png"]
    text = md(styled)
    assert text.count("media/fig-001.png") == 2  # 1枚目と3枚目は同じ中身
    assert "media/fig-002.png" in text


def test_review_marks(styled):
    text = md(styled)
    assert '::: {.review reason="table-merged-cells"}\n+---' in text
    assert '::: {.review reason="lost-textbox"}\nテキストボックスの中身\n:::' in text
    assert '::: {.review reason="lost-chart"}' in text
    # テキストボックスは、付いていた段落の直後に出る
    assert text.index("本文の途中にテキストボックスがある。") < text.index("テキストボックスの中身")


def test_report(styled):
    report = (styled / "report.md").read_text(encoding="utf-8")
    assert "| テキストボックス | 1 |" in report
    assert "| グラフ | 1 |" in report
    assert "| 結合セルのある表 | 1 |" in report
    assert "| 変更履歴 | 挿入 1 / 削除 1 |" in report
    assert "| 重複した画像 | 1 |" in report
    assert "`lost-textbox`" in report


def test_inferred_headings(fixtures, tmp_path):
    out = tmp_path / "plain"
    convert(fixtures["plain"], out, load("paper"))
    text = md(out)
    assert '::: {.review reason="heading-inferred"}\n# 1. はじめに\n:::' in text
    assert "## 1.1 背景" in text
    assert "### 実験の条件" in text  # 本文と同じ大きさの太字は一番下のレベル
    assert "# 2. 測定方法" in text
    # 文中の太字や、句点で終わる長い太字の段落は見出しにしない
    assert "**重要**な点" in text
    assert "\n**太字だけの長い段落は" in text


def test_infer_headings_off(fixtures, tmp_path):
    p = tmp_path / "p.yaml"
    p.write_text("name: x\ninput:\n  docx:\n    infer_headings: false\n", encoding="utf-8")
    out = tmp_path / "w"
    convert(fixtures["plain"], out, load(str(p)))
    assert ".review" not in md(out)


def test_existing_document_is_protected(styled, fixtures):
    with pytest.raises(ConvertError, match="--force"):
        convert(fixtures["styled"], styled, load("manual"))
    convert(fixtures["styled"], styled, load("manual"), force=True)


def test_pdf_input_not_yet(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4")
    with pytest.raises(ConvertError, match="v0.2"):
        convert(f, tmp_path / "w", load("manual"))
