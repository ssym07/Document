"""要確認の印を付ける。

- 結合セルのある表 → table-merged-cells
- テキストボックスの中身 → lost-textbox（中身を、付いていた段落の後ろに出す）
- グラフ、SmartArt、埋め込みオブジェクト → lost-chart（置き場所を示す段落を入れる）
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import ast
from ..adapters.docx import Anchored
from ..ast import Element

LOST_LABEL = {
    "chart": "グラフ",
    "smartart": "SmartArt",
    "object": "埋め込みオブジェクト",
}


@dataclass
class ReviewStats:
    merged_tables: int = 0
    textboxes: int = 0
    lost: list[Anchored] = field(default_factory=list)  # 本文に入れた「取り出せなかった」印
    unplaced: list[Anchored] = field(default_factory=list)  # 付いていた段落が見つからなかったもの


def _table_cells(table: Element) -> list[list]:
    c = table["c"]
    rows = list(c[3][1])  # TableHead
    for body in c[4]:  # TableBody: [attr, rowHeadCols, headRows, bodyRows]
        rows += body[2] + body[3]
    rows += c[5][1]  # TableFoot
    return [cell for row in rows for cell in row[1]]


def has_merged_cells(table: Element) -> bool:
    return any(cell[2] > 1 or cell[3] > 1 for cell in _table_cells(table))


def mark_merged_tables(doc: dict, stats: ReviewStats) -> None:
    def fn(blocks: list[Element]) -> list[Element]:
        out = []
        for b in blocks:
            if b["t"] == "Table" and has_merged_cells(b):
                stats.merged_tables += 1
                out.append(ast.review([b], "table-merged-cells"))
            else:
                out.append(b)
        return out

    doc["blocks"] = ast.map_block_lists(doc["blocks"], fn)


def _key(b: Element) -> str:
    return ast.squash(ast.stringify(b, math=False))


def _placeholder(item: Anchored) -> Element:
    label = LOST_LABEL.get(item.kind, item.kind)
    return ast.review([ast.para_text(f"（{label}を取り出せませんでした。元の文書で内容を確認してください）")], "lost-chart")


def attach_anchored(doc: dict, items: list[Anchored], stats: ReviewStats) -> None:
    existing = {_key(b) for b in ast.iter_elements(doc["blocks"]) if b["t"] in ("Para", "Plain")}
    for item in items:
        if item.kind == "textbox":
            if all(ast.squash(t) in existing for t in item.texts):
                # Pandoc が本文に出している場合は、その段落に印を付ける
                keys = {ast.squash(t) for t in item.texts}
                _wrap_matching(doc, keys)
                stats.textboxes += 1
                continue
            new = ast.review([ast.para_text(t) for t in item.texts], "lost-textbox")
            stats.textboxes += 1
        else:
            new = _placeholder(item)
            stats.lost.append(item)
        if not _insert_after(doc, ast.squash(item.anchor), new):
            doc["blocks"].append(new)
            stats.unplaced.append(item)


def _insert_after(doc: dict, anchor: str, new: Element) -> bool:
    done = False

    def fn(blocks: list[Element]) -> list[Element]:
        nonlocal done
        if done:
            return blocks
        for i, b in enumerate(blocks):
            if b["t"] in ("Para", "Plain") and _key(b) == anchor:
                done = True
                return blocks[: i + 1] + [new] + blocks[i + 1 :]
        return blocks

    doc["blocks"] = ast.map_block_lists(doc["blocks"], fn)
    return done


def _wrap_matching(doc: dict, keys: set[str]) -> None:
    def fn(blocks: list[Element]) -> list[Element]:
        return [
            ast.review([b], "lost-textbox") if b["t"] in ("Para", "Plain") and _key(b) in keys else b
            for b in blocks
        ]

    doc["blocks"] = ast.map_block_lists(doc["blocks"], fn)
