"""reflow convert: 入力ファイル → 作業フォルダ（document.md ほか）。"""

from __future__ import annotations

import hashlib
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import __version__, ast, pandoc, report, sources
from .adapters import docx, pdf, txt
from .normalize import blocks, figures, headings, media, review, styles
from .profile import TRACK_CHANGES, Profile
from .progress import QUIET, Progress


class ConvertError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def convert(source: Path, out: Path, profile: Profile, *, track_changes: str | None = None,
            force: bool = False, progress: Progress = QUIET) -> dict:
    with progress.step("入力ファイルを確かめる") as step:
        source = source.resolve()
        if not source.is_file():
            raise ConvertError(f"{source} がありません")
        suffix = source.suffix.lower()
        if suffix not in (".docx", ".pdf", ".txt"):
            raise ConvertError(f"対応していない形式です: {suffix}（docx、PDF、txt だけ）")
        if (out / "document.md").exists() and not force:
            raise ConvertError(f"{out}/document.md はすでにあります。編集を上書きしてよければ --force を付けてください。")
        tc = TRACK_CHANGES[track_changes or profile.get("input.docx.track_changes")]
        out.mkdir(parents=True, exist_ok=True)
        step.done(f"{source.name}（{suffix[1:]}、{source.stat().st_size / 1024:.0f} KB）、プロファイル {profile.name}")

    pdf_stats = None
    with tempfile.TemporaryDirectory(prefix="reflow-") as tmp:
        # 1. 取り込み（アダプタ）。PDF も docx と同じ形の情報（段落、画像の位置）を返す
        if suffix == ".pdf":
            with progress.step("PDF を読み取る（文字、画像、ページの領域、読み順）") as step:
                try:
                    doc, info, pdf_stats = pdf.read(source, Path(tmp), progress=step.note)
                except pdf.PdfError as e:
                    raise ConvertError(str(e)) from e
                style_stats = styles.StyleStats()
                infer = profile.get("input.pdf.infer_headings", True)
                step.done(f"{pdf_stats.pages} ページ、段落 {len(info.paragraphs)}、図・表 {len(info.pictures)}")
        elif suffix == ".txt":
            with progress.step("txt を読み取る（段落は空行で区切る）") as step:
                try:
                    doc, info, encoding = txt.read(source)
                except txt.TxtError as e:
                    raise ConvertError(str(e)) from e
                style_stats = styles.StyleStats()
                infer = False  # 文字の大きさなどの手がかりがないので、見出しは推定しない
                step.done(f"段落 {len(info.paragraphs)}（文字コード {encoding}）")
        else:
            with progress.step("docx を読み取る（Pandoc）") as step:
                info = docx.inspect(source)
                doc = docx.to_ast(source, track_changes=tc, media_dir=Path(tmp))
                style_stats = styles.apply(doc, profile.style_map)
                infer = profile.get("input.docx.infer_headings")
                step.done(f"段落 {len(info.paragraphs)}、画像 {len(info.pictures)}")

        # 2. 正規化
        with progress.step("構造を整える（タイトル、見出し、図の位置、要確認の印）") as step:
            title = headings.title(doc, info)
            inferred = headings.infer(doc, info) if infer else []
            review_stats = review.ReviewStats()
            review.mark_merged_tables(doc, review_stats)
            review.attach_anchored(doc, info.anchored, review_stats)
            figure_stats = figures.place(doc, info)
            blocks.apply(doc)
            n_heads = sum(1 for el in ast.iter_elements(doc["blocks"]) if el["t"] == "Header")
            step.done(f"タイトル {'あり' if title or doc.get('meta', {}).get('title') else 'なし'}、見出し {n_heads}"
                      f"、回り込みの図 {figure_stats.wrapped}")
        with progress.step("画像を保存する") as step:
            media_dir = out / "media"
            if media_dir.exists() and force:
                for f in media_dir.glob("fig-*"):
                    f.unlink()
            media_stats = media.rename(doc, media_dir)
            step.done(f"{len(media_stats.files)} 枚 → {media_dir}")
    if not media_stats.files and media_dir.exists() and not any(media_dir.iterdir()):
        media_dir.rmdir()

    # 3. 書き出し
    with progress.step("書き出す（document.md、report.md、meta.yaml、sources.json）") as step:
        (out / "ast.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        markdown = pandoc.write_from_json(doc, pandoc.MD_WRITE, ["-s", "--wrap=none"])
        (out / "document.md").write_text(markdown, encoding="utf-8")

        meta = {
            "source": str(source),
            "source_sha256": _sha256(source),
            "profile": profile.name,
            "profile_path": str(profile.path),
            "converted_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "options": {"track_changes": {v: k for k, v in TRACK_CHANGES.items()}[tc]} if suffix == ".docx" else {},
            "tools": {
                "reflow": __version__,
                "pandoc": pandoc.version("pandoc"),
                "typst": pandoc.version("typst"),
            },
        }
        if pdf_stats is not None:
            if pdf_stats.bibliography:
                meta["bibliography"] = pdf_stats.bibliography  # 推定（DOI があれば、Crossref で引き直せる）
            if pdf_stats.keywords:
                meta["keywords"] = pdf_stats.keywords
            src = sources.build(doc, pdf_stats.sources, pages=pdf_stats.pages, page_widths=pdf_stats.page_widths,
                                renamed=media_stats.renamed)
            (out / "sources.json").write_text(json.dumps(src, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "meta.yaml").write_text(yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8")

        report.write(
            out / "report.md", source=source, profile=profile.name, info=info, styles=style_stats,
            media=media_stats, figures=figure_stats, review=review_stats, title=title, inferred=inferred, track_changes=tc, markdown=markdown, pdf=pdf_stats,
        )
        reviews = len(report.find_reviews(markdown))
        step.done(f"{out / 'document.md'}（{len(markdown.splitlines())} 行）、要確認 {reviews} か所")
        return {"reviews": reviews, "images": len(media_stats.files)}
