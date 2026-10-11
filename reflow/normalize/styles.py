"""Word のスタイル名を、Markdown の囲み（::: warning など）に対応付ける。

Pandoc（docx+styles）は、独自スタイルの段落を1段落ずつ
Div {custom-style="注意"} で包んで返す。ここでは

- 同じスタイルが続く段落を1つの囲みにまとめ、
- style_map にあるものはクラス名の囲みに、
- style_map にないものは包みを外して普通の段落に戻す。

style_map の値には、クラス名のほかに次のものを書ける。

- h1〜h6: 見出しにする（日本語版Wordの見出しスタイルが認識されないとき）
- unwrap: 包みを外す（何も書かないのと同じだが、レポートに出なくなる）
- drop: 段落ごと削除する
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .. import ast
from ..ast import Element


@dataclass
class StyleStats:
    mapped: Counter = field(default_factory=Counter)  # スタイル名 → 段落数
    unmapped: Counter = field(default_factory=Counter)


def _custom_style(el: Element) -> str | None:
    if el.get("t") != "Div":
        return None
    return ast.kv_get(el["c"][0], "custom-style")


def _to_header(block: Element, level: int) -> Element:
    inlines = block["c"] if block["t"] in ("Para", "Plain") else [{"t": "Str", "c": ast.stringify(block)}]
    return {"t": "Header", "c": [level, ast.attr(), inlines]}


def _transform(blocks: list[Element], style_map: dict[str, str], stats: StyleStats) -> list[Element]:
    out: list[Element] = []
    i = 0
    while i < len(blocks):
        name = _custom_style(blocks[i])
        if name is None:
            out.append(blocks[i])
            i += 1
            continue
        # 同じスタイルが続くところをまとめる
        group: list[Element] = []
        while i < len(blocks) and _custom_style(blocks[i]) == name:
            group.extend(blocks[i]["c"][1])
            i += 1

        target = style_map.get(name)
        if target is None:
            stats.unmapped[name] += len(group)
            out.extend(group)
            continue
        stats.mapped[name] += len(group)
        if target == "unwrap":
            out.extend(group)
        elif target == "drop":
            pass
        elif m := re.fullmatch(r"h([1-6])", target):
            out.extend(_to_header(b, int(m.group(1))) for b in group)
        elif target == "steps" and all(b["t"] in ("Para", "Plain") for b in group):
            items = [[{"t": "Plain", "c": b["c"]}] for b in group]
            ol = {"t": "OrderedList", "c": [[1, {"t": "Decimal"}, {"t": "Period"}], items]}
            out.append(ast.div([ol], classes=["steps"]))
        else:
            out.append(ast.div(group, classes=[target]))
    return out


def _unwrap_spans(node):
    """文字スタイル（Span {custom-style=...}）の包みを外す。"""
    if isinstance(node, dict):
        for k, v in node.items():
            node[k] = _unwrap_spans(v)
        return node
    if isinstance(node, list):
        out = []
        for x in node:
            x = _unwrap_spans(x)
            if isinstance(x, dict) and x.get("t") == "Span":
                a = x["c"][0]
                if ast.kv_get(a, "custom-style") is not None:
                    ast.kv_del(a, "custom-style")
                    if not a[0] and not a[1] and not a[2]:
                        out.extend(x["c"][1])
                        continue
            out.append(x)
        return out
    return node


def apply(doc: dict, style_map: dict[str, str]) -> StyleStats:
    stats = StyleStats()
    doc["blocks"] = ast.map_block_lists(doc["blocks"], lambda bl: _transform(bl, style_map, stats))
    doc["blocks"] = _unwrap_spans(doc["blocks"])
    # 表のスタイル（TableGrid など）は組版で決めるので捨てる
    for el in ast.iter_elements(doc["blocks"]):
        if el["t"] == "Table":
            ast.kv_del(el["c"][0], "custom-style")
    return stats
