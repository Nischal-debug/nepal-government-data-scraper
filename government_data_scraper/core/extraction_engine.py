"""Shared document download and extraction engine.

Responsibilities
----------------
* Download attachments with bounded memory (streamed to disk) and SHA-256 hashes.
* Identify file types from magic bytes rather than trusting file extensions.
* Extract embedded PDF text page by page with PyMuPDF.
* Decide per page whether the embedded text is good enough, using conservative
  text-quality thresholds. This prevents a scanned page with only a small
  digital letterhead from being treated as fully readable.
* Render *only* pages that need OCR, at 300 DPI grayscale, and OCR them with
  Tesseract through pytesseract using ``ne+eng``.
* OCR image attachments (JPEG, PNG, GIF, WebP).
* Preserve embedded text and OCR text in separate page fields. No translation,
  summarization, spelling correction or fabricated text is performed.
* Deduplicate identical downloads by URL and identical files by SHA-256.

OCR is accessed through a small backend interface (``verify`` and
``image_to_text``). ``TesseractOCR`` is the only built-in backend; replacing it
later does not require touching PDF/image orchestration.
"""

from __future__ import annotations

import copy
import hashlib
import logging
import os
import posixpath
import re
import shutil
import subprocess
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, Sequence
from urllib.parse import unquote, urlsplit

import pytesseract
from PIL import Image, ImageOps

from core.http_client import HTTPClient

try:  # PyMuPDF >= 1.24 exposes the ``pymupdf`` module name.
    import pymupdf
except ImportError:  # pragma: no cover - compatibility with older PyMuPDF
    import fitz as pymupdf  # type: ignore[no-redef]


LOGGER = logging.getLogger(__name__)

OCR_ENGINE_NAME = "tesseract"
DEFAULT_OCR_LANGUAGE = "ne+eng"
DEFAULT_RENDER_DPI = 300
DEFAULT_OCR_TIMEOUT_SECONDS = 180
DEFAULT_MAX_ATTACHMENT_BYTES = 100 * 1024 * 1024
DEFAULT_MIN_READABLE_WORDS = 20
DEFAULT_MIN_READABLE_WORD_SHARE = 0.6

IMAGE_FILE_TYPES = frozenset({"jpeg", "png", "gif", "webp"})
_REQUIRED_HELP = (
    "Required languages are 'ne' and 'eng'. The official Tesseract Nepali "
    "model is distributed as nep.traineddata; this project uses the configured "
    "language code 'ne', so copy nep.traineddata to ne.traineddata in the "
    "Tesseract tessdata directory, and make sure eng.traineddata is present."
)


# ---------------------------------------------------------------------------
# OCR backend and verification
# ---------------------------------------------------------------------------
@dataclass
class OCRVerification:
    """Result of checking the Tesseract executable and language data."""

    available: bool
    executable: str | None = None
    version: str | None = None
    languages: list[str] = field(default_factory=list)
    required_languages: list[str] = field(default_factory=list)
    missing_languages: list[str] = field(default_factory=list)
    tessdata_dir: str | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def error_summary(self) -> str:
        if self.available:
            return ""
        detail = "; ".join(self.errors) if self.errors else "unknown verification failure"
        return f"Tesseract OCR unavailable: {detail}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "executable": self.executable,
            "version": self.version,
            "languages": list(self.languages),
            "required_languages": list(self.required_languages),
            "missing_languages": list(self.missing_languages),
            "tessdata_dir": self.tessdata_dir,
            "errors": list(self.errors),
        }


class OCRBackend(Protocol):
    """Minimal interface implemented by OCR engines."""

    language: str

    def verify(self) -> OCRVerification: ...

    def image_to_text(self, image: Image.Image) -> str: ...


def _decode_process_output(raw: bytes | None) -> str:
    if not raw:
        return ""
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def resolve_tesseract_executable(explicit: str | None = None) -> tuple[str | None, str | None]:
    """Locate ``tesseract``.

    Priority: explicit argument, ``TESSERACT_CMD`` environment variable,
    ``PATH``, then common Windows/macOS/Linux installation directories.
    Returns ``(path, error)``. An explicit path or environment override that
    does not exist is reported instead of silently falling back.
    """

    override = explicit or os.environ.get("TESSERACT_CMD")
    if override:
        if Path(override).is_file():
            return str(Path(override)), None
        source = "argument" if explicit else "TESSERACT_CMD"
        return None, f"Tesseract executable from {source} was not found at {override}"

    on_path = shutil.which("tesseract")
    if on_path:
        return on_path, None

    candidates: list[Path] = []
    program_files = os.environ.get("ProgramFiles")
    program_files_x86 = os.environ.get("ProgramFiles(x86)")
    local_app_data = os.environ.get("LOCALAPPDATA")
    if program_files:
        candidates.append(Path(program_files) / "Tesseract-OCR" / "tesseract.exe")
    if program_files_x86:
        candidates.append(Path(program_files_x86) / "Tesseract-OCR" / "tesseract.exe")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Tesseract-OCR" / "tesseract.exe")
        candidates.append(Path(local_app_data) / "Tesseract-OCR" / "tesseract.exe")
    candidates.extend(
        [
            Path("/usr/bin/tesseract"),
            Path("/usr/local/bin/tesseract"),
            Path("/opt/homebrew/bin/tesseract"),
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate), None

    return None, (
        "Tesseract executable not found. Install Tesseract OCR (Windows: "
        "UB-Mannheim build), add it to PATH, or set TESSERACT_CMD/--tesseract-cmd."
    )


class OCRBackendError(RuntimeError):
    """Raised when an OCR operation cannot be completed."""


class TesseractOCR:
    """Tesseract OCR backend using pytesseract.

    ``language`` is the Tesseract language expression, e.g. ``ne+eng``.
    Output is returned exactly as produced by Tesseract; no correction or
    normalization is applied.
    """

    def __init__(
        self,
        *,
        language: str = DEFAULT_OCR_LANGUAGE,
        tesseract_cmd: str | None = None,
        timeout: int = DEFAULT_OCR_TIMEOUT_SECONDS,
        psm: int = 3,
    ) -> None:
        self.language = language
        self.tesseract_cmd = tesseract_cmd
        self.timeout = max(1, int(timeout))
        self.psm = int(psm)
        self.executable: str | None = None
        self._verification: OCRVerification | None = None

    @property
    def required_languages(self) -> list[str]:
        return [part.strip() for part in self.language.split("+") if part.strip()]

    @staticmethod
    def _run_command(executable: str, args: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [executable, *args],
            capture_output=True,
            timeout=30,
            check=False,
        )

    def verify(self) -> OCRVerification:
        """Check executable availability, version and required traineddata."""

        required = self.required_languages
        verification = OCRVerification(
            available=False,
            required_languages=required,
            missing_languages=list(required),
        )

        executable, resolution_error = resolve_tesseract_executable(self.tesseract_cmd)
        if not executable:
            verification.errors.append(resolution_error or "Tesseract executable not found.")
            self._verification = verification
            return verification

        verification.executable = executable
        self.executable = executable
        try:
            version_process = self._run_command(executable, ["--version"])
        except (OSError, subprocess.SubprocessError) as exc:
            verification.errors.append(f"Could not run Tesseract executable: {exc}")
            self._verification = verification
            return verification

        version_output = _decode_process_output(
            (version_process.stdout or b"") + b"\n" + (version_process.stderr or b"")
        )
        version_line = next(
            (line.strip() for line in version_output.splitlines() if line.strip()), ""
        )
        if version_process.returncode != 0 or not version_line:
            verification.errors.append(
                "Tesseract --version failed"
                + (f" with exit code {version_process.returncode}" if version_process.returncode else "")
            )
        else:
            verification.version = version_line

        try:
            langs_process = self._run_command(executable, ["--list-langs"])
            langs_output = _decode_process_output(
                (langs_process.stdout or b"") + b"\n" + (langs_process.stderr or b"")
            )
            if langs_process.returncode not in (0, 1):
                verification.errors.append(
                    f"Tesseract --list-langs failed with exit code {langs_process.returncode}"
                )
            else:
                languages: list[str] = []
                for line in langs_output.splitlines():
                    stripped = line.strip()
                    header = re.match(r'List of available languages in "?(.+?)"?\s*\(\d+\):', stripped)
                    if header:
                        verification.tessdata_dir = header.group(1)
                        continue
                    if re.fullmatch(r"[A-Za-z0-9_]+", stripped):
                        languages.append(stripped)
                verification.languages = sorted(set(languages))
        except (OSError, subprocess.SubprocessError) as exc:
            verification.errors.append(f"Could not list Tesseract languages: {exc}")

        verification.missing_languages = [
            language for language in required if language not in verification.languages
        ]
        if verification.missing_languages:
            missing = ", ".join(verification.missing_languages)
            location = (
                f" in {verification.tessdata_dir!r}" if verification.tessdata_dir else ""
            )
            verification.errors.append(
                f"Missing Tesseract traineddata for language(s): {missing}{location}. "
                + _REQUIRED_HELP
            )

        verification.available = not verification.errors and not verification.missing_languages
        self._verification = verification
        if verification.available:
            pytesseract.pytesseract.tesseract_cmd = executable
        return verification

    def image_to_text(self, image: Image.Image) -> str:
        """Run Tesseract on a PIL image and return its raw output."""

        if not self.executable:
            verification = self._verification or self.verify()
            if not verification.available:
                raise OCRBackendError(verification.error_summary)
        assert self.executable is not None
        pytesseract.pytesseract.tesseract_cmd = self.executable
        config = f"--oem 1 --psm {self.psm}"
        try:
            return str(
                pytesseract.image_to_string(
                    image,
                    lang=self.language,
                    config=config,
                    timeout=self.timeout,
                )
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise OCRBackendError(
                f"Tesseract executable not found at {self.executable!r}"
            ) from exc
        except pytesseract.TesseractError as exc:
            raise OCRBackendError(f"Tesseract failed: {exc}") from exc
        except RuntimeError as exc:
            # pytesseract raises RuntimeError when its timeout timer fires.
            raise OCRBackendError(f"Tesseract failed: {exc}") from exc
        except OSError as exc:
            raise OCRBackendError(f"Could not start Tesseract: {exc}") from exc


# ---------------------------------------------------------------------------
# Embedded-text quality assessment
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class TextQualityThresholds:
    """Thresholds used to decide whether a PDF page needs OCR.

    ``min_readable_words`` catches scanned pages whose only embedded text is a
    short digital letterhead (for example, a municipality name and "Notice").
    ``min_readable_word_share`` catches text layers that are mostly broken
    glyphs, replacement characters or private-use codepoints.
    """

    min_readable_words: int = DEFAULT_MIN_READABLE_WORDS
    min_readable_word_share: float = DEFAULT_MIN_READABLE_WORD_SHARE


@dataclass(frozen=True)
class TextAssessment:
    requires_ocr: bool
    reason: str | None
    readable_word_share: float
    readable_word_count: int
    token_count: int


def _is_word_codepoint(character: str) -> bool:
    return character.isalnum() or unicodedata.category(character).startswith("M")


def _is_readable_token(raw_token: str) -> bool:
    """Heuristically decide whether a whitespace token looks like real text."""

    token = raw_token.strip()
    if not token:
        return False

    word_chars = [ch for ch in token if _is_word_codepoint(ch)]
    if not word_chars:
        return False

    # Replacement characters, private-use glyphs, controls, surrogates and
    # unassigned codepoints are strong signals of a broken/scanned text layer.
    for ch in token:
        category = unicodedata.category(ch)
        if ch == "\ufffd" or category in {"Co", "Cc", "Cs", "Cn", "So", "Sk"}:
            return False

    # Long runs of unpronounceable replacement symbols are not natural words.
    if len(token) > 80:
        return False

    non_space = [ch for ch in token if not ch.isspace()]
    if not non_space:
        return False
    word_like = sum(
        1
        for ch in non_space
        if _is_word_codepoint(ch)
        or ch in {"-", "/", ".", ",", ":", ";", "(", ")", "[", "]", "%", "+", "&", "'", "’", "“", "”", "\""}
    )
    if word_like / len(non_space) < 0.7:
        return False

    # Repeated single-character noise such as "aaaaaaaaaaaa" is not text.
    letters_only = "".join(ch for ch in token if _is_word_codepoint(ch))
    if len(letters_only) >= 8 and len(set(letters_only.lower())) == 1:
        return False
    return True


def assess_embedded_text(
    text: str | None,
    thresholds: TextQualityThresholds | None = None,
) -> TextAssessment:
    """Evaluate the quality of embedded PDF text for one page."""

    thresholds = thresholds or TextQualityThresholds()
    raw = (text or "").replace("\x00", " ")
    candidate_tokens = [token for token in raw.split() if any(_is_word_codepoint(ch) for ch in token)]
    readable_tokens = [token for token in candidate_tokens if _is_readable_token(token)]
    token_count = len(candidate_tokens)
    readable_count = len(readable_tokens)
    share = (readable_count / token_count) if token_count else 0.0

    if not raw.strip():
        return TextAssessment(True, "no_embedded_text", 0.0, 0, 0)
    if token_count == 0:
        return TextAssessment(True, "no_embedded_words", 0.0, 0, 0)
    if readable_count < thresholds.min_readable_words and share < thresholds.min_readable_word_share:
        return TextAssessment(True, "low_readable_word_share", share, readable_count, token_count)
    if readable_count < thresholds.min_readable_words:
        return TextAssessment(True, "too_few_readable_words", share, readable_count, token_count)
    if share < thresholds.min_readable_word_share:
        return TextAssessment(True, "low_readable_word_share", share, readable_count, token_count)
    return TextAssessment(False, None, share, readable_count, token_count)


# ---------------------------------------------------------------------------
# Engine data types
# ---------------------------------------------------------------------------
@dataclass
class AttachmentOutcome:
    """One attachment result plus flags describing work actually performed.

    URL/hash cache hits return the cached attachment dict with all flags false
    (except ``downloaded`` when a new URL was downloaded but its hash was
    already processed). The collector uses these flags to keep summary counts
    tied to real work.
    """

    attachment: dict[str, Any]
    downloaded: bool = False
    download_failed: bool = False
    processed: bool = False
    extraction_failed: bool = False
    cache_hit: bool = False


def identify_file_type(header: bytes) -> str:
    """Identify a supported format from its leading bytes."""

    if not header:
        return "unknown"
    if header.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "webp"
    # The PDF header is allowed to begin within the first 1024 bytes.
    if b"%PDF-" in header[:1024]:
        return "pdf"
    return "unknown"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_filename(url: str) -> str:
    try:
        raw_name = posixpath.basename(unquote(urlsplit(url).path))
    except ValueError:
        raw_name = ""
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name).strip("._-")
    if not name:
        name = "attachment"
    stem, dot, extension = name.rpartition(".")
    if dot and extension:
        extension = "." + extension[:12]
        stem = stem[: 80 - len(extension)]
        name = f"{stem}{extension}"
    else:
        name = name[:80]
    return name or "attachment"


def _truncate_error(message: str, limit: int = 1200) -> str:
    message = " ".join(str(message).split())
    return message if len(message) <= limit else message[: limit - 3] + "..."


def _error_text(exc: BaseException) -> str:
    return _truncate_error(f"{type(exc).__name__}: {exc}")


def _make_page(
    page_number: int,
    *,
    text: str = "",
    ocr_text: str | None = None,
    ocr_engine: str | None = None,
    ocr_language: str | None = None,
    ocr_error: str | None = None,
    extraction_method: str = "embedded_text",
    requires_ocr: bool = False,
    ocr_reason: str | None = None,
    readable_word_share: float | None = None,
) -> dict[str, Any]:
    return {
        "page_number": page_number,
        "text": text,
        "ocr_text": ocr_text,
        "ocr_engine": ocr_engine,
        "ocr_language": ocr_language,
        "ocr_error": ocr_error,
        "extraction_method": extraction_method,
        "requires_ocr": requires_ocr,
        "ocr_reason": ocr_reason,
        "readable_word_share": readable_word_share,
    }


def _failure_attachment(
    url: str,
    error: str,
    *,
    file_type: str | None = None,
    file_path: str | None = None,
    file_hash: str | None = None,
    extraction_method: str | None = None,
    requires_ocr: bool | None = None,
    pages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "source_url": url,
        "file_type": file_type,
        "file_path": file_path,
        "file_hash": file_hash,
        "success": False,
        "extraction_method": extraction_method,
        "requires_ocr": requires_ocr,
        "error": _truncate_error(error),
        "pages": pages or [],
    }


# ---------------------------------------------------------------------------
# Extraction engine
# ---------------------------------------------------------------------------
class ExtractionEngine:
    """Download, identify and extract supported attachments.

    One instance should be shared across the pipeline run so that its URL and
    SHA-256 caches prevent duplicate downloads and repeated OCR of identical
    files.
    """

    def __init__(
        self,
        http_client: HTTPClient,
        output_dir: str | os.PathLike[str],
        *,
        ocr_backend: OCRBackend | None = None,
        ocr_language: str = DEFAULT_OCR_LANGUAGE,
        render_dpi: int = DEFAULT_RENDER_DPI,
        ocr_timeout_seconds: int = DEFAULT_OCR_TIMEOUT_SECONDS,
        thresholds: TextQualityThresholds | None = None,
        max_attachment_bytes: int = DEFAULT_MAX_ATTACHMENT_BYTES,
        tesseract_cmd: str | None = None,
    ) -> None:
        self.http = http_client
        self.output_dir = Path(output_dir).resolve()
        self.attachments_dir = self.output_dir / "attachments"
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        self.ocr_language = str(getattr(ocr_backend, "language", ocr_language) or ocr_language)
        self.render_dpi = max(72, int(render_dpi))
        self.thresholds = thresholds or TextQualityThresholds()
        self.max_attachment_bytes = int(max_attachment_bytes)
        self.ocr: OCRBackend = ocr_backend or TesseractOCR(
            language=self.ocr_language,
            tesseract_cmd=tesseract_cmd,
            timeout=ocr_timeout_seconds,
        )
        self.ocr_verification: OCRVerification = self.ocr.verify()
        self._url_cache: dict[str, tuple[dict[str, Any], bool]] = {}
        self._hash_cache: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Attachment orchestration
    # ------------------------------------------------------------------
    def process_attachment(self, url: str) -> AttachmentOutcome:
        """Download, identify and extract one attachment. Never raises.

        Cache semantics:
        * Same URL again: cached result, no work flags.
        * New URL, same SHA-256: downloaded=True, processed=False (reuses pages).
        * Download failure is cached by URL and counted once.
        """

        try:
            scheme = urlsplit(url).scheme.lower() if isinstance(url, str) else ""
        except (TypeError, ValueError):
            scheme = ""
        if scheme not in {"http", "https"}:
            attachment = _failure_attachment(str(url), f"Invalid attachment URL: {url!r}")
            return AttachmentOutcome(attachment, download_failed=True)

        cached = self._url_cache.get(url)
        if cached is not None:
            attachment, _was_download_failure = cached
            return AttachmentOutcome(copy.deepcopy(attachment), cache_hit=True)

        temp_path = self.attachments_dir / f".download-{uuid.uuid4().hex}.part"
        try:
            try:
                self.http.download(url, temp_path, max_bytes=self.max_attachment_bytes)
            except Exception as exc:  # noqa: BLE001 - failures become JSON fields
                attachment = _failure_attachment(url, _error_text(exc))
                self._url_cache[url] = (copy.deepcopy(attachment), True)
                LOGGER.warning("Attachment download failed: %s (%s)", url, attachment["error"])
                return AttachmentOutcome(attachment, download_failed=True)

            try:
                with temp_path.open("rb") as handle:
                    header = handle.read(1024)
                file_type = identify_file_type(header)
                file_hash = _sha256_file(temp_path)
            except Exception as exc:  # noqa: BLE001
                attachment = _failure_attachment(url, f"Could not inspect downloaded file: {_error_text(exc)}")
                self._url_cache[url] = (copy.deepcopy(attachment), True)
                return AttachmentOutcome(attachment, downloaded=True, download_failed=True)

            cached_by_hash = self._hash_cache.get(file_hash)
            if cached_by_hash is not None:
                attachment = copy.deepcopy(cached_by_hash)
                attachment["source_url"] = url
                self._url_cache[url] = (copy.deepcopy(attachment), False)
                LOGGER.debug(
                    "Reusing extraction for duplicate SHA-256 %s (%s)", file_hash[:16], url
                )
                return AttachmentOutcome(attachment, downloaded=True)

            final_path = self.attachments_dir / f"{file_hash[:16]}_{_safe_filename(url)}"
            relative_path = final_path.relative_to(self.output_dir).as_posix()
            try:
                os.replace(temp_path, final_path)
            except OSError as exc:
                attachment = _failure_attachment(
                    url,
                    f"Could not store attachment file: {_error_text(exc)}",
                    file_type=file_type,
                    file_hash=file_hash,
                )
                self._url_cache[url] = (copy.deepcopy(attachment), True)
                return AttachmentOutcome(attachment, downloaded=True, download_failed=True)

            attachment = self._extract_file(
                url=url,
                path=final_path,
                relative_path=relative_path,
                file_hash=file_hash,
                file_type=file_type,
            )
            self._hash_cache[file_hash] = copy.deepcopy(attachment)
            self._url_cache[url] = (copy.deepcopy(attachment), False)
            LOGGER.info(
                "Attachment processed: type=%s success=%s pages=%d %s",
                file_type,
                attachment["success"],
                len(attachment["pages"]),
                url,
            )
            return AttachmentOutcome(
                attachment,
                downloaded=True,
                processed=True,
                extraction_failed=not attachment["success"],
            )
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------
    def _extract_file(
        self,
        *,
        url: str,
        path: Path,
        relative_path: str,
        file_hash: str,
        file_type: str,
    ) -> dict[str, Any]:
        if file_type == "pdf":
            return self._extract_pdf(url, path, relative_path, file_hash)
        if file_type in IMAGE_FILE_TYPES:
            return self._extract_image(url, path, relative_path, file_hash, file_type)
        return _failure_attachment(
            url,
            f"Unsupported or unrecognized attachment format (detected: {file_type})",
            file_type=None if file_type == "unknown" else file_type,
            file_path=relative_path,
            file_hash=file_hash,
        )

    # ------------------------------------------------------------------
    # PDF
    # ------------------------------------------------------------------
    def _render_page_for_ocr(self, page: Any) -> Image.Image:
        pixmap = page.get_pixmap(
            dpi=self.render_dpi,
            colorspace=pymupdf.csGRAY,
            alpha=False,
        )
        try:
            image = Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples)
        finally:
            # Drop the raster buffer before OCR to keep peak RAM low.
            del pixmap
        return image

    def _ocr_page_from_pdf(self, page: Any) -> tuple[str | None, str | None, str | None]:
        """Return ``(ocr_text, ocr_engine, ocr_error)`` for one rendered page."""

        if not self.ocr_verification.available:
            return None, OCR_ENGINE_NAME, self.ocr_verification.error_summary
        image: Image.Image | None = None
        try:
            image = self._render_page_for_ocr(page)
            ocr_text = self.ocr.image_to_text(image)
            return ocr_text, OCR_ENGINE_NAME, None
        except Exception as exc:  # noqa: BLE001 - page-level error field
            return None, OCR_ENGINE_NAME, _error_text(exc)
        finally:
            if image is not None:
                image.close()

    def _extract_pdf(
        self, url: str, path: Path, relative_path: str, file_hash: str
    ) -> dict[str, Any]:
        pages: list[dict[str, Any]] = []
        try:
            with pymupdf.open(str(path)) as document:
                if getattr(document, "needs_pass", False):
                    return _failure_attachment(
                        url,
                        "PDF is password-protected and cannot be extracted without a password",
                        file_type="pdf",
                        file_path=relative_path,
                        file_hash=file_hash,
                    )
                page_count = int(document.page_count)
                if page_count == 0:
                    return _failure_attachment(
                        url,
                        "PDF contains no pages",
                        file_type="pdf",
                        file_path=relative_path,
                        file_hash=file_hash,
                    )

                for index in range(page_count):
                    page_number = index + 1
                    try:
                        page = document.load_page(index)
                        embedded_text = (page.get_text("text") or "").replace("\r\n", "\n").replace("\r", "\n")
                        assessment = assess_embedded_text(embedded_text, self.thresholds)
                        readable_share = round(float(assessment.readable_word_share), 4)

                        if not assessment.requires_ocr:
                            pages.append(
                                _make_page(
                                    page_number,
                                    text=embedded_text,
                                    extraction_method="embedded_text",
                                    requires_ocr=False,
                                    readable_word_share=readable_share,
                                )
                            )
                            continue

                        ocr_text, ocr_engine, ocr_error = self._ocr_page_from_pdf(page)
                        pages.append(
                            _make_page(
                                page_number,
                                text=embedded_text,
                                ocr_text=ocr_text,
                                ocr_engine=ocr_engine,
                                ocr_language=self.ocr_language,
                                ocr_error=ocr_error,
                                extraction_method="ocr",
                                requires_ocr=True,
                                ocr_reason=assessment.reason,
                                readable_word_share=readable_share,
                            )
                        )
                    except Exception as exc:  # noqa: BLE001 - keep other pages
                        pages.append(
                            _make_page(
                                page_number,
                                text="",
                                ocr_text=None,
                                ocr_engine=OCR_ENGINE_NAME,
                                ocr_language=self.ocr_language,
                                ocr_error=_truncate_error(
                                    f"Page extraction failed: {_error_text(exc)}"
                                ),
                                extraction_method="ocr",
                                requires_ocr=True,
                                ocr_reason="page_extraction_error",
                                readable_word_share=0.0,
                            )
                        )
                        LOGGER.warning("PDF page %d failed in %s: %s", page_number, url, exc)

                requires_ocr = any(page["requires_ocr"] for page in pages)
                if requires_ocr and all(page["requires_ocr"] for page in pages):
                    method = "pdf_ocr"
                elif requires_ocr:
                    method = "pdf_mixed"
                else:
                    method = "pdf_embedded_text"
                return {
                    "source_url": url,
                    "file_type": "pdf",
                    "file_path": relative_path,
                    "file_hash": file_hash,
                    "success": True,
                    "extraction_method": method,
                    "requires_ocr": requires_ocr,
                    "error": None,
                    "pages": pages,
                }
        except Exception as exc:  # noqa: BLE001 - corrupted/unsupported PDF
            return _failure_attachment(
                url,
                f"Could not open PDF: {_error_text(exc)}",
                file_type="pdf",
                file_path=relative_path,
                file_hash=file_hash,
                extraction_method=None,
                requires_ocr=None,
                pages=[],
            )

    # ------------------------------------------------------------------
    # Images
    # ------------------------------------------------------------------
    @staticmethod
    def _prepare_pil_for_ocr(source: Image.Image) -> tuple[Image.Image, list[Image.Image]]:
        """Apply only necessary preprocessing: EXIF orientation and alpha flattening."""

        owned: list[Image.Image] = []
        image = ImageOps.exif_transpose(source)
        if image is not source:
            owned.append(image)

        has_transparency = "transparency" in image.info
        if image.mode in {"RGBA", "LA", "PA"} or (
            has_transparency and image.mode in {"P", "RGB", "L"}
        ):
            rgba = image.convert("RGBA")
            if rgba is not image:
                owned.append(rgba)
            flattened = Image.new("RGB", rgba.size, (255, 255, 255))
            flattened.paste(rgba, mask=rgba.getchannel("A"))
            owned.append(flattened)
            return flattened, owned

        if image.mode in {"RGB", "L"}:
            return image, owned

        converted = image.convert("RGB")
        if converted is not image:
            owned.append(converted)
        return converted, owned

    def _extract_image(
        self,
        url: str,
        path: Path,
        relative_path: str,
        file_hash: str,
        file_type: str,
    ) -> dict[str, Any]:
        prepared: Image.Image | None = None
        owned: list[Image.Image] = []
        try:
            try:
                with Image.open(path) as source:
                    # Decode the first frame now so corrupt/truncated images fail
                    # before OCR is attempted. Only the current frame is loaded.
                    source.load()
                    prepared, owned = self._prepare_pil_for_ocr(source)
                    if not self.ocr_verification.available:
                        error = self.ocr_verification.error_summary
                        page = _make_page(
                            1,
                            text="",
                            ocr_text=None,
                            ocr_engine=OCR_ENGINE_NAME,
                            ocr_language=self.ocr_language,
                            ocr_error=error,
                            extraction_method="ocr",
                            requires_ocr=True,
                            ocr_reason="image_attachment",
                            readable_word_share=None,
                        )
                        return _failure_attachment(
                            url,
                            error,
                            file_type=file_type,
                            file_path=relative_path,
                            file_hash=file_hash,
                            extraction_method="image_ocr",
                            requires_ocr=True,
                            pages=[page],
                        )

                    try:
                        ocr_text = self.ocr.image_to_text(prepared)
                    except Exception as exc:  # noqa: BLE001 - OCR failure is data
                        error = _error_text(exc)
                        page = _make_page(
                            1,
                            text="",
                            ocr_text=None,
                            ocr_engine=OCR_ENGINE_NAME,
                            ocr_language=self.ocr_language,
                            ocr_error=error,
                            extraction_method="ocr",
                            requires_ocr=True,
                            ocr_reason="image_attachment",
                            readable_word_share=None,
                        )
                        return _failure_attachment(
                            url,
                            error,
                            file_type=file_type,
                            file_path=relative_path,
                            file_hash=file_hash,
                            extraction_method="image_ocr",
                            requires_ocr=True,
                            pages=[page],
                        )

                    page = _make_page(
                        1,
                        text="",
                        ocr_text=ocr_text,
                        ocr_engine=OCR_ENGINE_NAME,
                        ocr_language=self.ocr_language,
                        ocr_error=None,
                        extraction_method="ocr",
                        requires_ocr=True,
                        ocr_reason="image_attachment",
                        readable_word_share=None,
                    )
                    return {
                        "source_url": url,
                        "file_type": file_type,
                        "file_path": relative_path,
                        "file_hash": file_hash,
                        "success": True,
                        "extraction_method": "image_ocr",
                        "requires_ocr": True,
                        "error": None,
                        "pages": [page],
                    }
            except Exception as exc:  # noqa: BLE001 - corrupt/truncated image
                return _failure_attachment(
                    url,
                    f"Could not decode image: {_error_text(exc)}",
                    file_type=file_type,
                    file_path=relative_path,
                    file_hash=file_hash,
                    extraction_method=None,
                    requires_ocr=True,
                    pages=[],
                )
        finally:
            # Close derived images first, then the prepared image if it was not
            # one of them. The source image is closed by its ``with`` block.
            for image in reversed(owned):
                try:
                    image.close()
                except Exception:  # noqa: BLE001
                    pass
            if prepared is not None and all(prepared is not image for image in owned):
                try:
                    prepared.close()
                except Exception:  # noqa: BLE001
                    pass
