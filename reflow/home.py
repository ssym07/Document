"""作業フォルダの置き場所と名前。

- 置き場所は ~/Documents/Reflow/（環境変数 REFLOW_HOME か、~/.config/reflow/config.yaml の home で変えられる）
- 名前は元のファイル名から拡張子を除いたもの。空白とコマンドで特別な意味を持つ記号は _ にする（日本語は残す）
- 同じ名前で別のファイルを取り込んだときは、-2、-3 … を付ける。同じファイルなら、既存の作業フォルダを使う
- コマンドでは、作業フォルダを名前（biwako）でもパスでも指定でき、作業フォルダの中にいれば省略できる
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

CONFIG = Path.home() / ".config" / "reflow" / "config.yaml"
DEFAULT_HOME = Path.home() / "Documents" / "Reflow"


def config() -> dict:
    if not CONFIG.is_file():
        return {}
    try:
        data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def home() -> Path:
    """作業フォルダを作る場所。"""
    if os.environ.get("REFLOW_HOME"):
        return Path(os.environ["REFLOW_HOME"]).expanduser()
    if config().get("home"):
        return Path(str(config()["home"])).expanduser()
    return DEFAULT_HOME


def safe_name(stem: str) -> str:
    """作業フォルダの名前。空白と、シェルで特別な意味を持つ記号を _ にする（日本語は残す）。"""
    name = re.sub(r"[\s()\[\]{}<>&;|$`'\"\\*?!#~^=,:/]+", "_", stem.strip())
    name = re.sub(r"_+", "_", name).strip("_.")
    return name or "document"


def _source_of(workdir: Path) -> Path | None:
    meta = workdir / "meta.yaml"
    if not meta.is_file():
        return None
    try:
        data = yaml.safe_load(meta.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return None
    src = data.get("source")
    return Path(src).resolve() if src else None


def workdir_for(source: Path, base: Path | None = None) -> tuple[Path, bool]:
    """取り込むファイルの作業フォルダ（と、同じファイルを取り込んだ作業フォルダが既にあるか）。"""
    base = base or home()
    source = source.resolve()
    name = safe_name(source.stem)
    n = 1
    while True:
        cand = base / (name if n == 1 else f"{name}-{n}")
        if not cand.exists() or not (cand / "document.md").exists():
            return cand, False  # まだないか、取り込みが途中で止まった作業フォルダ（使い直す）
        if _source_of(cand) == source:
            return cand, True
        n += 1


def resolve(arg: str | None) -> Path:
    """コマンドで指定された作業フォルダ。省略したら、いまいるフォルダ（作業フォルダの中なら）。"""
    if not arg:
        cwd = Path.cwd()
        for d in (cwd, *cwd.parents):
            if (d / "document.md").is_file():
                return d
        return cwd
    p = Path(arg).expanduser()
    if p.exists() or "/" in arg or arg.startswith("."):
        return p
    return home() / arg
