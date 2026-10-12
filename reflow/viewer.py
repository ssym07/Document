"""見る用のフォルダ（~/Documents/PDFviewer/<名前>/）に、元のファイル、原文と訳文の md、組んだ PDF をコピーする。

作業フォルダ（~/Documents/Reflow/<名前>/）は画像や途中のファイルも入っていて見にくいので、
見るときに要るものだけを並べる。取り込み、翻訳、組版のたびに上書きする（見る用。ここで直しても作業フォルダには戻らない）。

    english_01.pdf      元のファイル（docx なら english_01.docx）
    english_01.md       原文（document.md）
    english_01.ja.md    訳文（document.ja.md）
    english_01.ja.pdf   訳文から組んだ PDF
    english_01.en.pdf   原文から組んだ PDF（doen / build --original で組んだときだけ）

置き場所は環境変数 REFLOW_PDFVIEWER か、~/.config/reflow/config.yaml の pdfviewer で変えられる。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import yaml

from . import home

DEFAULT_DIR = Path.home() / "Documents" / "PDFviewer"


def viewer_dir() -> Path:
    if os.environ.get("REFLOW_PDFVIEWER"):
        return Path(os.environ["REFLOW_PDFVIEWER"]).expanduser()
    if home.config().get("pdfviewer"):
        return Path(str(home.config()["pdfviewer"])).expanduser()
    return DEFAULT_DIR


def _source(workdir: Path) -> Path | None:
    try:
        meta = yaml.safe_load((workdir / "meta.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    src = meta.get("source")
    return Path(src) if src and Path(src).is_file() else None


def files(workdir: Path) -> dict[str, Path]:
    """見る用のフォルダに置く名前と、コピー元（あるものだけ）。"""
    name = workdir.resolve().name
    out: dict[str, Path] = {}
    src = _source(workdir)
    if src:
        out[f"{name}{src.suffix.lower()}"] = src
    for dest, rel in ((f"{name}.md", "document.md"), (f"{name}.ja.md", "document.ja.md"),
                      (f"{name}.ja.pdf", f"{name}.ja.pdf"), (f"{name}.en.pdf", f"{name}.pdf")):
        if (workdir / rel).is_file():
            out[dest] = workdir / rel
    return out


def sync(workdir: Path) -> Path | None:
    """見る用のフォルダにコピーする（コピーしたフォルダ）。失敗しても本来の処理は止めない。"""
    try:
        dest = viewer_dir() / workdir.resolve().name
        dest.mkdir(parents=True, exist_ok=True)
        for name, src in files(workdir).items():
            shutil.copy2(src, dest / name)
        return dest
    except OSError as e:
        print(f"警告: 見る用のフォルダにコピーできませんでした（{e}）", file=sys.stderr)
        return None
