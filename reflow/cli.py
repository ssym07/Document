"""reflow のコマンド: convert / build / check（reorder / translate は v0.2 以降）。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .check import CheckResult, check
from .convert import ConvertError, convert
from .pandoc import ToolError
from .profile import ProfileError, load
from .render import docx as render_docx
from .render import typst as render_typst
from .workdir import WorkdirError, document
from .workdir import profile as workdir_profile


def _print_issues(result: CheckResult) -> None:
    for title, issues in (("エラー", result.errors), ("要確認", result.reviews), ("警告", result.warnings)):
        if not issues:
            continue
        print(f"{title}（{len(issues)}）")
        for i in issues:
            loc = f"document.md:{i.line}" if i.line else "document.md"
            print(f"  {loc}  {i.detail}")


def cmd_convert(args: argparse.Namespace) -> int:
    source = Path(args.input)
    out = Path(args.output) if args.output else Path("work") / source.stem
    profile = load(args.profile)
    stats = convert(source, out, profile, track_changes=args.track_changes, force=args.force)
    print(f"{out}/ を作りました（画像 {stats['images']} 枚、要確認 {stats['reviews']} か所）")
    print(f"  まず {out / 'report.md'} を確認し、{out / 'document.md'} を編集してください。")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir)
    document(workdir)
    profile = workdir_profile(workdir, args.profile)
    out = Path(args.output) if args.output else Path(f"{workdir.resolve().name}.{args.to}")

    result = check(workdir)
    if result.errors:
        _print_issues(CheckResult(errors=result.errors))
        print("組版できません。上のエラーを直してください。", file=sys.stderr)
        return 1

    if args.to == "pdf":
        kept = render_typst.build(workdir, out, profile, show_review=args.show_review, keep_typ=args.keep_typ)
        if kept:
            print(f"Typst のソース: {kept}")
    else:
        for w in render_docx.build(workdir, out, profile):
            print(f"警告: {w}", file=sys.stderr)
    print(f"{out} を作りました（プロファイル: {profile.name}）")
    if result.reviews:
        print(f"  要確認が {len(result.reviews)} か所残っています（`reflow check {workdir}` で一覧）")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    result = check(Path(args.workdir))
    if not (result.errors or result.reviews or result.warnings):
        print("問題はありません。")
        return 0
    _print_issues(result)
    return 0 if result.ok else 1


def cmd_later(version: str):
    def run(args: argparse.Namespace) -> int:
        print(f"`reflow {args.command}` は {version} で対応します。", file=sys.stderr)
        return 2

    return run


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="reflow", description="原稿を構造化したMarkdownにして、組版し直す")
    p.add_argument("--version", action="version", version=f"reflow {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("convert", help="docx / PDF を作業フォルダ（document.md）に変換する")
    c.add_argument("input", help="入力ファイル（.docx / .pdf）")
    c.add_argument("--profile", default="manual", help="paper / manual / magazine、または YAML のパス（既定: manual）")
    c.add_argument("-o", "--output", help="作業フォルダ（既定: work/<ファイル名>）")
    c.add_argument("--track-changes", choices=["accept", "reject", "both"], help="変更履歴の扱い（docx だけ。既定はプロファイルの設定）")
    c.add_argument("--force", action="store_true", help="既存の document.md を上書きする")
    c.set_defaults(func=cmd_convert)

    b = sub.add_parser("build", help="作業フォルダから PDF / docx を作る")
    b.add_argument("workdir")
    b.add_argument("-o", "--output", help="出力ファイル（既定: <作業フォルダ名>.pdf）")
    b.add_argument("--to", choices=["pdf", "docx"], default="pdf")
    b.add_argument("--profile", help="プロファイルを変えて組む（既定は convert のときのもの）")
    b.add_argument("--show-review", action="store_true", help="要確認の箇所に枠を付けて組む")
    b.add_argument("--keep-typ", action="store_true", help="Typst のソース（document.typ）を残す")
    b.set_defaults(func=cmd_build)

    k = sub.add_parser("check", help="壊れた参照、存在しない画像、未解決の要確認を一覧にする")
    k.add_argument("workdir")
    k.set_defaults(func=cmd_check)

    r = sub.add_parser("reorder", help="（v0.2）order.yaml に従って document.md を作り直す")
    r.add_argument("workdir")
    r.set_defaults(func=cmd_later("v0.2"))

    t = sub.add_parser("translate", help="（v0.3）document.md を翻訳する")
    t.add_argument("workdir")
    t.add_argument("--to", default="ja")
    t.set_defaults(func=cmd_later("v0.3"))
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.func(args)
    except (ConvertError, ProfileError, WorkdirError, ToolError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
