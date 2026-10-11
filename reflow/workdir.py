"""作業フォルダ（document.md / meta.yaml / report.md / ast.json / media/）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .profile import Profile, load


class WorkdirError(RuntimeError):
    pass


def document(workdir: Path, name: str = "document.md") -> Path:
    doc = workdir / name
    if not doc.is_file():
        if name != "document.md":
            raise WorkdirError(f"{doc} がありません。先に `reflow translate` で訳文を作ってください。")
        raise WorkdirError(f"{doc} がありません。先に `reflow convert` で作業フォルダを作ってください。")
    return doc


def meta(workdir: Path) -> dict[str, Any]:
    p = workdir / "meta.yaml"
    if not p.is_file():
        return {}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def profile(workdir: Path, override: str | None = None) -> Profile:
    """作業フォルダのプロファイル（--profile で上書きできる）。"""
    m = meta(workdir)
    name = override or m.get("profile_path") or m.get("profile") or "manual"
    if not override and m.get("profile_path") and not Path(name).exists():
        name = m.get("profile") or "manual"
    return load(name)


def front_matter(workdir: Path, name: str = "document.md") -> dict[str, Any]:
    """document.md の先頭の YAML（なければ空）。"""
    doc = workdir / name
    if not doc.is_file():
        return {}
    text = doc.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    if end < 0:
        return {}
    try:
        data = yaml.safe_load(text[4:end])
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}
