"""docx の取り込み。

本文の変換は Pandoc（docx+styles）に任せ、Pandoc が捨てる情報
（文字サイズ、太字、テキストボックス、グラフなど）は document.xml を直接読んで補う。
"""

from __future__ import annotations

import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator
from xml.etree import ElementTree as ET

from .. import pandoc
from ..ast import squash

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"


def w(tag: str) -> str:
    return f"{{{W}}}{tag}"


PICTURE_URI = "http://schemas.openxmlformats.org/drawingml/2006/picture"
CHART_URI = "http://schemas.openxmlformats.org/drawingml/2006/chart"
SMARTART_URI = "http://schemas.openxmlformats.org/drawingml/2006/diagram"


@dataclass
class Paragraph:
    text: str
    size: float | None  # pt。文字のある run の中で最大のもの
    bold: bool  # 文字のある run がすべて太字
    style: str | None  # スタイル名
    numbered: bool  # 箇条書き・番号付きリストの項目
    align: str | None = None  # 段落の揃え（left / center / right / both など。w:jc の値）


@dataclass
class Anchored:
    """本文の段落に付いていた要素（テキストボックスやグラフ）。"""

    kind: str  # textbox / chart / smartart / object
    anchor: str  # 付いていた段落の文字（照合用）
    texts: list[str] = field(default_factory=list)


@dataclass
class Picture:
    """本文の画像（文書の中での順。Pandoc が出す Image の順と同じ）。"""

    floating: bool  # 浮動配置（wp:anchor）
    anchor: str  # 付いていた段落の文字
    side: str = "left"  # 本文の幅の中での位置（left / center / right）
    wrap: bool = False  # 本文を横に回り込ませる（四角・外周・内部）
    width: float = 0.0  # インチ
    height: float = 0.0  # インチ
    offset_y: float = 0.0  # 付いていた段落の上端から画像の上端まで（インチ）
    beside: float = 0.0  # 回り込む本文の幅（インチ）


@dataclass
class DocxInfo:
    paragraphs: list[Paragraph]
    anchored: list[Anchored]
    heading_styles_used: int
    comments: int
    insertions: int
    deletions: int
    merged_tables: int
    styles_used: Counter
    pictures: list[Picture] = field(default_factory=list)
    text_width: float | None = None  # 本文の幅（インチ）
    line_pitch: float | None = None  # 行送り（pt）。文字グリッドが行に合わせる設定のときだけ


# --- スタイルの解決 ---------------------------------------------------------------


def _on(el: ET.Element | None) -> bool | None:
    if el is None:
        return None
    return el.get(w("val"), "true") not in ("0", "false", "off")


def _rpr_props(rpr: ET.Element | None) -> dict[str, Any]:
    if rpr is None:
        return {}
    out: dict[str, Any] = {}
    b = _on(rpr.find(w("b")))
    if b is not None:
        out["bold"] = b
    sz = rpr.find(w("sz"))
    if sz is not None and sz.get(w("val"), "").isdigit():
        out["size"] = int(sz.get(w("val"))) / 2
    return out


class Styles:
    def __init__(self, xml: bytes | None):
        self.by_id: dict[str, ET.Element] = {}
        self.default_para: str | None = None
        self.defaults: dict[str, Any] = {"size": 10.0, "bold": False}
        if not xml:
            return
        root = ET.fromstring(xml)
        dflt = root.find(f"{w('docDefaults')}/{w('rPrDefault')}/{w('rPr')}")
        self.defaults.update(_rpr_props(dflt))
        for st in root.findall(w("style")):
            sid = st.get(w("styleId"))
            if sid:
                self.by_id[sid] = st
        self.default_para = next(
            (sid for sid, st in self.by_id.items()
             if st.get(w("type")) == "paragraph" and st.get(w("default")) in ("1", "true")),
            None,
        )

    def name(self, sid: str | None) -> str | None:
        st = self.by_id.get(sid or "")
        if st is None:
            return sid
        n = st.find(w("name"))
        return n.get(w("val")) if n is not None else sid

    def props(self, sid: str | None, _depth: int = 0) -> dict[str, Any]:
        st = self.by_id.get(sid or "")
        if st is None or _depth > 20:
            return {}
        based = st.find(w("basedOn"))
        out = self.props(based.get(w("val")), _depth + 1) if based is not None else {}
        out.update(_rpr_props(st.find(w("rPr"))))
        return out

    def is_heading(self, sid: str | None) -> bool:
        st = self.by_id.get(sid or "")
        if st is None:
            return False
        if st.find(f"{w('pPr')}/{w('outlineLvl')}") is not None:
            return True
        name = (self.name(sid) or "").lower()
        return bool(re.match(r"(heading|見出し)\s*\d", name)) or name == "title"


# --- 本文の走査 -----------------------------------------------------------------


def _runs(el: ET.Element) -> Iterator[ET.Element]:
    """段落の中の run を返す。テキストボックスの中身と互換用の代替表現には入らない。"""
    for ch in el:
        if ch.tag in (w("txbxContent"), f"{{{MC}}}Fallback", w("del"), w("moveFrom")):
            continue
        if ch.tag == w("r"):
            yield ch
        yield from _runs(ch)


def _run_text(r: ET.Element) -> str:
    parts = []
    for ch in r:
        if ch.tag == w("t"):
            parts.append(ch.text or "")
        elif ch.tag == w("tab"):
            parts.append(" ")
    return "".join(parts)


def _para_text(p: ET.Element) -> str:
    return "".join(_run_text(r) for r in _runs(p))


def _analyse_para(p: ET.Element, styles: Styles) -> Paragraph:
    ppr = p.find(w("pPr"))
    sid = None
    numbered = False
    align = None
    if ppr is not None:
        ps = ppr.find(w("pStyle"))
        sid = ps.get(w("val")) if ps is not None else None
        numbered = ppr.find(w("numPr")) is not None
        jc = ppr.find(w("jc"))
        align = jc.get(w("val")) if jc is not None else None
    sid = sid or styles.default_para
    base = {**styles.defaults, **styles.props(sid)}

    sizes: list[float] = []
    bolds: list[bool] = []
    texts: list[str] = []
    for r in _runs(p):
        t = _run_text(r)
        if not t.strip():
            continue
        props = dict(base)
        rpr = r.find(w("rPr"))
        if rpr is not None:
            rs = rpr.find(w("rStyle"))
            if rs is not None:
                props.update(styles.props(rs.get(w("val"))))
            props.update(_rpr_props(rpr))
        sizes.append(props["size"])
        bolds.append(bool(props["bold"]))
        texts.append(t)
    return Paragraph(
        text="".join(texts),
        size=max(sizes) if sizes else None,
        bold=bool(bolds) and all(bolds),
        style=styles.name(sid),
        numbered=numbered,
        align=align,
    )


def _anchored(p: ET.Element) -> list[Anchored]:
    anchor = _para_text(p)
    found: list[Anchored] = []
    seen_boxes: set[str] = set()
    for tb in p.iter(w("txbxContent")):
        texts = [_para_text(q) for q in tb.iter(w("p"))]
        texts = [t for t in texts if t.strip()]
        key = "\n".join(texts)
        if key in seen_boxes:  # 新旧の表現（DrawingML と VML）で同じ中身が二重に入っている
            continue
        seen_boxes.add(key)
        found.append(Anchored("textbox", anchor, texts))
    for gd in p.iter(f"{{{A}}}graphicData"):
        uri = gd.get("uri")
        if uri == CHART_URI:
            found.append(Anchored("chart", anchor))
        elif uri == SMARTART_URI:
            found.append(Anchored("smartart", anchor))
    for _ in p.iter(w("object")):
        found.append(Anchored("object", anchor))
    return found


EMU = 914400  # 1インチ
WRAP_BESIDE = ("wrapSquare", "wrapTight", "wrapThrough")  # 本文が横に回り込む配置


def _emu(el: ET.Element | None, attr: str) -> float:
    try:
        return int(el.get(attr)) / EMU  # type: ignore[union-attr]
    except (AttributeError, TypeError, ValueError):
        return 0.0


def _section(body: ET.Element) -> tuple[float, float] | None:
    """本文の幅と左の余白（インチ）。"""
    sect = body.find(w("sectPr"))
    if sect is None:
        return None
    size, mar = sect.find(w("pgSz")), sect.find(w("pgMar"))
    try:
        left = int(mar.get(w("left")))
        width = int(size.get(w("w"))) - left - int(mar.get(w("right")))
    except (AttributeError, TypeError, ValueError):
        return None
    return width / 1440, left / 1440  # twip → インチ


def _side(left: float, width: float, text_width: float) -> str:
    """画像の中心が本文の幅のどこにあるか。"""
    center = (left + width / 2) / text_width
    return "left" if center < 0.4 else "right" if center > 0.6 else "center"


def _floating(d: ET.Element, pic: Picture, section: tuple[float, float] | None) -> None:
    """浮動配置の画像の位置と回り込みを読む。"""
    pic.wrap = any(d.find(f"{{{WP}}}{k}") is not None for k in WRAP_BESIDE)
    v = d.find(f"{{{WP}}}positionV")
    if v is not None and v.get("relativeFrom") in ("paragraph", "line"):
        pic.offset_y = _offset(v)
    h = d.find(f"{{{WP}}}positionH")
    if h is None or section is None:
        return
    text_width, margin = section
    align = h.findtext(f"{{{WP}}}align")
    if align:
        pic.side = {"left": "left", "inside": "left", "right": "right", "outside": "right"}.get(align, "center")
        x = 0.0 if pic.side == "left" else text_width - pic.width
    elif h.get("relativeFrom") in ("column", "margin", "character"):
        x = _offset(h)
        pic.side = _side(x, pic.width, text_width)
    elif h.get("relativeFrom") == "page":
        x = _offset(h) - margin
        pic.side = _side(x, pic.width, text_width)
    else:
        return
    if pic.side == "right":
        pic.beside = x - _emu(d, "distL")
    elif pic.side == "left":
        pic.beside = text_width - x - pic.width - _emu(d, "distR")
    if pic.side == "center" or pic.beside < text_width / 4:
        pic.wrap = False  # 左右に分かれる回り込みや、狭すぎる回り込みは扱わない


def _offset(pos: ET.Element) -> float:
    try:
        return int(pos.findtext(f"{{{WP}}}posOffset") or 0) / EMU
    except ValueError:
        return 0.0


def _pictures(body: ET.Element, section: tuple[float, float] | None) -> list[Picture]:
    out: list[Picture] = []
    text_width = section[0] if section else None
    for p in body.iter(w("p")):
        anchor = None
        jc = p.find(f"{w('pPr')}/{w('jc')}")
        align = jc.get(w("val")) if jc is not None else None
        for r in _runs(p):
            for kind in ("inline", "anchor"):
                for d in r.iter(f"{{{WP}}}{kind}"):
                    gd = d.find(f".//{{{A}}}graphicData")
                    if gd is None or gd.get("uri") != PICTURE_URI:
                        continue
                    if anchor is None:
                        anchor = _para_text(p)
                    ext = d.find(f"{{{WP}}}extent")
                    pic = Picture(
                        floating=kind == "anchor", anchor=anchor,
                        width=_emu(ext, "cx"), height=_emu(ext, "cy"),
                    )
                    if pic.floating:
                        _floating(d, pic, section)
                    else:
                        pic.side = {"center": "center", "right": "right", "end": "right"}.get(align or "", "left")
                    if text_width and pic.width > text_width * 0.95:
                        pic.side, pic.wrap = "center", False
                    out.append(pic)
    return out


def _line_pitch(body: ET.Element) -> float | None:
    grid = body.find(f"{w('sectPr')}/{w('docGrid')}")
    if grid is None or grid.get(w("type")) not in ("lines", "linesAndChars", "snapToChars"):
        return None
    try:
        return int(grid.get(w("linePitch"))) / 20  # twip → pt
    except (TypeError, ValueError):
        return None


def inspect(path: Path) -> DocxInfo:
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        doc = ET.fromstring(z.read("word/document.xml"))
        styles = Styles(z.read("word/styles.xml") if "word/styles.xml" in names else None)
        comments = 0
        if "word/comments.xml" in names:
            comments = len(ET.fromstring(z.read("word/comments.xml")).findall(w("comment")))
    body = doc.find(w("body"))
    assert body is not None

    paragraphs: list[Paragraph] = []
    anchored: list[Anchored] = []
    heading_used = 0
    styles_used: Counter = Counter()
    for el in body:
        if el.tag == w("p"):
            info = _analyse_para(el, styles)
            paragraphs.append(info)
            if info.style:
                styles_used[info.style] += 1
            ppr = el.find(w("pPr"))
            ps = ppr.find(w("pStyle")) if ppr is not None else None
            if ps is not None and styles.is_heading(ps.get(w("val"))):
                heading_used += 1
            anchored.extend(_anchored(el))
        elif el.tag == w("tbl"):
            for p in el.iter(w("p")):
                anchored.extend(_anchored(p))

    section = _section(body)
    merged = 0
    for tbl in body.iter(w("tbl")):
        if tbl.find(f".//{w('gridSpan')}") is not None or tbl.find(f".//{w('vMerge')}") is not None:
            merged += 1

    return DocxInfo(
        paragraphs=paragraphs,
        anchored=anchored,
        heading_styles_used=heading_used,
        comments=comments,
        insertions=len(list(body.iter(w("ins")))) + len(list(body.iter(w("moveTo")))),
        deletions=len(list(body.iter(w("del")))) + len(list(body.iter(w("moveFrom")))),
        merged_tables=merged,
        styles_used=styles_used,
        pictures=_pictures(body, section),
        text_width=section[0] if section else None,
        line_pitch=_line_pitch(body),
    )


# --- Pandoc ------------------------------------------------------------------


def to_ast(path: Path, *, track_changes: str, media_dir: Path) -> dict[str, Any]:
    """Pandoc で docx を AST にする。画像は media_dir に取り出される。"""
    return pandoc.read_json([
        str(path),
        "-f", "docx+styles",
        f"--track-changes={track_changes}",
        f"--extract-media={media_dir}",
    ])


def paragraph_index(info: DocxInfo) -> dict[str, Paragraph]:
    """空白を除いた文字列から段落を引けるようにする（最初に出てきたものを使う）。"""
    out: dict[str, Paragraph] = {}
    for p in info.paragraphs:
        key = squash(p.text)
        if key and key not in out:
            out[key] = p
    return out
