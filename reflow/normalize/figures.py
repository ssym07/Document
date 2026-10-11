"""画像を本文の流れから切り離し、Wordでの位置を残す。

Wordでは、写真を段落に浮動配置（右に置いて本文を回り込ませる）することが多い。
Pandoc はその位置を捨てて、画像を段落の文字の中に入れてしまうので、
そのまま組むと「背の高い1文字」になって行が崩れる。そこで、

- 文字と同じ段落に入っている画像は、その段落の直後に独立した段落として置く。
- 本文の幅を超える画像は、幅を本文に合わせる。
- 本文を横に回り込ませていた画像は、Wordで横に並んでいた段落と一緒に
  `::: {.wrap side="right"}` で囲む（組版では本文と画像を左右に並べる）。
- それ以外の画像は、Wordでの位置に合わせて `.center` / `.right` を付ける（付けなければ左）。
- 回り込みでない画像の幅は、Wordの本文の幅に対する割合（width="NN%"）にする。
  組版のときに、段組みなら段の幅に換算する（PDFから取り込んだときと同じ書き方）。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .. import ast
from ..adapters.docx import DocxInfo, Picture
from ..ast import Element
from .headings import body_size

BLANK = {"Space", "SoftBreak", "LineBreak"}
# 回り込みの囲みに入れない（ここで回り込みを終える）ブロック
STOP = {"Header", "HorizontalRule", "Table", "Figure", "CodeBlock", "RawBlock", "Div"}


@dataclass
class FigureStats:
    floating: int = 0  # Wordで浮動配置だった画像
    split: int = 0  # 文字から切り離した画像
    resized: int = 0  # 本文の幅に合わせた画像
    wrapped: int = 0  # 本文を回り込ませた画像


def _strip(inlines: list[Element]) -> list[Element]:
    while inlines and inlines[0]["t"] in BLANK:
        inlines = inlines[1:]
    while inlines and inlines[-1]["t"] in BLANK:
        inlines = inlines[:-1]
    return inlines


def _split(blocks: list[Element], stats: FigureStats) -> list[Element]:
    out: list[Element] = []
    for b in blocks:
        if b["t"] not in ("Para", "Plain"):
            out.append(b)
            continue
        images = [x for x in b["c"] if x["t"] == "Image"]
        text = _strip([x for x in b["c"] if x["t"] != "Image"])
        if not images or not text:
            out.append(b)
            continue
        stats.split += len(images)
        out.append({"t": b["t"], "c": text})
        out.extend({"t": "Para", "c": [img]} for img in images)
    return out


def _inches(value: str | None) -> float | None:
    m = re.fullmatch(r"([\d.]+)(in|cm|mm|pt|px)?", value or "")
    if not m:
        return None
    n = float(m.group(1))
    return n * {"in": 1, None: 1 / 96, "px": 1 / 96, "cm": 1 / 2.54, "mm": 1 / 25.4, "pt": 1 / 72}[m.group(2)]


def _fit(doc: dict, text_width: float, stats: FigureStats) -> None:
    for el in ast.iter_elements(doc["blocks"]):
        if el["t"] != "Image":
            continue
        a = el["c"][0]
        width = _inches(ast.kv_get(a, "width"))
        if width and width > text_width:
            ast.kv_del(a, "width")
            ast.kv_del(a, "height")
            a[2].append(["width", "100%"])
            stats.resized += 1


# --- 回り込み -----------------------------------------------------------------


def _is_image_para(b: Element, img: Element | None = None) -> bool:
    if b["t"] not in ("Para", "Plain") or len(b["c"]) != 1 or b["c"][0]["t"] != "Image":
        return False
    return img is None or b["c"][0] is img


def _remove(block: Element, img: Element) -> Element | None:
    """block の中から、img だけの段落を取り除く。block そのものがその段落なら None。"""
    if _is_image_para(block, img):
        return None
    ast.map_block_lists(block, lambda bl: [b for b in bl if not _is_image_para(b, img)])
    return block


def _text_lines(inlines: list[Element], per_line: float) -> int:
    """段落が何行になるか。半角の文字は全角の半分の幅として数える。"""
    lines, segment = 0, []
    for x in inlines + [{"t": "LineBreak"}]:
        if x["t"] == "LineBreak":
            text = ast.stringify(segment)
            width = sum(0.5 if ord(ch) < 0x2000 else 1 for ch in text)
            lines += max(1, math.ceil(width / per_line))
            segment = []
        else:
            segment.append(x)
    return lines


def _lines(b: Element, per_line: float) -> int | None:
    """Wordで横に並んでいたときの行数の見積もり。回り込みに入れないブロックは None。"""
    t = b["t"]
    if t in ("Para", "Plain"):
        if any(x["t"] == "Math" and x["c"][0]["t"] == "DisplayMath" for x in b["c"]):
            return 3
        if any(x["t"] == "Image" for x in b["c"]):
            return None
        return _text_lines(b["c"], per_line)
    if t in ("BulletList", "OrderedList"):
        items = b["c"] if t == "BulletList" else b["c"][1]
        total = 0
        for item in items:
            for x in item:
                n = _lines(x, per_line - 2)  # 番号と字下げの分
                if n is None:
                    return None
                total += n
        return total
    return None


def _wrap(blocks: list[Element], pictures: dict[int, Picture], line: float, size: float,
          stats: FigureStats) -> list[Element]:
    out: list[Element] = []
    i = 0
    while i < len(blocks):
        b = blocks[i]
        found = next((x for x in ast.iter_elements(b) if x["t"] == "Image" and id(x) in pictures), None)
        if found is None:
            out.append(b)
            i += 1
            continue
        pic = pictures.pop(id(found))
        per_line = max(pic.beside * 72 / size, 4)
        budget = (pic.offset_y + pic.height) * 72
        head = _remove(b, found)
        # 画像が付いていた段落から切り離されて、直前に残っているときは、その段落から並べる
        if head is None and out and pic.anchor.strip() and _lines(out[-1], per_line) is not None \
                and ast.squash(ast.stringify(out[-1])) == ast.squash(pic.anchor):
            head = out.pop()
        candidates = ([head] if head is not None else []) + blocks[i + 1:]
        body: list[Element] = []
        used = 0.0
        for k, c in enumerate(candidates):
            if used >= budget:
                break
            # 次の回り込みの画像が付いている段落（直後にその画像がある段落）は、次の囲みに回す
            nxt = candidates[k + 1] if k + 1 < len(candidates) else None
            anchors_next = nxt is not None and _is_image_para(nxt) and _has_wrap(nxt, pictures)
            stop = c["t"] in STOP or (k and _has_wrap(c, pictures)) or (k and anchors_next)
            n = None if stop else _lines(c, per_line)
            if n is None:
                break
            body.append(c)
            used += n * line
        figure = {"t": "Para", "c": [found]}
        if not body:
            _mark(found, pic.side)
            out.extend(([head] if head is not None else []) + [figure])
            i += 1
            continue
        stats.wrapped += 1
        out.append(ast.div([figure] + body, classes=["wrap"], kv={"side": pic.side}))
        i += 1 + len(body) - (1 if head is not None else 0)
    return out


def _has_wrap(b: Element, pictures: dict[int, Picture]) -> bool:
    return any(x["t"] == "Image" and id(x) in pictures for x in ast.iter_elements(b))


def _mark(img: Element, side: str) -> None:
    if side in ("center", "right"):
        img["c"][0][1].append(side)


def _relative_widths(blocks: list[Element], text_width: float) -> None:
    """回り込みの囲みの外にある画像の幅を、本文の幅に対する割合にする。"""
    for b in blocks:
        if b["t"] == "Div" and ast.has_class(b, "wrap"):
            continue
        for el in ast.iter_elements(b):
            if el["t"] != "Image":
                continue
            a = el["c"][0]
            width = _inches(ast.kv_get(a, "width"))
            if width and not (ast.kv_get(a, "width") or "").endswith("%"):
                ast.kv_del(a, "width")
                ast.kv_del(a, "height")
                a[2].append(["width", f"{min(100, round(100 * width / text_width))}%"])


def place(doc: dict, info: DocxInfo) -> FigureStats:
    stats = FigureStats(floating=sum(p.floating for p in info.pictures))
    images = [el for el in ast.iter_elements(doc["blocks"]) if el["t"] == "Image"]
    doc["blocks"] = ast.map_block_lists(doc["blocks"], lambda bl: _split(bl, stats))
    if info.text_width:
        _fit(doc, info.text_width, stats)

    # Word の画像と Pandoc の Image は同じ順に並ぶ。数が合わないときは位置を使わない
    if len(images) != len(info.pictures):
        if info.text_width:
            _relative_widths(doc["blocks"], info.text_width)
        return stats
    wrapping: dict[int, Picture] = {}
    for img, pic in zip(images, info.pictures):
        if pic.wrap and ast.kv_get(img["c"][0], "width") != "100%":
            wrapping[id(img)] = pic
        else:
            _mark(img, pic.side)
    if wrapping:
        size = body_size(info.paragraphs) or 10.5
        line = info.line_pitch or size * 1.5
        doc["blocks"] = _wrap(doc["blocks"], wrapping, line, size, stats)
        # 本文の一番外側に出ていない画像（表の中など）は、位置だけ付ける
        for img in images:
            if id(img) in wrapping:
                _mark(img, wrapping.pop(id(img)).side)
    if info.text_width:
        _relative_widths(doc["blocks"], info.text_width)
    return stats
