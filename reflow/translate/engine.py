"""翻訳エンジン。

既定は PLaMo 翻訳（plamo-2-translate）を手元の Mac（MLX）で動かす。
翻訳するときだけモデルを読み込み、訳し終えたら解放する（サーバーを常駐させない）。

plamo-translate-cli は経由せず、モデルを直接読み込む。
- mlx_lm.load() は、トークナイザを読むときにモデルの PyTorch 版のコードまで読み込み、torch を要求する。
  そのため、モデルは mlx_lm.utils.load_model で、トークナイザは付属の tokenization_plamo.py から直接読む
- 新しい mlx-lm では、trust_remote_code を引数で渡す必要がある
"""

from __future__ import annotations

import gc
import importlib.util
import os
import platform
from pathlib import Path
from typing import Callable, Protocol


class TranslateError(RuntimeError):
    pass


class Engine(Protocol):
    name: str

    def translate(self, text: str) -> str: ...  # on_progress（できた分の訳文を受け取る）を取れるエンジンもある

    def close(self) -> None: ...


MODELS = {
    "4bit": "mlx-community/plamo-2-translate",
    "8bit": "mlx-community/plamo-2-translate-8bit",
}


def _hub_dir() -> Path:
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    return home / "hub"


def model_path(repo: str) -> Path:
    """Hugging Face のキャッシュにあるモデルのフォルダ。なければダウンロードする（初回だけ、約5.5GB）。"""
    snapshots = _hub_dir() / f"models--{repo.replace('/', '--')}" / "snapshots"
    if snapshots.is_dir():
        found = sorted((p for p in snapshots.iterdir() if (p / "config.json").exists()),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if found:
            return found[0]
    try:
        from huggingface_hub import snapshot_download
    except ImportError as e:  # pragma: no cover
        raise TranslateError("翻訳には mlx-lm が必要です。`pip install -e '.[translate]'` でインストールしてください。") from e
    print(f"モデル {repo} をダウンロードしています（初回だけ）…")
    return Path(snapshot_download(repo))


class PlamoEngine:
    """PLaMo 翻訳（英語 → 日本語）。"""

    def __init__(self, precision: str = "4bit"):
        if precision not in MODELS:
            raise TranslateError(f"モデルの精度は 4bit か 8bit です（{precision!r}）")
        self.precision = precision
        self.name = f"plamo-2-translate-{precision}"
        self._model = None
        self._tok = None
        self._hf_tok = None

    def load(self) -> None:
        """モデルを読み込む（translate を最初に呼んだときにも読み込む）。"""
        self._load()

    def _load(self) -> None:
        if self._model is not None:
            return
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            raise TranslateError("PLaMo 翻訳は Apple Silicon の Mac（MLX）でだけ動きます。")
        try:
            from mlx_lm.tokenizer_utils import TokenizerWrapper
            from mlx_lm.utils import load_model
        except ImportError as e:
            raise TranslateError("翻訳には mlx-lm が必要です。`pip install -e '.[translate]'` でインストールしてください。") from e
        path = model_path(MODELS[self.precision])
        self._model, _ = load_model(path, trust_remote_code=True)
        spec = importlib.util.spec_from_file_location("tokenization_plamo", path / "tokenization_plamo.py")
        if spec is None or spec.loader is None:
            raise TranslateError(f"{path} にトークナイザ（tokenization_plamo.py）がありません")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self._hf_tok = mod.Plamo2Tokenizer.from_pretrained(str(path))
        self._tok = TokenizerWrapper(self._hf_tok, eos_token_ids=[1, 4])

    def translate(self, text: str, on_progress: Callable[[str], None] | None = None) -> str:
        """訳す。on_progress には、トークンができるたびに、それまでにできた訳文を渡す。"""
        self._load()
        from mlx_lm import stream_generate

        prompt = self._hf_tok.apply_chat_template(
            [{"role": "user", "content": text}], add_generation_prompt=True, tokenize=False,
            source_language="English", target_language="Japanese",
        )
        # 日本語の訳はトークン数が原文と同じくらい。余裕を見て原文の文字数まで
        out = ""
        for r in stream_generate(self._model, self._tok, prompt=prompt, max_tokens=max(256, len(text))):
            out += r.text
            if on_progress:
                on_progress(out)
        return out.strip()

    def close(self) -> None:
        """モデルを解放する（翻訳が終わったらメモリを返す）。"""
        self._model = self._tok = self._hf_tok = None
        gc.collect()
        try:
            import mlx.core as mx

            mx.clear_cache()
        except Exception:
            pass
