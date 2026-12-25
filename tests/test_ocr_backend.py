from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PIL import Image

import pytesseract

from core.extraction_engine import (
    OCRBackendError,
    TesseractOCR,
    resolve_tesseract_executable,
)
from tests.helpers import UNICODE_OCR_TEXT, make_image_bytes


def _dummy_exe(tmp_path: Path) -> Path:
    path = tmp_path / "tesseract.exe"
    path.write_bytes(b"fake executable")
    return path


def _patch_commands(monkeypatch, *, version=b"tesseract v5.4.0\n leptonica-1.84.1", langs=b"", returncode=0):
    calls = []

    def fake_run(executable, args):
        calls.append((executable, list(args)))
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, returncode, version, b"")
        if args == ["--list-langs"]:
            return subprocess.CompletedProcess(args, returncode, langs, b"")
        raise AssertionError(f"Unexpected command: {args}")

    monkeypatch.setattr(TesseractOCR, "_run_command", staticmethod(fake_run))
    return calls


def test_resolve_tesseract_explicit_override_and_env(tmp_path, monkeypatch):
    dummy = _dummy_exe(tmp_path)
    path, error = resolve_tesseract_executable(str(dummy))
    assert path == str(dummy) and error is None

    missing = tmp_path / "missing-tesseract.exe"
    path, error = resolve_tesseract_executable(str(missing))
    assert path is None
    assert error and "argument" in error and str(missing) in error

    monkeypatch.setenv("TESSERACT_CMD", str(dummy))
    path, error = resolve_tesseract_executable(None)
    assert path == str(dummy) and error is None

    monkeypatch.setenv("TESSERACT_CMD", str(missing))
    path, error = resolve_tesseract_executable(None)
    assert path is None
    assert error and "TESSERACT_CMD" in error


def test_verify_success_reports_version_languages_and_sets_pytesseract_cmd(tmp_path, monkeypatch):
    dummy = _dummy_exe(tmp_path)
    calls = _patch_commands(
        monkeypatch,
        langs=b'List of available languages in "C:/fake/tessdata/" (3):\neng\nne\nosd\n',
    )
    ocr = TesseractOCR(tesseract_cmd=str(dummy))

    verification = ocr.verify()

    assert verification.available is True
    assert verification.executable == str(dummy)
    assert verification.version == "tesseract v5.4.0"
    assert verification.languages == ["eng", "ne", "osd"]
    assert verification.required_languages == ["ne", "eng"]
    assert verification.missing_languages == []
    assert verification.tessdata_dir == "C:/fake/tessdata/"
    assert verification.errors == []
    assert ocr.executable == str(dummy)
    assert pytesseract.pytesseract.tesseract_cmd == str(dummy)
    assert [args for _, args in calls] == [["--version"], ["--list-langs"]]


def test_verify_detects_missing_ne_alias_even_when_nep_exists(tmp_path, monkeypatch):
    dummy = _dummy_exe(tmp_path)
    _patch_commands(
        monkeypatch,
        langs=b'List of available languages in "C:/fake/tessdata/" (2):\neng\nnep\n',
    )
    ocr = TesseractOCR(tesseract_cmd=str(dummy))

    verification = ocr.verify()

    assert verification.available is False
    assert verification.languages == ["eng", "nep"]
    assert verification.missing_languages == ["ne"]
    assert "ne" in verification.errors[-1]
    assert "nep.traineddata" in verification.errors[-1]
    assert "ne.traineddata" in verification.errors[-1]
    assert "Tesseract OCR unavailable" in verification.error_summary
    assert verification.to_dict()["available"] is False


def test_verify_reports_missing_executable(tmp_path, monkeypatch):
    missing = tmp_path / "nope" / "tesseract.exe"
    monkeypatch.setattr(
        TesseractOCR,
        "_run_command",
        staticmethod(lambda *args: (_ for _ in ()).throw(AssertionError("must not run"))),
    )
    ocr = TesseractOCR(tesseract_cmd=str(missing), language="ne+eng")
    verification = ocr.verify()
    assert verification.available is False
    assert verification.executable is None
    assert "not found" in verification.errors[0]
    assert verification.missing_languages == ["ne", "eng"]


def test_verify_reports_version_failure_but_still_checks_languages(tmp_path, monkeypatch):
    dummy = _dummy_exe(tmp_path)
    _patch_commands(
        monkeypatch,
        version=b"",
        langs=b"List of available languages (2):\neng\nne\n",
        returncode=1,
    )
    verification = TesseractOCR(tesseract_cmd=str(dummy)).verify()
    assert verification.available is False
    assert verification.version is None
    assert verification.languages == ["eng", "ne"]
    assert any("--version failed" in error for error in verification.errors)


def test_image_to_text_passes_language_config_timeout_and_preserves_output(tmp_path, monkeypatch):
    dummy = _dummy_exe(tmp_path)
    _patch_commands(
        monkeypatch,
        langs=b"List of available languages (2):\neng\nne\n",
    )
    ocr = TesseractOCR(tesseract_cmd=str(dummy), language="ne+eng", timeout=77, psm=6)
    assert ocr.verify().available is True

    captured = {}

    def fake_image_to_string(image, lang, config, timeout):
        captured.update(
            {"size": image.size, "lang": lang, "config": config, "timeout": timeout}
        )
        return UNICODE_OCR_TEXT

    monkeypatch.setattr(pytesseract, "image_to_string", fake_image_to_string)
    with Image.open(__import__("io").BytesIO(make_image_bytes(fmt="PNG"))) as image:
        output = ocr.image_to_text(image)

    assert output == UNICODE_OCR_TEXT
    assert captured["lang"] == "ne+eng"
    assert captured["config"] == "--oem 1 --psm 6"
    assert captured["timeout"] == 77
    assert captured["size"] == (900, 320)


def test_image_to_text_wraps_pytesseract_failures_and_refuses_when_unavailable(
    tmp_path, monkeypatch
):
    dummy = _dummy_exe(tmp_path)
    _patch_commands(monkeypatch, langs=b"List of available languages (1):\neng\n")
    ocr = TesseractOCR(tesseract_cmd=str(dummy))
    image = Image.new("RGB", (20, 20), "white")
    monkeypatch.setattr(
        pytesseract,
        "image_to_string",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not run")),
    )
    with pytest.raises(OCRBackendError) as excinfo:
        ocr.image_to_text(image)
    assert "Tesseract OCR unavailable" in str(excinfo.value)

    _patch_commands(monkeypatch, langs=b"List of available languages (2):\neng\nne\n")
    available_ocr = TesseractOCR(tesseract_cmd=str(dummy))
    assert available_ocr.verify().available is True
    for exception, expected in [
        (RuntimeError("Tesseract process timeout"), "Tesseract failed"),
        (pytesseract.TesseractNotFoundError(), "not found"),
        (pytesseract.TesseractError(1, "bad image"), "Tesseract failed"),
    ]:
        monkeypatch.setattr(
            pytesseract,
            "image_to_string",
            lambda *args, _exc=exception, **kwargs: (_ for _ in ()).throw(_exc),
        )
        with pytest.raises(OCRBackendError) as excinfo:
            available_ocr.image_to_text(image)
        assert expected in str(excinfo.value)
