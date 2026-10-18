"""sources.json：本文のブロックごとに、元のPDFでの位置（ページ、段、枠）を記録する。

取り込みのとき（adapters/pdf.py）に、組み立てたブロックの元の位置を記録しておき、
正規化を終えたあとの文書のブロックと、本文の文字（空白をそろえたもの）で突き合わせる。
図と表の画像は、画像のファイルで突き合わせる。

document.md を手で直したあとも、text_hash で対応を取り直せる（同じ本文の段落は同じ値になる）。
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict, deque

from . import ast
from .ast import Element

VERSION = 1
SECTION_NUMBER = re.compile(r"^\W{0,3}(\d{1,2}(?:\.\d{1,2}){0,3})\.?(?!\d)")


def normalize(text: str) -> str:
    """照合に使う本文（空白をそろえ、前後の空白を除く）。"""
    return " ".join(text.split())


def text_hash(text: str) -> str:
    return "sha1:" + hashlib.sha1(normalize(text).encode("utf-8")).hexdigest()


def _units(blocks: list[Element], kind: str = "") -> list[tuple[str, Element, str]]:
    """文書のブロックを、sources.json の単位（段落、見出し、リストの項目、図、表）に分ける。"""
    out: list[tuple[str, Element, str]] = []
    for b in blocks:
        t = b.get("t")
        if t == "Header":
            out.append(("heading", b, ast.stringify(b["c"][2])))
        elif t in ("Para", "Plain"):
            inlines = [i for i in b["c"] if i.get("t") not in ("Space", "SoftBreak", "LineBreak")]
            if inlines and all(i.get("t") == "Image" for i in inlines):
                out.append(("figure", b, ""))
            else:
                out.append((kind or "para", b, ast.stringify(b["c"])))
        elif t == "Figure":
            out.append(("figure", b, ast.stringify(b["c"][1][1])))
        elif t == "Table":
            out.append(("table", b, ""))
        elif t == "Div":
            classes = b["c"][0][1]
            out += _units(b["c"][1], "abstract" if "abstract" in classes else kind)
        elif t == "BlockQuote":
            out += _units(b["c"], kind)
        elif t in ("BulletList", "OrderedList"):
            items = b["c"] if t == "BulletList" else b["c"][1]
            for item in items:
                out += _units(item, "list-item")
    return out


def _images(el: Element) -> list[str]:
    return [i["c"][2][0] for i in ast.iter_elements([el]) if i.get("t") == "Image"]


def _column(box: list[float], width: float | None) -> str | None:
    """段の左右（ページの幅に対する位置）。"""
    if not width:
        return None
    x0, x1 = box[1], box[3]
    if x1 <= 0.55 * width:
        return "left"
    if x0 >= 0.45 * width:
        return "right"
    return "span"


def build(doc: dict, records: list[dict], *, pages: int, page_widths: list[float],
          renamed: dict[str, str]) -> dict:
    """正規化を終えた文書（doc）と、取り込みのときの記録（records）から、sources.json の中身を作る。

    renamed は、取り込みのときの画像の名前 → media/ の中の名前（画像の付け直しの結果）。
    """
    by_text: dict[str, deque[int]] = defaultdict(deque)
    by_image: dict[str, int] = {}
    tables: deque[int] = deque()
    for i, r in enumerate(records):
        if r.get("src"):
            by_image[renamed.get(r["src"], r["src"])] = i
        elif r["kind"] == "table":
            tables.append(i)
        else:
            by_text[normalize(r["text"])].append(i)
    used: set[int] = set()
    blocks = []
    section = None
    for kind, el, text in _units(doc["blocks"]):
        rec = None
        if kind == "figure":
            for src in _images(el):
                if src in by_image and by_image[src] not in used:
                    rec = by_image[src]
                    break
        elif kind == "table":
            rec = tables.popleft() if tables else None
        else:
            queue = by_text.get(normalize(text))
            while queue and queue[0] in used:
                queue.popleft()
            rec = queue.popleft() if queue else None
            if rec is None and len(normalize(text)) >= 30:  # 正規化で少し変わった段落は、書き出しで探す
                head = normalize(text)[:30]
                rec = next((i for i, r in enumerate(records)
                            if i not in used and not r.get("src") and normalize(r["text"]).startswith(head)), None)
        if kind == "heading":
            m = SECTION_NUMBER.match(text)
            section = m.group(1) if m else normalize(text)[:60]
        entry: dict = {"id": f"b{len(blocks) + 1:04d}", "kind": kind, "section": section}
        if rec is not None:
            used.add(rec)
            r = records[rec]
            if kind == "figure":
                entry["kind"] = r["kind"]  # 表の画像、数式の画像
            boxes = r["boxes"]
            entry["pages"] = [boxes[0][0], boxes[-1][0]] if boxes else None
            first = boxes[0] if boxes else None
            entry["column"] = _column(first, page_widths[first[0] - 1]) if first else None
            entry["bbox"] = boxes
            if r.get("label"):
                entry["label"] = r["label"]
        else:
            entry.update({"pages": None, "column": None, "bbox": []})
        if kind == "figure":
            entry["media"] = next(iter(_images(el)), None)
        entry["text_hash"] = text_hash(text)
        entry["text_head"] = normalize(text)[:60]
        blocks.append(entry)
    return {"version": VERSION, "pdf_pages": pages, "blocks": blocks}
