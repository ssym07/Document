"""プロファイル（YAML）の読み込み。

文書の種類ごとの違いは、コードの分岐ではなくここに書く。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

# 同梱の profiles/ templates/ filters/ はリポジトリの直下にある（pip install -e . を前提にする）
ROOT = Path(__file__).resolve().parent.parent
BUNDLED_PROFILES = ROOT / "profiles"

DEFAULTS: dict[str, Any] = {
    "name": "default",
    "lang": "ja",
    "input": {
        "docx": {
            "track_changes": "accept",  # accept / reject / both
            "infer_headings": True,
            "style_map": {},
        },
    },
    "structure": {
        "numbered_figures": True,
        "numbered_tables": True,
        "numbered_headings": False,
        "toc": False,
        "toc_depth": 3,
    },
    "render": {
        "pdf": {
            "engine": "typst",
            "template": "templates/manual.typ",
            "paper": "a4",
            "columns": 1,
            "fontsize": "10pt",
            "fonts": {
                "serif": ["Noto Serif JP", "Noto Serif CJK JP", "Hiragino Mincho ProN", "Yu Mincho"],
                "sans": ["Noto Sans JP", "Noto Sans CJK JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "Yu Gothic"],
            },
            "show_review": False,
        },
        "docx": {
            "reference_doc": None,
        },
    },
}

TRACK_CHANGES = {"accept": "accept", "reject": "reject", "both": "all"}


class ProfileError(ValueError):
    pass


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def find(name_or_path: str) -> Path:
    p = Path(name_or_path)
    if p.suffix in (".yaml", ".yml") and p.exists():
        return p.resolve()
    for d in (Path.cwd() / "profiles", BUNDLED_PROFILES):
        for ext in (".yaml", ".yml"):
            cand = d / f"{name_or_path}{ext}"
            if cand.exists():
                return cand.resolve()
    available = sorted(p.stem for p in BUNDLED_PROFILES.glob("*.yaml"))
    raise ProfileError(f"プロファイル '{name_or_path}' が見つかりません（同梱: {', '.join(available)}）")


@dataclass
class Profile:
    name: str
    path: Path
    data: dict[str, Any]

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def resolve(self, rel: str | None) -> Path | None:
        """プロファイルに書かれたパスを解決する（プロファイルの場所 → リポジトリの直下の順）。"""
        if not rel:
            return None
        p = Path(rel)
        if p.is_absolute():
            return p
        for base in (self.path.parent, self.path.parent.parent, ROOT):
            if (base / p).exists():
                return (base / p).resolve()
        raise ProfileError(f"プロファイル {self.name} のファイル '{rel}' が見つかりません")

    @property
    def style_map(self) -> dict[str, str]:
        return dict(self.get("input.docx.style_map") or {})


def load(name_or_path: str) -> Profile:
    path = find(name_or_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data = deep_merge(DEFAULTS, raw)
    tc = data["input"]["docx"]["track_changes"]
    if tc not in TRACK_CHANGES:
        raise ProfileError(f"track_changes は accept / reject / both のどれかです（{tc!r}）")
    return Profile(name=data.get("name") or path.stem, path=path, data=data)
