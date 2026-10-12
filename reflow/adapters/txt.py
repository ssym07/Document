"""txt を読み取る。docx / PDF と同じ形（Pandoc の AST と DocxInfo）で返す。

- 段落は空行（と改ページ）で区切る。段落の中の改行はつなげる（英語は空白を挟み、日本語はそのまま続ける）
- 文字コードは UTF-8（BOM 付きも）、UTF-16（BOM 付き）、Shift_JIS、EUC-JP の順に試す
- 見出しは推定しない（文字の大きさなどの手がかりがないため。すべて本文として扱う）
- txt の中の * や # は、Markdown の記号ではなく文字として扱う（書き出すときに Pandoc がエスケープする）
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from pathlib import Path

from ..ast import Element
from .docx import DocxInfo, Paragraph

ENCODINGS = ("utf-8-sig", "cp932", "euc_jp")  # cp932 は Windows の Shift_JIS（機種依存文字も読める）


class TxtError(RuntimeError):
    pass


def decode(data: bytes) -> tuple[str, str]:
    """文字列と、読めた文字コードの名前。"""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    for enc in ENCODINGS:
        try:
            return data.decode(enc), {"utf-8-sig": "utf-8", "cp932": "shift_jis"}.get(enc, enc)
        except UnicodeDecodeError:
            continue
    raise TxtError("文字コードを判定できませんでした（UTF-8、UTF-16、Shift_JIS、EUC-JP のどれでもない）")


def _wide(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in ("W", "F")


def _join(lines: list[str]) -> str:
    """段落の中の行をつなげる。行の境目の両側が日本語なら空白を入れない。"""
    out = ""
    for line in lines:
        if out and not (_wide(out[-1]) and _wide(line[0])):
            out += " "
        out += line
    return out


def paragraphs(text: str) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    out = []
    for chunk in re.split(r"\n[ \t　]*\n", text):
        lines = [ln.strip(" \t　") for ln in chunk.split("\n")]
        lines = [ln for ln in lines if ln]
        if lines:
            out.append(_join(lines))
    return out


def _inlines(text: str) -> list[Element]:
    out: list[Element] = []
    for i, word in enumerate(text.split()):
        if i:
            out.append({"t": "Space"})
        out.append({"t": "Str", "c": word})
    return out


def read(path: Path) -> tuple[dict, DocxInfo, str]:
    """AST、段落の情報、読めた文字コード。"""
    text, encoding = decode(path.read_bytes())
    paras = paragraphs(text)
    blocks = [{"t": "Para", "c": _inlines(p)} for p in paras]
    info = DocxInfo(
        paragraphs=[Paragraph(text=p, size=None, bold=False, style=None, numbered=False) for p in paras],
        anchored=[], heading_styles_used=0, comments=0, insertions=0, deletions=0, merged_tables=0,
        styles_used=Counter(),
    )
    return {"pandoc-api-version": [1, 23, 1], "meta": {}, "blocks": blocks}, info, encoding
