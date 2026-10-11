"""Pandoc AST（JSON）を扱うための小さな道具。

要素は {"t": 型, "c": 中身} の辞書。属性は [id, [classes], [[key, value], ...]]。
"""

from __future__ import annotations

from typing import Any, Callable, Iterator

Element = dict[str, Any]

BLOCK_TYPES = {
    "Plain", "Para", "LineBlock", "CodeBlock", "RawBlock", "BlockQuote", "OrderedList",
    "BulletList", "DefinitionList", "Header", "HorizontalRule", "Table", "Figure", "Div",
}


# --- 生成 -----------------------------------------------------------------


def attr(id_: str = "", classes: list[str] | None = None, kv: dict[str, str] | None = None) -> list:
    return [id_, list(classes or []), [[k, v] for k, v in (kv or {}).items()]]


def div(blocks: list[Element], *, classes: list[str] | None = None, kv: dict[str, str] | None = None) -> Element:
    return {"t": "Div", "c": [attr("", classes, kv), blocks]}


def para_text(text: str) -> Element:
    return {"t": "Para", "c": [{"t": "Str", "c": text}]}


def review(blocks: list[Element], reason: str) -> Element:
    return div(blocks, classes=["review"], kv={"reason": reason})


# --- 属性 -----------------------------------------------------------------


def get_attr(el: Element) -> list | None:
    """要素の属性を返す（属性を持たない要素は None）。"""
    t, c = el.get("t"), el.get("c")
    if t in ("Div", "Span", "CodeBlock", "Code", "Table", "Figure"):
        return c[0]
    if t == "Header":
        return c[1]
    if t in ("Image", "Link"):
        return c[0]
    return None


def kv_get(a: list, key: str) -> str | None:
    for k, v in a[2]:
        if k == key:
            return v
    return None


def kv_del(a: list, key: str) -> None:
    a[2] = [[k, v] for k, v in a[2] if k != key]


def has_class(el: Element, cls: str) -> bool:
    a = get_attr(el)
    return a is not None and cls in a[1]


# --- 走査 -----------------------------------------------------------------


def iter_elements(node: Any) -> Iterator[Element]:
    """前順ですべての要素を返す。"""
    if isinstance(node, dict):
        if "t" in node:
            yield node
        for v in node.values():
            yield from iter_elements(v)
    elif isinstance(node, list):
        for v in node:
            yield from iter_elements(v)


def is_block_list(node: Any) -> bool:
    return (
        isinstance(node, list)
        and len(node) > 0
        and all(isinstance(x, dict) and x.get("t") in BLOCK_TYPES for x in node)
    )


def map_block_lists(node: Any, fn: Callable[[list[Element]], list[Element]]) -> Any:
    """ブロックの並びを、内側から順に fn で置き換える。"""
    if isinstance(node, dict):
        for k, v in node.items():
            node[k] = map_block_lists(v, fn)
        return node
    if isinstance(node, list):
        node = [map_block_lists(v, fn) for v in node]
        if is_block_list(node):
            node = fn(node)
        return node
    return node


# --- 文字列化 ---------------------------------------------------------------


def stringify(node: Any, *, math: bool = True) -> str:
    """要素の文字だけを取り出す（pandoc.utils.stringify と同じ考え方）。

    math=False にすると数式を飛ばす（docx の XML から取った文字と照合するとき）。
    """
    out: list[str] = []

    def go(n: Any) -> None:
        if isinstance(n, list):
            for x in n:
                go(x)
            return
        if not isinstance(n, dict) or "t" not in n:
            return
        t, c = n["t"], n.get("c")
        if t == "Str":
            out.append(c)
        elif t in ("Space", "SoftBreak", "LineBreak"):
            out.append(" ")
        elif t == "Code" or (t == "Math" and math):
            out.append(c[1])
        elif t == "Math":
            return
        elif t == "Note":
            return
        elif t in ("Image", "Link", "Span"):
            go(c[1])
        elif t == "Header":
            go(c[2])
        elif t in ("Div", "Figure"):
            go(c[-1])
        elif t == "Quoted":
            go(c[1])
        elif t == "Cite":
            go(c[1])
        elif t == "RawInline" or t == "RawBlock":
            return
        else:
            go(c)

    go(node)
    return "".join(out)


def squash(text: str) -> str:
    """空白を除いた文字列（日本語の段落を照合するため）。"""
    return "".join(text.split())
