"""テスト用のdocxを生のXMLから作る。PDF は Typst で組む。

python-docx では作れない要素（変更履歴、テキストボックス、結合セル、数式）を
含めたいので、OOXMLを直接書き出す。

    python tests/fixtures/make_fixtures.py
"""

from __future__ import annotations

import base64
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent

NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
)

# 1x1 の PNG（赤）と、別の内容の 1x1 PNG（青）
PNG_RED = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)
PNG_BLUE = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYPgPAAEDAQAIicLsAAAAAElFTkSuQmCC"
)


# --- 部品 -----------------------------------------------------------------


def run(text: str, *, b: bool = False, sz: int | None = None) -> str:
    rpr = ""
    if b or sz:
        rpr = "<w:rPr>" + ("<w:b/>" if b else "") + (f'<w:sz w:val="{sz}"/>' if sz else "") + "</w:rPr>"
    return f'<w:r>{rpr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def para(*runs: str, style: str | None = None, num: tuple[int, int] | None = None) -> str:
    ppr = ""
    if style or num:
        ppr = "<w:pPr>"
        if style:
            ppr += f'<w:pStyle w:val="{style}"/>'
        if num:
            ppr += f'<w:numPr><w:ilvl w:val="{num[1]}"/><w:numId w:val="{num[0]}"/></w:numPr>'
        ppr += "</w:pPr>"
    body = "".join(r if r.startswith("<") else run(r) for r in runs)
    return f"<w:p>{ppr}{body}</w:p>"


def cell(text: str, *, span: int = 1, vmerge: str | None = None) -> str:
    tcpr = '<w:tcPr><w:tcW w:w="2000" w:type="dxa"/>'
    if span > 1:
        tcpr += f'<w:gridSpan w:val="{span}"/>'
    if vmerge == "restart":
        tcpr += '<w:vMerge w:val="restart"/>'
    elif vmerge == "continue":
        tcpr += "<w:vMerge/>"
    tcpr += "</w:tcPr>"
    return f"<w:tc>{tcpr}{para(text)}</w:tc>"


def table(rows: list[list[str]], ncols: int) -> str:
    grid = "".join('<w:gridCol w:w="2000"/>' for _ in range(ncols))
    trs = "".join("<w:tr>" + "".join(r) + "</w:tr>" for r in rows)
    return (
        '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/></w:tblPr>'
        f"<w:tblGrid>{grid}</w:tblGrid>{trs}</w:tbl>"
    )


def simple_table(rows: list[list[str]]) -> str:
    return table([[cell(t) for t in r] for r in rows], len(rows[0]))


def image(rid: str, n: int, name: str) -> str:
    cx = cy = 914400  # 1in
    return (
        "<w:r><w:drawing><wp:inline>"
        f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{n}" name="{name}"/>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="{name}"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"
    )


def floating_image(rid: str, n: int, name: str, *, cx: int = 914400, cy: int = 914400) -> str:
    """右に浮動配置して、本文を回り込ませた画像（Wordで写真を置いたときの形）。"""
    return (
        '<w:r><w:drawing><wp:anchor distT="0" distB="0" distL="114300" distR="114300" simplePos="0" '
        'relativeHeight="2" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="column"><wp:posOffset>3500000</wp:posOffset></wp:positionH>'
        '<wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset></wp:positionV>'
        f'<wp:extent cx="{cx}" cy="{cy}"/><wp:wrapSquare wrapText="bothSides"/><wp:docPr id="{n}" name="{name}"/>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="{name}"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        "</a:graphicData></a:graphic></wp:anchor></w:drawing></w:r>"
    )


def textbox(text: str) -> str:
    inner = para(text)
    return (
        "<w:r><mc:AlternateContent><mc:Choice Requires=\"wps\"><w:drawing>"
        '<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="1" '
        'behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="column"><wp:posOffset>0</wp:posOffset></wp:positionH>'
        '<wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset></wp:positionV>'
        '<wp:extent cx="1828800" cy="457200"/><wp:wrapSquare wrapText="bothSides"/>'
        '<wp:docPr id="90" name="TextBox 1"/>'
        '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        "<wps:wsp><wps:cNvSpPr txBox=\"1\"/><wps:spPr/>"
        f"<wps:txbx><w:txbxContent>{inner}</w:txbxContent></wps:txbx><wps:bodyPr/></wps:wsp>"
        "</a:graphicData></a:graphic></wp:anchor></w:drawing></mc:Choice>"
        "<mc:Fallback/></mc:AlternateContent></w:r>"
    )


def chart(rid: str) -> str:
    return (
        '<w:r><w:drawing><wp:inline><wp:extent cx="1828800" cy="1828800"/><wp:docPr id="91" name="Chart 1"/>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        f'<c:chart r:id="{rid}"/></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>'
    )


def ins(text: str) -> str:
    return f'<w:ins w:id="1" w:author="編集者" w:date="2026-01-01T00:00:00Z">{run(text)}</w:ins>'


def dele(text: str) -> str:
    return (
        '<w:del w:id="2" w:author="編集者" w:date="2026-01-01T00:00:00Z">'
        f'<w:r><w:delText xml:space="preserve">{escape(text)}</w:delText></w:r></w:del>'
    )


def footnote_ref(fid: int) -> str:
    return f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="{fid}"/></w:r>'


def hyperlink(rid: str, text: str) -> str:
    return f'<w:hyperlink r:id="{rid}">{run(text)}</w:hyperlink>'


MATH = (
    "<m:oMath><m:r><m:t>E</m:t></m:r><m:r><m:t>=</m:t></m:r><m:r><m:t>m</m:t></m:r>"
    "<m:sSup><m:e><m:r><m:t>c</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup></m:oMath>"
)


# --- パッケージ ---------------------------------------------------------------


def styles_xml() -> str:
    def pstyle(sid: str, name: str, *, sz: int | None = None, b: bool = False, outline: int | None = None) -> str:
        ppr = f'<w:pPr><w:outlineLvl w:val="{outline}"/></w:pPr>' if outline is not None else ""
        rpr = ""
        if sz or b:
            rpr = "<w:rPr>" + ("<w:b/>" if b else "") + (f'<w:sz w:val="{sz}"/>' if sz else "") + "</w:rPr>"
        return (
            f'<w:style w:type="paragraph" w:customStyle="1" w:styleId="{sid}"><w:name w:val="{name}"/>'
            f'<w:basedOn w:val="Normal"/>{ppr}{rpr}</w:style>'
        )

    return (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {NS}>'
        '<w:docDefaults><w:rPrDefault><w:rPr><w:sz w:val="21"/></w:rPr></w:rPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
        + pstyle("Title", "Title", sz=40, b=True)
        + pstyle("Heading1", "heading 1", sz=32, b=True, outline=0)
        + pstyle("Heading2", "heading 2", sz=26, b=True, outline=1)
        + pstyle("a1", "注意")
        + pstyle("a2", "警告")
        + pstyle("a3", "手順")
        + pstyle("a4", "コラム")
        + pstyle("a5", "社内メモ")
        + '<w:style w:type="character" w:styleId="FootnoteReference"><w:name w:val="footnote reference"/>'
        '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr></w:style>'
        '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/></w:style>'
        "</w:styles>"
    )


def numbering_xml() -> str:
    def abstract(aid: int, fmt: str, text: str) -> str:
        return (
            f'<w:abstractNum w:abstractNumId="{aid}"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
            f'<w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/></w:lvl></w:abstractNum>'
        )

    return (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:numbering {NS}>'
        + abstract(0, "bullet", "•")
        + abstract(1, "decimal", "%1.")
        + '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
        "</w:numbering>"
    )


def footnotes_xml(notes: dict[int, str]) -> str:
    body = (
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
        '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
    )
    for fid, text in notes.items():
        body += f'<w:footnote w:id="{fid}">{para(text)}</w:footnote>'
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes {NS}>{body}</w:footnotes>'


def write_docx(path: Path, body: str, *, media: dict[str, tuple[str, bytes]] | None = None,
               links: dict[str, str] | None = None, footnotes: dict[int, str] | None = None,
               charts: list[str] | None = None, title: str | None = None) -> None:
    media = media or {}
    links = links or {}
    charts = charts or []
    rels = [
        '<Relationship Id="rStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
        '<Relationship Id="rNum" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>',
    ]
    for rid, (name, _) in media.items():
        rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{name}"/>')
    for rid, url in links.items():
        rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="{escape(url)}" TargetMode="External"/>')
    if footnotes:
        rels.append('<Relationship Id="rFn" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>')
    for rid in charts:
        rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart" Target="charts/chart1.xml"/>')

    overrides = [
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>',
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>',
        '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>',
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
    ]
    if footnotes:
        overrides.append('<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>')
    if charts:
        overrides.append('<Override PartName="/word/charts/chart1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>')

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        + "".join(overrides)
        + "</Types>"
    )
    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        + (f"<dc:title>{escape(title)}</dc:title>" if title else "")
        + "</cp:coreProperties>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            "</Relationships>",
        )
        z.writestr("docProps/core.xml", core)
        z.writestr(
            "word/_rels/document.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(rels)
            + "</Relationships>",
        )
        z.writestr("word/styles.xml", styles_xml())
        z.writestr("word/numbering.xml", numbering_xml())
        if footnotes:
            z.writestr("word/footnotes.xml", footnotes_xml(footnotes))
        if charts:
            z.writestr("word/charts/chart1.xml", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><c:chartSpace {NS}/>')
        for name, data in media.values():
            z.writestr(f"word/media/{name}", data)
        z.writestr(
            "word/document.xml",
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {NS}><w:body>{body}'
            '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1985" w:right="1701" w:bottom="1701" w:left="1701"/></w:sectPr></w:body></w:document>',
        )


# --- フィクスチャ ---------------------------------------------------------------


def make_styled(path: Path) -> None:
    """見出しスタイルがあり、MVPの対象要素を一通り含む文書（マニュアル風）。"""
    body = "".join([
        para("装置の取扱説明書", style="Title"),
        para("はじめに", style="Heading1"),
        para("この説明書は、", ins("新しい"), dele("古い"), "装置の使い方を説明します。", footnote_ref(1)),
        para("詳しくは", hyperlink("rLink", "公式サイト"), "を参照してください。"),
        para("電源を切ってから作業すること。", style="a1"),
        para("濡れた手で触れないこと。", style="a1"),
        para("高電圧部に触れると感電します。", style="a2"),
        para("準備", style="Heading2"),
        para("付属品を確認する", num=(1, 0)),
        para("設置場所を決める", num=(1, 0)),
        para("組み立て", style="Heading1"),
        para("カバーを外す。", style="a3"),
        para("ネジを締める。", style="a3"),
        para("カバーを戻す。", style="a3"),
        para(image("rImg1", 1, "fig1")),
        para("図の説明です。エネルギーは ", MATH, " で表されます。"),
        para(image("rImg2", 2, "fig2")),
        para(image("rImg3", 3, "fig3")),  # 1枚目と同じ内容の別ファイル（重複の除去を確かめる）
        simple_table([["項目", "値"], ["電圧", "100V"], ["周波数", "50Hz"]]),
        para("結合セルのある表："),
        table([
            [cell("区分", span=2), cell("備考")],
            [cell("A", vmerge="restart"), cell("A-1"), cell("x")],
            [cell("", vmerge="continue"), cell("A-2"), cell("y")],
        ], 3),
        para("本文の途中にテキストボックスがある。", textbox("テキストボックスの中身")),
        para("グラフ：", chart("rChart")),
        para("この段落は社内メモのスタイル。", style="a5"),
        para("昔の製品について。", style="a4"),
        para(floating_image("rImg4", 4, "fig4"), run("Tewameter", b=True), num=(2, 0)),
        para("右の写真のように、プローブを当てて測る。" * 5),  # 写真の高さを超える長さ
        para("回り込みの後の段落。"),
        para("横に長い写真：", floating_image("rImg5", 5, "fig5", cx=914400 * 9, cy=914400)),
    ])
    write_docx(
        path, body,
        media={"rImg1": ("image1.png", PNG_RED), "rImg2": ("image2.png", PNG_BLUE), "rImg3": ("image3.png", PNG_RED),
               "rImg4": ("image4.png", PNG_BLUE), "rImg5": ("image5.png", PNG_RED)},
        links={"rLink": "https://example.com/"},
        footnotes={1: "旧型には対応していません。"},
        charts=["rChart"],
        title="装置の取扱説明書",
    )


def make_plain(path: Path) -> None:
    """見出しスタイルを使わず、文字サイズと太字だけで見出しを表した文書（論文風）。"""
    body = "".join([
        para(run("新しい測定方法の提案", sz=40)),  # タイトル（ほかのどの段落よりも大きい）
        para(run("1. はじめに", b=True, sz=32)),
        para("本研究では、新しい測定方法を提案する。従来の方法には、測定に時間がかかるという問題があった。"),
        para(run("1.1 背景", b=True, sz=26)),
        para("背景について述べる。多くの研究が行われてきたが、結論は出ていない。"),
        para(run("実験の条件", b=True)),
        para("温度は25℃、湿度は50%とした。", run("重要", b=True), "な点として、試料は乾燥させた。"),
        para(run("2. 測定方法", b=True, sz=32)),
        para("測定には、市販の装置を用いた。"),
        para(run("太字だけの長い段落は見出しとみなさない。なぜなら文末に句点があり、内容も長いからである。", b=True)),
    ])
    write_docx(path, body)


PARAGRAPH = (
    "Phytochromes are photosensor proteins that regulate many responses in plants, algae, and bacteria. "
    "They undergo a reversible photoconversion between two states, and the conversion starts with an "
    "isomerization of the chromophore. "
)

PAPER_TYP = """
#set page(paper: "a4", columns: 2,
  header: align(right, text(8pt)[Journal of Layout Tests]),
  footer: context align(center, text(8pt)[Page #counter(page).display() of 2]))
#set text(size: 10pt)
#set par(justify: true, first-line-indent: 1em, spacing: 0.65em)
#show heading.where(level: 1): it => block(above: 1.2em, below: 0.6em, text(11pt, weight: "bold", upper(it.body)))
#show heading.where(level: 2): it => block(above: 1em, below: 0.5em, text(10pt, weight: "bold", it.body))
#place(top + center, scope: "parent", float: true, block(below: 1.5em)[
  #text(20pt, weight: "bold")[A Test Paper on Page Layout]
])

= Abstract
A short summary of the paper.

_Keywords:_ page layout; test documents; PDF

= Introduction
{intro}

The first study was reported in 2001.#super[1,2] {p}

- First item of a list.
- Second item of a list.

#block(fill: rgb("#3366aa"), stroke: 0.8pt, inset: 8pt, width: 100%)[
  *Sample Exercise* \
  A boxed exercise that explains how the measurement is done in two short sentences.
  The box has a dark blue background and a frame around it for the test.
]

= Methods
== Sample preparation
{methods}

#figure(image("fig.png", width: 80%), caption: [A red square used as a test image.])

== Measurements
{long}
"""


def make_paper_pdf(path: Path) -> None:
    """2段組みの論文風のPDF（タイトル、柱、ノンブル、見出し2階層、上付きの引用、リスト、図とキャプション）。"""
    src = PAPER_TYP.format(
        intro=PARAGRAPH * 3, p=PARAGRAPH, methods=PARAGRAPH * 4, long=PARAGRAPH * 14,
    )
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "fig.png").write_bytes(PNG_RED)
        (d / "paper.typ").write_text(src, encoding="utf-8")
        subprocess.run(["typst", "compile", str(d / "paper.typ"), str(path)], check=True, capture_output=True)


if __name__ == "__main__":
    make_styled(HERE / "styled.docx")
    make_plain(HERE / "plain.docx")
    make_paper_pdf(HERE / "paper.pdf")
    print("wrote", HERE / "styled.docx", HERE / "plain.docx", HERE / "paper.pdf")
