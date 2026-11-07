"""メニューから papersum（論文の要約・発表構成）を呼ぶ。papersum は外部のコマンドとして呼ぶだけ。"""

import subprocess

import pytest

from reflow import menu, papersum


@pytest.fixture
def calls(monkeypatch, tmp_path):
    """papersum の呼び出しを記録する（本物は動かさない）。estimate の終了コードは変えられる。"""
    log = []
    rc = {"estimate": 0}

    def fake_run(cmd, *a, **k):
        log.append(cmd)
        return subprocess.CompletedProcess(cmd, rc.get(cmd[1], 0) if len(cmd) > 1 else 0)

    monkeypatch.setenv("PAPERSUM_BIN", "papersum-fake")
    monkeypatch.setattr(papersum.subprocess, "run", fake_run)
    (tmp_path / "document.md").write_text("# A\n", encoding="utf-8")
    return log, rc


def _do(workdir, key):
    action = next(fn for k, _, fn in menu.items(workdir) if k == key)
    return action()


def test_items_appear_when_papersum_is_installed(calls, tmp_path):
    keys = [k for k, _, _ in menu.items(tmp_path)]
    assert keys[keys.index("open") + 1: keys.index("info")] == ["estimate", "sum", "sumdo", "pre", "predo", "sumall"]


def test_items_hidden_without_papersum(monkeypatch, tmp_path):
    monkeypatch.delenv("PAPERSUM_BIN", raising=False)
    monkeypatch.setattr(papersum.shutil, "which", lambda name: None)
    monkeypatch.setattr(papersum.Path, "home", lambda: tmp_path / "nohome")
    (tmp_path / "document.md").write_text("# A\n", encoding="utf-8")
    assert "sum" not in [k for k, _, _ in menu.items(tmp_path)]


def test_each_item_runs_the_papersum_command(calls, tmp_path, monkeypatch):
    log, _ = calls
    monkeypatch.setattr("builtins.input", lambda *_: "15")
    d = str(tmp_path)
    for key in ("estimate", "sum", "sumdo", "pre", "predo"):
        _do(tmp_path, key)
    assert log == [
        ["papersum-fake", "estimate", d],
        ["papersum-fake", "run", d],
        ["papersum-fake", "pdf", d, "--only", "overview"],
        ["papersum-fake", "present", d, "--minutes", "15"],
        ["papersum-fake", "pdf", d, "--only", "presentation,slides"],
    ]


def test_sumall_asks_after_estimate_and_runs_everything(calls, tmp_path, monkeypatch):
    log, _ = calls
    answers = iter(["", "y"])  # 発表時間は既定、見積もりを見て y
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    _do(tmp_path, "sumall")
    d = str(tmp_path)
    assert [c[1:] for c in log] == [
        ["estimate", d],
        ["run", d, "--yes"],
        ["pdf", d, "--only", "overview"],
        ["present", d, "--yes"],
        ["pdf", d, "--only", "presentation,slides"],
    ]


def test_sumall_stops_on_no_and_over_budget(calls, tmp_path, monkeypatch):
    log, rc = calls
    answers = iter(["", "n"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    _do(tmp_path, "sumall")
    assert [c[1] for c in log] == ["estimate"]  # n なら何も流さない
    log.clear()
    rc["estimate"] = 2  # 上限を超える見積もり
    monkeypatch.setattr("builtins.input", lambda *_: "")
    _do(tmp_path, "sumall")
    assert [c[1] for c in log] == ["estimate"]  # 尋ねずに止める


def test_status_shows_summary_state(tmp_path):
    s = tmp_path / "summary"
    s.mkdir()
    assert papersum.status(tmp_path) == ""
    (s / "overview.md").write_text("x", encoding="utf-8")
    (s / "presentation.md").write_text("x", encoding="utf-8")
    (s / "slides.pdf").write_bytes(b"%PDF")
    assert papersum.status(tmp_path) == "要約あり・発表構成あり（PDF）"
