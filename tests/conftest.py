import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

import make_fixtures  # noqa: E402

needs_pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc がない")
needs_typst = pytest.mark.skipif(not shutil.which("typst"), reason="typst がない")


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory) -> dict[str, Path]:
    d = tmp_path_factory.mktemp("fixtures")
    make_fixtures.make_styled(d / "styled.docx")
    make_fixtures.make_plain(d / "plain.docx")
    return {"styled": d / "styled.docx", "plain": d / "plain.docx"}
