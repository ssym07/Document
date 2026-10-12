"""実行中のチェックポイントと、進み具合のバーの表示。

    ▶ PDF を読み取る（文字、画像、ページの領域、読み順）
      ✓ 9 ページ、段落 154、図・表 13（3.0秒）
    ▶ 構造を整える（タイトル、見出し、図の位置、要確認の印）
      ページ 3/9 の領域を判定中
    残り時間：372秒
    ------------------------------------------------------------------------
    ##################                                                  25%
    ------------------------------------------------------------------------

段階の名前とできたこと（✓）は残し、その下のバーは同じ場所を書き換えて動かす。
割合は「終わった段階 + 実行中の段階の進み具合」÷ 段階の数。remaining（全体の残り秒を返す関数）があるときは、
時間で「経過秒 ÷（経過秒 + 残り秒）」にする（翻訳のように、1つの段階が時間のほとんどを占めるとき）。
残り秒がまだ分からない（None）間は、バーを止めておく。
標準エラー出力に出す（標準出力には、最後の結果だけを出す）。
端末でないとき（ファイルやパイプ）は、バーと途中の様子は出さない。
翻訳中は、バーの上に残り時間（残り時間：372秒）も出す。「残り時間：」は動かさず、値だけを段落の半分の速さ
（0.2 秒に1文字）で書き足す（頭から書き直しても、行が消えないように）。
"""

from __future__ import annotations

import shutil
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from itertools import repeat
from typing import Callable, Generator, Iterator, TextIO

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


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


DOTS = "...."
PAUSE = 5  # 終わりに止まるコマ数（1コマ 0.1 秒で 0.5 秒）
ETA_EVERY = 2  # 残り時間は、このコマ数（0.2 秒）ごとに1文字書き足す
ETA_LABEL = "残り時間："  # 残り時間の行の頭（動かさない）


def text_cycle(prefix: str, text: str, width: int) -> Iterator[str]:
    """訳している段落の表示の1回分（1コマずつ）。
    0 文字から1文字ずつ書き足し、行の端（または段落の最後）まで来たら .... を1つずつ足し、PAUSE コマ止まる。"""
    room = width - _width(prefix) - len(DOTS)
    shown, used = "", 0
    for ch in text:
        used += _width(ch)
        if used > room:
            break
        shown += ch
    for k in range(len(shown) + 1):
        yield prefix + shown[:k]
    for d in range(1, len(DOTS) + 1):
        yield prefix + shown + DOTS[:d]
    for _ in range(PAUSE):
        yield prefix + shown + DOTS


def eta_cycle(text: str) -> Iterator[str]:
    """残り時間の表示の1回分（1コマずつ）。0 文字から1文字ずつ書き足し、最後まで来たら PAUSE コマ止まる。"""
    for k in range(len(text) + 1):
        yield text[:k]
    yield from [text] * PAUSE


def bar_cycle(target: int) -> Iterator[int]:
    """訳している間のバーの # の数の1回分（1コマずつ）。
    0 から target（いまの割合の位置）まで1つずつ増やし、着いたら PAUSE コマ止まる。"""
    yield from range(target + 1)
    if target > 0:
        yield from [target] * PAUSE


def bar_cells(fraction: float, width: int) -> int:
    """バーの # の欄の幅（割合の表示を除いた分）。"""
    pct = f"{round(min(max(fraction, 0.0), 1.0) * 100):>3d}%"
    return max(width - len(pct) - 1, 10)


def render_bar(fraction: float, width: int, filled: int | None = None) -> list[str]:
    """進み具合のバー（罫線、# のバーと右端の割合、罫線の3行）。filled を渡すと # の数をそれにする。"""
    fraction = min(max(fraction, 0.0), 1.0)
    pct = f"{round(fraction * 100):>3d}%"
    inner = bar_cells(fraction, width)
    if filled is None:
        filled = round(inner * fraction)
    filled = min(max(filled, 0), inner)
    rule = "-" * width
    return [rule, "#" * filled + " " * (inner - filled) + " " + pct, rule]


class Step:
    def __init__(self, progress: "Progress"):
        self._progress = progress
        self.detail = ""
        self.fraction = 0.0
        self.timed = True  # 終わったときに、かかった時間を（）で付ける

    def done(self, detail: str) -> None:
        """この段階でできたこと（終わったときに ✓ の後ろに出す）。"""
        self.detail = detail

    def note(self, text: str, fraction: float | None = None) -> None:
        """途中の様子と、この段階の中での進み具合（0〜1）。バーの上の1行を書き換えて出す。"""
        if fraction is not None:
            self.fraction = min(max(fraction, 0.0), 1.0)
        self._progress._live(text)

    @contextmanager
    def typing(self, prefix: str | Callable[[], str], text: str, fraction: float | None = None,
               interval: float = 0.1, eta: Callable[[], str] | None = None) -> Generator[None, None, None]:
        """with の間、text を interval 秒ごとに1文字ずつ書き足して出す（text_cycle を繰り返す）。
        バーの # も同じように、0 からいまの割合の位置まで1つずつ増やす（bar_cycle を繰り返す）。
        prefix に関数を渡すと、コマごとに呼んで頭の文字を最新にする（翻訳中の「xx/yy 文字完了」）。
        eta を渡すと、その文字（残り時間の値）を ETA_LABEL の後ろに ETA_EVERY コマに1文字ずつ書き足して出す。
        1回書き終えるごとに eta を呼び直して、最新にする。残り時間の動きは with をまたいで続け（短い単位が
        続いても、途中で頭に戻らない）、段階が終わったら消す。"""
        if fraction is not None:
            self.fraction = min(max(fraction, 0.0), 1.0)
        pr = self._progress
        text = " ".join(text.split())
        if not (pr.enabled and pr._tty) or not text:
            yield
            return
        stop = threading.Event()

        def width() -> int:
            return min(shutil.get_terminal_size((BAR_MAX, 20)).columns, BAR_MAX)

        def head() -> str:  # 頭に付ける文字（関数なら、コマごとに呼んで最新にする）
            return prefix() if callable(prefix) else prefix

        def lines() -> Iterator[str]:
            while True:
                for body in text_cycle("", text, width() - 1 - _width(head())):
                    yield head() + body

        def fills() -> Iterator[int]:
            while True:
                yield from bar_cycle(round(bar_cells(pr.fraction(), width()) * pr.fraction()))

        def etas() -> Iterator[str]:
            while True:
                for frame in eta_cycle(pr._eta_source()):
                    yield from [ETA_LABEL + frame] * ETA_EVERY

        if eta is not None:
            pr._eta_source = eta  # 動いている残り時間の表示は、次の with でも続けて、最新の eta を呼ぶ
            if pr._eta_frames is None:
                pr._eta_frames = etas()

        def run() -> None:
            for line, fill, rest in zip(lines(), fills(), pr._eta_frames if eta else repeat("")):
                pr._bar_fill = fill
                pr._eta = rest
                pr._live(line)
                if stop.wait(interval):
                    return

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
            pr._bar_fill = None


class Progress:
    def __init__(self, total: int, *, out: TextIO | None = None, enabled: bool = True):
        self.total = total
        self.n = 0  # 始めた段階の数
        self.out = out if out is not None else sys.stderr
        self.enabled = enabled
        self._current: Step | None = None
        self._live_lines = 0  # 画面の下にいま出しているバーなどの行数
        self._lock = threading.RLock()  # 訳している間の表示（別スレッド）と書き込みが重ならないように
        self._note = ""
        self._eta = ""  # 残り時間の行（翻訳中だけ）
        self._eta_source: Callable[[], str] = lambda: ""  # 残り時間の文字を返す関数（いま訳している単位のもの）
        self._eta_frames: Iterator[str] | None = None  # 残り時間の表示のコマ（段階の中で続ける）
        self._bar_fill: int | None = None  # 訳している間に動かす # の数（None ならいまの割合のとおり）
        self.remaining: Callable[[], float | None] | None = None  # 全体の残り秒を返す関数。あればバーを時間で進める
                                                                  # （None を返す間は、まだ分からないので止めておく）
        self._started: float | None = None  # 最初の段階を始めた時刻
        self._time_fraction = 0.0  # 時間で進めたバーの割合の最大（残り秒の見積もりが増えても、バーは戻さない）

    # --- 表示 ---

    @property
    def _tty(self) -> bool:
        return hasattr(self.out, "isatty") and self.out.isatty()

    def fraction(self) -> float:
        if self.remaining is not None:
            rest = self.remaining()
            if rest is not None and self._started is not None:
                elapsed = time.monotonic() - self._started
                f = elapsed / (elapsed + rest) if elapsed + rest > 0 else 1.0
                self._time_fraction = max(self._time_fraction, min(f, 1.0))
            return self._time_fraction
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
        lines = ([_fit(self._note, width - 1)] if self._note else []) + \
                ([_fit(self._eta, width - 1)] if self._eta else []) + render_bar(self.fraction(), width, self._bar_fill)
        self.out.write("\n".join(lines) + "\n")
        self._live_lines = len(lines)
        self.out.flush()

    def _print(self, text: str) -> None:
        """残す行（段階の名前、✓）。バーの上に出し、バーを描き直す。"""
        if not self.enabled:
            return
        with self._lock:
            self._clear_live()
            self.out.write(text + "\n")
            self._draw_live()
            self.out.flush()

    def _live(self, note: str) -> None:
        if not (self.enabled and self._tty):
            return
        with self._lock:
            self._note = note
            self._clear_live()
            self._draw_live()

    # --- 段階 ---

    def begin(self, label: str) -> Step:
        """段階を始める。終わったら finish を呼ぶ（with を使うなら step）。"""
        self.n += 1
        step = Step(self)
        step._start = time.monotonic()  # type: ignore[attr-defined]
        if self._started is None:
            self._started = step._start  # type: ignore[attr-defined]
        self._current = step
        self._note = ""
        self._print(f"▶ {label}")
        return step

    def finish(self, step: Step) -> None:
        took = time.monotonic() - getattr(step, "_start", time.monotonic())
        self._current = None
        self._note = self._eta = ""
        self._eta_frames = None
        self._print(f"  ✓ {step.detail or '完了'}" + (f"（{duration(took)}）" if step.timed else ""))
        if self.n >= self.total:
            self.close()

    def fail(self, label: str) -> None:
        self._current = None
        self._note = self._eta = ""
        self._eta_frames = None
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


def duration(s: float) -> str:
    if s < 60:
        return f"{s:.1f}秒"
    return f"{int(s // 60)}分{int(s % 60)}秒"


QUIET = Progress(0, enabled=False)  # 表示しないとき（ライブラリとして呼ぶとき、テスト）
