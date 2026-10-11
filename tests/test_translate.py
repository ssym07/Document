import re

import pytest
import yaml

from conftest import needs_pandoc
from reflow import cli
from reflow.translate import translate

pytestmark = needs_pandoc

SOURCE = """---
title: A Test Paper
---

# Introduction

Phytochromes regulate many responses.^1,2^ The change is $\\Delta S > 0$ as shown in @fig:setup.

![A red square.](media/fig-001.png){#fig:setup width="40%"}

- First item of a list.

既に日本語の段落。

# References

1\\. Smith J. A paper title. *J. Test* 2020.
"""


class FakeEngine:
    """訳文の代わりに「訳:」を付けて返す（記号 ⟦n⟧ はそのまま残す）。"""

    name = "fake"

    def __init__(self, drop_marks: bool = False):
        self.calls: list[str] = []
        self.closed = False
        self.drop_marks = drop_marks

    def translate(self, text: str) -> str:
        self.calls.append(text)
        out = "訳:" + text
        return re.sub(r"⟦\d+⟧", "", out) if self.drop_marks else out

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def work(tmp_path):
    d = tmp_path / "work"
    (d / "media").mkdir(parents=True)
    (d / "media" / "fig-001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (d / "document.md").write_text(SOURCE, encoding="utf-8")
    return d


def ja(work):
    return (work / "document.ja.md").read_text(encoding="utf-8")


def test_translates_and_protects(work):
    engine = FakeEngine()
    stats = translate(work, lambda: engine)
    text = ja(work)
    assert engine.closed  # 訳し終えたらモデルを解放する
    assert 'title: "訳:A Test Paper"' in text
    assert "# 訳:Introduction" in text
    # 数式・引用番号・図の参照は、記号にして守り、元に戻す
    assert not any("$" in c or "@fig" in c or "^1,2^" in c for c in engine.calls)
    assert "^1,2^" in text and "$\\Delta S > 0$" in text and "@fig:setup" in text
    assert "![訳:A red square.](media/fig-001.png)" in text
    assert "- 訳:First item of a list." in text
    # 日本語の段落と参考文献の一覧は訳さない
    assert "既に日本語の段落。" in text and "訳:既に" not in text
    assert "訳:Smith" not in text and "# 訳:References" in text
    assert "lang: ja" in text
    assert stats.translated == len(engine.calls)
    assert (work / "document.md").read_text(encoding="utf-8") == SOURCE  # 原文はそのまま


def test_cache_retranslates_only_changed(work):
    translate(work, lambda: FakeEngine())
    md = work / "document.md"
    md.write_text(md.read_text(encoding="utf-8").replace("First item", "Changed item"), encoding="utf-8")
    engine = FakeEngine()
    stats = translate(work, lambda: engine)
    assert engine.calls == ["Changed item of a list."]
    assert stats.cached >= 3
    cache = yaml.safe_load((work / "translations" / "ja.yaml").read_text(encoding="utf-8"))
    assert any(v["source"] == "Changed item of a list." for v in cache.values())


def test_engine_not_loaded_when_everything_is_cached(work):
    translate(work, lambda: FakeEngine())
    loaded = []
    translate(work, lambda: loaded.append(1) or FakeEngine())
    assert not loaded  # 訳すものがなければ、モデルを読み込まない


def test_hand_edits_are_kept(work):
    translate(work, lambda: FakeEngine())
    out = work / "document.ja.md"
    out.write_text(out.read_text(encoding="utf-8").replace("訳:First item of a list.", "最初の項目（手で直した）"),
                   encoding="utf-8")
    # 原文は変えずに訳し直しても、手で直した訳は残る
    translate(work, lambda: FakeEngine())
    assert "最初の項目（手で直した）" in ja(work)
    # 原文が変わったら、手で直した訳を残して、確かめる印を付ける
    md = work / "document.md"
    md.write_text(md.read_text(encoding="utf-8").replace("First item", "Changed item"), encoding="utf-8")
    stats = translate(work, lambda: FakeEngine())
    text = ja(work)
    assert '[最初の項目（手で直した）]{.review reason="translation-outdated"}' in text
    assert stats.outdated


def test_structure_change_writes_new_file(work):
    translate(work, lambda: FakeEngine())
    out = work / "document.ja.md"
    out.write_text(out.read_text(encoding="utf-8") + "\n手で足した段落。\n", encoding="utf-8")
    stats = translate(work, lambda: FakeEngine())
    assert stats.new_file == work / "document.ja.new.md"
    assert "手で足した段落。" in ja(work)  # 手で直したファイルは上書きしない


def test_failed_restore_keeps_original(work):
    stats = translate(work, lambda: FakeEngine(drop_marks=True))
    text = ja(work)
    assert stats.failed
    assert 'reason="translation-failed"' in text
    assert "$\\Delta S > 0$" in text  # 数式を失わない


def test_build_from_translation(work, tmp_path):
    translate(work, lambda: FakeEngine())
    from reflow.render.typst import to_typst
    from reflow.profile import load

    typ = to_typst(work, load("paper"), source="document.ja.md")
    assert "訳:Introduction" in typ
    out = tmp_path / "x.pdf"
    with pytest.raises(SystemExit):
        cli.main(["build", str(work), "--lang", "en", "-o", str(out)])  # 英語の訳文はない
