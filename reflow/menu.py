"""reflow menu：作業フォルダの操作を、短いコマンド（cat、translate、do …）で選ぶメニュー
（ターミナルで中身を確認して訳すとき）。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from . import papersum, report
from .launch import open_vscode, reflow_command


def _viewer() -> list[str]:
    """中身を見るエディタ（REFLOW_VIEWER で変えられる。既定は nano）。"""
    name = os.environ.get("REFLOW_VIEWER") or "nano"
    return name.split()


def _status(workdir: Path) -> str:
    src = workdir / "document.md"
    ja = workdir / "document.ja.md"
    reviews = len(report.find_reviews(src.read_text(encoding="utf-8"))) if src.is_file() else 0
    parts = [f"要確認 {reviews} か所", "訳文あり" if ja.is_file() else "訳文なし"]
    pdfs = sorted(p.name for p in workdir.glob("*.pdf"))
    if pdfs:
        parts.append("PDF：" + "、".join(pdfs))
    if papersum.command():
        s = papersum.status(workdir)
        if s:
            parts.append(s)
    return "・".join(parts)


def items(workdir: Path) -> list[tuple[str, str, Callable[[], object]]]:
    """メニューの項目（キー、説明、実行すること）。"""
    name = workdir.name

    def run(*args: str) -> Callable[[], object]:
        return lambda: subprocess.run(reflow_command(*args), cwd=workdir)

    def view(file: str) -> Callable[[], object]:
        return lambda: subprocess.run([*_viewer(), str(workdir / file)])

    def open_pdf() -> object:
        # 要約・発表資料の PDF（summary/）も含めて、いちばん新しいもの
        found = [*workdir.glob("*.pdf"), *(workdir / "summary").glob("*.pdf")]
        pdfs = sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)
        if not pdfs:
            print("まだ PDF がありません。先に do（PDF を組む）を実行してください。")
            return None
        return subprocess.run(["open", str(pdfs[0])])

    out = [("cat", "原文を見る（document.md）", view("document.md"))]
    if (workdir / "document.ja.md").is_file():
        out.append(("catja", "訳文を見る（document.ja.md）", view("document.ja.md")))
    out += [
        ("translate", "訳す（英語 → 日本語。PLaMo）", run("translate", str(workdir))),
        ("do", "PDF を組む（訳文があれば訳文から）", run("build", str(workdir))),
        ("doen", "原文から PDF を組む", run("build", str(workdir), "--original")),
        ("open", "いちばん新しい PDF を開く（要約・発表資料の PDF も含む）", open_pdf),
    ]
    # papersum（要約・発表構成）が入っていれば、その項目を出す
    cmd = papersum.command()
    if cmd:
        out += papersum.items(workdir, cmd)
    out += [
        ("info", "要確認の一覧を見る", run("check", str(workdir))),
        ("vs", "VS Code で開く", lambda: open_vscode(workdir, workdir / "document.md")),
        ("r", "取り込み直す（document.md を上書きする）", lambda: _reimport(workdir)),
        ("q", "終わる", lambda: None),
    ]
    return out


def _reimport(workdir: Path) -> object:
    import yaml

    meta = yaml.safe_load((workdir / "meta.yaml").read_text(encoding="utf-8")) or {}
    src = meta.get("source")
    if not src or not Path(src).is_file():
        print(f"元のファイルが見つかりません（{src}）。")
        return None
    if input("document.md を上書きします。よろしいですか？ [y/N] ").strip().lower() != "y":
        return None
    return subprocess.run(reflow_command("convert", src, "-o", str(workdir), "--force",
                                         "--profile", meta.get("profile") or "manual"))


def main(workdir: Path) -> int:
    if not (workdir / "document.md").is_file():
        print(f"{workdir} は作業フォルダではありません（document.md がありません）。")
        return 1
    while True:
        width = min(shutil.get_terminal_size((72, 20)).columns, 72)
        print("\n" + "-" * width)
        print(f"Reflow — {workdir.name}（{_status(workdir)}）")
        print("-" * width)
        menu = items(workdir)
        width_key = max(len(k) for k, _, _ in menu)
        for key, label, _ in menu:
            print(f"  {key.ljust(width_key)}  {label}")
        try:
            choice = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice in ("q", "quit", "exit"):
            return 0
        action = next((fn for key, _, fn in menu if key == choice), None)
        if action is None:
            print("上の一覧のコマンドを入力してください（例：translate、do、q）。")
            continue
        action()
