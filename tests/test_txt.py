from conftest import needs_pandoc
from reflow.adapters import txt
from reflow.convert import convert
from reflow.profile import load


def test_paragraphs_split_on_blank_lines_and_join_lines():
    text = "The sum of the entropy\nof a system.\n\n  \n日本語の文が\n途中で折り返されている。\r\n\r\nlast\fpage two"
    assert txt.paragraphs(text) == [
        "The sum of the entropy of a system.",
        "日本語の文が途中で折り返されている。",
        "last",
        "page two",
    ]


def test_decode_detects_encodings():
    s = "エントロピー"
    assert txt.decode(s.encode("utf-8")) == (s, "utf-8")
    assert txt.decode(("﻿" + s).encode("utf-8")) == (s, "utf-8")
    assert txt.decode(s.encode("cp932")) == (s, "shift_jis")
    assert txt.decode(s.encode("utf-16")) == (s, "utf-16")


@needs_pandoc
def test_convert_txt(tmp_path):
    src = tmp_path / "note.txt"
    src.write_text("Heading-like line\n\nBody with *stars* and # hash.\nNext line.\n", encoding="cp932")
    out = tmp_path / "work"
    convert(src, out, load("manual"))
    md = (out / "document.md").read_text(encoding="utf-8")
    assert "Heading-like line" in md and "\n# " not in md  # 見出しは推定しない
    assert r"\*stars\*" in md  # txt の記号は文字のまま
    assert "Body with \\*stars\\* and \\# hash. Next line." in md
