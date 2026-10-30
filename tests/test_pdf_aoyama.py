"""実際の論文（Carota et al., Anal. Bioanal. Chem. 414 (2022) 4667）での確認。

本文の字体が STIX（Times 系）の文書。STIX を数式の字体とみなして、本文を画像にしていた不具合の確認。
PDF はリポジトリに入れない。REFLOW_TEST_AOYAMA に PDF のパスを入れるか、~/Downloads/青山さん.pdf に置いたときだけ動く。
"""

import os
import re
from pathlib import Path

import pytest
import yaml

from conftest import needs_pandoc
from reflow.convert import convert
from reflow.profile import load

PDF = Path(os.environ.get("REFLOW_TEST_AOYAMA", Path.home() / "Downloads" / "青山さん.pdf"))

pytestmark = [needs_pandoc, pytest.mark.skipif(not PDF.is_file(), reason=f"{PDF} がない")]


@pytest.fixture(scope="module")
def out(tmp_path_factory):
    pytest.importorskip("pymupdf")
    out = tmp_path_factory.mktemp("work") / "aoyama"
    convert(PDF, out, load("manual"))
    return out


@pytest.fixture(scope="module")
def text(out):
    return (out / "document.md").read_text(encoding="utf-8")


def test_body_text_is_not_math_image(text):
    # STIX の本文を数式の画像にしない（表の見出しの記号だけが残ってもよい）
    assert text.count('reason="math-image"') == 0
    assert "Neurodegenerative diseases represent a growing cause of disability" in text
    assert "Using Raman spectroscopy as a tool for the monitoring of DAT progression" in text


def test_figures_and_captions(text):
    labels = re.findall(r'src-label="([^"]+)"', text)
    assert labels == ["Fig. 1", "Table 1", "Fig. 2", "Table 2", "Fig. 3"]
    # 次のページにあるキャプション（「◂Fig. 3」）も図に付ける。飾りの矢印は画像にしない
    assert re.search(r"!\[\*\*A\*\* PCA score plot of disease severity", text)
    assert "◂" not in text


def test_paragraphs_across_figures(text):
    # 図とキャプションをまたいで、ページの終わりで切れた段落をつなぐ
    assert "computed on distinct datasets, were compared. In particular" in text
    assert "The first 10 PCA scores were extracted" in text
    assert "D7_1, D7_2 and D7_3, instead" in text


def test_meta(out):
    meta = yaml.safe_load((out / "meta.yaml").read_text(encoding="utf-8"))
    bib = meta["bibliography"]
    assert bib["doi"] == "10.1007/s00216-022-04087-3"
    assert (bib["journal"], bib["volume"], bib["year"]) == ("Analytical and Bioanalytical Chemistry", 414, 2022)
    assert bib["authors"][0] == "Angela Gilda Carota" and len(bib["authors"]) == 6
    assert meta["keywords"][0] == "Raman spectroscopy" and len(meta["keywords"]) == 6
