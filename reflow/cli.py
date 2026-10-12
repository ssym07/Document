"""reflow のコマンド: convert / open / build / translate / check / menu / install-app（reorder は今後）。

作業フォルダは ~/Documents/Reflow/<名前>/ に作る。コマンドでは、名前（biwako）でもパスでも指定でき、
作業フォルダの中にいれば省略できる。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .check import CheckResult, check
from . import home, viewer
from .convert import ConvertError, convert
from .launch import LaunchError, install_app, open_vscode, open_wezterm
from .pandoc import ToolError
from .profile import ProfileError, load
from .progress import Progress, duration
from .render import docx as render_docx
from .render import typst as render_typst
from .translate.engine import TranslateError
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


def _default_profile() -> str:
    return str(home.config().get("profile") or "manual")


def _import(source: Path, output: str | None, profile_name: str | None, *, force: bool,
            track_changes: str | None = None) -> tuple[Path, bool]:
    """取り込む（作業フォルダと、新しく取り込んだか）。同じファイルを取り込んだ作業フォルダがあれば、それを使う。"""
    if output:
        out, existing = Path(output), False
    else:
        out, existing = home.workdir_for(source)
    if existing and not force:
        print(f"{out}/ は取り込み済みです（取り込み直すときは --force）。", file=sys.stderr)
        return out, False
    profile = load(profile_name or _default_profile())
    stats = convert(source, out, profile, track_changes=track_changes, force=force or existing,
                    progress=Progress(5))
    print(f"{out}/ を作りました（画像 {stats['images']} 枚、要確認 {stats['reviews']} か所）")
    _sync_viewer(out)
    return out, True


def _sync_viewer(workdir: Path) -> None:
    """見る用のフォルダ（~/Documents/PDFviewer/<名前>/）にコピーする。"""
    dest = viewer.sync(workdir)
    if dest:
        print(f"  見る用のフォルダにコピーしました：{dest}/")


def cmd_convert(args: argparse.Namespace) -> int:
    out, created = _import(Path(args.input), args.output, args.profile, force=args.force,
                           track_changes=args.track_changes)
    if created:
        print(f"  まず {out / 'report.md'} を確認し、{out / 'document.md'} を編集してください。")
    print(f"  名前で指定できます：reflow build {out.name}")
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    """取り込んで（取り込み済みならそのまま）、VS Code か WezTerm で開く。Reflow.app から使う。"""
    out, _ = _import(Path(args.input), None, args.profile, force=args.force)
    if args.editor == "vscode":
        open_vscode(out, out / "document.md")
    else:
        open_wezterm(out)
    return 0


def cmd_menu(args: argparse.Namespace) -> int:
    from .menu import main as menu_main

    return menu_main(home.resolve(args.workdir))


def cmd_install_app(args: argparse.Namespace) -> int:
    dest = install_app(Path(args.dest).expanduser() if args.dest else None)
    print(f"{dest} を作りました。")
    print("  Finder でファイルを右クリック →「このアプリケーションで開く」→「Reflow」で使えます。")
    print("  Dock に置けば、ファイルをアイコンにドラッグしても使えます。")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    workdir = home.resolve(args.workdir)
    document(workdir)
    # 訳文があれば訳文から組む（--original なら原文から）
    use_ja = (workdir / "document.ja.md").is_file() and not args.original
    source = "document.ja.md" if use_ja else "document.md"
    profile = workdir_profile(workdir, args.profile)
    suffix = ".ja" if use_ja else ""
    out = Path(args.output) if args.output else workdir / f"{workdir.resolve().name}{suffix}.{args.to}"

    progress = Progress(3 if args.to == "pdf" else 2)
    which = "訳文" if use_ja else "原文"
    with progress.step(f"{which}（{source}）を確かめる（相互参照、画像、要確認の印）") as step:
        result = check(workdir, source)
        step.done(f"エラー {len(result.errors)}、要確認 {len(result.reviews)}、警告 {len(result.warnings)}"
                  f"（プロファイル {profile.name}）")
    if result.errors:
        _print_issues(CheckResult(errors=result.errors))
        print("組版できません。上のエラーを直してください。", file=sys.stderr)
        return 1

    if args.to == "pdf":
        with progress.step("Typst のソースを作る（Pandoc とフィルタ）") as step:
            typ_source = render_typst.to_typst(workdir, profile, show_review=args.show_review, source=source)
            step.done(f"{len(typ_source.splitlines())} 行")
        with progress.step("PDF を組む（Typst）") as step:
            kept = render_typst.compile(workdir, typ_source, out, keep_typ=args.keep_typ)
            step.done(f"{out}（{out.stat().st_size / 1024:.0f} KB{_pages(out)}）")
        if kept:
            print(f"Typst のソース: {kept}")
    else:
        with progress.step("docx を作る（Pandoc）") as step:
            warnings = render_docx.build(workdir, out, profile, source=source)
            step.done(f"{out}（{out.stat().st_size / 1024:.0f} KB）")
        for w in warnings:
            print(f"警告: {w}", file=sys.stderr)
    print(f"{out} を作りました（プロファイル: {profile.name}）")
    _sync_viewer(workdir)
    if result.reviews:
        print(f"  要確認が {len(result.reviews)} か所残っています（`reflow check {workdir}` で一覧）")
    return 0


def _pages(pdf: Path) -> str:
    """PDF のページ数（PyMuPDF があるときだけ）。"""
    try:
        import pymupdf

        with pymupdf.open(pdf) as d:
            return f"、{d.page_count} ページ"
    except Exception:
        return ""


def cmd_check(args: argparse.Namespace) -> int:
    progress = Progress(1)
    with progress.step("document.md を確かめる（相互参照、画像、要確認の印）") as step:
        result = check(home.resolve(args.workdir))
        step.done(f"エラー {len(result.errors)}、要確認 {len(result.reviews)}、警告 {len(result.warnings)}")
    if not (result.errors or result.reviews or result.warnings):
        print("問題はありません。")
        return 0
    _print_issues(result)
    return 0 if result.ok else 1


def cmd_translate(args: argparse.Namespace) -> int:
    from .translate import PlamoEngine, translate

    workdir = home.resolve(args.workdir)
    document(workdir)
    precision = args.model or workdir_profile(workdir).get("translate.precision") or "4bit"

    stats = translate(workdir, lambda: PlamoEngine(precision), force=args.force, progress=Progress(4))
    out = stats.new_file or workdir / "document.ja.md"
    print(f"{out} を作りました（今回訳した {stats.translated}、前の訳を使った {stats.cached}、"
          f"手で直した訳を残した {stats.kept_edits}、訳さなかった {stats.skipped}）")
    if stats.translated:
        print(f"  今回訳した文字数：原文 {stats.source_chars:,} 文字 → 訳文 {stats.ja_chars:,} 文字")
        print(f"  訳すのにかかった時間：{duration(stats.seconds)}（モデルの読み込みを除く）")
    if stats.new_file:
        print("  document.ja.md の段落を足したり消したりしていたので、上書きせずに別のファイルに出しました。"
              "差分を確かめて取り込んでください。")
    if stats.failed or stats.outdated or stats.glossary or stats.checks:
        print(f"  確認が必要な箇所があります（{workdir / 'translations' / 'ja-report.md'}）")
    _sync_viewer(workdir)
    print(f"  組むときは `reflow build {workdir.name}`（訳文から組む）")
    return 0


def cmd_later(version: str):
    def run(args: argparse.Namespace) -> int:
        print(f"`reflow {args.command}` は {version} で対応します。", file=sys.stderr)
        return 2

    return run


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="reflow", description="原稿を構造化したMarkdownにして、組版し直す")
    p.add_argument("--version", action="version", version=f"reflow {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("convert", help="docx / PDF / txt を作業フォルダ（document.md）に変換する")
    c.add_argument("input", help="入力ファイル（.docx / .pdf）")
    c.add_argument("--profile", help="paper / manual / magazine、または YAML のパス（既定: manual。config.yaml の profile で変えられる）")
    c.add_argument("-o", "--output", help="作業フォルダ（既定: ~/Documents/Reflow/<ファイル名>）")
    c.add_argument("--track-changes", choices=["accept", "reject", "both"], help="変更履歴の扱い（docx だけ。既定はプロファイルの設定）")
    c.add_argument("--force", action="store_true", help="取り込み済みでも取り込み直す（document.md を上書きする）")
    c.set_defaults(func=cmd_convert)

    o = sub.add_parser("open", help="取り込んで（取り込み済みならそのまま）、VS Code か WezTerm で開く")
    o.add_argument("input", help="入力ファイル（.docx / .pdf）")
    o.add_argument("--editor", choices=["vscode", "terminal"], default="vscode", help="開くもの（既定: vscode）")
    o.add_argument("--profile", help="取り込むときのプロファイル")
    o.add_argument("--force", action="store_true", help="取り込み済みでも取り込み直す")
    o.set_defaults(func=cmd_open)

    m = sub.add_parser("menu", help="作業フォルダの操作を短いコマンドで選ぶ（cat、translate、do …）")
    m.add_argument("workdir", nargs="?", help="作業フォルダの名前かパス（省略：いまいるフォルダ）")
    m.set_defaults(func=cmd_menu)

    a = sub.add_parser("install-app", help="Finder から使う Reflow.app を作る（/Applications/Reflow.app）")
    a.add_argument("--dest", help="作る場所")
    a.set_defaults(func=cmd_install_app)

    b = sub.add_parser("build", help="作業フォルダから PDF / docx を作る")
    b.add_argument("workdir", nargs="?", help="作業フォルダの名前かパス（省略：いまいるフォルダ）")
    b.add_argument("-o", "--output", help="出力ファイル（既定: 作業フォルダの中の <名前>.pdf、訳文からなら <名前>.ja.pdf）")
    b.add_argument("--to", choices=["pdf", "docx"], default="pdf")
    b.add_argument("--profile", help="プロファイルを変えて組む（既定は convert のときのもの）")
    b.add_argument("--show-review", action="store_true", help="要確認の箇所に枠を付けて組む")
    b.add_argument("--keep-typ", action="store_true", help="Typst のソース（document.typ）を残す")
    b.add_argument("--original", action="store_true", help="訳文があっても原文（document.md）から組む")
    b.set_defaults(func=cmd_build)

    k = sub.add_parser("check", help="壊れた参照、存在しない画像、未解決の要確認を一覧にする")
    k.add_argument("workdir", nargs="?", help="作業フォルダの名前かパス（省略：いまいるフォルダ）")
    k.set_defaults(func=cmd_check)

    r = sub.add_parser("reorder", help="（v0.2）order.yaml に従って document.md を作り直す")
    r.add_argument("workdir")
    r.set_defaults(func=cmd_later("v0.2"))

    t = sub.add_parser("translate", help="document.md（英語）を日本語に訳して document.ja.md を作る（PLaMo 翻訳）")
    t.add_argument("workdir", nargs="?", help="作業フォルダの名前かパス（省略：いまいるフォルダ）")
    t.add_argument("--to", choices=["ja"], default="ja", help="訳す言語（今は日本語だけ）")
    t.add_argument("--model", choices=["4bit", "8bit"], help="PLaMo 翻訳のモデル（既定: 4bit。8bit は質が高いが重い）")
    t.add_argument("--force", action="store_true", help="前の訳を使わず、すべて訳し直す")
    t.set_defaults(func=cmd_translate)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.func(args)
    except (ConvertError, ProfileError, WorkdirError, ToolError, TranslateError, LaunchError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
