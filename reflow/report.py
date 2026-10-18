"""変換レポート（report.md）の作成と、要確認の印の一覧。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

REVIEW_REASONS = {
    "heading-inferred": "見出しスタイルがなく、書式から見出しと推定した",
    "abstract-inferred": "「Abstract」などの見出し語から、要旨と推定した",
    "table-merged-cells": "結合セルがあったため、表を単純化した",
    "lost-textbox": "テキストボックスの中身を本文に出した（位置は失われた）",
    "lost-chart": "グラフやSmartArtを取り出せなかった",
    "low-confidence": "PDFの抽出やOCRの信頼度が低い",
    "math-image": "PDFの数式を文字に戻せず、画像にした。`$...$` で書き直すとよい",
    "translation-failed": "数式や引用を訳文に戻せなかったので、原文のまま残した",
    "translation-check": "引用番号などの上付きが訳文で減った。原文と見比べる",
    "translation-outdated": "手で直した訳文を残したが、原文が変わっている。訳を確かめる",
    "figure-image": "PDFの図（線や塗りで描いたもの、表として読めなかったもの）を、画像として切り出した",
    "table-from-pdf": "PDFの罫線と文字の位置から表を推定した。列の区切りと結合セルを確かめる",
}

_ATTRS = re.compile(r"\{([^{}]*\.review\b[^{}]*)\}")
_REASON = re.compile(r'reason\s*=\s*"?([\w-]+)"?')
_FENCE = re.compile(r"^:{3,}")


@dataclass
class ReviewMark:
    line: int  # document.md の行番号（1始まり）
    reason: str
    text: str  # 対象の文字（先頭の一部）


def find_reviews(markdown: str) -> list[ReviewMark]:
    """document.md に残っている .review の印を返す（囲みと、[...]{.review} の両方）。"""
    lines = markdown.splitlines()
    marks: list[ReviewMark] = []
    in_code = False
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        if in_code:
            continue
        for m in _ATTRS.finditer(line):
            r = _REASON.search(m.group(1))
            reason = r.group(1) if r else "unspecified"
            if _FENCE.match(line):
                text = next((l.strip() for l in lines[i + 1 :] if l.strip() and not _FENCE.match(l)), "")
            else:
                text = line[: m.start()].strip()
            if text.startswith(("+-", "|", "<table")):
                text = "（表）"
            marks.append(ReviewMark(i + 1, reason, _clip(text)))
    return marks


def _clip(text: str, n: int = 40) -> str:
    text = text.replace("|", "\\|")
    return text if len(text) <= n else text[:n] + "…"


def _table(headers: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def _pdf_rows(pdf) -> list[list[str]]:
    rows: list[list[str]] = [["読み順と段落", "全体", "文字の位置から推定した。段落の切れ目、リスト、見出しを確かめる"]]
    if pdf.headers_removed:
        rows.append(["柱とノンブル", str(pdf.headers_removed), "ページの上下で繰り返す行とページ番号を除いた"])
    if pdf.math_images:
        rows.append(["数式", str(pdf.math_images), "文字に戻せないので画像にした（`math-image`）"])
    if pdf.tables:
        rows.append(["表", str(pdf.tables), "元の見た目のまま画像として埋め込んだ（文字は編集できない）"])
    if pdf.broken_glyphs:
        rows.append(["文字に戻せない字形", f"{pdf.broken_glyphs} 段落", "「�」になった文字がある（`low-confidence`）"])
    if pdf.textless_pages:
        rows.append(["文字のないページ", ", ".join(map(str, pdf.textless_pages)), "スキャンした画像のみ。OCRは未対応のため本文に入っていない"])
    rows.append(["図形（線や塗りで描いたもの）", "—", "取り込まない。必要なら元のPDFから画像にして差し込む"])
    return rows


def write(path: Path, *, source: Path, profile: str, info, styles, media, figures, review, inferred: list[str],
          title: str | None = None, pdf=None,
          track_changes: str, markdown: str) -> None:
    lost: list[list[str]] = []
    if pdf is not None:
        lost += _pdf_rows(pdf)
    if info.comments and track_changes != "all":
        lost.append(["コメント", str(info.comments), "`--track-changes both` で取り込むと残せる"])
    if track_changes != "all" and (info.insertions or info.deletions):
        verb = "承認" if track_changes == "accept" else "却下"
        lost.append(["変更履歴", f"挿入 {info.insertions} / 削除 {info.deletions}", f"すべて{verb}して取り込んだ"])
    if figures.wrapped:
        lost.append(["本文を回り込ませた画像", str(figures.wrapped),
                     "横に並んでいた段落と一緒に `::: wrap` で囲んだ。囲みに入れる段落は書式から推定した"])
    if figures.floating > figures.wrapped:
        lost.append(["浮動配置の画像", str(figures.floating - figures.wrapped),
                     "付いていた段落の直後に置いた。左右の位置は `.center` / `.right` で残した"])
    if figures.split:
        lost.append(["文字と同じ段落にあった画像", str(figures.split), "段落から切り離し、直後に置いた"])
    if figures.resized:
        lost.append(["本文より幅の広い画像", str(figures.resized), "幅を本文に合わせた"])
    if review.textboxes:
        lost.append(["テキストボックス", str(review.textboxes), "中身を本文に出した。位置は失われた"])
    kinds: dict[str, int] = {}
    for item in review.lost:
        kinds[item.kind] = kinds.get(item.kind, 0) + 1
    for kind, n in kinds.items():
        label = {"chart": "グラフ", "smartart": "SmartArt", "object": "埋め込みオブジェクト"}.get(kind, kind)
        lost.append([label, str(n), "取り出せなかった。本文に置き場所の印を入れた"])
    if review.merged_tables:
        lost.append(["結合セルのある表", str(review.merged_tables), "grid table か HTML で出力した"])
    if media.duplicates:
        lost.append(["重複した画像", str(media.duplicates), "中身が同じ画像を1つにまとめた"])
    if media.unsupported:
        lost.append(["PDFに組めない画像", ", ".join(media.unsupported), "PNGかSVGに変換して差し替える"])
    if media.missing:
        lost.append(["取り出せなかった画像", str(len(media.missing)), ""])
    for item in review.unplaced:
        lost.append([f"置き場所不明（{item.kind}）", "1", f"付いていた段落「{_clip(item.anchor, 20)}」が見つからず、末尾に置いた"])

    marks = find_reviews(markdown)
    parts = [
        "# 変換レポート",
        "",
        _table(["項目", "値"], [
            ["元のファイル", f"`{source.name}`"],
            ["プロファイル", profile],
            *([["ページ", str(pdf.pages)],
               ["領域の判定", "PyMuPDF Layout（見出し、本文、図、表、数式、柱）" if pdf.layout
                else "文字の位置だけ（`pip install pymupdf-layout` で精度が上がる）"]] if pdf is not None else
              [["変更履歴", {"accept": "承認", "reject": "却下", "all": "両方残す"}[track_changes]]]),
            *([["タイトル", f"「{_clip(title)}」（先頭の大きな段落から推定）"]] if title else []),
            ["画像", f"{len(media.files)} 枚（`media/`）"],
            ["要確認", f"{len(marks)} か所"],
        ]),
        "",
        "## 失われた要素",
        "",
        _table(["要素", "数", "扱い"], lost) if lost else "なし",
        "",
        "## 要確認の一覧",
        "",
        "確認したら、`document.md` の `::: {.review ...}` と、対応する `:::` の行を消してください（中身は残す）。",
        "",
        _table(["行", "理由", "内容"], [[str(m.line), f"`{m.reason}`", m.text] for m in marks]) if marks else "なし",
    ]
    if marks:
        used = sorted({m.reason for m in marks})
        parts += ["", _table(["理由", "意味"], [[f"`{r}`", REVIEW_REASONS.get(r, "")] for r in used])]
    if styles.unmapped or styles.mapped:
        rows = [[f"「{n}」", str(c), "囲みにした"] for n, c in styles.mapped.items()]
        rows += [[f"「{n}」", str(c), "対応付けがないので普通の段落にした"] for n, c in styles.unmapped.items()]
        parts += [
            "",
            "## Wordの独自スタイル",
            "",
            "囲みにしたいスタイルは、プロファイルの `input.docx.style_map` に追加してください。",
            "",
            _table(["スタイル", "段落数", "扱い"], rows),
        ]
    if inferred:
        parts += ["", "## 推定した見出し", ""] + [f"- {t}" for t in inferred]
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
