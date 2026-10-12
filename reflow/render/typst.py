"""document.md → Typst → PDF。"""

from __future__ import annotations

from pathlib import Path

from .. import pandoc
from ..profile import ROOT, Profile
from ..workdir import front_matter

FILTER = ROOT / "filters" / "typst.lua"


def _typst_bool(v) -> str:
    return "true" if v else "false"


def _font_array(names: list[str]) -> str:
    """プロファイルのフォントのうち、手元にあるものだけを Typst の配列にする。"""
    available = {n.lower() for n in pandoc.typst_fonts()}
    found = [n for n in names if n.lower() in available] or names
    return "(" + "".join(f'"{n}", ' for n in found) + ")"


def variables(profile: Profile, *, show_review: bool, doc_meta: dict | None = None) -> list[str]:
    """プロファイルの設定を Typst のテンプレートに渡す。document.md の YAML に numbered-headings があれば、そちらを優先する。"""
    doc_meta = doc_meta or {}
    pdf = profile.get("render.pdf")
    st = profile.get("structure")
    vs = {
        "lang": profile.get("lang") or "ja",
        "paper": pdf["paper"],
        "fontsize": pdf["fontsize"],
        "columns": str(pdf.get("columns") or 1),
        "serif-fonts": _font_array(pdf["fonts"]["serif"]),
        "sans-fonts": _font_array(pdf["fonts"]["sans"]),
        "numbered-headings": _typst_bool(st.get("numbered_headings") if doc_meta.get("numbered-headings") is None
                                         else doc_meta.get("numbered-headings")),
        "numbered-figures": _typst_bool(st.get("numbered_figures")),
        "numbered-tables": _typst_bool(st.get("numbered_tables")),
        "toc-enabled": _typst_bool(st.get("toc")),
        "toc-depth": str(st.get("toc_depth") or 3),
    }
    args = [f"-V{k}={v}" for k, v in vs.items()]
    args.append(f"-Mshow-review={_typst_bool(show_review or pdf.get('show_review'))}")
    args.append(f"-Mreflow-columns={pdf.get('columns') or 1}")  # 図の大きさを段の幅に換算するため
    return args


def to_typst(workdir: Path, profile: Profile, *, show_review: bool = False, source: str = "document.md") -> str:
    template = profile.resolve(profile.get("render.pdf.template"))
    return pandoc.pandoc([
        source,
        "-f", pandoc.MD_READ,
        "-t", "typst",
        "-s",
        f"--template={template}",
        f"--lua-filter={FILTER}",
        *variables(profile, show_review=show_review, doc_meta=front_matter(workdir, source)),
    ], cwd=workdir)


def compile(workdir: Path, typ_source: str, out: Path, *, keep_typ: bool = False) -> Path | None:
    """Typst のソースを PDF にする。"""
    # 画像の相対パスが document.md と同じになるように、作業フォルダの中に置いてコンパイルする
    typ = workdir / ("document.typ" if keep_typ else ".reflow-build.typ")
    typ.write_text(typ_source, encoding="utf-8")
    try:
        pandoc.run(["typst", "compile", "--root", str(workdir), str(typ), str(out.resolve())])
    finally:
        if not keep_typ:
            typ.unlink(missing_ok=True)
    return typ if keep_typ else None


def build(workdir: Path, out: Path, profile: Profile, *, show_review: bool = False, keep_typ: bool = False,
          source: str = "document.md") -> Path | None:
    typ_source = to_typst(workdir, profile, show_review=show_review, source=source)
    return compile(workdir, typ_source, out, keep_typ=keep_typ)
