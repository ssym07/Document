"""編集しやすい Markdown にするための、ブロックの整理。

- 見出し行の指定がない表は、1行目を見出し行にする（Wordの表の多くはこの指定がない）。
  結合セルがなければ、pipe table で書き出せるようになる。
- 表の列幅は捨てる（組版のときに決める。列幅があると pipe table で書き出せない）。
- 項目が1段落ずつのリストは、詰めたリストにする（項目の間の空行をなくす）。
- Pandoc が書き出した docx を読み戻したときの目次の見出し（TOC Heading）を除く。
"""

from __future__ import annotations

from .. import ast
from ..ast import Element


def promote_header_row(table: Element) -> bool:
    c = table["c"]
    head, bodies = c[3], c[4]
    if head[1] or len(bodies) != 1:
        return False
    rows = bodies[0][3]
    if len(rows) < 2 or bodies[0][2]:
        return False
    first = rows[0]
    if any(cell[2] > 1 or cell[3] > 1 for cell in first[1]):
        return False
    head[1] = [first]
    bodies[0][3] = rows[1:]
    return True


def drop_widths(table: Element) -> None:
    for spec in table["c"][2]:
        spec[1] = {"t": "ColWidthDefault"}


def _is_toc_heading(b: Element) -> bool:
    return b["t"] == "Header" and "TOC-Heading" in b["c"][1][1]


def _tighten(items: list[list[Element]]) -> None:
    if all(len(item) == 1 and item[0]["t"] == "Para" for item in items):
        for item in items:
            item[0]["t"] = "Plain"


def apply(doc: dict) -> None:
    doc["blocks"] = [b for b in doc["blocks"] if not _is_toc_heading(b)]
    for el in ast.iter_elements(doc["blocks"]):
        if el["t"] == "Table":
            promote_header_row(el)
            drop_widths(el)
        elif el["t"] == "BulletList":
            _tighten(el["c"])
        elif el["t"] == "OrderedList":
            _tighten(el["c"][1])
