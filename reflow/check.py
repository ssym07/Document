"""reflow check: 壊れた参照、存在しない画像、未解決の「要確認」を一覧にする。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import ast, pandoc, report
from .normalize.media import TYPST_FORMATS
from .workdir import document

CROSSREF_PREFIXES = ("fig:", "tbl:", "sec:", "eq:")


@dataclass
class Issue:
    kind: str  # broken-ref / missing-image / unsupported-image / review
    line: int | None
    detail: str


@dataclass
class CheckResult:
    errors: list[Issue] = field(default_factory=list)  # 組版が失敗するもの
    reviews: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and not self.reviews


def _line_of(lines: list[str], needle: str) -> int | None:
    for i, line in enumerate(lines):
        if needle in line:
            return i + 1
    return None


def check(workdir: Path, name: str = "document.md") -> CheckResult:
    md_path = document(workdir, name)
    text = md_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    doc = pandoc.read_json(["-f", pandoc.MD_READ], input=text)
    result = CheckResult()

    ids: set[str] = set()
    cites: list[str] = []
    images: list[str] = []
    for el in ast.iter_elements(doc["blocks"]):
        a = ast.get_attr(el)
        if a and a[0]:
            ids.add(a[0])
        if el["t"] == "Cite":
            cites += [c["citationId"] for c in el["c"][0]]
        elif el["t"] == "Image":
            images.append(el["c"][2][0])

    for cid in dict.fromkeys(cites):
        if cid.startswith(CROSSREF_PREFIXES) and cid not in ids:
            result.errors.append(Issue("broken-ref", _line_of(lines, "@" + cid), f"@{cid} の参照先がありません"))

    for src in dict.fromkeys(images):
        if re.match(r"^[a-z]+://", src):
            continue
        if not (workdir / src).is_file():
            result.errors.append(Issue("missing-image", _line_of(lines, src), f"{src} がありません"))
        elif Path(src).suffix.lower() not in TYPST_FORMATS:
            result.warnings.append(Issue("unsupported-image", _line_of(lines, src), f"{src} はPDFに組めない形式です"))

    for m in report.find_reviews(text):
        result.reviews.append(Issue("review", m.line, f"{m.reason}: {m.text}"))
    return result
