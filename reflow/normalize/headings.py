"""見出しの推定。

見出しスタイルを使っていない文書で、文字サイズと太字から見出しを推定する。
推定した見出しには、要確認の印（heading-inferred）を付ける。
"""

from __future__ import annotations

from collections import Counter

from .. import ast
from ..adapters.docx import DocxInfo, Paragraph
from ..ast import Element

MAX_LEN = 60  # これより長い段落は見出しとみなさない
BOLD_MAX_LEN = 30  # 本文と同じ大きさの太字は、さらに短いものだけ
SENTENCE_END = tuple("。．.、,，：:;；")


def body_size(paragraphs: list[Paragraph]) -> float | None:
    """本文の文字サイズ（文字数で重み付けした最頻値）。"""
    c: Counter = Counter()
    for p in paragraphs:
        if p.size is not None:
            c[p.size] += len(p.text)
    return c.most_common(1)[0][0] if c else None


def candidates(paragraphs: list[Paragraph]) -> dict[str, int]:
    """見出しと推定した段落（空白を除いた文字列 → レベル）。"""
    body = body_size(paragraphs)
    if body is None:
        return {}
    big: dict[str, float] = {}
    bold: set[str] = set()
    for p in paragraphs:
        text = p.text.strip()
        if not text or p.numbered or p.size is None or len(text) > MAX_LEN or text.endswith(SENTENCE_END):
            continue
        key = ast.squash(text)
        if p.size >= body + 1:
            big[key] = p.size
        elif p.bold and p.size >= body and len(text) <= BOLD_MAX_LEN:
            bold.add(key)
    sizes = sorted(set(big.values()), reverse=True)
    level_of = {s: min(i + 1, 6) for i, s in enumerate(sizes)}
    out = {k: level_of[s] for k, s in big.items()}
    bold_level = min(len(sizes) + 1, 6)
    out.update({k: bold_level for k in bold})
    return out


def _strip_strong(inlines: list[Element]) -> list[Element]:
    """全体が太字になっている段落から、太字の包みを外す。"""
    core = [x for x in inlines if x["t"] not in ("Space", "SoftBreak")]
    if len(core) == 1 and core[0]["t"] == "Strong":
        return core[0]["c"]
    return inlines


def infer(doc: dict, info: DocxInfo) -> list[str]:
    """推定した見出しの文字列を返す。見出しが1つでもある文書では何もしない。"""
    if info.heading_styles_used or any(el["t"] == "Header" for el in ast.iter_elements(doc["blocks"])):
        return []
    found = candidates(info.paragraphs)
    if not found:
        return []
    inferred: list[str] = []
    blocks: list[Element] = []
    for b in doc["blocks"]:
        if b["t"] in ("Para", "Plain"):
            key = ast.squash(ast.stringify(b, math=False))
            if key in found:
                h = {"t": "Header", "c": [found[key], ast.attr(), _strip_strong(b["c"])]}
                blocks.append(ast.review([h], "heading-inferred"))
                inferred.append(ast.stringify(b))
                continue
        blocks.append(b)
    doc["blocks"] = blocks
    return inferred
