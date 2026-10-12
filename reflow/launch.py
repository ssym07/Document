"""作業フォルダを、VS Code や WezTerm で開く。Finder から使う Reflow.app を作る。

- VS Code：作業フォルダと document.md を開く。作業フォルダに .vscode/tasks.json を置き、
  ⌘⇧B で「PDF を組む」、「タスクの実行」で「訳す」「原文から組む」を使えるようにする
- WezTerm：作業フォルダで新しいウィンドウを開き、reflow menu を出す
- Reflow.app：Finder の「このアプリケーションで開く」や、Dock へのドラッグで、ファイルを取り込んで開く
"""

from __future__ import annotations

import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path


class LaunchError(RuntimeError):
    pass


def reflow_command(*args: str) -> list[str]:
    """この Python（.venv）で reflow を動かすコマンド。PATH に reflow がなくても動く。"""
    return [sys.executable, "-m", "reflow.cli", *args]


# --- VS Code ---------------------------------------------------------------------


def write_vscode_tasks(workdir: Path) -> Path:
    """作業フォルダ用の VS Code のタスク（⌘⇧B で PDF を組む）。"""
    def task(label: str, args: list[str], default: bool = False) -> dict:
        t = {
            "label": label,
            "type": "process",
            "command": sys.executable,
            "args": ["-m", "reflow.cli", *args],
            "problemMatcher": [],
            "presentation": {"reveal": "always", "panel": "shared", "clear": True},
        }
        if default:
            t["group"] = {"kind": "build", "isDefault": True}
        return t

    tasks = {
        "version": "2.0.0",
        "tasks": [
            task("Reflow: PDF を組む（訳文があれば訳文から）", ["build", "${workspaceFolder}"], default=True),
            task("Reflow: 原文から PDF を組む", ["build", "${workspaceFolder}", "--original"]),
            task("Reflow: 訳す（英語 → 日本語）", ["translate", "${workspaceFolder}"]),
            task("Reflow: 確かめる（要確認の一覧）", ["check", "${workspaceFolder}"]),
        ],
    }
    path = workdir / ".vscode" / "tasks.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def open_vscode(workdir: Path, file: Path | None = None) -> None:
    write_vscode_tasks(workdir)
    target = [str(workdir)] + ([str(file)] if file else [])
    code = shutil.which("code") or "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"
    if Path(code).exists():
        subprocess.Popen([code, *target])
        return
    if Path("/Applications/Visual Studio Code.app").exists():
        subprocess.Popen(["open", "-a", "Visual Studio Code", *target])
        return
    raise LaunchError("VS Code が見つかりません。")


# --- WezTerm ---------------------------------------------------------------------


def _wezterm() -> str | None:
    for cand in (shutil.which("wezterm"), "/Applications/WezTerm.app/Contents/MacOS/wezterm"):
        if cand and Path(cand).exists():
            return cand
    return None


def open_wezterm(workdir: Path) -> None:
    """作業フォルダで WezTerm の新しいウィンドウを開き、reflow menu を出す（終わったらそのままシェルに戻る）。"""
    wez = _wezterm()
    if not wez:
        raise LaunchError("WezTerm が見つかりません。")
    menu = " ".join(shlex.quote(a) for a in reflow_command("menu", str(workdir)))
    shell = ["/bin/zsh", "-lc", f"{menu}; exec /bin/zsh -l"]
    # 起動中の WezTerm があれば、その新しいウィンドウに出す。なければ起動する
    spawned = subprocess.run([wez, "cli", "spawn", "--new-window", "--cwd", str(workdir), "--", *shell],
                             capture_output=True)
    if spawned.returncode != 0:
        subprocess.Popen([wez, "start", "--cwd", str(workdir), "--", *shell],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    subprocess.run(["open", "-a", "WezTerm"], capture_output=True)  # 前面に出す


# --- Finder から使う Reflow.app --------------------------------------------------------

APPLESCRIPT = r'''
on run
	set theFiles to choose file with prompt "Reflow で開くファイル（PDF / docx / txt）" of type {"pdf", "docx", "txt", "com.adobe.pdf", "org.openxmlformats.wordprocessingml.document", "public.plain-text"} with multiple selections allowed
	open theFiles
end run

on open theFiles
	repeat with f in theFiles
		set p to POSIX path of f
		set answer to button returned of (display dialog "「" & (name of (info for f)) & "」をどこで開きますか？" buttons {"キャンセル", "ターミナルで確認", "VS Code で編集"} default button "VS Code で編集" cancel button "キャンセル" with title "Reflow")
		if answer is "VS Code で編集" then
			set editor to "vscode"
		else
			set editor to "terminal"
		end if
		try
			set msg to do shell script "@PYTHON@ -m reflow.cli open --editor " & editor & " " & quoted form of p
			display notification msg with title "Reflow"
		on error errMsg
			-- 進み具合の行は省いて、最後の行（エラー: …）を出す
			set lastLine to errMsg
			try
				set lastLine to paragraph -1 of errMsg
			end try
			display dialog lastLine buttons {"OK"} default button "OK" with title "Reflow（エラー）" with icon stop
		end try
	end repeat
end open
'''


def default_app_path() -> Path:
    """Reflow.app を置く場所。Finder の「アプリケーション」（/Applications）。書き込めなければ ~/Applications。"""
    system = Path("/Applications")
    if system.is_dir() and os.access(system, os.W_OK):
        return system / "Reflow.app"
    return Path.home() / "Applications" / "Reflow.app"


LSREGISTER = ("/System/Library/Frameworks/CoreServices.framework/Frameworks/"
              "LaunchServices.framework/Support/lsregister")


def install_app(dest: Path | None = None) -> Path:
    """Finder から使う Reflow.app を作る（/Applications/Reflow.app）。"""
    dest = dest or default_app_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not shutil.which("osacompile"):
        raise LaunchError("osacompile がありません（macOS でだけ作れます）。")
    script = APPLESCRIPT.replace("@PYTHON@", shlex.quote(sys.executable).replace('"', '\\"'))
    if dest.exists():
        shutil.rmtree(dest)
    proc = subprocess.run(["osacompile", "-o", str(dest), "-e", script], capture_output=True, text=True)
    if proc.returncode != 0:
        raise LaunchError(f"Reflow.app を作れませんでした: {proc.stderr.strip()}")
    _declare_documents(dest)
    if Path(LSREGISTER).exists():  # Finder の「このアプリケーションで開く」にすぐ出るように登録する
        subprocess.run([LSREGISTER, "-f", str(dest)], capture_output=True)
    return dest


BUNDLE_ID = "local.reflow.app"
DOCUMENT_TYPES = [  # 「このアプリケーションで開く」の一覧に出す種類（既定のアプリにはしない）
    {"CFBundleTypeName": "PDF", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
     "LSItemContentTypes": ["com.adobe.pdf"]},
    {"CFBundleTypeName": "Word 文書", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
     "LSItemContentTypes": ["org.openxmlformats.wordprocessingml.document"]},
    # txt は拡張子で宣言する（種類 public.plain-text にすると、md や py などにも出てしまう）
    {"CFBundleTypeName": "テキスト", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
     "CFBundleTypeExtensions": ["txt"]},
]


def _declare_documents(app: Path) -> None:
    """osacompile が作る Info.plist は「どのファイルでも（*）」の古い宣言で、識別子もない。
    これでは Finder の「このアプリケーションで開く」の一覧に出ず、「その他…」からしか選べないので、
    PDF、docx、txt を種類（UTI）で宣言し、識別子を付けて、署名し直す。"""
    info = app / "Contents" / "Info.plist"
    with info.open("rb") as f:
        plist = plistlib.load(f)
    plist["CFBundleIdentifier"] = BUNDLE_ID
    plist["CFBundleDocumentTypes"] = DOCUMENT_TYPES
    with info.open("wb") as f:
        plistlib.dump(plist, f)
    if shutil.which("codesign"):  # Info.plist を変えると署名が合わなくなるので、その場で署名し直す
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], capture_output=True)
