"""reflow translate: document.md（英語）→ document.ja.md（日本語）。

段落、見出し、キャプション、表のセル、脚注を1つずつ訳す。構造（見出しの階層、図、表、囲み）はそのまま残す。

- 訳さないもの：数式、引用、図表の参照、コード、画像、リンク、脚注の印。記号（⟦1⟧）に置き換えてから訳し、
  訳したあとで元に戻す。戻せなかった段落は原文のまま残し、要確認の印（translation-failed）を付ける
- 訳さない段落：参考文献の一覧、もう日本語の段落、英字のない段落
- 訳文は translations/ja.yaml に、原文の段落ごとに保存する。原文を直した段落だけを訳し直す
- document.ja.md を手で直した段落は上書きしない。原文が変わっていたら、手で直した訳を残して
  要確認の印（translation-outdated）を付ける
- glossary.yaml（英語 → 日本語の用語）があれば、訳文で用語がそろっているかをレポートに出す
- 訳す前に所要時間の見込みを、訳している間は残り時間（秒）を、訳し終えたらかかった時間を出す。
  見込みには前に訳したときの速さ（~/.cache/reflow/translate-speed.yaml、エンジンごと）を使う。
  訳し始めて少したつと Mac が熱で遅くなるので、所要時間には全体の平均の速さを、残り時間には遅くなったあとの速さを使う
- 単位ごとにかかった時間を translations/ja-timing.csv に残す（残り時間の見積もりを確かめるため。前回の分は上書き）
"""

from __future__ import annotations

import csv
import difflib
import hashlib
import inspect
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from .. import ast, pandoc
from ..ast import Element
from ..workdir import document
from ..progress import QUIET, Progress, duration
from .engine import Engine, TranslateError

OUTPUT = "document.ja.md"
CACHE = Path("translations") / "ja.yaml"
STATE = Path("translations") / "ja.state.yaml"
REPORT = Path("translations") / "ja-report.md"
TIMING = Path("translations") / "ja-timing.csv"
TIMING_COLUMNS = ["番号", "経過秒", "原文文字", "訳文文字", "区切り", "秒", "最初のトークンまでの秒", "トークン",
                  "トークン毎秒", "表示した残り秒", "実際の残り秒"]
SEP = "<!-- reflow:sep -->"
MARK = re.compile(r"⟦\s*(\d+)\s*⟧")
REFERENCES = re.compile(r"^\W*(references?( and notes)?|bibliography|literature cited|works cited|参考文献|引用文献)\W*$", re.I)
CJK = re.compile(r"[぀-ヿ㐀-鿿]")
SPEED = Path.home() / ".cache" / "reflow" / "translate-speed.yaml"  # 原文1文字を訳すのにかかる秒数の実測（エンジンごと。全体の平均と遅くなったあと）
SPEED_GUESS = {"plamo-2-translate-4bit": 0.03, "plamo-2-translate-8bit": 0.05}  # 実測がないときの見込み
SPEED_MIN_CHARS = 300  # これより少なく訳したときは、速さを保存しない（単位ごとの決まった時間の分だけ、遅く出る）
SLOW_AFTER = 100  # 訳し始めてこの秒数がたつと、Mac が熱で遅くなる（ファンのない MacBook Air で、速さが約半分になった）
BLEND_CHARS = 2000  # 残り時間の速さ：今回の実測をこの文字数だけ訳すと、保存した速さと半分ずつ混ぜる（少ないうちは保存した速さに寄せる）
WARMUP_UNITS = 2  # 残り時間は、この数の単位を訳し終え、
WARMUP_SHARE = 0.05  # 原文のこの割合を訳すまでは「------」にする（始めは速さがぶれる）
MAX_CHARS = 1500  # これより長い段落は、文の区切りで分けて訳す（モデルの上限 8,192 トークンに余裕を持たせる）

# 訳さずに守るインライン要素
PROTECT = {"Math", "Cite", "Code", "Image", "Note", "RawInline", "Link"}


@dataclass
class Unit:
    """訳す単位（段落、見出し、キャプションの段落、表のセル、リストの項目）。"""

    block: Element  # Para / Plain / Header（中身の inlines を置き換える）
    skip: str = ""  # 訳さない理由（references / japanese / no-text）
    protected: list[Element] = field(default_factory=list)
    source: str = ""  # 守る要素を記号にした原文の Markdown
    key: str = ""


@dataclass
class TranslateStats:
    units: int = 0
    translated: int = 0
    source_chars: int = 0  # 今回訳した原文の文字数（空白を除く）
    ja_chars: int = 0  # できた訳文の文字数（空白を除く）
    cached: int = 0
    skipped: int = 0
    kept_edits: int = 0
    outdated: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)  # 上付き（引用番号など）が訳文で減った段落
    glossary: list[tuple[str, str, str]] = field(default_factory=list)  # （用語、訳語、原文の一部）
    new_file: Path | None = None  # 手で直した訳文と構造が合わず、別のファイルに出したとき
    seconds: float = 0.0  # 訳すのにかかった時間（モデルの読み込みを除く）


# --- 単位の取り出し ------------------------------------------------------------------


def _inlines(block: Element) -> list[Element]:
    return block["c"][2] if block["t"] == "Header" else block["c"]


def _set_inlines(block: Element, inlines: list[Element]) -> None:
    if block["t"] == "Header":
        block["c"][2] = inlines
    else:
        block["c"] = inlines


def collect(blocks: list[Element]) -> list[Unit]:
    """訳す単位を文書の順に集める（参考文献の一覧は訳さない印を付ける）。"""
    units: list[Unit] = []
    ref_level: int | None = None

    def walk(node: Any) -> None:
        nonlocal ref_level
        if isinstance(node, list):
            for x in node:
                walk(x)
            return
        if not isinstance(node, dict) or "t" not in node:
            return
        t = node["t"]
        if t == "Header":
            level = node["c"][0]
            if ref_level is not None and level <= ref_level:
                ref_level = None
            text = ast.stringify(node["c"][2])
            units.append(Unit(node))
            if REFERENCES.match(text):
                ref_level = level
            return
        if t in ("Para", "Plain"):
            u = Unit(node)
            if ref_level is not None:
                u.skip = "references"
            units.append(u)
            # 脚注の中の段落も訳す
            for x in node["c"]:
                if x.get("t") == "Note":
                    walk(x["c"])
            return
        if t in ("CodeBlock", "RawBlock", "HorizontalRule"):
            return
        walk(node.get("c"))

    walk(blocks)
    return units


def _letters(text: str) -> tuple[int, int]:
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    cjk = len(CJK.findall(text))
    return latin, cjk


def _mask(inlines: list[Element], protected: list[Element]) -> list[Element]:
    """守る要素を ⟦n⟧ に置き換える（上付きの引用番号も守る）。"""
    out: list[Element] = []
    for x in inlines:
        t = x["t"]
        # 上付き・下付き（引用番号、cm^−1^、^15^N、H~2~O）は記号にしない。PLaMo はそのまま残すか、
        # cm⁻¹ のような自然な表記に直す。記号にすると、単位を繰り返したり消したりして戻せなくなる
        if t in PROTECT or (t == "Span" and ast.has_class(x, "ruby")):
            protected.append(x)
            out.append({"t": "Str", "c": f"⟦{len(protected)}⟧"})
        elif t in ("Strong", "Emph", "Underline", "Strikeout", "Superscript", "Subscript", "SmallCaps"):
            out.append({"t": t, "c": _mask(x["c"], protected)})
        elif t == "Span":
            out.append({"t": "Span", "c": [x["c"][0], _mask(x["c"][1], protected)]})
        elif t == "Quoted":
            out.append({"t": "Quoted", "c": [x["c"][0], _mask(x["c"][1], protected)]})
        else:
            out.append(x)
    return out


def _unmask(inlines: list[Element], protected: list[Element], used: list[int]) -> list[Element]:
    """⟦n⟧ を元の要素に戻す。"""
    out: list[Element] = []
    for x in inlines:
        t = x["t"]
        if t == "Str" and MARK.search(x["c"]):
            pos = 0
            for m in MARK.finditer(x["c"]):
                if m.start() > pos:
                    out.append({"t": "Str", "c": x["c"][pos:m.start()]})
                n = int(m.group(1))
                if 1 <= n <= len(protected):
                    # 同じ記号が2回出てきたら（単位を繰り返した訳など）、写しを入れる
                    out.append(protected[n - 1] if n not in used else _copy(protected[n - 1]))
                    used.append(n)
                pos = m.end()
            if pos < len(x["c"]):
                out.append({"t": "Str", "c": x["c"][pos:]})
        elif t in ("Strong", "Emph", "Underline", "Strikeout", "Superscript", "Subscript", "SmallCaps"):
            out.append({"t": t, "c": _unmask(x["c"], protected, used)})
        elif t in ("Span", "Quoted"):
            out.append({"t": t, "c": [x["c"][0], _unmask(x["c"][1], protected, used)]})
        else:
            out.append(x)
    return out


def _to_markdown(inline_lists: list[list[Element]]) -> list[str]:
    """インラインの並びを、まとめて Markdown の文字にする（Pandoc を1回だけ呼ぶ）。"""
    if not inline_lists:
        return []
    blocks: list[Element] = []
    for i, inl in enumerate(inline_lists):
        if i:
            blocks.append({"t": "RawBlock", "c": ["html", SEP]})
        blocks.append({"t": "Para", "c": inl})
    doc = {"pandoc-api-version": [1, 23, 1], "meta": {}, "blocks": blocks}
    text = pandoc.write_from_json(doc, pandoc.MD_WRITE, ["--wrap=none"])
    parts = text.split(SEP)
    return [p.strip() for p in parts]


def _from_markdown(texts: list[str]) -> list[list[Element]]:
    """Markdown の文字を、まとめてインラインの並びに戻す。"""
    if not texts:
        return []
    joined = f"\n\n{SEP}\n\n".join(t.replace("\n\n", " ") for t in texts)
    doc = pandoc.read_json(["-f", pandoc.MD_READ], input=joined)
    out: list[list[Element]] = [[]]
    for b in doc["blocks"]:
        if b["t"] == "RawBlock" and SEP in b["c"][1]:
            out.append([])
        elif b["t"] in ("Para", "Plain"):
            if out[-1]:
                out[-1].append({"t": "Space"})
            out[-1].extend(b["c"])
        else:  # 訳文が見出しやリストの記法として読まれたときは、文字のまま戻す
            out[-1].append({"t": "Str", "c": ast.stringify(b)})
    return out


JA_PER_EN = 0.52  # 訳文の文字数 ÷ 原文の文字数（英語 → 日本語。空白を除く）の最初の見込み


def _chars(text: str) -> int:
    """文字数（空白と改行は数えない）。"""
    return sum(1 for ch in text if not ch.isspace())


def _key(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _chunks(text: str) -> list[str]:
    """長い段落を、文の区切りで MAX_CHARS 以下に分ける。"""
    if len(text) <= MAX_CHARS:
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z(⟦\[])", text)
    out, cur = [], ""
    for s in sentences:
        if cur and len(cur) + len(s) + 1 > MAX_CHARS:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}" if cur else s
    if cur:
        out.append(cur)
    return out


def _count_sup(inlines: list[Element]) -> int:
    """上付き（引用番号など）の数。Unicode の上付き文字（⁻¹）に直されたものは数えない。"""
    return sum(1 for el in ast.iter_elements(inlines) if el["t"] == "Superscript"
               and re.fullmatch(r"[\d,\s–—−-]+", ast.stringify(el["c"]) or "x")
               and not re.fullmatch(r"[−-]\d", ast.stringify(el["c"])))


NAME = re.compile(r"^(?:[A-Z][\w'’.-]*|[A-Z]\.|van|von|de|der|da|del|di|le|la)$")


def _is_name_list(text: str) -> bool:
    """著者の一覧（「Yuji Okuda, Risako Miyoshi, ... and Masashi Unno」）か。名前は訳さない。"""
    text = re.sub(r"[\^~*†‡§¶\d\\]+", " ", text)
    parts = [p.strip() for p in re.split(r",|;|\band\b|&", text) if p.strip()]
    if len(parts) < 3:
        return False
    names = sum(1 for p in parts if 1 <= len(p.split()) <= 5 and all(NAME.match(w) for w in p.split()))
    return names >= 0.8 * len(parts)


def _copy(x: Element) -> Element:
    import copy

    return copy.deepcopy(x)


def _review(inlines: list[Element], reason: str) -> list[Element]:
    return [{"t": "Span", "c": [ast.attr("", ["review"], {"reason": reason}), inlines]}]


# --- 全体 -------------------------------------------------------------------------


def _load_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def _speeds(data: dict, engine: str) -> dict:
    v = data.get(engine)
    if isinstance(v, (int, float)):  # 前の形（全体の平均だけ）
        v = {"average": v}
    return {k: float(x) for k, x in v.items() if isinstance(x, (int, float)) and x > 0} if isinstance(v, dict) else {}


def _load_speed(engine: str) -> tuple[float | None, float | None]:
    """原文1文字を訳すのにかかる秒数（全体の平均、遅くなったあと）。
    平均は前に訳したときの実測、なければ見込み（知らないエンジンなら None）。遅くなったあとは実測だけ（なければ None）。"""
    v = _speeds(_load_yaml(SPEED), engine)
    return v.get("average") or SPEED_GUESS.get(engine), v.get("steady")


def _save_speed(engine: str, average: float | None = None, steady: float | None = None) -> None:
    """今回の速さを保存する。前の実測があれば、半分ずつ混ぜる（1回の速さのぶれを抑える）。"""
    data = _load_yaml(SPEED)
    old = _speeds(data, engine)
    new = dict(old)
    for k, v in (("average", average), ("steady", steady)):
        if v is not None:
            new[k] = round((old[k] + v) / 2 if k in old else v, 5)
    data[engine] = new
    try:
        SPEED.parent.mkdir(parents=True, exist_ok=True)
        SPEED.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    except OSError:
        pass  # 保存できなくても、翻訳は続ける


def _rest_speed(steady: float | None, slow_sec: float, slow_chars: int, elapsed: float, done: int) -> float | None:
    """残りの文字を訳す速さ（原文1文字あたりの秒数）。
    前の遅くなったあとの速さ（steady）があれば、今回の遅くなったあとの実測（slow_sec / slow_chars）を、
    訳した文字数に応じて混ぜる（1単位だけで測ると、訳文の短い段落などで大きくぶれる）。
    なければ、今回の遅くなったあとの実測 → ここまでの平均（elapsed / done）。"""
    if steady:
        if not slow_chars:
            return steady
        w = slow_chars / (slow_chars + BLEND_CHARS)
        return (1 - w) * steady + w * slow_sec / slow_chars
    if slow_chars >= SPEED_MIN_CHARS:
        return slow_sec / slow_chars
    return elapsed / done if done else None


def _eta(done: int, total: int, finished: int, sec_per_char: float | None) -> float | None:
    """残りの文字を訳す秒数。始めのうちは（速さがぶれるので）None。"""
    if sec_per_char is None or finished < WARMUP_UNITS or done < max(total * WARMUP_SHARE, 1):
        return None
    return (total - done) * sec_per_char


def _write_timing(path: Path, rows: list[dict], complete: bool) -> None:
    """単位ごとにかかった時間の記録。最後まで訳したときは、実際の残り秒（最後の経過秒 − その単位の経過秒）も入れる。"""
    end = rows[-1]["経過秒"] if complete else None
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TIMING_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({**r, "実際の残り秒": round(end - r["経過秒"], 1) if end is not None else ""})


def _minutes(sec: float) -> str:
    """推定時間の表示（分に切り上げる）。8分、1時間35分、1分未満。"""
    if sec < 60:
        return "1分未満"
    m = math.ceil(sec / 60)
    return f"{m // 60}時間{m % 60}分" if m >= 60 else f"{m}分"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _units_markdown(doc: dict) -> list[str]:
    """文書の訳す単位を Markdown の文字にしたもの（手で直したかどうかの照合用）。"""
    units = collect(doc["blocks"])
    return _to_markdown([_inlines(u.block) for u in units])


def translate(workdir: Path, engine_factory: Callable[[], Engine], *, force: bool = False,
              progress: Progress = QUIET) -> TranslateStats:
    src_path = document(workdir)
    out_path = workdir / OUTPUT
    cache_path, state_path = workdir / CACHE, workdir / STATE
    cache: dict = {} if force else _load_yaml(cache_path)
    state = _load_yaml(state_path)
    stats = TranslateStats()
    # バーは時間で進める。訳す時間が見積もれるまでは止めておく
    progress.remaining = lambda: None

    step = progress.begin("原文を読み、訳す単位を集める（段落、見出し、キャプション…）")
    doc = pandoc.read_json(["-f", pandoc.MD_READ], input=src_path.read_text(encoding="utf-8"))
    units = collect(doc["blocks"])
    title = doc.get("meta", {}).get("title")
    if title and title.get("t") == "MetaInlines":
        units.insert(0, Unit({"t": "Plain", "c": title["c"]}))

    masked = [_mask(_inlines(u.block), u.protected) for u in units]
    for u, md, m in zip(units, _to_markdown(masked), masked):
        u.source = md
        u.key = _key(md)
        latin, cjk = _letters(ast.stringify(m))  # 守る要素（画像の代替テキストなど）は数えない
        if not u.skip:
            if latin < 3:
                u.skip = "no-text"
            elif cjk > latin * 0.3:
                u.skip = "japanese"
            elif _is_name_list(ast.stringify(m)):
                u.skip = "names"
    stats.units = len(units)
    stats.skipped = sum(1 for u in units if u.skip)

    # 前に出した訳文を手で直した段落。Reflow が書き出した訳（machine）と違えば、手で直したものとみなす
    edited: dict[int, str] = {}  # 前回の並びでの番号 → 手で直した訳文の Markdown
    old_units = state.get("units", [])
    old_keys: list[str] = [x["key"] for x in old_units]
    if out_path.is_file() and old_units and not force:
        current = pandoc.read_json(["-f", pandoc.MD_READ], input=out_path.read_text(encoding="utf-8"))
        cur_md = _units_markdown(current)
        if (current.get("meta", {}).get("title") or {}).get("t") == "MetaInlines":
            cur_md = _to_markdown([current["meta"]["title"]["c"]]) + cur_md
        if len(cur_md) != len(old_units):
            stats.new_file = workdir / "document.ja.new.md"  # 段落を足したり消したりしていて、照合できない
        else:
            edited = {i: c for i, (c, x) in enumerate(zip(cur_md, old_units)) if c != x.get("machine")}

    # 原文の並びの変化（前回 → 今回）。変わらない段落は手で直した訳を使い、変わった段落は訳し直す
    new_keys = [u.key for u in units]
    keep: dict[int, tuple[str, bool]] = {}  # 今回の番号 → （使う訳文、原文が変わったか）
    if edited:
        sm = difflib.SequenceMatcher(a=old_keys, b=new_keys, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                for k in range(i2 - i1):
                    if i1 + k in edited:
                        keep[j1 + k] = (edited[i1 + k], False)
            elif tag == "replace" and i2 - i1 == j2 - j1:
                for k in range(i2 - i1):
                    if i1 + k in edited:
                        keep[j1 + k] = (edited[i1 + k], True)

    # 訳す
    todo = [i for i, u in enumerate(units) if not u.skip and i not in keep and u.key not in cache]
    stats.cached = sum(1 for i, u in enumerate(units) if not u.skip and i not in keep and u.key in cache)
    step.done(f"{len(units)} 単位：今回訳す {len(todo)}、前の訳を使う {stats.cached}、"
              f"手で直した訳を残す {len(keep)}、訳さない {stats.skipped}")
    progress.finish(step)
    engine: Engine | None = None
    timing: list[dict] = []  # 単位ごとにかかった時間（ja-timing.csv）
    try:
        if not todo:  # 訳すものがなければ、モデルを読み込まない（番号をそろえるため、段階は表示する）
            progress.remaining = lambda: 0.0  # 残りはすぐ終わる
            for label in ("PLaMo 翻訳のモデルを読み込む", "訳す（0 単位）"):
                step = progress.begin(label)
                step.done("不要（すべて前の訳を使う）")
                progress.finish(step)
        else:
            step = progress.begin("PLaMo 翻訳のモデルを読み込む")
            engine = engine_factory()
            texts = {i: ast.stringify(_inlines(units[i].block)) for i in todo}
            total = sum(_chars(t) for t in texts.values())
            average, steady = _load_speed(engine.name)
            guess = total * average if average else None
            # ここからバーは時間で進める（読み込む間は、残り秒を訳す時間の見込みとする）
            progress.remaining = lambda: guess
            if hasattr(engine, "load"):
                engine.load()
            step.done(engine.name)
            progress.finish(step)
            streams = "on_progress" in inspect.signature(engine.translate).parameters
            if guess is None:
                guess_label = "推定 不明（初めて使うエンジン）"
            else:
                guess_label = "推定 " + ("" if guess < 60 else "約") + _minutes(guess)
            step = progress.begin(f"訳す（{len(todo)} 単位、{total:,} 文字、{guess_label}）")
            started = time.monotonic()
            slow = [0.0, 0]  # 遅くなってから訳し始めた単位の、秒の合計と原文の文字数

            def rest_speed(elapsed: float, done: int) -> float | None:
                return _rest_speed(steady, slow[0], slow[1], elapsed, done)

            current: list[Callable[[], int]] = [lambda: stats.source_chars]  # いま訳している単位の done_chars

            def time_left() -> float | None:
                # バーを時間で進めるための残り秒（「------」の間も、見積もれれば使う）
                done = current[0]()
                speed = rest_speed(time.monotonic() - started, done) or average
                return (total - done) * speed if speed else None

            progress.remaining = time_left

            for n, i in enumerate(todo, 1):
                u = units[i]
                size = _chars(texts[i])
                made = [0, 0]  # この単位で、前の区切りまでにできた訳文の文字数、いまの区切りでできた文字数
                ratio = stats.ja_chars / stats.source_chars if stats.source_chars else JA_PER_EN

                def done_chars(size=size, made=made, ratio=ratio) -> int:
                    # できた訳文の文字数から、原文の何文字目まで訳したかを見積もる（単位が終わるまでは size を超えない）
                    return stats.source_chars + min(int(sum(made) / ratio), max(size - 1, 0))

                current[0] = done_chars

                def done_label(done_chars=done_chars) -> str:
                    return f"{done_chars():>{len(f'{total:,}')},}/{total:,} 文字完了："

                def remaining(n=n, done_chars=done_chars) -> str:
                    done = done_chars()
                    rest = _eta(done, total, n - 1, rest_speed(time.monotonic() - started, done))
                    return "------" if rest is None else f"{round(rest):,}秒"

                # 区切りを訳し始めた時刻、最初のトークンができた時刻、トークンの数、最初のトークンまでの秒の合計
                tick: dict[str, Any] = {"chunk": 0.0, "first": None, "tokens": 0, "wait": 0.0}

                def on_progress(out: str, made=made, tick=tick) -> None:
                    made[1] = _chars(out)
                    tick["tokens"] += 1  # トークンができるたびに呼ばれる
                    if tick["first"] is None:
                        tick["first"] = time.monotonic()
                        tick["wait"] += tick["first"] - tick["chunk"]

                # 訳している間、段落を0.1秒ごとに1文字ずつ書き足して出す（終わりに .... を付けて少し止まる。バーの # も同じ）
                # 残り時間も、その半分の速さ（0.2秒ごとに1文字）で書き足して出す
                t0 = time.monotonic()
                with step.typing(done_label, texts[i], (n - 1) / len(todo), eta=remaining):
                    parts = []
                    for chunk in _chunks(u.source):
                        tick["chunk"], tick["first"] = time.monotonic(), None
                        parts.append(engine.translate(chunk, on_progress=on_progress) if streams
                                     else engine.translate(chunk))
                        made[0], made[1] = made[0] + _chars(parts[-1]), 0
                    ja = "".join(parts)
                cache[u.key] = {"source": u.source, "ja": ja, "engine": engine.name}
                stats.translated += 1
                stats.source_chars += _chars(texts[i])
                stats.ja_chars += _chars(ja)
                took, elapsed = time.monotonic() - t0, time.monotonic() - started
                if t0 - started >= SLOW_AFTER:
                    slow[0] += took
                    slow[1] += _chars(texts[i])
                rest = _eta(stats.source_chars, total, n, rest_speed(elapsed, stats.source_chars))
                gen = took - tick["wait"]  # 訳文を作っていた秒（最初のトークンまでを除く）
                timing.append({
                    "番号": n, "経過秒": round(elapsed, 1), "原文文字": _chars(texts[i]), "訳文文字": _chars(ja),
                    "区切り": len(parts), "秒": round(took, 2), "最初のトークンまでの秒": round(tick["wait"], 2),
                    "トークン": tick["tokens"],
                    "トークン毎秒": round(tick["tokens"] / gen, 1) if tick["tokens"] and gen > 0 else "",
                    "表示した残り秒": round(rest, 1) if rest is not None else "",
                })
            stats.seconds = time.monotonic() - started
            _save_speed(engine.name,
                        average=stats.seconds / stats.source_chars if stats.source_chars >= SPEED_MIN_CHARS else None,
                        steady=slow[0] / slow[1] if slow[1] >= SPEED_MIN_CHARS else None)
            step.done(f"{stats.translated} 単位、{stats.source_chars:,} 文字を訳した（訳文 {stats.ja_chars:,} 文字）、"
                      f"かかった時間 {duration(stats.seconds)}" +
                      (f"（推定 {'' if guess < 60 else '約'}{_minutes(guess)}）" if guess is not None else ""))
            step.timed = False  # かかった時間は上で出した
            progress.remaining = lambda: 0.0  # 訳し終えたら、残りの書き出しはすぐ終わる
            progress.finish(step)
    finally:
        if engine is not None:
            engine.close()
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(yaml.safe_dump(cache, allow_unicode=True, sort_keys=False, width=1000), encoding="utf-8")
        if timing:  # 途中で止まったときも、そこまでの分を残す
            _write_timing(workdir / TIMING, timing, complete=len(timing) == len(todo))

    # 訳文を文書に入れる
    step = progress.begin("訳文を元に戻して書き出す（数式、引用、図の参照）")
    texts: list[str] = []
    for i, u in enumerate(units):
        if i in keep:
            texts.append(keep[i][0])
        elif u.skip:
            texts.append(u.source)
        else:
            texts.append(cache[u.key]["ja"])
    parsed = _from_markdown(texts)
    for i, (u, inl) in enumerate(zip(units, parsed)):
        if u.skip:
            continue
        if i in keep:
            stats.kept_edits += 1
            if keep[i][1]:
                inl = _review(inl, "translation-outdated")
                stats.outdated.append(ast.stringify(_inlines(u.block))[:40])
            _set_inlines(u.block, inl)
            continue
        used: list[int] = []
        restored = _unmask(inl, u.protected, used)
        if set(used) != set(range(1, len(u.protected) + 1)):
            # 守った要素を戻せなかった（訳文で消えた）。原文のまま残し、次に訳すときは訳し直す
            _set_inlines(u.block, _review(_inlines(u.block), "translation-failed"))
            stats.failed.append(ast.stringify(_inlines(u.block))[:40])
            cache.pop(u.key, None)
            continue
        if _count_sup(restored) < _count_sup(_inlines(u.block)):
            # 引用番号などの上付きが訳文で減った。訳文は使うが、確かめる印を付ける
            stats.checks.append(ast.stringify(_inlines(u.block))[:40])
            restored = _review(restored, "translation-check")
        _set_inlines(u.block, restored)

    if stats.failed:  # 戻せなかった訳文をキャッシュから消したので、保存し直す
        cache_path.write_text(yaml.safe_dump(cache, allow_unicode=True, sort_keys=False, width=1000), encoding="utf-8")
    if title and title.get("t") == "MetaInlines":
        title["c"] = units[0].block["c"]
    _sync_figure_alt(doc["blocks"])
    doc.setdefault("meta", {})["lang"] = {"t": "MetaInlines", "c": [{"t": "Str", "c": "ja"}]}

    markdown = pandoc.write_from_json(doc, pandoc.MD_WRITE, ["-s", "--wrap=none"])
    target = stats.new_file or out_path
    target.write_text(markdown, encoding="utf-8")
    if not stats.new_file:
        out_doc = pandoc.read_json(["-f", pandoc.MD_READ], input=markdown)
        gen_md = _units_markdown(out_doc)
        if title and title.get("t") == "MetaInlines":
            gen_md = _to_markdown([out_doc["meta"]["title"]["c"]]) + gen_md
        # Reflow が書き出した訳文（machine）を覚えておく。次に訳すとき、これと違えば手で直したものとみなす。
        # 手で直した訳を残した段落は machine を持たない（次も手で直したものとして扱う）
        state = {"output_sha": _sha(out_path), "units": [
            {"key": u.key, "machine": None if i in keep else md}
            for i, (u, md) in enumerate(zip(units, gen_md))
        ]}
        state_path.write_text(yaml.safe_dump(state, allow_unicode=True, sort_keys=False, width=1000), encoding="utf-8")

    _check_glossary(workdir, units, cache, stats)
    _write_report(workdir / REPORT, stats)
    step.done(f"{target}、訳せなかった {len(stats.failed)}、上付きが減った {len(stats.checks)}、"
              f"原文が変わった手直し {len(stats.outdated)}")
    progress.finish(step)
    return stats


def _sync_figure_alt(blocks: list[Element]) -> None:
    """図の画像の代替テキストを、訳したキャプションにそろえる（ずれると Markdown の図の記法で書けない）。"""
    import copy

    for el in ast.iter_elements(blocks):
        if el["t"] != "Figure":
            continue
        caption = [x for b in el["c"][1][1] if b["t"] in ("Plain", "Para") for x in b["c"]]
        for img in ast.iter_elements(el["c"][2]):
            if img["t"] == "Image":
                img["c"][1] = copy.deepcopy(caption)


def _check_glossary(workdir: Path, units: list[Unit], cache: dict, stats: TranslateStats) -> None:
    glossary = _load_yaml(workdir / "glossary.yaml")
    if not glossary:
        return
    for u in units:
        if u.skip or u.key not in cache:
            continue
        ja = cache[u.key]["ja"]
        for en, jp in glossary.items():
            if re.search(rf"\b{re.escape(str(en))}\b", u.source, re.I) and str(jp) not in ja:
                stats.glossary.append((str(en), str(jp), ast.stringify(_inlines(u.block))[:40]))


def _write_report(path: Path, stats: TranslateStats) -> None:
    lines = [
        "# 翻訳レポート（英語 → 日本語）",
        "",
        "| 項目 | 数 |",
        "|---|---|",
        f"| 訳す単位（段落、見出し、キャプションなど） | {stats.units} |",
        f"| 今回訳した | {stats.translated} |",
        f"| 前に訳したものを使った | {stats.cached} |",
        f"| 手で直した訳文を残した | {stats.kept_edits} |",
        f"| 訳さなかった（参考文献、日本語、英字なし、著者の一覧） | {stats.skipped} |",
        f"| 訳せなかった（原文のまま。`translation-failed`） | {len(stats.failed)} |",
        f"| 原文が変わった、手で直した訳文（`translation-outdated`） | {len(stats.outdated)} |",
        f"| 引用番号などの上付きが減った（訳文を使った。`translation-check`） | {len(stats.checks)} |",
    ]
    if stats.failed:
        lines += ["", "## 訳せなかった段落", ""] + [f"- {t}" for t in stats.failed]
    if stats.checks:
        lines += ["", "## 引用番号などの上付きが訳文で減った段落", ""] + [f"- {t}" for t in stats.checks]
    if stats.outdated:
        lines += ["", "## 原文が変わったので、訳を確かめる段落", ""] + [f"- {t}" for t in stats.outdated]
    if stats.glossary:
        lines += ["", "## 用語集（glossary.yaml）と違う訳", "", "| 用語 | 訳語 | 段落 |", "|---|---|---|"]
        lines += [f"| {en} | {jp} | {t} |" for en, jp, t in stats.glossary]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
