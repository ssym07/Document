"""document.md → docx（参照用の docx のスタイルを使う）。"""

from __future__ import annotations

import json
from pathlib import Path

from .. import pandoc
from ..profile import ROOT, Profile, ProfileError

FILTER = ROOT / "filters" / "docx.lua"


def build(workdir: Path, out: Path, profile: Profile, *, source: str = "document.md") -> list[str]:
    warnings: list[str] = []
    # 囲みのクラス → Wordのスタイル名（style_map を逆にしたもの。最初に書かれた名前を使う）
    reverse: dict[str, str] = {}
    for style, cls in profile.style_map.items():
        reverse.setdefault(cls, style)
    args = [
        source,
        "-f", pandoc.MD_READ,
        "-t", "docx",
        "-o", str(out.resolve()),
        f"--lua-filter={FILTER}",
        f"-Mreflow-styles={json.dumps(reverse, ensure_ascii=False)}",
        f"-Mreflow-numbered-figures={str(bool(profile.get('structure.numbered_figures'))).lower()}",
        f"-Mreflow-numbered-tables={str(bool(profile.get('structure.numbered_tables'))).lower()}",
    ]
    try:
        ref = profile.resolve(profile.get("render.docx.reference_doc"))
    except ProfileError as e:
        ref = None
        warnings.append(f"{e}。Pandoc の既定のスタイルで出力します。")
    if ref:
        args.append(f"--reference-doc={ref}")
    if profile.get("structure.toc"):
        args += ["--toc", "-Mtoc-title=目次"]
    pandoc.pandoc(args, cwd=workdir)
    return warnings
