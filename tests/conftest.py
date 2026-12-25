from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = PROJECT_ROOT / "government_data_scraper"
for path in (str(PROJECT_ROOT), str(PACKAGE_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

from tests.helpers import FakeOCR  # noqa: E402


@pytest.fixture
def ocr_factory():
    """Return the FakeOCR class so each test can build its own backend."""

    return FakeOCR


@pytest.fixture
def devanagari_font():
    from tests.helpers import devanagari_font_path

    path = devanagari_font_path()
    if not path:
        pytest.skip("No Devanagari font found for synthetic PDF tests")
    return path
