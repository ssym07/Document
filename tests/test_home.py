import json
import shutil
import subprocess

import pytest

from conftest import needs_pandoc, needs_typst
from reflow import cli, home, launch, menu


def test_safe_name():
    # 空白と、シェルで特別な意味を持つ記号は _ にする。日本語は残す
    assert home.safe_name("PBL演習 徳留先生 レポート") == "PBL演習_徳留先生_レポート"
    assert home.safe_name("jpcb(Okuda2022_RcaE-Pr)") == "jpcb_Okuda2022_RcaE-Pr"
    assert home.safe_name("biwako") == "biwako"


def test_workdir_for_same_and_different_files(tmp_path, reflow_home):
    a = tmp_path / "a" / "report.pdf"
    b = tmp_path / "b" / "report.pdf"
    for f in (a, b):
        f.parent.mkdir()
        f.write_bytes(b"%PDF")
    first, existing = home.workdir_for(a)
    assert first == reflow_home / "report" and not existing
    first.mkdir()
    (first / "meta.yaml").write_text(f"source: {a}\n", encoding="utf-8")
    (first / "document.md").write_text("x", encoding="utf-8")
    assert home.workdir_for(a) == (first, True)  # 同じファイル → 既存の作業フォルダ
    (first / "document.md").write_text("x", encoding="utf-8")
    assert home.workdir_for(b) == (reflow_home / "report-2", False)  # 別のファイル → 番号を付ける
    stopped = reflow_home / "stopped"
    (stopped / "media").mkdir(parents=True)  # 取り込みが途中で止まった（document.md がない）
    c = tmp_path / "stopped.pdf"
    c.write_bytes(b"%PDF")
    assert home.workdir_for(c) == (stopped, False)  # 使い直す


def test_resolve(tmp_path, reflow_home, monkeypatch):
    assert home.resolve("biwako") == reflow_home / "biwako"  # 名前で指定
    assert home.resolve(str(tmp_path)) == tmp_path  # パスで指定
    work = tmp_path / "w"
    (work / "media").mkdir(parents=True)
    (work / "document.md").write_text("x", encoding="utf-8")
    monkeypatch.chdir(work / "media")
    assert home.resolve(None) == work  # 作業フォルダの中なら省略できる


@needs_pandoc
@needs_typst
def test_convert_build_by_name(fixtures, reflow_home, monkeypatch, capsys):
    # 名前だけで取り込み・組版。PDF は作業フォルダの中に出る。訳文があれば訳文から組む
    assert cli.main(["convert", str(fixtures["styled"])]) == 0
    work = reflow_home / "styled"
    assert (work / "document.md").is_file()
    assert cli.main(["convert", str(fixtures["styled"])]) == 0  # 取り込み済み → そのまま使う
    assert "取り込み済み" in capsys.readouterr().err
    assert cli.main(["build", "styled"]) == 0
    assert (work / "styled.pdf").is_file()
    shutil.copy(work / "document.md", work / "document.ja.md")
    assert cli.main(["build", "styled"]) == 0
    assert (work / "styled.ja.pdf").is_file()
    assert "訳文（document.ja.md）" in capsys.readouterr().err
    assert cli.main(["build", "styled", "--original"]) == 0


@needs_pandoc
@needs_typst
def test_viewer_folder_gets_copies(fixtures, reflow_home, pdfviewer):
    # 見る用のフォルダに、元のファイル、原文と訳文の md、組んだ PDF を名前＋種類でコピーする
    assert cli.main(["convert", str(fixtures["styled"])]) == 0
    view = pdfviewer / "styled"
    assert sorted(p.name for p in view.iterdir()) == ["styled.docx", "styled.md"]
    work = reflow_home / "styled"
    shutil.copy(work / "document.md", work / "document.ja.md")
    assert cli.main(["build", "styled"]) == 0
    assert sorted(p.name for p in view.iterdir()) == ["styled.docx", "styled.ja.md", "styled.ja.pdf", "styled.md"]
    assert cli.main(["build", "styled", "--original"]) == 0
    assert (view / "styled.en.pdf").is_file()
    assert (view / "styled.md").read_text(encoding="utf-8") == (work / "document.md").read_text(encoding="utf-8")


def test_open_uses_chosen_editor(fixtures, reflow_home, monkeypatch):
    opened = []
    monkeypatch.setattr(cli, "open_vscode", lambda w, f=None: opened.append(("vscode", w)))
    monkeypatch.setattr(cli, "open_wezterm", lambda w: opened.append(("terminal", w)))
    assert cli.main(["open", "--editor", "terminal", str(fixtures["plain"])]) == 0
    assert cli.main(["open", "--editor", "vscode", str(fixtures["plain"])]) == 0
    assert opened == [("terminal", reflow_home / "plain"), ("vscode", reflow_home / "plain")]


def test_vscode_tasks(tmp_path):
    path = launch.write_vscode_tasks(tmp_path)
    tasks = json.loads(path.read_text(encoding="utf-8"))["tasks"]
    build = next(t for t in tasks if t.get("group", {}).get("isDefault"))  # ⌘⇧B で組む
    assert build["args"][-2:] == ["build", "${workspaceFolder}"]
    assert any(t["args"][-2:] == ["translate", "${workspaceFolder}"] for t in tasks)


def test_menu_items(tmp_path, monkeypatch):
    monkeypatch.setattr(menu.papersum, "command", lambda: None)  # papersum が入っていない環境
    (tmp_path / "document.md").write_text("# A\n", encoding="utf-8")
    keys = [k for k, _, _ in menu.items(tmp_path)]
    assert "catja" not in keys  # 訳文がなければ「訳文を見る」は出さない
    (tmp_path / "document.ja.md").write_text("# あ\n", encoding="utf-8")
    labels = {k: label for k, label, _ in menu.items(tmp_path)}
    assert list(labels) == ["cat", "catja", "translate", "do", "doen", "open", "info", "vs", "r", "q"]
    assert "訳文" in labels["catja"] and "訳す" in labels["translate"] and "原文から" in labels["doen"]


@pytest.mark.skipif(not shutil.which("osacompile"), reason="macOS でだけ作れる")
def test_install_app(tmp_path):
    app = launch.install_app(tmp_path / "Reflow.app")
    assert (app / "Contents" / "Resources" / "Scripts" / "main.scpt").is_file()
    src = subprocess.run(["osadecompile", str(app)], capture_output=True, text=True).stdout
    assert "reflow.cli open --editor" in src and "VS Code で編集" in src and "ターミナルで確認" in src


def test_tool_paths_are_found_without_shell_profile(monkeypatch):
    # Finder から起動したとき（PATH に Homebrew がない）でも、pandoc と typst を見つける
    import os

    from reflow import pandoc

    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    pandoc._add_tool_paths()
    path = os.environ["PATH"].split(os.pathsep)
    for d in ("/opt/homebrew/bin", "/usr/local/bin"):
        if os.path.isdir(d):
            assert d in path
