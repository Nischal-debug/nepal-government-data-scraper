"""Synthetic fixtures shared by tests (no network, no real OCR required)."""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageFont

try:  # PyMuPDF >= 1.24 exposes ``pymupdf``; older versions only ``fitz``.
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore[no-redef]


FONT_CANDIDATES = [
    os.environ.get("DEVANAGARI_FONT", ""),
    r"C:\Windows\Fonts\mangal.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
    "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
    "/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc",
]


def devanagari_font_path() -> str | None:
    for candidate in FONT_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def make_image_bytes(
    *,
    fmt: str = "PNG",
    size: tuple[int, int] = (900, 320),
    mode: str = "RGB",
    color: str | tuple[int, ...] = "white",
    text: str | None = None,
    font_size: int = 36,
) -> bytes:
    """Create a small deterministic image in memory."""

    if mode == "P":
        image = Image.new("RGB", size, color if not isinstance(color, int) else "white").convert("P")
    else:
        image = Image.new(mode, size, color)
    if text:
        draw = ImageDraw.Draw(image)
        fill = "black" if mode in {"RGB", "L", "P"} else (0, 0, 0, 255)
        font = ImageFont.load_default()
        if font_size > 16:
            font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", font_size) if Path(
                r"C:\Windows\Fonts\arial.ttf"
            ).is_file() else font
        draw.text((30, 40), text, fill=fill, font=font)
    buffer = io.BytesIO()
    save_kwargs: dict[str, object] = {}
    if fmt.upper() in {"JPEG", "JPG"}:
        if mode not in {"RGB", "L"}:
            image = image.convert("RGB")
        save_kwargs["quality"] = 90
    image.save(buffer, format=fmt, **save_kwargs)
    image.close()
    return buffer.getvalue()


def make_pdf_bytes(pages: Iterable[dict[str, object]]) -> bytes:
    """Create a PDF.

    Each page spec may contain:
    ``text`` (embedded text), ``fontfile`` (needed for Devanagari), and
    ``image`` (bytes inserted as an embedded image).
    """

    document = pymupdf.open()
    try:
        for spec in pages:
            page = document.new_page(width=595, height=842)
            image_bytes = spec.get("image")
            if image_bytes:
                page.insert_image(pymupdf.Rect(40, 330, 555, 800), stream=bytes(image_bytes))
            text = spec.get("text")
            if text:
                fontfile = spec.get("fontfile")
                fontname = "helv"
                kwargs: dict[str, object] = {}
                if fontfile:
                    fontname = "testdeva"
                    kwargs = {"fontname": fontname, "fontfile": str(fontfile)}
                else:
                    kwargs = {"fontname": fontname}
                result = page.insert_textbox(
                    pymupdf.Rect(40, 40, 555, 310),
                    str(text),
                    fontsize=float(spec.get("fontsize", 13)),
                    **kwargs,
                )
                if result < 0:
                    raise RuntimeError("Synthetic PDF text did not fit on the test page")
        return document.tobytes()
    finally:
        document.close()


def make_encrypted_pdf_bytes() -> bytes:
    document = pymupdf.open()
    try:
        page = document.new_page()
        page.insert_text((50, 72), "Secret embedded notice text")
        return document.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="owner-password",
            user_pw="user-password",
        )
    finally:
        document.close()


GOOD_EMBEDDED_TEXT = (
    "Kathmandu Metropolitan City publishes this public notice for all residents. "
    "Applications are invited from eligible candidates within fifteen days of "
    "publication. Please read the complete notice carefully and submit every "
    "required document to the responsible office before the final deadline. "
    "This synthetic paragraph contains enough readable words to avoid OCR."
)

UNICODE_EMBEDDED_TEXT = (
    "काठमाडौं महानगरपालिका सार्वजनिक सूचना प्रकाशन गर्दछ। "
    "योग्य उम्मेदवारहरूबाट आवेदन आमन्त्रण गरिन्छ। "
    "आवश्यक कागजातहरू तोकिएको कार्यालयमा बुझाउनुहोला। "
    "थप विस्तृत जानकारीका लागि सूचना पूरा ध्यानपूर्वक पढ्नुहोस्। "
    "यो परीक्षण पाठमा ओसीआर आवश्यक पर्दैन। "
    "सूचना नम्बर २०८३।"
)

UNICODE_OCR_TEXT = (
    "काठमाडौं महानगरपालिका — सूचना २०८३\n"
    "सामाजिक सुरक्षा भत्ता / Social Security Allowance: Rs. 5,000\n"
    "पुस १०, २०८३"
)


class FakeOCR:
    """Deterministic OCR backend for unit and end-to-end tests."""

    def __init__(
        self,
        *args,
        language: str = "ne+eng",
        outputs: str | list[str] | None = None,
        errors: BaseException | list[BaseException | None] | None = None,
        available: bool = True,
        **kwargs,
    ) -> None:
        # ``*args/**kwargs`` let this class replace ``TesseractOCR`` in main()
        # tests, where the engine passes tesseract_cmd/timeout keyword args.
        self.language = language
        self.outputs = outputs if outputs is not None else "OCR OUTPUT"
        self.errors = errors
        self.available = available
        self.calls = 0
        self.image_sizes: list[tuple[int, int]] = []

    def verify(self):
        from core.extraction_engine import OCRVerification

        required = [part for part in self.language.split("+") if part]
        if self.available:
            return OCRVerification(
                available=True,
                executable="fake-tesseract",
                version="tesseract fake 5.0",
                languages=["eng", *required],
                required_languages=required,
                missing_languages=[],
                tessdata_dir="fake-tessdata",
                errors=[],
            )
        return OCRVerification(
            available=False,
            executable=None,
            version=None,
            languages=[],
            required_languages=required,
            missing_languages=list(required),
            tessdata_dir=None,
            errors=["Tesseract OCR unavailable: synthetic failure"],
        )

    def image_to_text(self, image: Image.Image) -> str:
        from core.extraction_engine import OCRBackendError

        self.calls += 1
        self.image_sizes.append(image.size)
        if not self.available:
            raise OCRBackendError("Tesseract OCR unavailable: synthetic failure")
        error = None
        if isinstance(self.errors, list):
            index = self.calls - 1
            error = self.errors[index] if index < len(self.errors) else None
        else:
            error = self.errors
        if error is not None:
            raise error
        if isinstance(self.outputs, list):
            index = min(self.calls - 1, len(self.outputs) - 1)
            return self.outputs[index]
        return self.outputs
