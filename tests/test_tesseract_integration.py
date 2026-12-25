"""Optional integration checks against the real local Tesseract installation.

These tests exercise the actual executable and traineddata. They are skipped
when Tesseract or the required ``ne``/``eng`` languages are not installed.
OCR accuracy is NOT asserted beyond a simple, clean English-numeral sample;
real notice scans can be blurry and OCR output is preserved without correction.
"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from core.extraction_engine import TesseractOCR
from tests.helpers import make_image_bytes


@pytest.fixture(scope="module")
def real_ocr():
    ocr = TesseractOCR(language="ne+eng")
    verification = ocr.verify()
    if not verification.available:
        pytest.skip(verification.error_summary)
    return ocr


def test_real_tesseract_version_and_languages(real_ocr):
    verification = real_ocr.verify()
    assert verification.available is True
    assert verification.version and "tesseract" in verification.version.lower()
    assert set(verification.required_languages) <= set(verification.languages)
    assert verification.missing_languages == []


def test_real_tesseract_ocr_clean_english_and_numerals(real_ocr):
    data = make_image_bytes(
        fmt="PNG",
        size=(1200, 360),
        text="HELLO 2083",
        font_size=84,
    )
    with Image.open(io.BytesIO(data)) as image:
        output = real_ocr.image_to_text(image)
    normalized = " ".join(output.split())
    assert normalized, "Tesseract returned no text for the clean synthetic image"
    assert "HELLO" in normalized.upper()
    assert "2083" in normalized
