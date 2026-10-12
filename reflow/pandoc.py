"""外部コマンド（Pandoc / Typst）の呼び出し。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

# document.md の読み書きに使う Markdown の方言。
# 単純な表は pipe table にし、複雑な表だけ grid table（それも無理なら HTML）にする。
MD_READ = "markdown"
MD_WRITE = "markdown-simple_tables-multiline_tables"


class ToolError(RuntimeError):
    pass


def _add_tool_paths() -> None:
    """Homebrew の場所を PATH に足す。Finder から起動した Reflow.app など、
    ターミナルの設定を読まない環境では、pandoc と typst が見つからないため。"""
    paths = os.environ.get("PATH", "").split(os.pathsep)
    for extra in ("/opt/homebrew/bin", "/usr/local/bin"):
        if os.path.isdir(extra) and extra not in paths:
            paths.append(extra)
    os.environ["PATH"] = os.pathsep.join(p for p in paths if p)


_add_tool_paths()


def require(cmd: str) -> str:
    path = shutil.which(cmd)
    if not path:
        raise ToolError(f"{cmd} が見つかりません。`brew install {cmd}` でインストールしてください。")
    return path


def run(args: list[str], *, input: str | None = None, cwd: Path | None = None) -> str:
    require(args[0])
    proc = subprocess.run(args, input=input, capture_output=True, text=True, cwd=cwd)
    if proc.returncode != 0:
        raise ToolError(f"{' '.join(args[:2])} が失敗しました:\n{proc.stderr.strip()}")
    return proc.stdout


def pandoc(args: list[str], *, input: str | None = None, cwd: Path | None = None) -> str:
    return run(["pandoc", *args], input=input, cwd=cwd)


def read_json(args: list[str], *, input: str | None = None) -> dict[str, Any]:
    return json.loads(pandoc([*args, "-t", "json"], input=input))


def write_from_json(doc: dict[str, Any], to: str, args: list[str] | None = None) -> str:
    return pandoc(["-f", "json", "-t", to, *(args or [])], input=json.dumps(doc, ensure_ascii=False))


@lru_cache
def version(cmd: str) -> str | None:
    if not shutil.which(cmd):
        return None
    out = subprocess.run([cmd, "--version"], capture_output=True, text=True).stdout
    m = re.search(r"\d+\.\d+(\.\d+)*", out)
    return m.group(0) if m else out.strip()


@lru_cache
def typst_fonts() -> frozenset[str]:
    if not shutil.which("typst"):
        return frozenset()
    out = subprocess.run(["typst", "fonts"], capture_output=True, text=True).stdout
    return frozenset(line.strip() for line in out.splitlines() if line.strip())
