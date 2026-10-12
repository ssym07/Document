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

Yuji Okuda,^1^ Risako Miyoshi, Takanari Kamo, and Masashi Unno\*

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

    def __init__(self, drop_marks: bool = False, repeat_marks: bool = False, drop_sup: bool = False):
        self.calls: list[str] = []
        self.closed = False
        self.drop_marks = drop_marks
        self.repeat_marks = repeat_marks
        self.drop_sup = drop_sup

    def translate(self, text: str) -> str:
        self.calls.append(text)
        out = "訳:" + text
        if self.repeat_marks:  # 単位を繰り返す訳のように、記号を2回使う
            out = re.sub(r"(⟦\d+⟧)", r"\1 \1", out)
        if self.drop_sup:  # 引用番号を落とす
            out = re.sub(r"\^[\d,]+\^", "", out)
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
    # 数式・図の参照は、記号にして守り、元に戻す（上付きはそのまま訳させる）
    assert not any("$" in c or "@fig" in c for c in engine.calls)
    assert any("^1,2^" in c for c in engine.calls)
    assert "^1,2^" in text and "$\\Delta S > 0$" in text and "@fig:setup" in text
    assert "![訳:A red square.](media/fig-001.png)" in text
    assert "- 訳:First item of a list." in text
    # 日本語の段落と参考文献の一覧は訳さない
    assert "既に日本語の段落。" in text and "訳:既に" not in text
    assert "訳:Smith" not in text and "# 訳:References" in text
    assert "lang: ja" in text
    # 著者の一覧は訳さない（名前を漢字に推測して変えてしまうため）
    assert "Yuji Okuda,^1^ Risako Miyoshi" in text and "訳:Yuji" not in text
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
        cli.main(["build", str(work), "--lang", "ja", "-o", str(out)])  # --lang はなくなった（訳文があれば訳文から組む）


def test_repeated_marks_are_restored(work):
    # 同じ記号を2回使った訳（「1166 and 1112 cm⟦1⟧」→「1166 cm⟦1⟧ と 1112 cm⟦1⟧」）も戻す
    stats = translate(work, lambda: FakeEngine(repeat_marks=True))
    assert not stats.failed
    assert ja(work).count("$\\Delta S > 0$") == 2


def test_dropped_citation_is_flagged(work):
    # 引用番号の上付きが訳文で減ったら、訳文を使いつつ、確かめる印を付ける
    stats = translate(work, lambda: FakeEngine(drop_sup=True))
    assert stats.checks
    assert 'reason="translation-check"' in ja(work)


def test_failed_paragraph_is_retranslated_next_time(work):
    # 訳せずに原文のまま残した段落は、手で直したものとはみなさず、次は訳し直す
    translate(work, lambda: FakeEngine(drop_marks=True))
    stats = translate(work, lambda: FakeEngine())
    assert not stats.failed and not stats.outdated and stats.kept_edits == 0
    assert "translation-failed" not in ja(work)


def test_translate_checkpoints(work, capsys):
    from reflow.progress import Progress

    translate(work, lambda: FakeEngine(), progress=Progress(4))
    err = capsys.readouterr().err
    assert "▶ 原文を読み" in err and "▶ PLaMo 翻訳のモデルを読み込む" in err
    assert "▶ 訳す" in err and "▶ 訳文を元に戻して書き出す" in err
    assert err.count("✓") == 4
    # 訳すものがなくても、段階はそろえる（モデルの読み込みと翻訳は「不要」）
    translate(work, lambda: FakeEngine(), progress=Progress(4))
    err = capsys.readouterr().err
    assert err.count("✓") == 4 and "不要" in err


def test_counts_translated_chars(work, capsys):
    from reflow.progress import Progress

    stats = translate(work, lambda: FakeEngine(), progress=Progress(4))
    assert stats.source_chars > 0 and stats.ja_chars > 0
    assert f"{stats.source_chars:,} 文字を訳した" in capsys.readouterr().err
    stats = translate(work, lambda: FakeEngine())  # 前の訳を使うだけなら 0 文字
    assert stats.source_chars == 0


def test_streaming_engine_reports_progress(work):
    seen = []

    class Streaming(FakeEngine):
        def translate(self, text, on_progress=None):
            out = super().translate(text)
            for k in range(1, len(out) + 1):
                on_progress(out[:k])
                seen.append(k)
            return out

    stats = translate(work, lambda: Streaming())
    assert seen and stats.translated and stats.ja_chars > 0
