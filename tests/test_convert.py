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
    assert text.count("media/fig-001.png") == 3  # 1・3・5枚目は同じ中身
    assert "media/fig-002.png" in text


def test_review_marks(styled):
    text = md(styled)
    assert '::: {.review reason="table-merged-cells"}\n+---' in text
    assert '::: {.review reason="lost-textbox"}\nテキストボックスの中身\n:::' in text
    assert '::: {.review reason="lost-chart"}' in text
    # テキストボックスは、付いていた段落の直後に出る
    assert text.index("本文の途中にテキストボックスがある。") < text.index("テキストボックスの中身")


def test_floating_images_are_split_from_text(styled):
    text = md(styled)
    # 回り込みの画像は、横に並んでいた段落と一緒に囲む（画像を先頭に）
    assert (
        '::: {.wrap side="right"}\n![](media/fig-002.png){width="1.0in" height="1.0in"}\n\n'
        "1.  **Tewameter**\n\n右の写真のように、プローブを当てて測る。右の写真"
    ) in text
    # 画像の高さを超えた段落は、囲みの外に出る
    assert ":::\n\n回り込みの後の段落。" in text
    # 回り込みでない浮動配置の画像は、付いていた段落の直後に置く
    assert "横に長い写真：\n\n![](media/fig-001.png)" in text
    report = (styled / "report.md").read_text(encoding="utf-8")
    assert "| 本文を回り込ませた画像 | 1 |" in report
    assert "| 浮動配置の画像 | 1 |" in report
    assert "| 文字と同じ段落にあった画像 | 2 |" in report
    assert "| 本文より幅の広い画像 | 1 |" in report


def test_wide_image_fits_text_width(styled):
    assert '![](media/fig-001.png){.center width="100%"}' in md(styled)


def test_report(styled):
    report = (styled / "report.md").read_text(encoding="utf-8")
    assert "| テキストボックス | 1 |" in report
    assert "| グラフ | 1 |" in report
    assert "| 結合セルのある表 | 1 |" in report
    assert "| 変更履歴 | 挿入 1 / 削除 1 |" in report
    assert "| 重複した画像 | 3 |" in report
    assert "`lost-textbox`" in report


def test_inferred_headings(fixtures, tmp_path):
    out = tmp_path / "plain"
    convert(fixtures["plain"], out, load("paper"))
    text = md(out)
    # 先頭の一番大きな段落は、見出しではなくタイトルにする（見出しのレベルもずらさない）
    assert text.startswith("---\ntitle: 新しい測定方法の提案\n---")
    assert "| タイトル | 「新しい測定方法の提案」" in (out / "report.md").read_text(encoding="utf-8")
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


def test_broken_pdf(tmp_path):
    pytest.importorskip("pymupdf")
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4")
    with pytest.raises(ConvertError, match="PDFを開けませんでした"):
        convert(f, tmp_path / "w", load("manual"))
