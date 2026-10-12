import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

import make_fixtures  # noqa: E402

needs_pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc がない")
needs_typst = pytest.mark.skipif(not shutil.which("typst"), reason="typst がない")


@pytest.fixture(scope="session")
def paper_pdf(tmp_path_factory) -> Path:
    """Typst で組んだ、2段組みの論文風のPDF。"""
    if not shutil.which("typst"):
        pytest.skip("typst がない")
    pytest.importorskip("pymupdf")
    path = tmp_path_factory.mktemp("pdf") / "paper.pdf"
    make_fixtures.make_paper_pdf(path)
    return path


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory) -> dict[str, Path]:
    d = tmp_path_factory.mktemp("fixtures")
    make_fixtures.make_styled(d / "styled.docx")
    make_fixtures.make_plain(d / "plain.docx")
    return {"styled": d / "styled.docx", "plain": d / "plain.docx"}


@pytest.fixture(autouse=True)
def reflow_home(tmp_path_factory, monkeypatch):
    """作業フォルダの置き場所（~/Documents/Reflow）を、テストでは一時フォルダにする。"""
    home = tmp_path_factory.mktemp("reflow-home")
    monkeypatch.setenv("REFLOW_HOME", str(home))
    return home


@pytest.fixture(autouse=True)
def pdfviewer(tmp_path_factory, monkeypatch):
    """見る用のフォルダ（~/Documents/PDFviewer）も、テストでは一時フォルダにする。"""
    d = tmp_path_factory.mktemp("pdfviewer")
    monkeypatch.setenv("REFLOW_PDFVIEWER", str(d))
    return d


@pytest.fixture(autouse=True)
def translate_speed(tmp_path_factory, monkeypatch):
    """訳す速さの実測（~/.cache/reflow/translate-speed.yaml）も、テストでは一時フォルダにする。"""
    from reflow.translate import core

    path = tmp_path_factory.mktemp("cache") / "translate-speed.yaml"
    monkeypatch.setattr(core, "SPEED", path)
    return path
