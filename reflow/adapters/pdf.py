"""PDF の取り込み（文字の層がある PDF。スキャンした PDF の OCR はまだ扱わない）。

PyMuPDF で、文字の行（大きさ、太字、位置）と画像を読み、Pandoc AST を組み立てる。
段落の情報と画像の位置は docx と同じ形（DocxInfo）で返すので、
タイトルと見出しの推定、画像の回り込みは docx と同じ正規化をそのまま使える。

推測で組み立てるところ（読み順、段落の区切り、リスト、表、数式）は、
docx より崩れやすい。迷ったところには要確認の印を付ける。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from .. import ast
from ..ast import Element
from .docx import DocxInfo, Paragraph, Picture

BOLD_FONT = re.compile(r"bold|black|heavy|semibold|demi|w[6-9]\b|-w[6-9]|[-_ ](?:hv|bd)\b", re.I)
ITALIC_FONT = re.compile(r"italic|oblique", re.I)
# 数式の組版用の字体（分数などが文字の並びに戻せないもの）。記号の字体（Symbol、MathematicalPi）は本文の記号として扱う
# STIX（STIX-Regular など）は Times 系の本文の字体なので含めない。数式用の STIXMath / STIXTwoMath は「math」で拾う
MATH_FONT = re.compile(r"math|^cm(?:mi|sy|ex)\d*|euler", re.I)
SYMBOL_FONT = re.compile(r"^(?:mathematicalpi|symbol)", re.I)

# 独自の文字の割り当てを使う記号の字体（教科書でよく使われる Pearson の字体など）。字体名の先頭 → 対応表
FONT_MAPS: dict[str, dict[str, str]] = {
    "Optr": {"¢": "Δ", "7": ">", "6": "<", "*": "×", "-": "−", "¡": "→", "Δ": "⇌"},
    "PBB": {"1": "(", "2": ")", "3": "[", "4": "]", "a": "(", "b": ")", ">": "/"},
    "MathematicalPi-One": {"\x02": "<", "\x03": "°", "\x04": ">", "\x05": "=", "\x06": "+", "\x07": "Δ", "\x08": "−"},
}
# 文字に戻せない飾りの記号だけの字体（図への矢印など）。消す
DECORATION_FONTS = ("EuropeanPi", "BLB8-Pi", "MathematicalPi-Four")
CONTROL = dict.fromkeys(range(0x20))  # 制御文字（対応表にない記号の字形）は消す
BULLET = re.compile(r"^([•●◦▪・‣○◇])\s*")
# 「1. 」「1) 」と、和文が続く「1.皮膚」。「7.6)」のような数は番号にしない
NUMBER = re.compile(r"^(\d{1,3})(?:[.)]\s+|[.．)）]\s*(?=[^\x00-\x7f]))")
HEADING_MARK = re.compile(r"^[■◆□]\s*")  # 論文の節の見出しに付く記号（ACS など）
# 「Figure 1.」「FIGURE 19.6」「▲ Fig. 2:」「図3」。番号の途中（「19.6」の「19.」）や、本文の「Figure 19.6(b) shows」は除く
CAPTION = re.compile(r"^\W*(?:[Ff]igure|FIGURE|[Ff]ig\.|FIG\.|図)\s*(\d+(?:\.\d+)*)(?:[.:：．|](?=\s|$)|(?=[\s:：|]|[A-Z])|$)\s*[.:：．|]?\s*")
# 合字を戻し、ソフトハイフンとゼロ幅の文字（組版ソフトが入れる改行位置の印）を消す
TABLE_CAPTION = re.compile(r"^\W*(?:[Tt]able|TABLE|表)\s*(\d+(?:\.\d+)*)(?:[.:：．|](?=\s|$)|(?=[\s:：|]|[A-Z])|$)\s*[.:：．|]?\s*")
CAPTION_START = re.compile(r"^\W*(?:figure|fig\.|table|図|表)\s*\d", re.I)  # 組み写真のラベルに含めない行
LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st",
                           "\u00ad": None, "\u200b": None, "\u200c": None, "\ufeff": None})
SOFT_HYPHEN = "\u00ad"
SENTENCE_END = tuple("。．.!?！？」』）)")
CJK = re.compile(r"[\u3000-\u9fff\uff00-\uffef]")
MIN_IMAGE = 24  # これより小さい画像（pt）は飾りとみなして捨てる
BAND = 0.13  # ページの上下この割合を、柱とノンブルを探す範囲にする（InDesign の論文は柱が低い）


class PdfError(RuntimeError):
    pass


# --- 読み取った要素 ------------------------------------------------------------


@dataclass
class Span:
    text: str
    size: float
    bold: bool
    italic: bool
    sup: bool
    math: bool
    sub: bool = False


@dataclass
class Line:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    spans: list[Span]
    baseline: float = 0.0  # 主な文字のベースライン（上付きで始まる行も、これで並べる）

    @property
    def text(self) -> str:
        return "".join(s.text for s in self.spans)

    @property
    def size(self) -> float:
        # 文字数の2割以上を占める大きさのうち、いちばん大きいもの（太字の語が別の大きさでも、行の大きさは本文のまま）
        count: Counter = Counter()
        for s in self.spans:
            count[s.size] += len(s.text.strip())
        total = sum(count.values())
        return max((sz for sz, n in count.items() if n >= total * 0.2), default=0.0) if total else 0.0

    @property
    def is_math(self) -> bool:
        spans = [s for s in self.spans if s.text.strip()]
        if not spans or not all(s.math for s in spans):
            return False
        # 数式の字体でも、語が6つ以上並ぶ行は文章（本文に数式用の字体を使う文書もある）
        return len(re.findall(r"[A-Za-z]{3,}", self.text)) < 6


@dataclass
class Unit:
    """読み順に並べる単位：文字の行、数式の領域、表。"""

    kind: str  # line / math / table / picture
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    line: Line | None = None
    rows: list[list[str]] | None = None
    image: bytes | None = None
    column: tuple[int, int] = (0, 0)  # （ページ、領域の番号）。段落はこの単位で組む
    region: str = "text"  # 行が入っていた領域の種類
    picture: "Picture_" | None = None
    caption: tuple | None = None  # （キャプションの段落、ラベルの文字数）
    panel: int = 0  # 入っている囲みの番号（0 は囲みの外）


@dataclass
class Image:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    data: bytes
    ext: str


@dataclass
class Picture_:
    """本文に入れる図（Layout の picture 領域、またはどの領域にも入らない画像）。"""

    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    data: bytes
    ext: str
    vector: bool = False  # 線や塗りで描かれた図を、画像として切り出したもの
    table: bool = False  # 表を、元の見た目のまま画像として切り出したもの
    wrap: bool = False
    caption: tuple | None = None  # （キャプションの段落、ラベルの文字数）


@dataclass
class PdfStats:
    pages: int = 0
    layout: bool = False  # ページの領域を PyMuPDF Layout で判定した
    headers_removed: int = 0  # 取り除いた柱とノンブルの行
    math_images: int = 0  # 画像にした数式
    tables: int = 0
    textless_pages: list[int] = field(default_factory=list)  # 文字のないページ（スキャンなど）
    broken_glyphs: int = 0  # 文字に戻せなかった字形のある段落
    keywords: list[str] = field(default_factory=list)  # 1ページ目の Keywords 欄
    sources: list[dict] = field(default_factory=list)  # 本文のブロックごとの元の位置（sources.json の元）
    page_widths: list[float] = field(default_factory=list)  # ページの幅（回転前）。段の左右を決めるのに使う
    bibliography: dict = field(default_factory=dict)  # 書誌情報（推定。meta.yaml の bibliography）


# --- PyMuPDF からの読み取り ---------------------------------------------------------


def _open(path: Path):
    try:
        import pymupdf
    except ImportError as e:  # pragma: no cover
        raise PdfError("PDFの取り込みには PyMuPDF が必要です。`pip install -e '.[pdf]'` でインストールしてください。") from e
    try:
        return pymupdf, pymupdf.open(path)
    except Exception as e:
        raise PdfError(f"PDFを開けませんでした（壊れているか、PDFではありません）: {e}") from e


def _font_text(text: str, font: str) -> str:
    """字体の独自の文字の割り当てを、ふつうの文字に戻す。"""
    name = font.split("+")[-1]
    if name.startswith(DECORATION_FONTS):
        return re.sub(r"\S", "", text)
    for prefix, table in FONT_MAPS.items():
        if name.startswith(prefix):
            text = "".join(table.get(ch, ch) for ch in text)
            break
    return text.translate(LIGATURES).translate(CONTROL)


def _span_text(s: dict[str, Any]) -> str:
    """rawdict の span の文字。字間を空けた文字（G I V E  I T）は、文字の位置から語の区切りを見て詰める。"""
    chars = s.get("chars")
    if chars is None:
        return s.get("text", "")
    text = "".join(c["c"] for c in chars)
    if not re.fullmatch(r"(?:\S ){3,}\S.*", text):
        return text
    letters = [c for c in chars if not c["c"].isspace()]
    gaps = [b["bbox"][0] - a["bbox"][2] for a, b in zip(letters, letters[1:])]
    if not gaps:
        return text
    usual = sorted(gaps)[len(gaps) // 3]
    out = letters[0]["c"]
    for g, c in zip(gaps, letters[1:]):
        out += (" " if g > usual * 1.5 + 0.5 else "") + c["c"]
    return out


def _span(s: dict[str, Any], main: float, baseline: float) -> Span:
    """上付き・下付きは、PDF の印ではなく、行の主な文字より小さく、ベースラインがずれているかで決める。"""
    font = s.get("font", "")
    flags = s.get("flags", 0)
    size = s.get("size", 0)
    y = s.get("origin", (0, baseline))[1]
    raw = s.get("text", "")
    small = size <= main * 0.85 and bool(raw.strip())
    return Span(
        text=_font_text(raw, font),
        size=round(size * 2) / 2,
        bold=bool(flags & 16) or bool(BOLD_FONT.search(font)),
        italic=bool(flags & 2) or bool(ITALIC_FONT.search(font)),
        sup=small and y < baseline - 0.2 * main,
        math=bool(MATH_FONT.search(font.split("+")[-1])) and not SYMBOL_FONT.search(font.split("+")[-1]),
        sub=small and y > baseline + 0.1 * main,
    )


def _main(spans: list[dict[str, Any]]) -> tuple[float, float]:
    """行の主な文字の大きさとベースライン。

    文字数の2割以上を占める大きさのうち、いちばん大きいもの
    （「¹⁵ᴱPr」「ΔS_univ」のように上付き・下付きの文字数が多くても本文の大きさを選び、
    見出しの記号のような大きな1文字には引きずられない）。
    """
    count: Counter = Counter()
    for s in spans:
        count[round(s.get("size", 0), 1)] += len(s.get("text", "").strip())
    total = sum(count.values())
    if not total:
        return 0.0, 0.0
    main = max(sz for sz, n in count.items() if n >= total * 0.2)
    ys = [s["origin"][1] for s in spans if round(s.get("size", 0), 1) == main and "origin" in s]
    return main, (Counter(round(y, 1) for y in ys).most_common(1)[0][0] if ys else 0.0)


def _lines(page, pno: int, pymupdf=None) -> list[Line]:
    out: list[Line] = []
    flags = None
    if pymupdf is not None:
        flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_LIGATURES
    for b in page.get_text("rawdict", flags=flags)["blocks"]:
        if b.get("type") != 0:
            continue
        for ln in b["lines"]:
            if ln.get("dir", (1, 0))[0] < 0.9:  # 縦や斜めの文字（署名など）は v0.2 では扱わない
                continue
            for sp in ln["spans"]:
                sp["text"] = _span_text(sp)
            main, baseline = _main(ln["spans"])
            raw = "".join(s.get("text", "") for s in ln["spans"]).rstrip()
            spans = [_span(s, main, baseline) for s in ln["spans"] if s.get("text")]
            if raw.endswith(SOFT_HYPHEN):
                spans.append(Span(SOFT_HYPHEN, main, False, False, False, False))  # 次の行とつなぐ印
            if not "".join(s.text for s in spans).strip():
                continue
            x0, y0, x1, y1 = ln["bbox"]
            out.append(Line(pno, x0, y0, x1, y1, spans, baseline or y1))
    return _merge_same_row(out)


def _merge_same_row(lines: list[Line], max_gap: float = 0.8) -> list[Line]:
    """同じ高さに並んだ行の断片（PDFでは1行が細切れになることがある）をつなぐ。

    ベースラインが近く（主な文字の 0.3 倍まで）、左右のすき間が狭い（文字の max_gap 倍まで）断片を、左から順につなぐ。
    文字の 0.8 倍を超えるすき間でつなぐのは、右の断片が1語のときだけ（両端揃えで語ごとに分かれた行。横に置いた数式はつながない）。

    上付き・下付きの付いた短い断片（「•−) and」など）は、基線がずれていても、行の上下の範囲に収まっていればつなぐ。
    上付きの分だけ、左の行と少し重なることもある（文字の半分まで）。断片の中の小さな文字は上付きにする。
    """
    out: list[Line] = []
    for ln in sorted(lines, key=lambda l: l.x0):
        for prev in out:
            size = max(ln.size, prev.size, 1)
            same_row = abs(prev.baseline - ln.baseline) < 0.3 * size
            tucked = (not same_row and len(ln.text.strip()) <= 12
                      and ln.y0 >= prev.y0 - 0.5 * size and ln.y1 <= prev.y1 + 0.5 * size and abs(ln.size - prev.size) < 1)
            if (not prev.is_math and not ln.is_math and (same_row or tucked)
                    and -0.5 * size <= ln.x0 - prev.x1 < max_gap * size
                    and (ln.x0 - prev.x1 < 0.8 * size or len(ln.text.split()) == 1)):
                spans = ln.spans
                if tucked:
                    spans = [replace(sp, sup=True, sub=False) if sp.size < 0.8 * prev.size and sp.text.strip() else sp
                             for sp in spans]
                gap = " " if ln.x0 - prev.x1 > 0.25 * ln.size else ""
                prev.spans += ([Span(gap, ln.size, False, False, False, False)] if gap else []) + spans
                prev.x1, prev.y0, prev.y1 = max(prev.x1, ln.x1), min(prev.y0, ln.y0), max(prev.y1, ln.y1)
                break
        else:
            out.append(ln)
    out.sort(key=lambda l: (round(l.baseline), l.x0))
    return out


def _page_box(page):
    """ページの枠（回転前の座標）。文字や画像の座標は回転前のページで測られる（page.rect は回転後）。"""
    import pymupdf
    return pymupdf.Rect(0, 0, page.cropbox.width, page.cropbox.height)


def _render(page, rect, dpi: int) -> bytes:
    """回転前の座標で指定した範囲を、PNG にする。

    get_pixmap の clip は回転後のページの座標なので、回転したページ（横置きの表など）では変換しないと、
    違う場所を切り出してしまう。できる画像は、ページを表示したときの向きになる。
    """
    clip = (rect & _page_box(page)) * page.rotation_matrix
    return page.get_pixmap(clip=clip, dpi=dpi).tobytes("png")


def _images(pymupdf, doc, page, pno: int) -> list[Image]:
    out: list[Image] = []
    seen: set[tuple] = set()
    for info in page.get_image_info(xrefs=True):
        x0, y0, x1, y1 = info["bbox"]
        r = _page_box(page)
        x0, y0, x1, y1 = max(x0, r.x0), max(y0, r.y0), min(x1, r.x1), min(y1, r.y1)
        if x1 - x0 < MIN_IMAGE or y1 - y0 < MIN_IMAGE:
            continue
        key = (info.get("xref"), round(x0), round(y0))
        if key in seen:
            continue
        seen.add(key)
        data, ext = _image_data(pymupdf, doc, page, info.get("xref", 0), (x0, y0, x1, y1), info.get("transform"))
        out.append(Image(pno, x0, y0, x1, y1, data, ext))
    return out


def _image_data(pymupdf, doc, page, xref: int, bbox, transform=None) -> tuple[bytes, str]:
    """画像を元のデータのまま取り出す（透明部分があるものと、取り出せないものは PNG にする）。

    反転や回転を付けて置かれた画像は、元のデータのままだと向きが変わるので、ページの見た目から切り出す。
    """
    if xref and not _upright(transform):
        width = (doc.extract_image(xref) or {}).get("width") or 0
        dpi = min(300, max(150, round(width / max(bbox[2] - bbox[0], 1) * 72)))
        return _render(page, pymupdf.Rect(*bbox), dpi), "png"
    if xref:
        try:
            img = doc.extract_image(xref)
            plain = bool(img) and _plain_color(doc, xref, img)
            if plain and not img.get("smask") and img.get("ext") in ("png", "jpeg", "jpg", "jpx", "gif", "webp"):
                ext = {"jpx": "jp2"}.get(img["ext"], img["ext"])
                if ext != "jp2" and not (ext in ("jpeg", "jpg") and _adobe_jpeg(img["image"])):
                    return img["image"], ext
            pix = pymupdf.Pixmap(doc, xref)
            if img and img.get("smask"):
                pix = pymupdf.Pixmap(pix, pymupdf.Pixmap(doc, img["smask"]))
            if pix.colorspace and (not plain or pix.colorspace.n > 3):
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            return pix.tobytes("png"), "png"
        except Exception:  # 壊れた画像などは、ページから切り出す
            pass
    return _render(page, pymupdf.Rect(*bbox), 200), "png"


def _upright(transform) -> bool:
    """画像が反転も回転もせずに置かれているか（ページの座標で、横と縦の倍率が正で、傾きがない）。"""
    if not transform:
        return True
    a, b, c, d = transform[:4]
    return a > 0 and d > 0 and abs(b) < 1e-6 * a and abs(c) < 1e-6 * d


def _adobe_jpeg(data: bytes) -> bool:
    """Adobe の印（APP14）が付いた JPEG か。Typst はこれを CMYK と取り違えて PDF に書き、図が表示されなくなる。"""
    head = data[:4096]
    i = 2
    while i + 4 <= len(head) and head[i] == 0xFF:
        marker, length = head[i + 1], int.from_bytes(head[i + 2:i + 4], "big")
        if marker == 0xEE and head[i + 4:i + 9] == b"Adobe":
            return True
        if marker == 0xDA:  # ここから画像のデータ
            break
        i += 2 + length
    return False


def _plain_color(doc, xref: int, img: dict) -> bool:
    """元のデータをそのまま画像ファイルにして、色が PDF での見た目と同じになるか。
    Separation（インクの量。0 が白）、CMYK、Decode の指定などは、そのままだと色が反転したり変わったりする。"""
    if "/Decode" in doc.xref_object(xref, compressed=True):
        return False
    cs = img.get("cs-name") or ""
    return not any(name in cs for name in ("Separation", "DeviceN", "CMYK", "Lab"))


# --- 柱とノンブル -----------------------------------------------------------------

PAGE_NUMBER = re.compile(
    r"^[\s\-–—・|]*(?:p\.?\s*|page\s+)?\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?[\s\-–—・|]*$", re.I)


def _remove_running(pages: list[list[Line]], heights: list[float], stats: PdfStats) -> list[list[Line]]:
    def in_band(ln: Line) -> bool:
        h = heights[ln.page]
        return ln.y1 < h * BAND or ln.y0 > h * (1 - BAND)

    def key(ln: Line) -> str:
        return re.sub(r"\d+", "#", ast.squash(ln.text))

    counts = Counter(key(ln) for lines in pages for ln in lines if in_band(ln))
    repeated = {k for k, n in counts.items() if len(pages) >= 2 and n >= max(2, len(pages) // 2)}
    out = []
    for lines in pages:
        kept = []
        for ln in lines:
            if in_band(ln) and (key(ln) in repeated or PAGE_NUMBER.match(ln.text)):
                stats.headers_removed += 1
                continue
            kept.append(ln)
        out.append(kept)
    return out


# --- 数式 ----------------------------------------------------------------------


POINTERS = "◂▸◀▶►◄◃▹"


def _math_units(pymupdf, page, lines: list[Line], pno: int, stats: PdfStats) -> tuple[list[Line], list[Unit]]:
    """数式の字体だけの行をまとめて、画像にする（分数などは文字に戻せないため）。"""
    rest, groups = [], []
    for ln in lines:
        if not ln.is_math:
            rest.append(ln)
            continue
        if ln.text.strip() and all(ch in POINTERS or ch.isspace() for ch in ln.text):
            continue  # キャプションを指す飾りの矢印（Springer の「◂Fig. 3」）。数式ではないので捨てる
        for g in groups:
            gx0, gy0, gx1, gy1 = g
            if ln.y0 < gy1 + ln.size * 0.8 and ln.y1 > gy0 - ln.size * 0.8 and ln.x0 < gx1 + ln.size * 3 and ln.x1 > gx0 - ln.size * 3:
                g[:] = [min(gx0, ln.x0), min(gy0, ln.y0), max(gx1, ln.x1), max(gy1, ln.y1)]
                break
        else:
            groups.append([ln.x0, ln.y0, ln.x1, ln.y1])
    units = []
    for x0, y0, x1, y1 in groups:
        clip = pymupdf.Rect(x0 - 2, y0 - 2, x1 + 2, y1 + 2)
        png = _render(page, clip, 300)
        units.append(Unit("math", pno, x0, y0, x1, y1, image=png))
        stats.math_images += 1
    return rest, units


# --- ページの領域と読み順 ---------------------------------------------------------------

# PyMuPDF Layout が返す領域の種類のうち、本文に入れないもの
DROP_REGIONS = {"page-header", "page-footer"}


@dataclass
class Region:
    """ページの領域（PyMuPDF Layout の結果。Layout がないときや、どの領域にも入らない行は text）。"""

    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    kind: str  # text / section-header / title / list-item / caption / footnote / picture / table / formula
    id: int = 0
    lines: list[Line] = field(default_factory=list)

    def x_overlap(self, o: "Region", tol: float = 2) -> bool:
        return self.x0 < o.x1 - tol and o.x0 < self.x1 - tol


def _layout(page, pno: int) -> list[Region]:
    try:
        page.get_layout()
        info = page.layout_information or []
    except Exception:
        info = []
    return [Region(pno, *map(float, x[:4]), str(x[4])) for x in info if len(x) >= 5]


def _assign(regions: list[Region], lines: list[Line], pno: int) -> tuple[list[Region], int]:
    """行を、中心が入っている領域に振り分ける。どこにも入らない行は、近い行どうしで text の領域にする。"""
    loose: list[Line] = []
    for ln in lines:
        cx, cy = (ln.x0 + ln.x1) / 2, (ln.y0 + ln.y1) / 2
        hits = [r for r in regions if r.x0 - 2 <= cx <= r.x1 + 2 and r.y0 - 2 <= cy <= r.y1 + 2]
        if hits:
            min(hits, key=lambda r: (r.x1 - r.x0) * (r.y1 - r.y0)).lines.append(ln)
        else:
            loose.append(ln)
    for ln in loose:
        for r in regions:
            if r.kind == "text" and r.id < 0 and r.lines and ln.y0 - r.y1 < 1.5 * max(ln.size, 1) \
                    and ln.x0 < r.x1 and r.x0 < ln.x1:
                r.lines.append(ln)
                r.x0, r.y0, r.x1, r.y1 = min(r.x0, ln.x0), min(r.y0, ln.y0), max(r.x1, ln.x1), max(r.y1, ln.y1)
                break
        else:
            regions.append(Region(pno, ln.x0, ln.y0, ln.x1, ln.y1, "text", -1, [ln]))
    dropped = 0
    out = []
    for r in regions:
        if r.kind in DROP_REGIONS:
            dropped += len(r.lines)
            continue
        if r.kind in ("text", "section-header", "title", "list-item", "caption", "footnote") and not r.lines:
            continue
        r.lines.sort(key=lambda l: (round(l.baseline), l.x0))
        out.append(r)
    return out, dropped


def _split_columns(regions: list[Region], mid: float) -> list[Region]:
    """段の境目（ページの中央）をまたぐ本文の領域のうち、中の行がどれも左右どちらかの段に収まるものを、段ごとに分ける。

    Layout が、左段の短い行（反応式など）と、同じ高さにある右段の段落を、1つの領域にまとめることがある。
    そのままでは、右段の先頭が左段の途中に読まれる。
    """
    out = []
    for r in regions:
        if r.kind in ("text", "list-item") and len(r.lines) >= 2 and r.x0 < mid - 10 and r.x1 > mid + 10:
            left = [l for l in r.lines if l.x1 <= mid + 5]
            right = [l for l in r.lines if l.x0 >= mid - 5]
            if left and right and len(left) + len(right) == len(r.lines):
                for part in (left, right):
                    out.append(Region(r.page, min(l.x0 for l in part), min(l.y0 for l in part),
                                      max(l.x1 for l in part), max(l.y1 for l in part), r.kind, r.id, part))
                continue
        out.append(r)
    return out


def _order(regions: list[Region]) -> list[Region]:
    """領域の読み順。上下に重なるものは上から、左右に分かれるものは左から
    （間に両方にまたがる領域があるときは、その領域の上下で分ける）。"""
    n = len(regions)
    before = [set() for _ in range(n)]  # before[j]: j より前に読む領域
    mid = (min(r.x0 for r in regions) + max(r.x1 for r in regions)) / 2 if regions else 0
    for i, a in enumerate(regions):
        for j, b in enumerate(regions):
            if i == j:
                continue
            if a.x_overlap(b):
                if (a.y0, a.x0) < (b.y0, b.x0):
                    before[j].add(i)
            elif a.x1 <= b.x0 + 2:
                upper, lower = (a, b) if a.y0 <= b.y0 else (b, a)
                if upper.y1 <= lower.y0 + 2 and upper.x0 < mid - 10 and upper.x1 > mid + 10:
                    # 上の領域がページの中央（段の境目）をまたいでいる：段をまたぐ区画なので、上から読む
                    before[j if upper is a else i].add(i if upper is a else j)
                    continue
                between = any(
                    c is not a and c is not b and c.x_overlap(a) and c.x_overlap(b)
                    and c.y0 >= upper.y1 - 4 and c.y1 <= lower.y0 + 4
                    for c in regions
                )
                if not between:
                    before[j].add(i)
    out: list[Region] = []
    done: set[int] = set()
    while len(done) < n:
        ready = [k for k in range(n) if k not in done and before[k] <= done]
        if not ready:  # 循環したときは、上にあるものから
            ready = [min((k for k in range(n) if k not in done), key=lambda k: (regions[k].y0, regions[k].x0))]
        k = min(ready, key=lambda k: (regions[k].y0, regions[k].x0))
        done.add(k)
        out.append(regions[k])
    return out


# --- 段落の組み立て ----------------------------------------------------------------


@dataclass
class Para:
    lines: list[Line]
    kind: str = "para"  # para / bullet / number / heading / caption / footnote / title
    number: int = 1
    column: tuple[int, int] = (0, 0)
    left: float = 0.0  # 段の左端と右端
    right: float = 0.0
    panel: int = 0  # 入っている囲みの番号（0 は囲みの外）

    @property
    def top(self) -> float:
        return self.lines[0].y0

    @property
    def page(self) -> int:
        return self.lines[0].page


def _marker(text: str) -> tuple[str, int, int] | None:
    """リストの記号や見出しの印（種類、番号、記号の文字数）。"""
    m = HEADING_MARK.match(text)
    if m and len(text) - m.end() <= 60 and not text.rstrip().endswith(SENTENCE_END):
        return "heading", 1, m.end()
    m = BULLET.match(text)
    if m:
        return "bullet", 1, m.end()
    m = NUMBER.match(text)
    if m:
        return "number", int(m.group(1)), m.end()
    return None


def _right_edge(ln: Line, col_right: float, images: list[Image]) -> float:
    """その行が使える右端（右に画像があれば、画像の左端）。"""
    edge = col_right
    for im in images:
        if im.page == ln.page and im.y0 < ln.y1 and im.y1 > ln.y0 and im.x0 > ln.x0:
            edge = min(edge, im.x0)
    return edge


def _paragraphs(units: list[Unit], images: list[Image], line_gap: float) -> list[Para | Unit]:
    out: list[Para | Unit] = []
    lines = [u for u in units if u.kind == "line"]
    bounds: dict[tuple[int, tuple[int, int]], tuple[float, float]] = {}
    by_col: dict[tuple[int, tuple[int, int]], list[Line]] = {}
    for u in lines:
        by_col.setdefault((u.page, u.column), []).append(u.line)
    local_gap: dict[tuple, float] = {}
    plain = _plain_height([u.line for u in lines])
    for k, ls in by_col.items():
        gaps = sorted(b.y0 - a.y1 for a, b in zip(ls, ls[1:])
                      if 0 < b.baseline - a.baseline < 3 * max(a.size, 1) and plain(a) and plain(b))
        if len(gaps) >= 3:
            local_gap[k] = gaps[len(gaps) // 2]  # 領域の中の行の間（上付きで行が高くなる文書でも、領域ごとならそろう）
        rights = sorted(l.x1 for l in ls)
        bounds[k] = (min(l.x0 for l in ls), rights[int(len(rights) * 0.9)] if len(rights) > 3 else max(rights))

    cur: Para | None = None
    prev_u: Unit | None = None
    for u in units:
        if u.kind != "line":
            cur = None
            out.append(u)
            prev_u = u
            continue
        ln = u.line
        left, right = bounds[(u.page, u.column)]
        mk = _marker(ln.text)
        if u.region in ("section-header", "title", "caption", "footnote") and mk and mk[0] != "heading":
            mk = None  # 見出しやキャプションの中の「1.」はリストにしない
        new = (cur is None or prev_u is None or prev_u.kind != "line" or prev_u.column != u.column
               or prev_u.page != u.page or prev_u.panel != u.panel)
        if not new:
            prev = cur.lines[-1]
            gap = ln.y0 - prev.y1
            size = max(ln.size, 1)
            typical = max(line_gap, local_gap.get((u.page, u.column), line_gap))
            if u.region in ("section-header", "title", "caption"):
                new = False  # 見出しとキャプションは、領域ごと1つの段落にする
            elif CAPTION_START.match(cur.lines[0].text) and gap <= typical + 0.5 * size and not mk:
                new = False  # 「FIGURE 19.6」に続く説明は、字体や大きさが違っても同じキャプション
            elif gap > typical + 0.3 * size or _size_changed(prev, ln) or mk or cur.kind == "heading":
                new = True
            elif prev.x1 + _first_word_width(ln) < _right_edge(prev, right, images) - 0.5 * size:
                new = True  # 前の行が途中で終わっている（次の行の最初の語が、前の行に入ったはず）
            elif cur.kind == "para" and ln.x0 > left + 0.8 * size and abs(prev.x0 - left) < 0.5 * size:
                new = True  # 字下げで始まる段落
            elif _style_changed(prev, ln):
                new = True
        if new:
            kind, number = (mk[0], mk[1]) if mk else ("para", 1)
            if u.region == "section-header" and not CAPTION.match(ln.text):
                kind = "heading"
            elif u.region in ("title", "caption", "footnote"):
                kind = u.region
            cur = Para([ln], kind, number, u.column, left, right, u.panel)
            out.append(cur)
        else:
            cur.lines.append(ln)
        prev_u = u
    return out


def _size_changed(prev: Line, ln: Line) -> bool:
    """文字の大きさが変わったか。行の中に前の行と同じ大きさの文字があれば、変わっていないとみなす（太字の語だけ字体が違う行など）。"""
    if abs(ln.size - prev.size) < 1:
        return False
    a = {s.size for s in prev.spans if s.text.strip()}
    b = {s.size for s in ln.spans if s.text.strip()}
    return not any(abs(x - y) < 0.5 for x in a for y in b)


def _first_word_width(ln: Line) -> float:
    """行の最初の語の幅の見積もり（和文は1文字、欧文は空白までの文字数 × 0.5em）。"""
    text = ln.text.lstrip()
    if not text:
        return 0.0
    size = max(ln.size, 1)
    if CJK.search(text[0]):
        return size
    word = re.match(r"\S+", text).group(0)
    return len(word) * size * 0.5


def _style_changed(prev: Line, ln: Line) -> bool:
    """太字だけの短い行（小見出し）の次の行は、別の段落にする。"""
    def all_bold(l: Line) -> bool:
        spans = [s for s in l.spans if s.text.strip()]
        return bool(spans) and all(s.bold for s in spans)

    return all_bold(prev) != all_bold(ln) and len(prev.text.strip()) <= 30


FOOTNOTE_MARK = re.compile(r"^\s*[*†‡§¶]")


def _mark_footnotes(items: list[Para | Unit]) -> None:
    """Layout が脚注と判定しなかった脚注を、脚注にする（段落をページの間でつなぐとき、飛ばせるように）。

    「*」「†」や上付きの番号で始まり、そのページのほかのどの行よりも下にある段落を脚注とみなす。
    """
    paras = [it for it in items if isinstance(it, Para)]
    for it in paras:
        if it.kind != "para":
            continue
        first = next((sp for sp in it.lines[0].spans if sp.text.strip()), None)
        if first is None or not (FOOTNOTE_MARK.match(first.text) or first.sup):
            continue
        others = [l.y1 for o in paras if o is not it and o.page == it.page for l in o.lines]
        if others and it.top >= max(others) - 1:
            it.kind = "footnote"


def _is_caption_like(cap: Para, body: Para) -> bool:
    """「Fig. 1」「Table 1」で始まり、本文より小さい文字の段落（まだ図に結び付けていないキャプション）か。
    本文の「Figure 3 shows …」は、本文と同じ大きさなので含めない。"""
    return bool(CAPTION_START.match(cap.lines[0].text)) and cap.lines[0].size < body.lines[0].size - 0.5


def _join_breaks(items: list[Para | Unit]) -> list[Para | Unit]:
    """段の終わりやページの終わりで切れた段落を、次の段の最初の段落とつなぐ。

    間に挟まった脚注、図、キャプション、囲み（の中身）は飛ばす（つないだ段落の後ろに残る）。
    """
    out: list[Para | Unit] = []
    for it in items:
        if isinstance(it, Para) and it.kind == "para":
            k = len(out) - 1
            while k >= 0 and ((isinstance(out[k], Para) and (out[k].kind in ("footnote", "caption") or out[k].panel != it.panel
                                                              or _is_caption_like(out[k], it)))
                              or (isinstance(out[k], Unit) and (out[k].kind == "picture" or out[k].panel != it.panel))):
                k -= 1
            prev = out[k] if k >= 0 else None
            if (isinstance(prev, Para) and prev.kind == "para" and prev.panel == it.panel
                    and not FRONT_LABEL.match(_squash(it.lines[0].text))
                    and (it.page, it.column) != (prev.page, prev.column)
                    and abs(it.lines[0].size - prev.lines[-1].size) < 1):
                last, first = prev.lines[-1], it.lines[0]
                # 前の段落の段の右端。1行だけの領域では、その行の右端が段の右端にならないので、段の幅は広いほうで見積もる
                right = prev.left + max(prev.right - prev.left, it.right - it.left)
                ended = last.text.rstrip().endswith(SENTENCE_END) or last.x1 + _first_word_width(first) < right - 0.5 * last.size
                # 番号の続く段落（式 3 → 式 4）は、文末の記号がなくても別の段落
                numbered = (m1 := SEQ_NUMBER.match(prev.lines[0].text)) and (m2 := SEQ_NUMBER.match(first.text)) \
                    and int(m2.group(1)) == int(m1.group(1)) + 1
                if not ended and not numbered and abs(first.x0 - it.left) < 0.5 * first.size:
                    prev.lines += it.lines
                    continue
        out.append(it)
    return out


def _para_size(it: Para) -> float:
    """段落の文字の大きさ（文字数で重み付けした最頻値。見出しの記号のような大きな1文字に引きずられない）。"""
    count: Counter = Counter()
    for l in it.lines:
        for s in l.spans:
            count[s.size] += len(s.text.strip())
    return count.most_common(1)[0][0] if count else 0.0


def _title(items: list[Para | Unit]) -> Para | None:
    """1ページ目で、ほかのどの段落よりも大きい文字の段落をタイトルにする（本文から外す）。"""
    paras = [it for it in items if isinstance(it, Para)]
    if not paras:
        return None
    count: Counter = Counter()
    for it in paras:
        count[_para_size(it)] += sum(len(l.text) for l in it.lines)
    body = count.most_common(1)[0][0]
    first = [it for it in paras[:20] if it.page == 0 and it.kind in ("para", "heading")]
    if not first:
        return None
    big = max(first, key=_para_size)
    size = _para_size(big)
    same = [it for it in paras if it.page == 0 and _para_size(it) >= size - 0.5]
    if size < body + 2 or len(same) != 1 or sum(len(l.text) for l in big.lines) > 300:
        return None
    before = paras[:paras.index(big)]
    if sum(len(l.text) for it in before for l in it.lines) > 200:
        return None
    items.remove(big)
    return big


def _captions(items: list[Para | Unit], extra: list | None = None) -> None:
    """キャプションの段落を、すぐ上か下（または横）にある図や表に結び付ける（本文から外す）。

    「Figure 1.」で始まるものを先に結び付け、Layout がキャプションとしただけのもの（軸の名前や、
    組み写真の小見出しのこともある）は、残った図にだけ結び付ける。
    """
    targets = [it for it in items if isinstance(it, Unit) and it.kind in ("picture", "table")] + list(extra or [])
    labelled = [it for it in items if isinstance(it, Para) and it.kind in ("caption", "para")
                and (CAPTION.match(it.lines[0].text) or TABLE_CAPTION.match(it.lines[0].text))]
    others = [it for it in items if isinstance(it, Para) and it.kind == "caption" and it not in labelled]
    for cap in labelled + others:
        first, last = cap.lines[0], cap.lines[-1]
        size = max(first.size, 1)
        best, best_d = None, 6 * size
        cx0, cx1 = min(l.x0 for l in cap.lines), max(l.x1 for l in cap.lines)
        is_table_cap = bool(TABLE_CAPTION.match(first.text))
        for t in targets:
            if t.page != cap.page or getattr(t, "caption", None) is not None:
                continue
            pic = t.picture if isinstance(t, Unit) else t
            is_table = isinstance(t, Unit) and t.kind == "table" or bool(pic is not None and pic.table)
            if (is_table_cap or is_table) and is_table_cap != is_table and cap.kind != "caption":
                continue  # 「Table 1」は表に、「Figure 1」は図に
            if first.y0 < t.y1 and last.y1 > t.y0 and (0 <= t.x0 - cx1 < 4 * size or 0 <= cx0 - t.x1 < 4 * size):
                d = min(abs(t.x0 - cx1), abs(cx0 - t.x1))  # 横に付く（余白のキャプション）
                if d < best_d:
                    best, best_d = t, d
                continue
            if not (first.x0 < t.x1 and cx1 > t.x0):
                continue
            if getattr(t, "caption", None) is not None:
                continue
            d = first.y0 - t.y1 if first.y0 >= t.y1 - 4 else t.y0 - last.y1  # 下に付く／上に付く
            if -4 <= d < best_d:
                best, best_d = t, d
        if best is None and cap in labelled and not any(t.page == cap.page and getattr(t, "caption", None) is None
                                                         for t in targets if isinstance(t, Unit)):
            # 見開きの誌面で、図だけのページの次のページにキャプションを置いたもの（Springer の「◂Fig. 3」）。
            # そのページにキャプションのない図がなければ、前のページのキャプションのない図に付ける
            prev = [t for t in targets if isinstance(t, Unit) and t.page == cap.page - 1
                    and getattr(t, "caption", None) is None
                    and (t.kind == "table") == bool(TABLE_CAPTION.match(first.text))]
            best = prev[-1] if prev else None
        if best is None:
            continue
        m = CAPTION.match(first.text) or TABLE_CAPTION.match(first.text)
        best.caption = (cap, m.end() if m else 0)
        items.remove(cap)


# --- AST への変換 -------------------------------------------------------------------


def _inlines(lines: list[Line], skip: int = 0) -> list[Element]:
    """行をつないで、インラインの並びにする（日本語の行の間には空白を入れない）。"""
    tokens: list[tuple[str, bool, bool, str]] = []
    for i, ln in enumerate(lines):
        spans = list(ln.spans)
        if i == 0 and skip:
            spans = _drop_chars(spans, skip)
        if i > 0 and tokens:
            text, b, it, sup = tokens[-1]
            nxt = next((s.text for s in spans if s.text.strip()), "").lstrip()
            if text == SOFT_HYPHEN:
                tokens.pop()  # 行末のソフトハイフン：単語をそのままつなぐ
            elif re.search(r"[A-Z0-9]-\s*$|[a-z]-\s+$", text) and nxt[:1].islower():
                # 語の一部のハイフン（「SqrR-mediated」、後ろに空白のある「heme- bound」）は、残したまま空白なしでつなぐ
                tokens[-1] = (text.rstrip(), b, it, sup)
            elif re.search(r"[a-z]-$", text) and nxt[:1].islower():
                tokens[-1] = (text[:-1], b, it, sup)  # 組版で単語を分けたハイフン（「cir-」「cular」）は消してつなぐ
            elif not (CJK.search(text[-1:] or "") or CJK.search(nxt[:1])) and not text.endswith(" "):
                tokens.append((" ", False, False, ""))
        for s in spans:
            tokens.append((s.text, s.bold, s.italic, "sup" if s.sup else "sub" if s.sub else ""))
    all_bold = all(b for t, b, _, _ in tokens if t.strip())
    out: list[Element] = []
    group: list[Element] = []
    style: tuple[bool, bool, str] | None = None

    def flush():
        # 前後の空白は、上付きや太字の外に出す
        lead = [x for x in group[:1] if x["t"] == "Space"]
        core = group[len(lead):]
        trail = [x for x in core[-1:] if x["t"] == "Space"]
        core = core[: len(core) - len(trail)]
        out.extend(lead)
        if core:
            b, it, pos = style
            node: list[Element] = list(core)
            if pos:
                node = [{"t": "Superscript" if pos == "sup" else "Subscript", "c": node}]
            if it:
                node = [{"t": "Emph", "c": node}]
            if b and not all_bold:
                node = [{"t": "Strong", "c": node}]
            out.extend(node)
        out.extend(trail)

    for text, b, it, pos in tokens:
        st = (b, it, pos)
        if not text.strip():
            group.extend(_words(text))
            continue
        if st != style:
            flush()
            group, style = [], st
        group.extend(_words(text))
    flush()
    out = _tidy(out)
    if all_bold and out:
        out = [{"t": "Strong", "c": out}]
    return out


def _drop_chars(spans: list[Span], n: int) -> list[Span]:
    out = []
    for s in spans:
        if n <= 0:
            out.append(s)
        elif len(s.text) <= n:
            n -= len(s.text)
        else:
            out.append(Span(s.text[n:].lstrip(), s.size, s.bold, s.italic, s.sup, s.math))
            n = 0
    return out


def _words(text: str) -> list[Element]:
    out: list[Element] = []
    for part in re.split(r"(\s+)", text):
        if not part:
            continue
        out.append({"t": "Space"} if part.isspace() else {"t": "Str", "c": part})
    return out


def _tidy(inlines: list[Element]) -> list[Element]:
    out: list[Element] = []
    for i, x in enumerate(inlines):
        # 和文と英数字の間のアキ（組版ソフトが空けたもの）は、空白として取り出されるので詰める
        if x["t"] == "Space" and out and out[-1]["t"] == "Str" and i + 1 < len(inlines) and inlines[i + 1]["t"] == "Str":
            a, b = out[-1]["c"][-1:], inlines[i + 1]["c"][:1]
            if (CJK.search(a) and b.isascii() and b.isalnum()) or (CJK.search(b) and a.isascii() and a.isalnum()):
                continue
        if x["t"] == "Space" and (not out or out[-1]["t"] == "Space"):
            continue
        if x["t"] == "Str" and out and out[-1]["t"] == "Str":
            out[-1] = {"t": "Str", "c": out[-1]["c"] + x["c"]}
            continue
        if x["t"] in ("Strong", "Emph", "Superscript", "Subscript") and out and out[-1]["t"] == x["t"]:
            out[-1] = {"t": x["t"], "c": _tidy(out[-1]["c"] + x["c"])}  # 太字が続くなら1つの太字に
            continue
        out.append(x)
    while out and (out[-1]["t"] == "Space" or (out[-1]["t"] == "Str" and out[-1]["c"] == SOFT_HYPHEN)):
        out.pop()  # 段落の末尾に残った行末の印（ソフトハイフン）は消す
    if out and out[-1]["t"] == "Str" and out[-1]["c"].endswith(SOFT_HYPHEN):
        out[-1] = {"t": "Str", "c": out[-1]["c"][:-1]}
    return out


def _table(rows: list[list[str]]) -> Element:
    ncols = max(len(r) for r in rows)
    rows = [r + [""] * (ncols - len(r)) for r in rows]

    def cell(text: str) -> list:
        blocks = [{"t": "Plain", "c": _words(text)}] if text else []
        return [ast.attr(), {"t": "AlignDefault"}, 1, 1, blocks]

    def row(r: list[str]) -> list:
        return [ast.attr(), [cell(c) for c in r]]

    return {"t": "Table", "c": [
        ast.attr(), [None, []],
        [[{"t": "AlignDefault"}, {"t": "ColWidthDefault"}] for _ in range(ncols)],
        [ast.attr(), [row(rows[0])]],
        [[ast.attr(), 0, [], [row(r) for r in rows[1:]]]],
        [ast.attr(), []],
    ]}


def _image(src: str) -> Element:
    return {"t": "Image", "c": [ast.attr(), [], [src, ""]]}


# --- 取り込みの全体 -------------------------------------------------------------------


def _body_pitch(units: list[Unit]) -> tuple[float, float]:
    """本文の行送りと、行の間のすき間（同じ段の、隣り合う行での値）。

    段落の間のほうが多い文書もあるので、最頻値ではなく小さいほうから2割の値を使う。
    """
    deltas, gaps = [], []
    plain = _plain_height([u.line for u in units if u.kind == "line"])
    for a, b in zip(units, units[1:]):
        if a.kind == b.kind == "line" and a.page == b.page and a.column == b.column:
            d = b.y0 - a.y0
            if 0 < d < a.line.size * 3:
                deltas.append(round(d * 2) / 2)
                if plain(a.line) and plain(b.line):
                    gaps.append(round((b.y0 - a.y1) * 2) / 2)
    if not deltas:
        return 0.0, 0.0
    deltas.sort()
    gaps.sort()
    return deltas[len(deltas) // 5], (gaps[len(gaps) // 5] if gaps else 0.0)


def _plain_height(lines: list[Line]) -> Callable[[Line], bool]:
    """行の高さが、その大きさの文字のふつうの高さか（上付き・下付きで上下に伸びた行を除く）を返す関数。

    上付きのある行は、上の行と枠が重なり、行の間のすき間がマイナスになる。
    そうした行で行の間を測ると、ふつうの行送りまで段落の切れ目に見えてしまう。
    """
    ratios = sorted((l.y1 - l.y0) / max(l.size, 1) for l in lines if l.text.strip())
    usual = ratios[len(ratios) // 2] if ratios else 1.2
    return lambda l: (l.y1 - l.y0) / max(l.size, 1) <= usual * 1.15


def _anchor_index(items: list[Para | Unit], pic: Picture_) -> int | None:
    """回り込みの図を置く場所：同じページで、図の上端より上から始まる段落のうち、読み順で最後のもの。"""
    best = None
    for i, it in enumerate(items):
        top = it.top if isinstance(it, Para) else it.y0
        if it.page < pic.page:
            best = i
        elif it.page == pic.page and top <= pic.y0 + 2:
            best = i
    return best


@dataclass
class Panel:
    """文章の囲み（塗った長方形や、色の背景画像の上に組まれた区画）。"""

    x0: float
    y0: float
    x1: float
    y1: float
    border: bool  # 枠線がある
    fill: str | None  # 背景の色（読みやすいように明るくしたもの。"#rrggbb"）
    id: int = 0
    page: int = 0
    page_height: float = 0.0


def _readable(rgb: tuple[float, float, float]) -> str:
    """背景の色を、黒い文字が読みやすい明るさ（相対輝度 0.9 以上）まで白に寄せる。"""
    r, g, b = (min(max(c, 0.0), 1.0) for c in rgb)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    if lum < 0.9:
        k = (1 - 0.92) / max(1 - lum, 1e-6)
        r, g, b = (1 - (1 - c) * k for c in (r, g, b))
    return "#{:02x}{:02x}{:02x}".format(*(round(c * 255) for c in (r, g, b)))


def _rgb(color) -> tuple[float, float, float] | None:
    if not color:
        return None
    if len(color) == 1:
        return (color[0],) * 3
    if len(color) == 4:  # CMYK
        c, m, y, k = color
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return tuple(color[:3])


def _panels(pymupdf, page, lines: list[Line], body: float) -> list[Panel]:
    """文章の囲みを見つける。塗りか枠線のある長方形と、文字の下に敷かれた色の背景画像のうち、
    文章の行を2行以上含むもの。ページの大半を覆うもの（ハイライトの層やページの枠）は除く。"""
    page_area = page.rect.width * page.rect.height
    cands: list[Panel] = []

    def lines_in(box) -> int:
        return sum(1 for l in lines if _center_in(l, box) and len(l.text.strip()) > 20)

    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []
    for dr in drawings:
        r = dr.get("rect")
        if r is None or r.width < 60 or r.height < 24 or r.width * r.height > 0.6 * page_area:
            continue
        box = [r.x0, r.y0, r.x1, r.y1]
        if lines_in(box) < 2:
            continue
        fill = _rgb(dr.get("fill")) if "f" in (dr.get("type") or "") else None
        if fill and min(fill) > 0.97:
            fill = None  # 白の塗り（下のものを隠すための塗り）は背景にしない
        border = "s" in (dr.get("type") or "") and dr.get("color") is not None
        same = next((c for c in cands if all(abs(a - b) < 4 for a, b in zip((c.x0, c.y0, c.x1, c.y1), box))), None)
        if same:
            same.border = same.border or border
            same.fill = same.fill or (_readable(fill) if fill else None)
        elif fill or border:
            cands.append(Panel(*box, border, _readable(fill) if fill else None))
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        im = Image(0, x0, y0, x1, y1, b"", "")
        if (x1 - x0) * (y1 - y0) > 0.6 * page_area or not _is_background(im, lines, body, _page_box(page)):
            continue
        pix = page.get_pixmap(clip=pymupdf.Rect(x0, y0, x1, y1) * page.rotation_matrix, dpi=12)
        n, data = pix.n, pix.samples
        count = max(len(data) // n, 1)
        avg = tuple(sum(data[i::n][:count]) / count / 255 for i in range(3)) if n >= 3 else (sum(data) / len(data) / 255,) * 3
        cands.append(Panel(x0, y0, x1, y1, False, _readable(avg)))
    # 入れ子は外側だけ
    out = []
    for c in cands:
        if any(o is not c and o.x0 - 2 <= c.x0 and c.x1 <= o.x1 + 2 and o.y0 - 2 <= c.y0 and c.y1 <= o.y1 + 2
               and (o.x1 - o.x0) * (o.y1 - o.y0) > (c.x1 - c.x0) * (c.y1 - c.y0) for o in cands):
            continue
        out.append(c)
    return out


@dataclass
class _Part:
    """図の部品（画像、Layout の図の領域、線や塗りで描いたものの塊）。"""

    box: list[float]
    images: list[int] = field(default_factory=list)  # 含んでいる画像（raw の番号）
    strong: bool = False  # 図になれる（画像か Layout の図を含む。キャプションから集めたもの）


def _is_body_line(ln: Line, body: float) -> bool:
    """文章の行（ある程度長い）。図の部品をまとめるときに、これをまたがない。

    本文より小さい文字の文章（キャプションや囲み記事）も含める。図の中のラベルは短いので区別できる。
    """
    return ln.size >= body * 0.7 and len(ln.text.strip()) > 45


def _center_in(ln: Line, box: list[float]) -> bool:
    return box[0] <= (ln.x0 + ln.x1) / 2 <= box[2] and box[1] <= (ln.y0 + ln.y1) / 2 <= box[3]


def _union(a: list[float], b: list[float]) -> list[float]:
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _gap(a: list[float], b: list[float]) -> tuple[float, float]:
    """横と縦のすき間（重なっていれば負）。"""
    return max(a[0], b[0]) - min(a[2], b[2]), max(a[1], b[1]) - min(a[3], b[3])


def _aligned(a: list[float], b: list[float]) -> bool:
    """大きさの近い画像が、上端か下端をそろえて横に並ぶ（または左端か右端をそろえて縦に積まれる）。"""
    gx, gy = _gap(a, b)
    ha, hb, wa, wb = a[3] - a[1], b[3] - b[1], a[2] - a[0], b[2] - b[0]
    if gy < 0 and 0 <= gx <= max(wa, wb) and min(ha, hb) / max(ha, hb, 1) > 0.7:
        return abs(a[1] - b[1]) < 6 or abs(a[3] - b[3]) < 6
    if gx < 0 and 0 <= gy <= 0.5 * max(ha, hb) and min(wa, wb) / max(wa, wb, 1) > 0.7:
        return abs(a[0] - b[0]) < 6 or abs(a[2] - b[2]) < 6
    return False


def _merge_parts(parts: list[_Part], body_lines: list[Line], rule) -> list[_Part]:
    """rule(a, b) が真になる部品どうしをまとめる。まとめた範囲に本文の行が入るときは、まとめない。"""
    changed = True
    while changed:
        changed = False
        for i in range(len(parts)):
            for j in range(i + 1, len(parts)):
                a, b = parts[i], parts[j]
                if not rule(a, b):
                    continue
                box = _union(a.box, b.box)
                if any(_center_in(l, box) and not _center_in(l, a.box) and not _center_in(l, b.box) for l in body_lines):
                    continue
                parts[i] = _Part(box, a.images + b.images, a.strong or b.strong)
                del parts[j]
                changed = True
                break
            if changed:
                break
    return parts


def _drawing_parts(page, body_lines: list[Line]) -> list[_Part]:
    """線や塗りで描いたものの塊。本文を囲む枠（囲み記事など）や、ページ全体の飾りは除く。"""
    try:
        clusters = page.cluster_drawings()
    except Exception:
        return []
    area = page.rect.width * page.rect.height
    out = []
    for r in clusters:
        box = [r.x0, r.y0, r.x1, r.y1]
        if (r.x1 - r.x0) * (r.y1 - r.y0) > 0.6 * area:
            continue
        if sum(1 for l in body_lines if _center_in(l, box)) >= 2:
            continue
        if _thin(box) and r.x1 - r.x0 > 0.5 * _page_box(page).width:
            continue  # 柱や本文の区切り線
        out.append(_Part(box))
    return out


def _thin(box: list[float]) -> bool:
    """区切り線や罫線のような細い線。図に接しているときだけ、のりとして使う。"""
    return box[2] - box[0] < 6 or box[3] - box[1] < 6


def _caption_parts(parts: list[_Part], lines: list[Line], regions: list[Region], body_lines: list[Line]) -> list[_Part]:
    """「Figure N」のキャプションから上へ、文字の領域（本文、表、見出し、別の図のキャプション）に
    ぶつかるまでの部品を、その図の部品としてまとめる。まとめた範囲に本文が入るときは、まとめない。"""
    caps = [l for l in lines if CAPTION.match(l.text)]
    for cap in caps:
        span = [cap.x0, cap.x1]
        for r in regions:  # キャプションの段落の幅（1行目だけでは短いことがある）
            if r.kind in ("caption", "text") and _center_in(cap, [r.x0, r.y0, r.x1, r.y1]):
                span = [min(span[0], r.x0), max(span[1], r.x1)]
        strong_boxes = [p.box for p in parts if p.strong]
        stops = [l.y1 for l in body_lines if l.y1 <= cap.y0 + 1 and l.x0 < span[1] and span[0] < l.x1
                 and not any(_center_in(l, b) for b in strong_boxes)]
        for r in regions:  # 文字の領域（図の中のラベルだけの領域は除く）
            box = [r.x0, r.y0, r.x1, r.y1]
            if r.kind in ("picture", "page-header", "page-footer") or r.y1 > cap.y0 + 1:
                continue
            if not (r.x0 < span[1] and span[0] < r.x1) or any(_center_in(cap, box) for _ in [0]):
                continue
            real = [l for l in lines if _center_in(l, box) and (l in body_lines or CAPTION_START.match(l.text) or r.kind == "table")]
            if real and not any(all(_center_in(l, b) for l in real) for b in strong_boxes):
                stops.append(r.y1)
        stops += [c.y1 for c in caps if c is not cap and c.y1 <= cap.y0 and c.x0 < span[1] and span[0] < c.x1]
        barrier = max(stops, default=0.0)
        members = [p for p in parts if p.box[3] <= cap.y0 + 2 and p.box[1] >= barrier - 2
                   and p.box[0] < span[1] and span[0] < p.box[2] and not _thin(p.box)]
        if len(members) < 2 and not any(m.strong for m in members):
            continue
        box = members[0].box
        for m in members[1:]:
            box = _union(box, m.box)
        if any(_center_in(l, box) and not any(_center_in(l, m.box) for m in members) for l in body_lines):
            continue  # まとめると本文が入る
        merged = _Part(box, [k for m in members for k in m.images], True)
        parts = [p for p in parts if p not in members] + [merged]
    return parts


def _pictures(pymupdf, doc, page, pno: int, regions: list[Region], lines: list[Line],
              stats: PdfStats, body: float = 10.0) -> tuple[list[Picture_], list[Line]]:
    """図を集める。

    図の部品（画像、Layout の図の領域、線や塗りで描いたもの）を、次の3つの方法でまとめて1枚の図にする。
    1. 重なる・接する部品をまとめる（パネルの枠や矢印、区切り線がのりになる）
    2. 「Figure N」のキャプションから上へ、本文にぶつかるまでの部品をまとめる
    3. 大きさの近い画像が、端をそろえて並んでいたらまとめる
    どの方法でも、まとめた範囲に本文の行が入るときはまとめない。
    """
    raw = [im for im in _images(pymupdf, doc, page, pno) if not _is_background(im, lines, body, _page_box(page))]
    labels = lines + _rotated_lines(page, pno)  # 縦書きの軸の名前も、図のラベルとして含める
    body_lines = [l for l in lines if _is_body_line(l, body)]

    parts: list[_Part] = []
    for r in regions:
        if r.kind != "picture":
            continue
        _exclude_text_regions(r, regions, lines, body)
        if r.x1 - r.x0 < MIN_IMAGE and r.y1 - r.y0 < MIN_IMAGE:
            continue  # 飾りの小さな記号
        parts.append(_Part([r.x0, r.y0, r.x1, r.y1], [], True))
    for k, im in enumerate(raw):
        parts.append(_Part([im.x0, im.y0, im.x1, im.y1], [k], True))
    parts += _drawing_parts(page, body_lines)

    def touching(a: _Part, b: _Part) -> bool:
        gx, gy = _gap(a.box, b.box)
        if not (gx <= 3 and gy <= 3):
            return False
        if (_thin(a.box) and not b.strong) or (_thin(b.box) and not a.strong):
            return False  # 細い線どうし、細い線と枠だけでは、まとめない
        return True

    def near_images(a: _Part, b: _Part) -> bool:
        if not (a.images and b.images):
            return False
        gx, gy = _gap(a.box, b.box)
        return (gx <= 24 and gy <= 24) or _aligned(a.box, b.box)

    parts = _merge_parts(parts, body_lines, lambda a, b: touching(a, b) or near_images(a, b))
    parts = _caption_parts(parts, lines, regions, body_lines)
    parts = _merge_parts(parts, body_lines, touching)

    pics: list[Picture_] = []
    for part in [p for p in parts if p.strong]:
        box = part.box
        if box[2] - box[0] < MIN_IMAGE and box[3] - box[1] < MIN_IMAGE:
            continue
        _grow_with_labels(box, labels, body)  # 枠の外の目盛りや軸の名前、(a) の説明も含める
        # 図の下に続くキャプションの行（「Fig. 1.」）が領域に入っていたら、その手前で切る
        for l in lines:
            if CAPTION_START.match(l.text) and l.x0 < box[2] and box[0] < l.x1 and (box[1] + box[3]) / 2 < l.y0 < box[3]:
                box[3] = l.y0 - 1
        inside_labels = [l for l in lines if _center_in(l, box)]
        if len(part.images) == 1 and not inside_labels:
            im = raw[part.images[0]]
            if (im.x1 - im.x0) * (im.y1 - im.y0) >= 0.85 * (box[2] - box[0]) * (box[3] - box[1]):
                pics.append(Picture_(pno, im.x0, im.y0, im.x1, im.y1, im.data, im.ext))  # 元のデータのまま
                continue
        png = _render(page, pymupdf.Rect(box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2), 200)
        pics.append(Picture_(pno, *box, png, "png", vector=not part.images))
    # 図の上に重なっている文字（図の中のラベル）は本文に入れない。
    # 行全体が図の枠の内側にあるものだけ（枠からはみ出す行は、図の上下に接した本文）
    rest = []
    for ln in lines:
        if any(pc.x0 - 3 <= ln.x0 and ln.x1 <= pc.x1 + 3 and pc.y0 - 3 <= ln.y0 and ln.y1 <= pc.y1 + 3 for pc in pics):
            continue
        rest.append(ln)
    return pics, rest


def _is_background(im: Image, lines: list[Line], body: float, rect) -> bool:
    """文字の下に敷かれた画像（ハイライトの色、地紋、囲み記事の色の背景）か。

    長い文章の行が3行以上重なるか、ページの3割以上を覆って文字の行が5行以上重なる。
    """
    box = [im.x0, im.y0, im.x1, im.y1]
    if sum(1 for l in lines if _is_body_line(l, body) and _center_in(l, box)) >= 3:
        return True
    area = (im.x1 - im.x0) * (im.y1 - im.y0)
    if area < 0.3 * rect.width * rect.height:
        return False
    return sum(1 for l in lines if l.size >= body * 0.7 and _center_in(l, box)) >= 5


TEXT_REGIONS = ("text", "caption", "section-header", "list-item", "title", "footnote", "formula", "table")


def _exclude_text_regions(r: Region, regions: list[Region], lines: list[Line] | None = None, body: float = 10.0) -> None:
    """図の領域に、本文やキャプションの領域が重なっていたら、それを外す向きに図の領域を縮める。

    Layout が、隣の段の本文や別の図まで含めた大きな枠を返すことがある（本文が画像に焼き込まれて消えるのを防ぐ）。
    縮める向きは、残る面積がいちばん大きくなるものを選ぶ。
    """
    changed = True
    while changed:
        changed = False
        for o in regions:
            if o is r or o.kind not in TEXT_REGIONS:
                continue
            if lines is not None and not any(
                    (_is_body_line(l, body) or CAPTION_START.match(l.text)) and _center_in(l, [o.x0, o.y0, o.x1, o.y1])
                    for l in lines):
                continue  # 小さなラベルや、組み写真の説明だけの領域は、図の一部
            ix = min(r.x1, o.x1) - max(r.x0, o.x0)
            iy = min(r.y1, o.y1) - max(r.y0, o.y0)
            if ix <= 2 or iy <= 2:
                continue
            cuts = []
            if o.x0 > r.x0 + 4:
                cuts.append((r.x0, r.y0, o.x0 - 2, r.y1))
            if o.x1 < r.x1 - 4:
                cuts.append((o.x1 + 2, r.y0, r.x1, r.y1))
            if o.y0 > r.y0 + 4:
                cuts.append((r.x0, r.y0, r.x1, o.y0 - 2))
            if o.y1 < r.y1 - 4:
                cuts.append((r.x0, o.y1 + 2, r.x1, r.y1))
            if not cuts:
                continue
            r.x0, r.y0, r.x1, r.y1 = max(cuts, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]))
            changed = True


# 1ページ目の要旨の欄の見出し語（「A B S T R A C T」のように字間を空けたものは、空白を除いて比べる）
FRONT_LABEL = re.compile(r"^(?:abstract|summary|articleinfo|articleinformation|keywords?|要旨|概要|キーワード)[:：.]?$", re.I)
ABSTRACT_LABEL = re.compile(r"^(?:abstract|summary|要旨|概要)[:：.]?$", re.I)
ABSTRACT_INLINE = re.compile(r"^\s*(?:abstract|summary|要旨|概要)\s*[:：.—–-]\s*(?=\S)", re.I)
KEYWORDS_INLINE = re.compile(r"^\s*(?:key\s*words?|キーワード)\s*[:：.—–-]?\s*", re.I)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _unwrap_text_tables(regions: list[Region], lines: list[Line]) -> list[Region]:
    """Layout が表と判定した領域のうち、表でないものを外す（中の行は本文として読む）。

    - 要旨の欄（ARTICLE INFO、ABSTRACT、Keywords の見出し語を含む）。罫線で上下を区切った2列の欄が、表に見える
    - 長い文章の行がほとんどを占めるもの（セルの中身が、何行にもわたる文章）
    """
    out = []
    for r in regions:
        if r.kind == "table":
            inside = [l for l in lines if _center_in(l, [r.x0 - 2, r.y0 - 2, r.x1 + 2, r.y1 + 2])]
            labels = [l for l in inside if FRONT_LABEL.match(_squash(l.text))]
            long = sum(len(l.text) for l in inside if len(l.text.strip()) >= 60)
            if labels:
                # 見出し語の左端で、段に分ける（ARTICLE INFO の段と ABSTRACT の段）
                edges = sorted({round(l.x0) for l in labels if l.x0 > r.x0 + 20})
                xs = [r.x0] + [e - 1 for e in edges] + [r.x1]
                out += [Region(r.page, a, r.y0, b, r.y1, "text") for a, b in zip(xs, xs[1:])]
                continue
            if long >= 180 and long >= 0.6 * sum(len(l.text) for l in inside):
                out.append(Region(r.page, r.x0, r.y0, r.x1, r.y1, "text"))
                continue
        out.append(r)
    return out


def _front_matter(items: list[Para | Unit], stats: PdfStats) -> list[Para | Unit]:
    """最初の2ページの要旨（Abstract）と Keywords の欄を見分ける。

    - 「ABSTRACT」だけの段落の後に続く、同じ段の段落を要旨（kind "abstract"）にする。見出し語の段落は除く
    - 「Abstract:」で始まる段落も要旨にする（見出し語は組み立てるときに除く）
    - 「Keywords」の後の語は stats.keywords に入れ、本文からは除く（1行に1語の欄も、「;」区切りの1行も）
    - 「ARTICLE INFO」の見出し語は除く
    """
    out: list[Para | Unit] = []
    mode, column = "", None
    for it in items:
        if not isinstance(it, Para) or it.page > 1:
            mode = ""
            out.append(it)
            continue
        text = "".join(l.text for l in it.lines)
        flat = _squash(text)
        if FRONT_LABEL.match(flat):
            mode = "abstract" if ABSTRACT_LABEL.match(flat) else ("keywords" if flat.lower().startswith("key") else "")
            column = None
            continue  # 見出し語だけの段落
        if KEYWORDS_INLINE.match(text) and flat.lower().startswith(("keyword", "キーワード")):
            rest = KEYWORDS_INLINE.sub("", text, count=1)
            stats.keywords += [w.strip().strip(".").strip() for w in re.split(r"[;；,，·•]", rest) if w.strip(" .\u00a0")]
            mode = "keywords"
            column = it.column
            continue
        if mode == "keywords" and (column is None or it.column == column) and it.kind != "heading" \
                and max(len(l.text) for l in it.lines) < 80:
            # 1行に1語の欄（行ごと）と、「;」で区切った欄
            stats.keywords += [w.strip().strip(".").strip() for l in it.lines for w in re.split(r"[;；·•]", l.text)
                               if w.strip(" .\u00a0")]
            column = it.column
            continue
        if mode == "abstract" and (column is None or it.column == column) and it.kind in ("para", "heading"):
            it.kind = "abstract"
            column = it.column
            out.append(it)
            continue
        if ABSTRACT_INLINE.match(text) and it.kind == "para":
            it.kind = "abstract"
            mode, column = "abstract", it.column
            out.append(it)
            continue
        mode = ""
        out.append(it)
    return out


def _landscape_picture(pymupdf, page, pno: int, lines: list[Line], body: float) -> Picture_ | None:
    """横置きにしたページ（回転の指定があり、文字の大半が回転して書かれている）の中身を、1枚の画像にする。

    範囲は、回転した文字（ページの余白の小さな注記は除く）と、線や塗りで描いたもの（表の罫線）を合わせたもの。
    画像は、ページを表示したときの向き（横書き）になる。「Table」で始まる行があれば表とみなす。
    """
    if page.rotation % 180 == 0:
        return None
    rotated = [l for l in _rotated_lines(page, pno) if l.size >= 0.5 * body]
    if sum(len(l.text) for l in rotated) <= sum(len(l.text) for l in lines):
        return None
    boxes = [[l.x0, l.y0, l.x1, l.y1] for l in rotated] + [list(d["rect"]) for d in page.get_drawings()]
    box = boxes[0]
    for b in boxes[1:]:
        box = _union(box, b)
    png = _render(page, pymupdf.Rect(box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2), 200)
    table = any(re.match(r"\s*table\b", l.text, re.I) for l in rotated)
    return Picture_(pno, *box, png, "png", table=table)


def _rotated_lines(page, pno: int) -> list[Line]:
    """縦や斜めの文字の行（グラフの縦軸の名前など）。本文には入れず、図のラベルを探すときだけ使う。"""
    out: list[Line] = []
    for b in page.get_text("dict")["blocks"]:
        if b.get("type") != 0:
            continue
        for ln in b["lines"]:
            if ln.get("dir", (1, 0))[0] >= 0.9:
                continue
            text = "".join(s.get("text", "") for s in ln["spans"])
            size = max((s.get("size", 0) for s in ln["spans"]), default=0)
            if text.strip():
                out.append(Line(pno, *ln["bbox"], [Span(text, size, False, False, False, False)]))
    return out


def _grow_with_labels(box: list[float], lines: list[Line], body: float) -> None:
    """図の領域を、すぐ周りにある小さな文字（(a)、(b) とその説明、目盛り、軸の名前）まで広げる。キャプションは含めない。"""
    # キャプションの始まる高さより下（と、キャプションと同じ行の断片）には広げない
    limit = min((l.y0 for l in lines if CAPTION_START.match(l.text) and l.y0 >= box[3] - 2), default=float("inf"))
    changed = True
    while changed:
        changed = False
        for ln in lines:
            if ln.y1 > limit - 1 and ln.y0 >= box[3] - 2:
                continue
            inside = box[0] - 2 <= ln.x0 and ln.x1 <= box[2] + 2 and box[1] - 2 <= ln.y0 and ln.y1 <= box[3] + 2
            text = ln.text.strip()
            if inside or CAPTION_START.match(ln.text) or len(text) > 40:
                continue  # ラベルは短い（目盛り、軸の名前、(a) の説明）。長い行は本文や囲みの文章
            gap = 1.5 * max(ln.size, 1)
            if ln.size >= body * 0.95:
                # 本文と同じか大きい文字は、図にほぼ接した短い軸の名前だけ（「Retention time / min」など）
                if len(text) > 30 or text.endswith(SENTENCE_END) or not (box[0] - 2 <= ln.x0 and ln.x1 <= box[2] + 2):
                    continue
                gap = 0.6 * max(ln.size, 1)
            below_above = ln.x0 >= box[0] - 20 and ln.x1 <= box[2] + 20 and (
                0 <= ln.y0 - box[3] < gap or 0 <= box[1] - ln.y1 < gap)
            beside = ln.y0 >= box[1] - 20 and ln.y1 <= box[3] + 20 and (
                0 <= ln.x0 - box[2] < gap or 0 <= box[0] - ln.x1 < gap)  # 縦軸の目盛りや名前
            overlapping = ln.x0 < box[2] and box[0] < ln.x1 and ln.y0 < box[3] and box[1] < ln.y1  # 枠の端にかかっている
            near = below_above or beside or overlapping
            if near:
                box[:] = [min(box[0], ln.x0), min(box[1], ln.y0), max(box[2], ln.x1), max(box[3], ln.y1)]
                changed = True


def _wraps(pic: Picture_, regions: list[Region], body: float) -> bool:
    """本文を横に回り込ませている図か。図の横に本文の大きさの文字があり、その文字と図の両方にまたがる本文が上か下にある。"""
    beside = [r for r in regions if r.kind in ("text", "list-item", "section-header") and r.page == pic.page
              and r.y0 < pic.y1 and r.y1 > pic.y0 and (r.x1 <= pic.x0 + 2 or r.x0 >= pic.x1 - 2)
              and any(l.size >= body * 0.95 for l in r.lines)]
    if not beside:
        return False
    for r in regions:
        if r.kind != "text" or r.page != pic.page or r in beside:
            continue
        if r.x0 < pic.x1 and pic.x0 < r.x1 and any(r.x0 < b.x1 and b.x0 < r.x1 for b in beside):
            return True
    return False


def read(path: Path, media_dir: Path, progress: Callable[[str, float], None] | None = None) -> tuple[dict, DocxInfo, PdfStats]:
    note = progress or (lambda text, fraction: None)  # 途中の様子と、読み取りの進み具合（0〜1）
    pymupdf, doc = _open(path)
    stats = PdfStats(pages=doc.page_count)
    if doc.needs_pass:
        raise PdfError("パスワードのかかったPDFは取り込めません。")
    media_dir.mkdir(parents=True, exist_ok=True)
    try:
        import pymupdf.layout  # noqa: F401  ページの領域の判定（見出し、本文、図、表、数式、柱）
        has_layout = True
    except ImportError:
        has_layout = False
    stats.layout = has_layout

    pages: list[list[Line]] = []
    heights = []
    for pno, page in enumerate(doc):
        note(f"文字を読み取り中（ページ {pno + 1}）", 0.3 * pno / doc.page_count)
        pages.append(_lines(page, pno, pymupdf))
        heights.append(_page_box(page).height)
        stats.page_widths.append(_page_box(page).width)
    stats.bibliography = _bibliography(pages[:2])  # 柱（誌名、巻、年）を取り除く前に読む
    pages = _remove_running(pages, heights, stats)  # Layout が見落とす柱（「Page 3 of 9」など）も除く

    chars: Counter = Counter()
    for lines in pages:
        for l in lines:
            chars[l.size] += len(l.text)
    body_all = chars.most_common(1)[0][0] if chars else 10.0  # 本文の文字の大きさ

    units: list[Unit] = []
    wrapping: list[Picture_] = []
    next_id = 0
    panel_info: dict[int, Panel] = {}
    for pno, page in enumerate(doc):
        note(f"領域・図・読み順を判定中（ページ {pno + 1}）", 0.3 + 0.6 * pno / doc.page_count)
        lines = pages[pno]
        panels = _panels(pymupdf, page, lines, body_all)
        for pn in panels:
            pn.page, pn.page_height = pno, _page_box(page).height
            pn.id = len(panel_info) + 1
            panel_info[pn.id] = pn
        landscape = _landscape_picture(pymupdf, page, pno, lines, body_all)
        if landscape is not None:
            # 横置きのページ（大きな表など）。Layout は領域を返さないので、ページの中身を丸ごと1枚の画像にする
            stats.tables += landscape.table
            regions, pics, lines = [], [landscape], []
        else:
            regions = _unwrap_text_tables(_layout(page, pno) if has_layout else [], lines)
            pics, lines = _pictures(pymupdf, doc, page, pno, regions, lines, stats, body_all)
        if not lines and not pics:
            stats.textless_pages.append(pno + 1)
            continue
        if not lines:
            stats.textless_pages.append(pno + 1)
        formulas = [r for r in regions if r.kind in ("formula", "table")]  # 領域ごと画像にするもの
        lines = [l for l in lines if not any(
            f.x0 - 2 <= (l.x0 + l.x1) / 2 <= f.x1 + 2 and f.y0 - 2 <= (l.y0 + l.y1) / 2 <= f.y1 + 2 for f in formulas)]
        lines, maths = _math_units(pymupdf, page, lines, pno, stats)
        regions = [r for r in regions if r.kind != "picture"]
        regions, dropped = _assign(regions, lines, pno)
        regions = _split_columns(regions, _page_box(page).width / 2)
        stats.headers_removed += dropped
        flow: list[tuple[Region, list[Unit]]] = []
        for r in regions:
            next_id += 1
            r.id = next_id
            if r.kind == "formula":
                rect = pymupdf.Rect(r.x0 - 2, r.y0 - 2, r.x1 + 2, r.y1 + 2)
                png = _render(page, rect, 300)
                stats.math_images += 1
                flow.append((r, [Unit("math", pno, r.x0, r.y0, r.x1, r.y1, image=png, column=(pno, r.id))]))
            elif r.kind == "table":
                # 表は組み立て直さず、元の見た目のまま画像として埋め込む（図や写真と同じ扱い）
                png = _render(page, pymupdf.Rect(r.x0 - 2, r.y0 - 2, r.x1 + 2, r.y1 + 2), 200)
                stats.tables += 1
                pc = Picture_(pno, r.x0, r.y0, r.x1, r.y1, png, "png", table=True)
                flow.append((r, [Unit("picture", pno, r.x0, r.y0, r.x1, r.y1, picture=pc, column=(pno, r.id))]))
            else:
                if r.kind in ("text", "list-item"):
                    # 両端揃えで語の間が広がった行は、語ごとの断片になっている。段の中だけなら、広いすき間でもつなぐ
                    # （ページ全体でつなぐと、段と段の間までつないでしまう）
                    r.lines = _merge_same_row([replace(l, spans=list(l.spans)) for l in r.lines], max_gap=3.0)
                flow.append((r, [Unit("line", pno, l.x0, l.y0, l.x1, l.y1, line=l, column=(pno, r.id), region=r.kind)
                                 for l in r.lines]))
        for m in maths:
            next_id += 1
            m.column = (pno, next_id)
            flow.append((Region(pno, m.x0, m.y0, m.x1, m.y1, "formula", next_id), [m]))
        for pc in pics:
            pc.wrap = _wraps(pc, [r for r, _ in flow], body_all)
            if pc.wrap:
                wrapping.append(pc)
                continue
            next_id += 1
            flow.append((Region(pno, pc.x0, pc.y0, pc.x1, pc.y1, "picture", next_id),
                         [Unit("picture", pno, pc.x0, pc.y0, pc.x1, pc.y1, picture=pc, column=(pno, next_id))]))
        by_region = {id(r): us for r, us in flow}
        inner: dict[int, list[Region]] = {}  # 囲みの番号 → 中の領域
        for r, us in flow:
            box = [r.x0, r.y0, r.x1, r.y1]
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            hits = [pn for pn in panels if pn.x0 - 2 <= cx <= pn.x1 + 2 and pn.y0 - 2 <= cy <= pn.y1 + 2]
            if hits:
                pn = min(hits, key=lambda q: (q.x1 - q.x0) * (q.y1 - q.y0))
                inner.setdefault(pn.id, []).append(r)
                for u in us:
                    u.panel = pn.id
        in_panel = {id(r) for rs in inner.values() for r in rs}
        top = [r for r, _ in flow if id(r) not in in_panel and r.kind != "footnote"]
        boxes = {pn.id: Region(pno, pn.x0, pn.y0, pn.x1, pn.y1, "panel", pn.id) for pn in panels if pn.id in inner}
        order = []
        for r in _order(top + list(boxes.values())):
            order += _order(inner[r.id]) if r.kind == "panel" else [r]
        order += [r for r, _ in flow if r.kind == "footnote" and id(r) not in in_panel]  # 脚注は、ページの本文のあとに置く
        for r in order:
            units += by_region[id(r)]
    if not any(u.kind == "line" for u in units):
        raise PdfError("文字を取り出せませんでした。スキャンしたPDFのOCRにはまだ対応していません。")

    note("段落・見出し・キャプションを組み立て中", 0.9)
    pitch, line_gap = _body_pitch(units)
    items = _paragraphs(units, wrapping, line_gap)
    _mark_footnotes(items)
    items = _join_breaks(items)
    title = next((it for it in items if isinstance(it, Para) and it.kind == "title" and it.page == 0), None)
    if title is not None:
        items.remove(title)
    else:
        title = _title(items)
    if title is not None:
        for it in items:
            if isinstance(it, Para) and it.kind == "heading" and it.page == 0 and it.lines[-1].y1 <= title.top + 2:
                it.kind = "para"
    _captions(items, wrapping)
    items = _front_matter(items, stats)
    items = _split_references(items)
    items = _keep_sequences(items)
    bib_title, authors = _authors(items, title)
    if bib_title:
        stats.bibliography = {"title": bib_title, "authors": authors, **stats.bibliography}

    # 回り込みの図を、付いていた段落の後ろに入れる
    placed: dict[int, list[Picture_]] = {}
    for pc in sorted(wrapping, key=lambda m: (m.page, m.y0)):
        if getattr(pc, "caption", None):
            pc.wrap = False  # キャプションのある図は、図表番号の付く図にする
        i = _anchor_index(items, pc)
        placed.setdefault(-1 if i is None else i, []).append(pc)

    page_width: dict[int, float] = {}  # ページごとの本文の幅（行の左端から右端まで）
    for u in units:
        if u.kind == "line":
            lo, hi = page_width.get(-u.page - 1, u.x0), page_width.get(u.page, 0)
            page_width[-u.page - 1] = min(lo, u.x0)
            page_width[u.page] = max(hi, u.x1)
    page_width = {pg: hi - page_width[-pg - 1] for pg, hi in page_width.items() if pg >= 0}
    page_area: dict[int, list[float]] = {}  # ページごとの本文の範囲（柱とノンブルを除いた行の外枠）
    for u in units:
        if u.kind == "line":
            a = page_area.setdefault(u.page, [u.x0, u.y0, u.x1, u.y1])
            a[:] = [min(a[0], u.x0), min(a[1], u.y0), max(a[2], u.x1), max(a[3], u.y1)]
    for it in items:  # 囲みの中の見出しは、文書の見出しの階層に入れず、囲みの小見出しにする
        if isinstance(it, Para) and it.kind == "heading" and it.panel:
            it.kind = "boxtitle"
    for it in items:  # Layout が見出しとした長い文や、文で終わるものは段落に戻す
        if isinstance(it, Para) and it.kind == "heading":
            text = "".join(l.text for l in it.lines).strip()
            if len(text) > 100 or text.endswith(SENTENCE_END[:4]) or text.endswith(("?", "？")):
                it.kind = "para"
            elif text.endswith((":", "：")) and abs(_para_size(it) - body_all) < 0.6:
                it.kind = "boxtitle"  # 「Proposed Reactions:」のような、本文と同じ大きさの導入の行は、太字の段落にする
    head_levels = _heading_levels([it for it in items if isinstance(it, Para) and it.kind == "heading"])
    blocks: list[Element] = []
    paragraphs: list[Paragraph] = []
    pictures: dict[int, Picture] = {}
    n_img = 0
    used_ids: set[str] = set()

    def record(kind: str, text: str = "", lines: list[Line] | None = None, box: tuple | None = None, **extra) -> None:
        """組み立てたブロックの、元のページと位置（sources.json の元）。"""
        boxes: dict[int, list[float]] = {}
        for l in lines or []:
            b = [l.x0, l.y0, l.x1, l.y1]
            boxes[l.page] = _union(boxes[l.page], b) if l.page in boxes else b
        if box is not None:
            boxes[box[0]] = list(box[1:])
        stats.sources.append({"kind": kind, "text": text, "boxes": [[pg + 1, *[round(v, 1) for v in b]]
                                                                     for pg, b in sorted(boxes.items())], **extra})

    def add_picture(pc: Picture_, caption: tuple | None, anchor: Para | None = None, anchor_text: str = ""):
        nonlocal n_img
        n_img += 1
        name = media_dir / f"img-{n_img:03d}.{pc.ext}"
        name.write_bytes(pc.data)
        img = _image(str(name))
        w, h = (pc.x1 - pc.x0) / 72, (pc.y1 - pc.y0) / 72
        if pc.wrap:
            img["c"][0][2] = [["width", f"{w:.2f}in"], ["height", f"{h:.2f}in"]]
        else:
            # 組み直したときの本文（段）の幅に合わせて縮むように、元の本文の幅に対する割合にする
            pct = min(100, round(100 * (pc.x1 - pc.x0) / max(page_width.get(pc.page, 1), 1)))
            img["c"][0][2] = [["width", f"{pct}%"]]
            if pc.page in page_area:
                col, pos = _occupancy(pc, page_area[pc.page])
                img["c"][0][2] += [["col", col], ["pos", pos]]
        pictures[id(img)] = _picture(pc, anchor, anchor_text, units)
        if pc.table:
            img["c"][0][1].append("table")  # 表の画像（組版で「表 N」の番号を振る）
        img["c"][0][2].append(["src-page", str(pc.page + 1)])
        label, ident = None, ""
        if caption:
            cap, skip = caption
            label, ident = _source_label("".join(l.text for l in cap.lines)[:skip], pc.table)
            if ident in used_ids:
                ident = ""
            used_ids.add(ident)
            if label:
                img["c"][0][2].append(["src-label", label])
            pictures[id(img)].wrap, pictures[id(img)].side = False, "center"  # キャプションのある図は、図表番号の付く図にする
            caption_inlines = _inlines(cap.lines, skip)
            block = {"t": "Figure", "c": [
                ast.attr(ident), [None, [{"t": "Plain", "c": caption_inlines}]],
                [{"t": "Plain", "c": [img]}],
            ]}
            record("table" if pc.table else "figure", ast.stringify(caption_inlines),
                   box=(pc.page, pc.x0, pc.y0, pc.x1, pc.y1), src=str(name), label=label)
        else:
            block = {"t": "Para", "c": [img]}
            record("table" if pc.table else "figure", box=(pc.page, pc.x0, pc.y0, pc.x1, pc.y1), src=str(name))
        if pc.vector:
            block = ast.review([block], "figure-image")
        blocks.append(block)

    for pc in placed.get(-1, []):
        add_picture(pc, pc.caption)
    block_panel: list[int] = []  # blocks と同じ並びで、入っている囲みの番号

    def sync(pid: int) -> None:
        block_panel.extend([pid] * (len(blocks) - len(block_panel)))

    prev_pid = 0
    open_list: Element | None = None
    for idx, it in enumerate(items):
        sync(prev_pid)
        if it.panel != prev_pid:
            open_list = None  # リストは囲みをまたがない
            prev_pid = it.panel
        if isinstance(it, Unit):
            open_list = None
            if it.kind == "table":
                table = _table(it.rows)
                if it.caption:
                    cap, skip = it.caption
                    table["c"][1] = [None, [{"t": "Plain", "c": _inlines(cap.lines, skip)}]]
                blocks.append(ast.review([table], "table-from-pdf"))
                record("table", box=(it.page, it.x0, it.y0, it.x1, it.y1))
            elif it.kind == "picture":
                add_picture(it.picture, it.caption)
            else:
                n_img += 1
                name = media_dir / f"math-{n_img:03d}.png"
                name.write_bytes(it.image)
                img = _image(str(name))
                pct = min(100, round(100 * (it.x1 - it.x0 + 4) / max(page_width.get(it.page, 1), 1)))
                img["c"][0][2] = [["width", f"{pct}%"]]  # 段の幅に合わせて縮むように（はみ出すと左右が切れる）
                blocks.append(ast.review([{"t": "Para", "c": [img]}], "math-image"))
                record("math", box=(it.page, it.x0, it.y0, it.x1, it.y1), src=str(name))
            for pc in placed.get(idx, []):
                add_picture(pc, pc.caption)
            continue
        mk = _marker(it.lines[0].text)
        skip = mk[2] if mk and (it.kind in ("bullet", "number") or (it.kind == "heading" and mk[0] == "heading")) else 0
        inlines = _inlines(it.lines, skip)
        if not inlines:
            continue
        text = "".join(l.text for l in it.lines)
        spans = [s for l in it.lines for s in l.spans if s.text.strip()]
        paragraphs.append(Paragraph(
            text=text[skip:] if skip else text,
            size=_para_size(it) or None,
            bold=bool(spans) and all(s.bold for s in spans),
            style=None,
            numbered=it.kind != "para",
        ))
        if it.kind == "abstract" and (m := ABSTRACT_INLINE.match(text)):
            inlines = _inlines(it.lines, m.end())
        para: Element = {"t": "Para", "c": inlines}
        if it.kind == "abstract":
            para["_abstract"] = True
        if it.kind == "boxtitle":
            para = {"t": "Para", "c": [{"t": "Strong", "c": _unstrong(inlines)}]}
        if it.kind == "heading" and id(it) in head_levels:
            level = head_levels.get(id(it), 1)
            para = ast.review([{"t": "Header", "c": [level, ast.attr(), _unemph_whole(_unstrong(inlines))]}],
                              "heading-inferred")
        if "�" in text:
            stats.broken_glyphs += 1
            para = ast.review([para], "low-confidence")
        kind = {"heading": "heading", "abstract": "abstract", "bullet": "list-item", "number": "list-item"}.get(it.kind, "para")
        if it.kind == "heading" and id(it) not in head_levels:
            kind = "para"
        record(kind, ast.stringify(inlines), lines=it.lines)
        if it.kind in ("bullet", "number"):
            item = [{"t": "Plain", "c": inlines}]
            if open_list is not None and open_list["_kind"] == it.kind:
                (open_list["c"] if it.kind == "bullet" else open_list["c"][1]).append(item)
            else:
                if it.kind == "bullet":
                    open_list = {"t": "BulletList", "c": [item], "_kind": "bullet"}
                else:
                    open_list = {"t": "OrderedList", "c": [[it.number, {"t": "Decimal"}, {"t": "Period"}], [item]], "_kind": "number"}
                blocks.append(open_list)
        else:
            open_list = None
            blocks.append(para)
        for pc in placed.get(idx, []):
            add_picture(pc, pc.caption, it, paragraphs[-1].text)
            open_list = None

    sync(prev_pid)
    for b in blocks:
        b.pop("_kind", None)
    blocks = _wrap_panels(blocks, block_panel, panel_info)
    blocks = _wrap_abstract(blocks)

    # Image の並び順と同じ順に、画像の位置の情報を並べる
    images_in_order = [el for el in ast.iter_elements(blocks) if el["t"] == "Image"]
    pics_all = [pictures.get(id(el)) or Picture(floating=False, anchor="", side="center") for el in images_in_order]

    body = _body_size(paragraphs)
    text_width = None
    full = [u for u in units if u.kind == "line"]
    if full:
        lefts = Counter(round(u.x0) for u in full)
        rights = Counter(round(u.x1) for u in full)
        text_width = (max(rights, key=lambda k: (rights[k], k)) - min(lefts, key=lambda k: (-lefts[k], k))) / 72
    info = DocxInfo(
        paragraphs=paragraphs, anchored=[], heading_styles_used=0, comments=0, insertions=0, deletions=0,
        merged_tables=0, styles_used=Counter(), pictures=pics_all, text_width=text_width,
        line_pitch=pitch or (body * 1.5 if body else None),
    )
    _shift_levels(blocks)
    meta = {}
    heads = [ast.stringify(el["c"][2]) for el in ast.iter_elements(blocks) if el["t"] == "Header"]
    if len(heads) >= 2 and sum(bool(re.match(r"^\s*\d+(?:\.\d+)*\b", h)) for h in heads) * 2 >= len(heads):
        # 見出しに元から番号が付いている。組版で番号を振ると二重になるので振らない
        meta["numbered-headings"] = {"t": "MetaBool", "c": False}
    if title is not None:
        meta["title"] = {"t": "MetaInlines", "c": _strip_strong(_inlines(title.lines))}
    return {"pandoc-api-version": [1, 23, 1], "meta": meta, "blocks": blocks}, info, stats


SOURCE_LABEL = re.compile(r"^\W*(fig(?:ure)?|table|tab|scheme|chart|図|表)\s*\.?\s*([A-Z]?\d+[A-Za-z]?)", re.I)


def _source_label(label: str, table: bool) -> tuple[str | None, str]:
    """キャプションの先頭（「Fig. 1.」「FIGURE 19.6」「Table 1」）から、原著の図番号と、相互参照の名前を作る。

    返すのは（「Fig. 1」のような原著の表記、「fig:1」のような名前）。読み取れなければ（None, ""）。
    """
    m = SOURCE_LABEL.match(label)
    if not m:
        return None, ""
    word, number = m.group(1), m.group(2)
    kind = "tbl" if word.lower().startswith("tab") or word == "表" else "fig"
    text = re.sub(r"[\s.:：、。]+$", "", " ".join(label.split()))  # 改行しない空白（Typst の「Figure 1」）もそろえる
    return text, f"{kind}:{number}"


DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)")
CITATION = [
    # Redox Biology 86 (2025) 103801
    re.compile(r"^(?P<journal>[A-Z][\w&.,' -]+?)\s+(?P<volume>\d{1,4})\s*\((?P<year>(?:19|20)\d\d)\)\s*(?P<article>[\w–-]+)$"),
    # J. Raman Spectrosc. 30, 815–825 (1999)
    re.compile(r"^(?P<journal>[A-Z][\w&.' -]+?)\s+(?P<volume>\d{1,4}),\s*(?P<article>[\w]+[–-][\w]+|\w+)\s*\((?P<year>(?:19|20)\d\d)\)$"),
    # Analytical and Bioanalytical Chemistry (2022) 414:4667–4675
    re.compile(r"^(?P<journal>[A-Z][\w&.,' -]+?)\s+\((?P<year>(?:19|20)\d\d)\)\s*(?P<volume>\d{1,4}):(?P<article>[\w]+(?:[–-][\w]+)?)$"),
    # J. Chin. Chem. Soc., Vol. 58, No. 4, 2011
    re.compile(r"^(?P<journal>[A-Z][\w&.' -]+?),\s*Vol\.\s*(?P<volume>\d{1,4}),(?:\s*No\.\s*\d+,)?\s*(?P<year>(?:19|20)\d\d)$"),
]


def _bibliography(pages: list[list[Line]]) -> dict:
    """最初のページから、DOI と、誌名・巻・年（柱やページの下の行）を推定する。柱を取り除く前の行を渡す。"""
    out: dict = {}
    for lines in pages:
        for ln in lines:
            text = ln.text.strip()
            if "doi" not in out and (m := DOI.search(text)):
                out["doi"] = m.group(1).rstrip(".,;)]")
            for pat in CITATION if "journal" not in out else []:
                if m := pat.match(text):
                    out.update({k: v for k, v in m.groupdict().items() if v})
                    out["volume"] = int(out["volume"])
                    out["year"] = int(out["year"])
                    break
    return out


def _authors(items: list[Para | Unit], title: Para | None) -> tuple[str | None, list[str]]:
    """1ページ目のタイトル（いちばん大きな文字の段落）と、その次の段落の著者名。推定。"""
    paras = [it for it in items if isinstance(it, Para) and it.page == 0 and len(it.lines[0].text.split()) >= 3]
    head = title or (max(paras, key=_para_size) if paras else None)
    if head is None:
        return None, []
    name = " ".join(" ".join(l.text.split()) for l in head.lines)
    rest = [it for it in items if isinstance(it, Para) and it.page == 0 and it is not head and it.top >= head.top]
    if not rest:
        return name, []
    nxt = min(rest, key=lambda it: it.top)
    text = "".join(s.text for l in nxt.lines for s in l.spans if not s.sup)
    text = re.sub(r"[*†‡§¶∗\d]+", "", text)
    if len(text) > 300 or re.search(r"[a-z]{3,}\.\s+[A-Z]", text):
        return name, []  # 文章（要旨など）
    authors = [" ".join(a.split()) for a in re.split(r",|;|·|•|\band\b|&", text)]
    authors = [a for a in authors if 2 <= len(a.split()) <= 5 and all(w[:1].isupper() for w in a.split() if w[0].isalpha())]
    return name, authors


REFERENCES_HEAD = re.compile(r"^\W*(?:references?(?: and notes)?|bibliography|literature cited|参考文献|引用文献)\W*$", re.I)
REF_START = re.compile(r"\[\d{1,3}\]\s")
REF_INLINE = re.compile(r"(?<=[.)])\s+(?=\[\d{1,3}\]\s)")  # 「…2359. [13] Koichi Hori」の、行の途中の項目の始まり


def _split_line(ln: Line, at: int) -> tuple[Line, Line]:
    """行を、文字の位置 at で2つに分ける（左右の位置は、文字数の割合で見積もる）。"""
    left, right, n = [], [], 0
    for sp in ln.spans:
        if n + len(sp.text) <= at:
            left.append(sp)
        elif n >= at:
            right.append(sp)
        else:
            left.append(replace(sp, text=sp.text[:at - n]))
            right.append(replace(sp, text=sp.text[at - n:]))
        n += len(sp.text)
    x = ln.x0 + (ln.x1 - ln.x0) * at / max(len(ln.text), 1)
    return replace(ln, spans=left, x1=x), replace(ln, spans=right, x0=x)


def _split_references(items: list[Para | Unit]) -> list[Para | Unit]:
    """参考文献の見出しの下の段落を、「[n]」で始まる項目ごとに組み直す。

    ぶら下げインデントの2行目以降が別の段落になったもの（[n] で始まらない段落）は、直前の項目につなぐ。
    行の途中で次の項目が始まるもの（「…2359. [13] Koichi Hori」）は、そこで分ける。
    [n] で始まる行が3つ未満なら、何もしない（番号の形が違う参考文献）。
    """
    out: list[Para | Unit] = []
    i = 0
    while i < len(items):
        it = items[i]
        out.append(it)
        i += 1
        if not (isinstance(it, Para) and it.kind == "heading" and REFERENCES_HEAD.match("".join(l.text for l in it.lines))):
            continue
        j = i
        while j < len(items) and not (isinstance(items[j], Para) and items[j].kind == "heading"):
            j += 1
        section = items[i:j]
        paras = [x for x in section if isinstance(x, Para) and x.kind in ("para", "number", "bullet")]
        lines: list[Line] = []
        for x in paras:
            for ln in x.lines:
                parts = [ln]
                while (m := REF_INLINE.search(parts[-1].text)) and m.end() > 0:
                    a, b = _split_line(parts[-1], m.end())
                    parts[-1:] = [a, b]
                lines += parts
        if sum(1 for ln in lines if REF_START.match(ln.text.lstrip())) < 3:
            i = j
            out += section
            continue
        refs: list[Para] = []
        owner = {id(ln): x for x in paras for ln in x.lines}
        for ln in lines:
            if REF_START.match(ln.text.lstrip()) or not refs:
                base = owner.get(id(ln)) or refs[-1] if refs else paras[0]
                refs.append(replace(base, lines=[ln], kind="para"))
            else:
                refs[-1].lines.append(ln)
        out += refs + [x for x in section if x not in paras]
        i = j
    return out


SEQ_NUMBER = re.compile(r"^\s*\(?(\d{1,3})\)?[.)]?\s")


def _keep_sequences(items: list[Para | Unit]) -> list[Para | Unit]:
    """番号の続く段落（番号付きの式やリスト）の途中に挟まった図は、続きの後ろに動かす。

    ページの区切りをまたぐと、次のページの上の図が、式1〜3と式4の間に入ることがある。
    """
    def number(x) -> int | None:
        if isinstance(x, Para) and x.kind in ("para", "number"):
            m = SEQ_NUMBER.match(x.lines[0].text)
            return int(m.group(1)) if m else None
        return None

    out = list(items)
    i = 1
    while i < len(out) - 1:
        if isinstance(out[i], Unit) and out[i].kind == "picture":
            k = i
            while k < len(out) and isinstance(out[k], Unit) and out[k].kind == "picture":
                k += 1  # 続けて並ぶ図
            a = number(out[i - 1])
            if a is not None and k < len(out) and number(out[k]) == a + 1:
                end, n = k, a + 1
                while end + 1 < len(out) and number(out[end + 1]) == n + 1:
                    end, n = end + 1, n + 1
                out[i:end + 1] = out[k:end + 1] + out[i:k]
                i = end + 1
                continue
        i += 1
    return out


def _wrap_abstract(blocks: list[Element]) -> list[Element]:
    """続けて並ぶ要旨の段落を、::: abstract の囲みにまとめる（見出し語から推定したので、要確認の印を付ける）。"""
    out: list[Element] = []
    run: list[Element] = []
    for b in blocks + [None]:
        if b is not None and b.pop("_abstract", False):
            run.append(b)
            continue
        if run:
            out.append(ast.review([ast.div(run, classes=["abstract"])], "abstract-inferred"))
            run = []
        if b is not None:
            if b.get("t") == "Div":
                b["c"][1] = _wrap_abstract(b["c"][1])
            out.append(b)
    return out


def _wrap_panels(blocks: list[Element], owner: list[int], panels: dict[int, Panel]) -> list[Element]:
    """同じ囲みに入っている続きのブロックを、::: {.box} でくくる。

    - 中身が図だけの囲み（キャプションごと枠で囲んだ図、広告の画像など）は、囲みにしない
    - 同じ見た目の囲みが、間に何もなく続くとき（ページをまたいだ囲み）は、1つにつなぐ
    """
    groups: list[tuple[int, list[Element]]] = []
    for i, b in enumerate(blocks):
        pid = owner[i] if i < len(owner) else 0
        if groups and groups[-1][0] == pid:
            groups[-1][1].append(b)
        else:
            groups.append((pid, [b]))

    def continues(prev: int, pid: int) -> bool:
        """前の囲みがページの下まで続き、同じ見た目の囲みが次のページの上から始まる（ページをまたいだ囲み）。"""
        a, b = panels[prev], panels[pid]
        return (a.fill == b.fill and b.page == a.page + 1
                and a.y1 > 0.8 * a.page_height and b.y0 < 0.25 * b.page_height)

    def text_inside(bs: list[Element]) -> bool:
        """図（とそのキャプション）以外の文章があるか。"""
        for b in bs:
            if b["t"] == "Figure":
                continue
            if b["t"] == "Div":
                if text_inside(b["c"][1]):
                    return True
                continue
            if b["t"] in ("Para", "Plain") and any(x["t"] == "Image" for x in b["c"]):
                continue
            if ast.stringify(b).strip():
                return True
        return False

    out: list[Element] = []
    last = 0  # 直前に作った囲みの番号
    for pid, bs in groups:
        if not pid or not text_inside(bs):
            out.extend(bs)
            last = 0
            continue
        if last and continues(last, pid) and out and ast.has_class(out[-1], "box"):
            out[-1]["c"][1].extend(bs)  # ページをまたいで続く囲み
            last = pid
            continue
        pn = panels[pid]
        # 枠線は必ず付ける（塗りだけの囲みにも、区画がわかるように細い枠線を付ける）。塗りがあれば背景も付ける
        kv = {"border": "true"}
        if pn.fill:
            kv["background"] = pn.fill
        out.append(ast.div(bs, classes=["box"], kv=kv))
        last = pid
    return out


def _heading_score(it: Para) -> float:
    """見出しの格。大きい文字ほど上。すべて大文字の見出し（INTRODUCTION など）は、少し大きいものとみなす。"""
    letters = [ch for l in it.lines for ch in l.text if ch.isalpha()]
    upper = bool(letters) and all(ch.isupper() for ch in letters if ch.isascii()) and any(ch.isascii() for ch in letters)
    return _para_size(it) + (1.5 if upper else 0)


MAX_HEADING_LEVEL = 2  # 見出しの階層の深さ（試験的に2段階）
SECTION_NUMBER = re.compile(r"^\W{0,3}(\d{1,2}(?:\.\d{1,2}){0,3})\.?(?=\s|[^\d.\w]|[^\x00-\x7f])")


def _section_depth(it: Para) -> int | None:
    """見出しの文字の先頭にある節の番号の深さ（「2.」は 1、「2.1.」は 2）。番号がなければ None。"""
    m = SECTION_NUMBER.match(it.lines[0].text.lstrip())
    return m.group(1).count(".") + 1 if m else None


def _heading_levels(heads: list[Para]) -> dict[int, int]:
    """見出しのレベル（最大 MAX_HEADING_LEVEL）。

    節の番号（「2.1.」）の付いた見出しが2つ以上あれば、番号の深さをレベルにする。番号のない見出しは、
    同じ格（文字の大きさ）の番号付きの見出しと同じレベルにする。番号がなければ、格の近いもの（0.5pt 以内）を
    まとめて、格の順にレベルを振る。
    いちばん上の格が1ページ目の1つだけで、ほかに見出しがあるときは、それは見出しにしない（レベル 0）。
    """
    by_score = _score_levels(heads)
    depth = {id(h): d for h in heads if (d := _section_depth(h)) is not None}
    if len(depth) < 2:
        return by_score
    level_of_score: dict[float, int] = {}
    for h in heads:
        if id(h) in depth:
            sc = round(_heading_score(h) * 2) / 2
            level_of_score[sc] = min(level_of_score.get(sc, 9), depth[id(h)])
    out = {}
    for h in heads:
        if id(h) not in by_score:
            continue
        if id(h) in depth:
            level = depth[id(h)]
        else:
            sc = round(_heading_score(h) * 2) / 2
            level = level_of_score.get(sc, by_score[id(h)])
        out[id(h)] = min(level, MAX_HEADING_LEVEL)
    return out


def _score_levels(heads: list[Para]) -> dict[int, int]:
    """格（文字の大きさ）の順に振ったレベル。"""
    scores = sorted({_heading_score(h) for h in heads}, reverse=True)
    top = [h for h in heads if scores and abs(_heading_score(h) - scores[0]) <= 0.5]
    if len(scores) > 1 and len(top) == 1 and top[0].page == 0:
        top[0].kind = "para"
        return _score_levels([h for h in heads if h is not top[0]])
    level_of: dict[float, int] = {}
    level, prev = 0, None
    for sc in scores:
        if prev is None or prev - sc > 0.5:
            level += 1
        level_of[sc] = min(level, MAX_HEADING_LEVEL)
        prev = sc
    return {id(h): level_of[_heading_score(h)] for h in heads}


UNNUMBERED = re.compile(
    r"^\W*(?:abstract|summary|keywords?|references?(?: and notes)?|bibliography|acknowledge?ments?|"
    r"supplementary materials?|要旨|概要|参考文献|引用文献|謝辞)\W*$", re.I)


def _shift_levels(blocks: list[Element]) -> None:
    """いちばん上の見出しがレベル1になるように詰める。

    最初の大見出しより前にある見出し（要旨など）と、決まった見出し（Abstract、References など）には
    番号を振らない（.unnumbered）。番号を振るプロファイルで「0.0.1 Abstract」にならないように。
    """
    heads = [el for el in ast.iter_elements(blocks) if el["t"] == "Header"]
    if not heads:
        return
    top = min(h["c"][0] for h in heads)
    seen_top = False
    for h in heads:
        h["c"][0] -= top - 1
        seen_top = seen_top or h["c"][0] == 1
        if not seen_top or UNNUMBERED.match(ast.stringify(h["c"][2])):
            h["c"][1][1].append("unnumbered")


def _table_rows(page, r: Region) -> list[list[str]] | None:
    try:
        import pymupdf
        found = page.find_tables(clip=pymupdf.Rect(r.x0 - 2, r.y0 - 2, r.x1 + 2, r.y1 + 2))
    except Exception:
        return None
    for t in found.tables:
        rows = [[(c or "").replace("\n", " ").strip() for c in row] for row in t.extract()]
        if len(rows) >= 2 and max(len(x) for x in rows) >= 2:
            return rows
    return None


def _unemph_whole(inlines: list[Element]) -> list[Element]:
    """見出しの全体が斜体なら、斜体の包みを外す（雑誌の見出しの書体。強調ではない）。"""
    body = [x for x in inlines if x["t"] not in ("Space", "SoftBreak")]
    if body and all(x["t"] == "Emph" for x in body):
        return _tidy([y for x in inlines for y in (x["c"] if x["t"] == "Emph" else [x])])
    return inlines


def _unstrong(inlines: list[Element]) -> list[Element]:
    """太字の包みをすべて外す（中の斜体などは残す）。"""
    out: list[Element] = []
    for x in inlines:
        if x["t"] == "Strong":
            out.extend(_unstrong(x["c"]))
        elif x["t"] in ("Emph", "Superscript", "Subscript"):
            out.append({"t": x["t"], "c": _unstrong(x["c"])})
        else:
            out.append(x)
    return _tidy(out)


def _strip_strong(inlines: list[Element]) -> list[Element]:
    if len(inlines) == 1 and inlines[0]["t"] == "Strong":
        return inlines[0]["c"]
    return inlines


def _body_size(paragraphs: list[Paragraph]) -> float | None:
    c: Counter = Counter()
    for p in paragraphs:
        if p.size:
            c[p.size] += len(p.text)
    return c.most_common(1)[0][0] if c else None


def _occupancy(pc: Picture_, area: list[float]) -> tuple[str, str]:
    """図が元のページの本文の範囲のどこを占めていたか。

    col: left / right / span（左右にわたる。ページの中央の線を、両側に 10pt 以上越える）
    pos: top（上端から 15% 以内で始まる）/ bottom（下端から 15% 以内で終わる）/
         full（高さが 75% を超える）/ middle（それ以外）
    """
    x0, y0, x1, y1 = area
    mid = (x0 + x1) / 2
    if pc.x0 < mid - 10 and pc.x1 > mid + 10:
        col = "span"
    else:
        col = "left" if (pc.x0 + pc.x1) / 2 < mid else "right"
    height = max(y1 - y0, 1)
    if (pc.y1 - pc.y0) / height > 0.75:
        pos = "full"
    elif (pc.y0 - y0) / height < 0.15:
        pos = "top"
    elif (y1 - pc.y1) / height < 0.15:
        pos = "bottom"
    else:
        pos = "middle"
    return col, pos


def _picture(pc: Picture_, anchor: Para | None, anchor_text: str, units: list[Unit]) -> Picture:
    """図の位置（docx の Picture と同じ形）。回り込みの幅は、横に並んでいた行から測る。"""
    page_lines = [u for u in units if u.kind == "line" and u.page == pc.page]
    left = min((u.x0 for u in page_lines), default=pc.x0)
    right = max((u.x1 for u in page_lines), default=pc.x1)
    width, height = (pc.x1 - pc.x0) / 72, (pc.y1 - pc.y0) / 72
    center = ((pc.x0 + pc.x1) / 2 - left) / max(right - left, 1)
    side = "left" if center < 0.4 else "right" if center > 0.6 else "center"
    pic = Picture(floating=pc.wrap, anchor=anchor_text, side=side, width=width, height=height)
    if pc.wrap and side != "center":
        pic.wrap = True
        pic.beside = ((pc.x0 - left) if side == "right" else (right - pc.x1)) / 72
        pic.offset_y = max(0.0, (pc.y0 - anchor.top) / 72) if anchor and anchor.page == pc.page else 0.0
    return pic
