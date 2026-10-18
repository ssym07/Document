"""画像の命名と重複の除去。

Pandoc が取り出した画像を、元の形式のまま media/ にコピーし、
出てきた順に fig-001.png のような連番の名前を付け直す。
中身が同じ画像は1つにまとめる。
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .. import ast

# Typst で組版できる形式
TYPST_FORMATS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".pdf"}


@dataclass
class MediaStats:
    files: list[str] = field(default_factory=list)  # 保存したファイル名
    duplicates: int = 0  # 中身が同じでまとめた数
    unsupported: list[str] = field(default_factory=list)  # PDFに組めない形式（EMF / WMF など）
    missing: list[str] = field(default_factory=list)  # 取り出せなかった画像
    renamed: dict[str, str] = field(default_factory=dict)  # 取り込んだときの名前 → media/ の中の名前


def rename(doc: dict, out_dir: Path) -> MediaStats:
    stats = MediaStats()
    out_dir.mkdir(parents=True, exist_ok=True)
    by_hash: dict[str, str] = {}
    by_src: dict[str, str] = {}
    for el in ast.iter_elements(doc["blocks"]):
        if el["t"] != "Image":
            continue
        src = el["c"][2][0]
        if src in by_src:
            el["c"][2][0] = by_src[src]
            continue
        path = Path(src)
        if not path.is_file():
            stats.missing.append(src)
            continue
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest in by_hash:
            stats.duplicates += 1
            name = by_hash[digest]
        else:
            ext = path.suffix.lower()
            name = f"fig-{len(by_hash) + 1:03d}{ext}"
            shutil.copyfile(path, out_dir / name)
            by_hash[digest] = name
            stats.files.append(name)
            if ext not in TYPST_FORMATS:
                stats.unsupported.append(name)
        rel = f"{out_dir.name}/{name}"
        by_src[src] = rel
        stats.renamed[src] = rel
        el["c"][2][0] = rel
    return stats
