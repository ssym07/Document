"""papersum（論文の要約・発表構成）をメニューから呼ぶ。

papersum のコードは import せず、papersum コマンドを外から呼ぶだけにする（作業フォルダのファイルだけでつなぐ）。
papersum が見つからなければ、メニューに項目を出さない。

  estimate  見積もり（要約と発表構成の最大額。無料）          papersum estimate
  sum       要約を作る（overview.md まで）                     papersum run
  sumdo     要約の PDF を組む                                  papersum pdf --only overview
  pre       発表構成を作る（presentation.md、slides.md まで）  papersum present
  predo     発表資料の PDF とスライドを組む                    papersum pdf --only presentation,slides
  sumall    見積もり → y/n → 上の sum、sumdo、pre、predo を順に
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable

Item = tuple[str, str, Callable[[], object]]


def command() -> list[str] | None:
    """papersum を呼ぶコマンド。PAPERSUM_BIN、PATH、~/.local/bin の順に探す。

    Finder から Reflow を起動したときは PATH に ~/.local/bin が入っていないので、直接も探す。
    """
    env = os.environ.get("PAPERSUM_BIN")
    if env:
        return env.split()
    found = shutil.which("papersum")
    if found:
        return [found]
    local = Path.home() / ".local" / "bin" / "papersum"
    return [str(local)] if local.exists() else None


def status(workdir: Path) -> str:
    """メニューの見出しに出す、要約と発表構成の状態。"""
    s = workdir / "summary"
    parts = []
    if (s / "overview.md").is_file():
        parts.append("要約あり" + ("（PDF）" if (s / "overview.pdf").is_file() else ""))
    if (s / "presentation.md").is_file():
        parts.append("発表構成あり" + ("（PDF）" if (s / "slides.pdf").is_file() else ""))
    return "・".join(parts)


def _ask_minutes() -> list[str]:
    """発表時間を尋ねる。空なら papersum の設定（既定は20分）に任せる。"""
    try:
        ans = input("発表時間（分）［Enter で設定の既定。ふつうは20分］: ").strip()
    except EOFError:
        return []
    if not ans:
        return []
    try:
        float(ans)
    except ValueError:
        print(f"数字ではないので、既定の時間にします（{ans}）")
        return []
    return ["--minutes", ans]


def items(workdir: Path, cmd: list[str]) -> list[Item]:
    d = str(workdir)

    def call(*args: str) -> int:
        return subprocess.run([*cmd, *args]).returncode

    def pre() -> object:
        return call("present", d, *_ask_minutes())

    def sumall() -> object:
        minutes = _ask_minutes()
        print("\n見積もり（無料）を流します。")
        if call("estimate", d, *minutes) != 0:
            print("上限を超えるか、要約を作れない状態なので、sumall は流しません（上の「注意」を参照）。")
            return None
        try:
            ok = input("この見積もりで、要約から発表資料まで流しますか？ [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            ok = False
        if not ok:
            print("やめました。")
            return None
        steps = [
            ("要約を作る（sum）", ["run", d, "--yes"]),
            ("要約の PDF を組む（sumdo）", ["pdf", d, "--only", "overview"]),
            ("発表構成を作る（pre）", ["present", d, "--yes", *minutes]),
            ("発表資料の PDF とスライドを組む（predo）", ["pdf", d, "--only", "presentation,slides"]),
        ]
        for label, args in steps:
            print(f"\n▶ {label}")
            rc = call(*args)
            if rc != 0:
                print(f"「{label}」で止まりました（終了コード {rc}）。終わった段の結果は残っているので、"
                      "直してから同じ項目を流せば続きから進みます。")
                return rc
        print("\nsumall：すべて終わりました（summary/ にあります）。")
        return 0

    return [
        ("estimate", "見積もり（要約と発表構成の最大額。無料）", lambda: call("estimate", d)),
        ("sum", "要約を作る（papersum run → summary/overview.md）", lambda: call("run", d)),
        ("sumdo", "要約の PDF を組む（overview.pdf）", lambda: call("pdf", d, "--only", "overview")),
        ("pre", "発表構成を作る（papersum present → presentation.md、slides.md）", pre),
        ("predo", "発表資料の PDF とスライドを組む（presentation.pdf、slides.pdf）",
         lambda: call("pdf", d, "--only", "presentation,slides")),
        ("sumall", "見積もりを見てから、要約から発表資料まで全部流す", sumall),
    ]
