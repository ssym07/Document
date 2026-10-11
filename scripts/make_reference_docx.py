"""templates/<profile>-reference.docx を作る。

Pandoc の既定の reference.docx をもとに、

- 和文フォントを 游明朝（本文）/ 游ゴシック（見出し）にし、
- プロファイルの style_map にある囲みのスタイル（「注意」など）を、枠付きの段落スタイルとして足す。

    python scripts/make_reference_docx.py
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from reflow.profile import load  # noqa: E402

BODY_FONT = "游明朝"
HEADING_FONT = "游ゴシック"

# 囲みのクラス → (左罫の色, 背景色)
BOX_COLORS = {
    "note": ("2F6DB5", "EEF4FB"),
    "warning": ("B7791F", "FFF8E6"),
    "danger": ("C0392B", "FDECEA"),
    "steps": ("555555", "FFFFFF"),
    "sidebar": ("999999", "F5F5F5"),
    "lead": (None, None),
    "pullquote": ("333333", "FFFFFF"),
    "abstract": (None, None),
}


def box_style(name: str, cls: str) -> str:
    color, fill = BOX_COLORS.get(cls, (None, None))
    ppr = ""
    if color:
        ppr += (
            f'<w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="{color}"/></w:pBdr>'
            f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>'
        )
    ppr += '<w:ind w:left="284"/>'
    rpr = ""
    if cls == "lead":
        rpr = f'<w:rPr><w:rFonts w:eastAsia="{HEADING_FONT}"/><w:b/><w:sz w:val="24"/></w:rPr>'
    elif cls == "pullquote":
        rpr = '<w:rPr><w:i/><w:sz w:val="28"/></w:rPr>'
    sid = "Reflow" + cls.capitalize()
    return (
        f'<w:style w:type="paragraph" w:customStyle="1" w:styleId="{sid}">'
        f"<w:name w:val={quoteattr(name)}/><w:basedOn w:val=\"BodyText\"/><w:qFormat/>"
        f"<w:pPr>{ppr}</w:pPr>{rpr}</w:style>"
    )


def make(profile_name: str) -> Path:
    profile = load(profile_name)
    base = subprocess.run(
        ["pandoc", "--print-default-data-file", "reference.docx"], capture_output=True, check=True
    ).stdout
    src = zipfile.ZipFile(io.BytesIO(base))
    styles = src.read("word/styles.xml").decode("utf-8")
    styles = styles.replace('w:eastAsiaTheme="minorEastAsia"', f'w:eastAsia="{BODY_FONT}"')
    styles = styles.replace('w:eastAsiaTheme="majorEastAsia"', f'w:eastAsia="{HEADING_FONT}"')

    added: dict[str, str] = {}
    for style, cls in profile.style_map.items():
        if cls in BOX_COLORS and cls not in added.values() and not re.fullmatch(r"h[1-6]|unwrap|drop", cls):
            added[style] = cls
    styles = styles.replace("</w:styles>", "".join(box_style(n, c) for n, c in added.items()) + "</w:styles>")

    out = ROOT / "templates" / f"{profile.name}-reference.docx"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = styles.encode("utf-8") if item.filename == "word/styles.xml" else src.read(item.filename)
            dst.writestr(item, data)
    return out


if __name__ == "__main__":
    for name in sys.argv[1:] or ["paper", "manual", "magazine"]:
        print("wrote", make(name))
