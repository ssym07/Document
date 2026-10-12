"""実行中のチェックポイントと、進み具合のバーの表示。

    ▶ PDF を読み取る（文字、画像、ページの領域、読み順）
      ✓ 9 ページ、段落 154、図・表 13（3.0秒）
    ▶ 構造を整える（タイトル、見出し、図の位置、要確認の印）
      ページ 3/9 の領域を判定中
    ------------------------------------------------------------------------
    ##################                                                  25%
    ------------------------------------------------------------------------

段階の名前とできたこと（✓）は残し、その下のバーは同じ場所を書き換えて動かす。
割合は「終わった段階 + 実行中の段階の進み具合」÷ 段階の数。
標準エラー出力に出す（標準出力には、最後の結果だけを出す）。
端末でないとき（ファイルやパイプ）は、バーと途中の様子は出さない。
"""

from __future__ import annotations

import shutil
import sys
import time
import unicodedata
from contextlib import contextmanager
from typing import Generator, TextIO

BAR_MAX = 80  # バーの幅の上限（文字）


def _fit(text: str, width: int) -> str:
    """表示の幅（全角は2）で width までに切り詰める。折り返すと、バーの描き直しの位置がずれるため。"""
    out, used = "", 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + w > width:
            return out[:-1] + "…" if out else ""
        out += ch
        used += w
    return out


def render_bar(fraction: float, width: int) -> list[str]:
    """進み具合のバー（罫線、# のバーと右端の割合、罫線の3行）。"""
    fraction = min(max(fraction, 0.0), 1.0)
    pct = f"{round(fraction * 100):>3d}%"
    inner = max(width - len(pct) - 1, 10)
    filled = round(inner * fraction)
    rule = "-" * width
    return [rule, "#" * filled + " " * (inner - filled) + " " + pct, rule]


class Step:
    def __init__(self, progress: "Progress"):
        self._progress = progress
        self.detail = ""
        self.fraction = 0.0

    def done(self, detail: str) -> None:
        """この段階でできたこと（終わったときに ✓ の後ろに出す）。"""
        self.detail = detail

    def note(self, text: str, fraction: float | None = None) -> None:
        """途中の様子と、この段階の中での進み具合（0〜1）。バーの上の1行を書き換えて出す。"""
        if fraction is not None:
            self.fraction = min(max(fraction, 0.0), 1.0)
        self._progress._live(text)


class Progress:
    def __init__(self, total: int, *, out: TextIO | None = None, enabled: bool = True):
        self.total = total
        self.n = 0  # 始めた段階の数
        self.out = out if out is not None else sys.stderr
        self.enabled = enabled
        self._current: Step | None = None
        self._live_lines = 0  # 画面の下にいま出しているバーなどの行数
        self._note = ""

    # --- 表示 ---

    @property
    def _tty(self) -> bool:
        return hasattr(self.out, "isatty") and self.out.isatty()

    def fraction(self) -> float:
        if self.total <= 0:
            return 1.0
        done = self.n - (1 if self._current is not None else 0)
        part = self._current.fraction if self._current is not None else 0.0
        return min((done + part) / self.total, 1.0)

    def _clear_live(self) -> None:
        if self._live_lines:
            self.out.write(f"\x1b[{self._live_lines}F\x1b[J")  # バーなどの行の先頭まで戻って消す
            self._live_lines = 0

    def _draw_live(self) -> None:
        if not (self.enabled and self._tty):
            return
        width = min(shutil.get_terminal_size((BAR_MAX, 20)).columns, BAR_MAX)
        lines = ([_fit(f"      {self._note}", width - 1)] if self._note else []) + render_bar(self.fraction(), width)
        self.out.write("\n".join(lines) + "\n")
        self._live_lines = len(lines)
        self.out.flush()

    def _print(self, text: str) -> None:
        """残す行（段階の名前、✓）。バーの上に出し、バーを描き直す。"""
        if not self.enabled:
            return
        self._clear_live()
        self.out.write(text + "\n")
        self._draw_live()
        self.out.flush()

    def _live(self, note: str) -> None:
        if not (self.enabled and self._tty):
            return
        self._note = note
        self._clear_live()
        self._draw_live()

    # --- 段階 ---

    def begin(self, label: str) -> Step:
        """段階を始める。終わったら finish を呼ぶ（with を使うなら step）。"""
        self.n += 1
        step = Step(self)
        step._start = time.monotonic()  # type: ignore[attr-defined]
        self._current = step
        self._note = ""
        self._print(f"▶ {label}")
        return step

    def finish(self, step: Step) -> None:
        took = time.monotonic() - getattr(step, "_start", time.monotonic())
        self._current = None
        self._note = ""
        self._print(f"  ✓ {step.detail or '完了'}（{_seconds(took)}）")
        if self.n >= self.total:
            self.close()

    def fail(self, label: str) -> None:
        self._current = None
        self._note = ""
        self._print(f"  ✗ ここで止まりました（{label}）")
        self.close()

    def close(self) -> None:
        """バーを最後の状態で残して終える（100% まで行ったときと、止まったとき）。"""
        if self.enabled and self._tty and self._live_lines:
            self._live_lines = 0  # 描いてあるバーは消さずに残す
            self.out.flush()

    @contextmanager
    def step(self, label: str) -> Generator[Step, None, None]:
        step = self.begin(label)
        try:
            yield step
        except BaseException:
            self.fail(label)
            raise
        self.finish(step)


def _seconds(s: float) -> str:
    if s < 60:
        return f"{s:.1f}秒"
    return f"{int(s // 60)}分{int(s % 60)}秒"


QUIET = Progress(0, enabled=False)  # 表示しないとき（ライブラリとして呼ぶとき、テスト）
