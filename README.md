# Nepal Government Notice Scraper

A working Python scraper for Nepalese government notices and curated
scholarship pages. By default it writes **one plain UTF-8 `.txt` file per
notice** containing the original extracted text (HTML + PDF embedded text +
Tesseract OCR text) for downstream use, plus a plain-text provenance manifest.
Downloaded PDFs/images are processed in a temporary directory and not kept in
default mode. Pass `--write-json` to also save page-level JSON, `run_summary.json`,
`text_manifest.json`, and the downloaded attachments.

The JSON/attachment schema remains available (`--write-json`) and stores notice
metadata, clean HTML text, per-page PDF text, OCR text, and downloaded
attachments.

The live-verified catalog contains **73 sources** in three categories:

| Category | Count | Coverage |
| --- | --- | --- |
| `municipality` | 28 | KMC, LMC, and 26 additional major Nepali municipalities |
| `ministry` | 18 | Reachable federal ministries and the Prime Minister's Office |
| `scholarship` | 27 | National scholarship portals and university scholarship pages in India (7), China (5), Germany (7), and the United States (8) |

Municipalities (`--category municipality`): `kmc`, `lmc`, `pokhara`,
`biratnagar`, `birgunj`, `itahari`, `hetauda`, `butwal`, `ghorahi`,
`dhangadhi`, `nepalgunj`, `dhulikhel`, `banepa`, `tansen`, `damak`,
`birtamod`, `mechinagar`, `kalaiya`, `budhanilkantha`, `tokha`, `chandragiri`,
`kirtipur`, `bhaktapur`, `bidur`, `waling`, `trishuli`, `ilam`, `dhankuta`.

Federal ministries (`--category ministry`): `opmcm`, `mod`, `mofa`, `moest`,
`moald`, `mohp`, `moics`, `tourism`, `moyle`, `mof`, `moic`, `molcfaga`,
`moid`, `moys`, `moud`, `mowcsc`, `moha`, `moljpa`.

Scholarship sources (`--category scholarship`):

- **India:** `in_iccr`, `in_nsp`, `in_iitb`, `in_iitd`, `in_iitm`, `in_du`,
  `in_jnu`
- **China:** `cn_embassy_edu`, `cn_pku`, `cn_tsinghua`, `cn_zju`, `cn_fudan`
- **Germany:** `de_deutschlandstipendium`, `de_tum`, `de_lmu`, `de_heidelberg`,
  `de_rwth`, `de_tu_berlin`, `de_fu_berlin`
- **United States:** `us_fulbright`, `us_embassy_nepal`, `us_harvard`, `us_mit`,
  `us_columbia`, `us_yale`, `us_princeton`, `us_berkeley`

Run `--list-sources` for names, categories, countries, and URLs.

**Scope boundary:** the scraper only collects source information. It does not
translate, summarize, autocorrect, rewrite, or fabricate text. OCR output is
stored exactly as Tesseract returns it.

---

## 1. Project layout

```
government_data_scraper/
├── config/
│   ├── __init__.py
│   └── sources.py              # Registry and per-site settings (add sources here)
├── core/
│   ├── __init__.py
│   ├── http_client.py          # Session reuse, retries, timeouts, streaming downloads
│   ├── html_extractor.py       # Generic HTML text/metadata/attachment extraction
│   ├── extraction_engine.py    # Download/hash cache, PDF text, OCR, image OCR
│   └── text_export.py          # Per-notice plain .txt export + provenance manifest
├── adapters/
│   ├── __init__.py             # NoticeStub / ListingPage / NoticeDetail / adapter factory
│   ├── common.py               # Shared pagination, date labels, selector-driven detail parsing
│   ├── kmc.py                  # Kathmandu Metropolitan City selectors and parsing
│   ├── lmc.py                  # Lalitpur Metropolitan City Ninja Tables parsing
│   ├── cms.py                  # Shared CMS adapter (cities, ministries)
│   ├── html_listing.py         # Configurable HTML/table listing adapter (Kirtipur, MOHA)
│   ├── page.py                 # Configured direct pages (scholarship pages)
│   └── moljpa.py               # Modal-based notice adapter (MOLJPA)
├── capture_notice.py           # One-notice capture: detail page + attachment outcomes
├── main.py                     # CLI, pagination, source loop, page JSON, run summary
├── requirements.txt
└── README.md

tests/                          # pytest suite (synthetic HTML/PDF/images/fakes + real Tesseract check)
requirements.txt                # Bootstrap requirements at project root
output/                         # Created at runtime (ignored by git)
```

The collector, HTTP client, HTML helper, and extraction engine are independent
of any one website. Site-specific knowledge lives in `config/sources.py` and
`adapters/`.

---

## 2. Setup on Windows (tested on Python 3.12, Windows)

### Python packages

From the project root:

```powershell
python -m pip install -r requirements.txt
```

The suite needs `pytest`. Runtime libraries are `requests`, `beautifulsoup4`,
`lxml`, `Pillow`, `PyMuPDF`, and `pytesseract`.

### Tesseract OCR (required for image/scanned-PDF OCR)

1. Install Tesseract 5.x for Windows (the UB-Mannheim build is suitable), or
   extract it portably. The following locations are detected automatically in
   addition to `PATH` and `TESSERACT_CMD`:
   - `C:\Program Files\Tesseract-OCR\tesseract.exe`
   - `C:\Program Files (x86)\Tesseract-OCR\tesseract.exe`
   - `%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe`
   - `%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe`
   - common Linux/macOS locations
2. Override explicitly with `--tesseract-cmd "C:\path\tesseract.exe"` or the
   `TESSERACT_CMD` environment variable.
3. Ensure `eng.traineddata` and Nepali traineddata are installed.
4. **Nepali language code alias:** the official Tesseract model is distributed
   as `nep.traineddata`, while this project requests the language expression
   `ne+eng`. Copy the downloaded `nep.traineddata` to `ne.traineddata` in the
   Tesseract `tessdata` folder:

   ```powershell
   $tess = "C:\Users\<you>\AppData\Local\Programs\Tesseract-OCR\tessdata"
   Copy-Item "$tess\nep.traineddata" "$tess\ne.traineddata"
   & "C:\Users\<you>\AppData\Local\Programs\Tesseract-OCR\tesseract.exe" --list-langs
   ```

   The expected list includes `eng`, `ne`, `nep` (and normally `osd`). While
   running, the scraper verifies the executable, its version, and the required
   languages (`ne`, `eng`), logs the result, and records it in
   `run_summary.json` when `--write-json` is used.
   Missing `ne` is reported clearly instead of silently switching languages.

Verified locally during development: `tesseract v5.4.0.20240606` with
`eng`, `nep`, and `ne` traineddata; `ne+eng` OCR of real downloaded notice
images produced Unicode Devanagari/English text via UTF-8. OCR mistakes remain
source errors from the scan/Tesseract and are **not** corrected.

---

## 3. Usage

Run from the project root:

```powershell
python government_data_scraper/main.py --help
python government_data_scraper/main.py --list-sources
```

Defaults are intentionally bounded: **1 listing page and up to 20 notices per
source**. Running with no filters walks all 73 sources, so use `--category`,
`--country`, or `--source` for routine runs. This avoids accidentally walking
all ~3,600 KMC notices, the 1,105-row LMC archive, or the full notice history
of every ministry.

**Default output is text-only:** each notice becomes one plain `.txt` under
`<output-dir>/<source>/text/` plus a plain-text
`<output-dir>/<source>/text_manifest.txt`. No JSON files or downloaded
attachments are left in the output directory. Use `--write-json` if you also
want the old JSON pages, `run_summary.json`, `text_manifest.json`, and retained
attachment files.

### Common commands

```powershell
# List the catalog with category/country metadata
python government_data_scraper/main.py --list-sources

# Bounded sample of one category: writes one .txt per notice (default)
python government_data_scraper/main.py --category municipality --max-notices 5 --output-dir output/municipalities_sample

# Federal ministries only
python government_data_scraper/main.py --category ministry --max-notices 5 --max-pages 1 --output-dir output/ministries_sample

# Scholarship pages for one country (no attachment downloads/OCR)
python government_data_scraper/main.py --category scholarship --country Germany --no-attachments --output-dir output/germany_scholarships

# Small KMC sample into its own output directory
python government_data_scraper/main.py --source kmc --max-notices 5 --max-pages 1 --output-dir output/kmc_sample

# LMC: one archive page holds all notices; --max-notices still bounds work
python government_data_scraper/main.py --source lmc --max-notices 10 --output-dir output/lmc_sample

# Also keep JSON pages, run_summary.json, text_manifest.json and raw attachments
python government_data_scraper/main.py --source lmc --max-notices 2 --write-json --output-dir output/lmc_json

# Collect HTML notice pages/text only (no attachments or OCR)
python government_data_scraper/main.py --source kmc --max-notices 20 --no-attachments

# Limit attachments per notice (for quick tests)
python government_data_scraper/main.py --source lmc --max-notices 5 --max-attachments 1

# Fail instead of falling back to unverified TLS for sites with bad certificates
python government_data_scraper/main.py --source moljpa --strict-ssl --no-attachments

# Full archive walk (large; run deliberately, preferably with a distinct output dir)
python government_data_scraper/main.py --source lmc --max-notices 0 --max-pages 0 --output-dir output/lmc_full
python government_data_scraper/main.py --source kmc --max-notices 0 --max-pages 0 --output-dir output/kmc_full
```

`--max-pages 0` and `--max-notices 0` mean **unlimited**.

### CLI flags

| Flag | Default | Meaning |
| --- | --- | --- |
| `--source` | all sources | Repeatable: `--source kmc --source lmc` |
| `--category` | all categories | Repeatable: `municipality`, `ministry`, `scholarship` |
| `--country` | all countries | Repeatable: `Nepal`, `India`, `China`, `Germany`, `United States` |
| `--list-sources` | — | Print key, name, category, country, listing URL and exit (respects filters) |
| `--strict-ssl` | off | Disable the per-host unverified-TLS fallback |
| `--output-dir` | `output` | Run output directory |
| `--write-json` | off | Also write page JSON, `run_summary.json`, `text_manifest.json`, and keep downloaded attachments |
| `--max-pages` | `1` | Listing pages per source; `0` = unlimited |
| `--max-notices` | `20` | Notices per source; `0` = unlimited |
| `--max-attachments` | `0` | Attachments per notice; `0` = unlimited |
| `--no-attachments` | off | Skip attachment download/extraction/OCR |
| `--no-text-files` | off | Skip `.txt` files (requires `--write-json`) |
| `--scraped-doc` | off | Also write `scraped-document-v1` JSON per notice (aashraya pipeline schema) |
| `--timeout` | `45` | HTTP read timeout seconds; connect timeout is capped at 10s |
| `--retries` | `3` | Retries after the first attempt |
| `--backoff` | `0.75` | Exponential base delay seconds |
| `--delay` | `0.25` | Minimum spacing between HTTP requests |
| `--max-download-mb` | `100` | Per-attachment size limit |
| `--ocr-lang` | `ne+eng` | Tesseract language expression |
| `--tesseract-cmd` | auto | Explicit Tesseract executable path |
| `--ocr-timeout` | `180` | Seconds allowed per OCR call |
| `--render-dpi` | `300` | PDF page render DPI for OCR |
| `--min-readable-words` | `20` | Embedded-text quality threshold |
| `--min-readable-word-share` | `0.6` | Embedded-text quality threshold |
| `-v`, `--verbose` | off | Debug logging |

Runtime logging goes to stderr in UTF-8. A normal run exits `0` even if some
listings/notices/attachments fail; failures are logged and (with `--write-json`)
recorded in JSON and counted in the summary. Fatal CLI errors exit non-zero.

---

## 4. Output format

### 4.0 Default text-only output

For a run with `--output-dir output`:

```
output/
├── kmc/
│   ├── text/
│   │   └── notice_<hash16>.txt # One plain extracted-text file per notice
│   └── text_manifest.txt       # Plain-text TSV provenance manifest
└── lmc/
    ├── text/
    └── text_manifest.txt
```

- Each `text/notice_<hash16>.txt` is plain UTF-8 text in reading order: the
  notice HTML text, then each attachment page's embedded PDF text and/or
  Tesseract OCR text, separated by blank lines. Nothing is translated,
  summarized, corrected, or AI-rewritten. Failed notices with no extractable
  text still get an empty `.txt` file so every notice has a corresponding file.
- Downloaded PDFs/images are used only in a temporary working directory for text
  extraction and are removed at the end of the run; no `attachments/` folder,
  page JSON, or `run_summary.json` is left behind.
- `<source>/text_manifest.txt` is a header + tab-separated provenance manifest.
  For each notice text file it records: notice URL, final URL, title, published
  date, retrieval timestamp, status, and per-segment `kind`, `source_url`,
  `file_hash`, `page_number`, `extraction_method` (`html_text`,
  `pdf_embedded_text`, `tesseract_ocr`), `ocr_engine`, `ocr_language`,
  `ocr_error`, and exact `start_char`/`end_char` offsets into the `.txt` text.

### 4.1 JSON + attachments mode (`--write-json`)

```
output/
├── run_summary.json
├── kmc/
│   ├── page_001.json           # JSON array of notices from KMC listing page 1
│   ├── text/
│   │   └── notice_<hash16>.txt # One plain extracted-text file per notice
│   └── text_manifest.json      # Maps each .txt to URL/page/method/offsets
├── lmc/
│   ├── page_001.json
│   ├── text/
│   └── text_manifest.json
└── attachments/
    └── <first-16-sha256>_<safe-original-filename>.<ext>
```

- Each `page_NNN.json` is a JSON **array of notice objects** with exactly the
  notice fields below. Use a separate `--output-dir` for separate runs if you
  want independent summaries.
- `<source>/text_manifest.json` records for each `.txt`: notice URL, final
  URL, title, published date, retrieval timestamp, status, and exact
  `start_char`/`end_char` spans for every segment with its source URL,
  attachment path/hash, page number, extraction method, OCR engine/language,
  and any OCR error.
- `notices[].text` in `page_NNN.json` is the HTML notice body only; attachment
  PDF/OCR text lives in `attachments[].pages[]` and is appended into the `.txt`.
- `run_summary.json` lists per-source `text_files` and `text_manifest` paths and
  `settings.text_files_enabled`/`json_files_enabled`.
- Files are UTF-8 (`ensure_ascii=False`), 2-space indented, with raw Devanagari
  and numerals preserved.
- `attachments[].file_path` is relative to the run output directory (POSIX
  separators), so output folders can be moved together.
- `run_summary.json` contains run settings, OCR verification, per-source stats,
  totals, output file names, and error lists.

### 4.2 Scraped-document-v1 mode (`--scraped-doc`)

```
output/
├── run_summary.json            # only with --write-json
├── kmc/
│   ├── text/
│   │   └── notice_<hash16>.txt # only when text files are enabled
│   ├── text_manifest.txt       # only when text files are enabled
│   ├── scraped_documents/
│   │   └── doc_<hash16>.json   # one scraped-document-v1 JSON per notice
│   └── scraped_documents_manifest.json  # lists all scraped documents
└── lmc/
    ├── text/
    ├── text_manifest.txt
    ├── scraped_documents/
    └── scraped_documents_manifest.json
```

Each `scraped_documents/doc_<hash16>.json` follows the `scraped-document-v1`
schema used by the `aashraya` scraper pipeline handoff
(`backend/scraper/handoff.py`, `get_ready_document`):

| Field | Meaning |
| --- | --- |
| `schema_version` | Always `scraped-document-v1` |
| `document_id` | Deterministic UUID5 from the notice URL |
| `document_version_id` | Deterministic UUID5 from `URL\|v1` |
| `source.authority_id` | `None` (no authority registry in this scraper) |
| `source.source_website_id` | Deterministic UUID5 from the source key |
| `source.document_title` | Notice title |
| `source.source_page_url` | Original notice URL |
| `source.direct_document_url` | Final URL after redirects |
| `source.publication_date_raw` | Notice publication date |
| `source.file_type` | Always `mixed` |
| `source.content_sha256` | SHA-256 of the combined document text |
| `source.fetched_at` | Retrieval timestamp |
| `source.archive_storage_key` | `None` (no archive storage) |
| `document_text` | Combined HTML + PDF embedded + Tesseract OCR text |
| `text_sha256` | SHA-256 of `document_text` |
| `extraction_status` | `ready`, `partial`, or `failed` |
| `extractor_version` | `gov-scraper-1.0` |
| `language_detected` | `ne+en` when Devanagari present, else `unknown` |
| `quality_flags` | Sorted flags (e.g. `INSUFFICIENT_SUBSTANTIVE_TEXT`, `MISSING_ASSET`) |
| `assets[]` | Per-attachment: `asset_id`, `source_url`, `sha256`, `page_count`, `status` |

Nothing is translated, summarized, corrected, or AI-rewritten. Tesseract
`ne+eng` OCR is used for scanned attachments; never PaddleOCR.

### 4.1 Notice object

Key order in emitted JSON:

| Field | Type / value |
| --- | --- |
| `source_name` | Registry name, e.g. `"Kathmandu Metropolitan City"` |
| `title` | Clean title, or `""` if none could be extracted |
| `published_date` | ISO 8601 string, or `null` if unavailable. Date-only values stay `YYYY-MM-DD`; timestamps keep available precision/offset. Unparseable source dates are preserved rather than invented |
| `publisher` | Source-specific publisher (KMC department badge); `null` when unavailable (LMC does not expose one) |
| `author` | KMC `Published by` value; LMC site meta author (`admin`); `null` if absent |
| `notice_url` | URL from listing/title link |
| `final_url` | Actual URL after redirects; if the detail GET failed, the attempted `notice_url` |
| `retrieval_timestamp` | UTC capture start, ISO 8601 second precision with `Z` |
| `status` | `"success"` or `"failed"`. Failed means the detail page fetch/parse failed; listing metadata and listing-level attachment URLs are still kept and attachments are still attempted |
| `text` | Clean HTML notice text (empty string if unavailable/failed; never OCR or AI-written) |
| `error` | `null` on success; diagnostic string on detail failure |
| `attachments` | Array of attachment objects (possibly empty) |

### 4.2 Attachment object

| Field | Type / value |
| --- | --- |
| `source_url` | Absolute URL requested |
| `file_type` | Canonical detected type from magic bytes: `pdf`, `jpeg`, `png`, `gif`, `webp`; `null` for failed download/unrecognized format |
| `file_path` | Relative path if downloaded/stored; `null` otherwise |
| `file_hash` | SHA-256 hex digest if file was downloaded; `null` otherwise |
| `success` | `true`/`false`. PDF `success` means the PDF opened and pages were processed; per-page OCR errors are stored in page fields. Image success requires decode + OCR success |
| `extraction_method` | `pdf_embedded_text`, `pdf_ocr`, `pdf_mixed`, `image_ocr`, or `null` on failure |
| `requires_ocr` | `true`/`false` for processed documents; `null` if not determined |
| `error` | `null` or diagnostic string |
| `pages` | Array of page objects (PDF pages in order; one page for an image; empty on failure) |

PDF method meanings:

- `pdf_embedded_text`: every page had acceptable embedded text; OCR was not run.
- `pdf_ocr`: every page required OCR.
- `pdf_mixed`: some pages had acceptable embedded text and others required OCR.
  OCR is rendered/run **only** for the pages that need it.

### 4.3 Page object

| Field | Type / value |
| --- | --- |
| `page_number` | 1-based |
| `text` | Embedded PDF text for this page (empty string on a scanned page/image) |
| `ocr_text` | Raw Tesseract output for this page, or `null` when OCR was not required/not available |
| `ocr_engine` | `"tesseract"` when OCR was attempted/required; `null` for embedded-only pages |
| `ocr_language` | OCR language expression (e.g. `"ne+eng"`) when OCR was required; `null` otherwise |
| `ocr_error` | `null`, or OCR failure/timeout/unavailable message for this page |
| `extraction_method` | `"embedded_text"` or `"ocr"` |
| `requires_ocr` | `true`/`false` |
| `ocr_reason` | Why OCR was required: `no_embedded_text`, `no_embedded_words`, `too_few_readable_words`, `low_readable_word_share`, `image_attachment`, `page_extraction_error`; otherwise `null` |
| `readable_word_share` | 0–1 embedded-text quality metric (rounded to 4 decimals); `null` for image OCR pages |

`text` and `ocr_text` are always separate. For a scanned page with a digital
letterhead, `text` keeps the embedded layer and `ocr_text` keeps the OCR output.
A PDF with some failed OCR pages still returns `success: true` with the failure
recorded in each affected page's `ocr_error`; other pages continue.

### 4.4 Example notice (truncated)

```json
[
  {
    "source_name": "Kathmandu Metropolitan City",
    "title": "Example Notice",
    "published_date": "2026-12-23T20:29:00",
    "publisher": "Social Development Department",
    "author": "Super Admin",
    "notice_url": "https://kathmandu.gov.np/en/notices/example",
    "final_url": "https://kathmandu.gov.np/en/notices/example",
    "retrieval_timestamp": "2026-12-25T10:00:00Z",
    "status": "success",
    "text": "सूचना ...\nEnglish text ...",
    "error": null,
    "attachments": [
      {
        "source_url": "https://files.kathmandu.gov.np/uploads/example.pdf",
        "file_type": "pdf",
        "file_path": "attachments/0123456789abcdef_example.pdf",
        "file_hash": "<64-hex-sha256>",
        "success": true,
        "extraction_method": "pdf_mixed",
        "requires_ocr": true,
        "error": null,
        "pages": [
          {
            "page_number": 1,
            "text": "Embedded digital page text ...",
            "ocr_text": null,
            "ocr_engine": null,
            "ocr_language": null,
            "ocr_error": null,
            "extraction_method": "embedded_text",
            "requires_ocr": false,
            "ocr_reason": null,
            "readable_word_share": 0.985
          },
          {
            "page_number": 2,
            "text": "",
            "ocr_text": "Tesseract raw OCR output ...",
            "ocr_engine": "tesseract",
            "ocr_language": "ne+eng",
            "ocr_error": null,
            "extraction_method": "ocr",
            "requires_ocr": true,
            "ocr_reason": "no_embedded_text",
            "readable_word_share": 0.0
          }
        ]
      }
    ]
  }
]
```

---

## 5. Extraction and reliability behavior

### HTTP

- One `requests.Session` per run reuses TCP/TLS connections.
- Retries (default 3 after first attempt) on timeouts, connection resets,
  chunked-transfer/decoding errors, and HTTP `408/425/429/500/502/503/504`.
- Exponential backoff with `Retry-After` support (bounded); non-retryable
  statuses such as 404 fail immediately.
- TLS certificate verification is enabled by default. If a public source has a
  mismatched or incomplete certificate chain (observed on `moljpa.gov.np` and
  `iccr.gov.in`), only that host is retried without verification after a
  warning for the rest of the run; all other hosts remain verified. Pass
  `--strict-ssl` to turn this fallback off.
- Streamed downloads write directly to `.part` temp files then atomically move
  to their hashed final names. `Content-Length` and actual streamed bytes are
  both checked against `--max-download-mb`; partial files are removed on error.
- File type is identified from magic bytes (PDF header within the first 1024
  bytes; JPEG/PNG/GIF/WebP signatures), not from file extensions.

### Deduplication

- Attachment URLs are cached for the run: repeating a URL does not download it
  again.
- A new URL whose file has an identical SHA-256 is downloaded once, but its
  extraction/OCR result is reused (`attachments_reused_identical_file`).
- Notice URLs are deduplicated per source across listing pages.
- KMC header marquee/ticker links (which repeat notice URLs outside the card
  list) are excluded from listing discovery.

### PDF text quality and OCR

Defaults per page:

1. Extract embedded text with PyMuPDF, page by page.
2. Tokenize whitespace and count readable tokens (Unicode letters, digits,
   combining marks, allowed punctuation).
3. Do **not** OCR if there are at least 20 readable words and at least 60% of
   candidate word tokens are readable, unless OCR is otherwise required.
4. Otherwise OCR that page with Tesseract, keeping embedded and OCR text apart.

This catches scanned pages that have only a short digital letterhead or a
broken text layer. Thresholds are configurable with
`--min-readable-words`, `--min-readable-word-share`, `--ocr-lang`.

Only pages requiring OCR are rendered (default 300 DPI grayscale) with PyMuPDF
and passed to Tesseract through `pytesseract` (`--oem 1 --psm 3`). Each OCR
call has its own timeout. Rendering buffers are released after each page.

### Images

- First frame of JPEG, PNG, GIF, WebP; EXIF orientation is applied.
- Transparency is flattened onto white; other modes are converted to RGB.
- OCR text is stored in the single page's `ocr_text`; `text` is `""` and
  `ocr_reason` is `"image_attachment"`.

### Tesseract unavailable / OCR failure

- The engine always verifies Tesseract at startup and records the result in
  `run_summary.json`.
- If unavailable, HTML/embedded PDF extraction continues. OCR pages/images get
  `ocr_error`; image attachments fail with `success: false`; scanned PDFs keep
  page-level errors while still returning their embedded page text.
- OCR failure never aborts the notice or the run.

### Source-specific notes

**KMC (Kathmandu Metropolitan City)**

- Next.js server-rendered listing, 20 cards per page, pagination `?page=N`;
  total pages read from the RSC payload (`totalPages: 180` observed).
- Card link, date, and department badge are read from each card; the animated
  header ticker is ignored.
- Detail title from `article header h1`; `Published :` and `Published by :`
  from the article header; body from `div[aria-label="Notice content"]`
  (`div.prose`); attachments from `div[aria-label="Attachments"]` plus inline
  content links/images.
- KMC's source date/time is local without an offset (`23 December 2026, 08:29
  PM`). The scraper emits `2026-12-23T20:29:00` without inventing a timezone.
- `publisher` is the department badge (e.g. `Social Development Department`);
  `author` is the `Published by` value (e.g. `Super Admin`).

**LMC (Lalitpur Metropolitan City)**

- One server-rendered Ninja Tables table contains the whole archive (1,105 rows
  observed, no pagination). `--max-notices` still limits how many are fetched
  and processed.
- Columns: `S.N. | Notice Table | Category | Published | View file | View
  Image | View Post`. The title cell link is canonical; `View Post` is only a
  fallback. Empty `View Post` cells (211 rows observed) do not mean the notice
  is skipped.
- Direct file/image links from the listing are kept even when the detail page
  fails or is missing. Unsupported formats (for example a stray `.docx`) are
  ignored by extension filtering.
- Detail content is scoped to `#main-content` (the site header has unrelated
  `h1` elements). `article:published_time` (UTC ISO offset) is preferred over
  the listing date-only value; `author` comes from site meta (`admin`);
  `publisher` is `null` when no explicit publisher exists.
- If the listing already supplies a notice image, resized WordPress content
  variants of that image are filtered out to avoid redundant downloads/OCR;
  content PDFs and images not already supplied are still collected.
- Notice pages often include EAEL/data-table markup, dates in Bikram Sambat,
  and download links. Source text is preserved as-is, including ZWJ and
  Devanagari digits.

**Shared CMS sources (19 municipalities and 16 ministries)**

- These sites share markup: cards `div.grid__card`, title
  `h3.card__title a`, date `.meta.post__date`, and links `/content/<id>/<slug>/`.
  Listing pagination is `?page=N`.
- Detail pages use `h1.news__title` for the title, `.details__desc` for the
  body, `.post__meta .meta.date` (Bikram Sambat creation/update labels) for
  dates, and `.detail-secondary-pdfs__download` plus inline body links/images
  for attachments.
- Source-specific overrides (for example selecting a ministry's notice
  category or removing a duplicate date label) live in `SourceConfig.settings`
  rather than in code.
- **Kirtipur Municipality** uses the generic `html` adapter with configured
  selectors (`h2` listing title, `.fw-text-muted` date, `article.fw-editor`
  body, `article.col-span-12 > figure a[href]` attachments). Google Drive links
  are ignored because they are not supported attachment file types.
- **Ministry of Home Affairs (MOHA)** uses a table listing
  (`table tr`, links matching `/post/<slug>`, `h6` title, first-cell date).
  Livewire pagination is detected from `wire:click="gotoPage(N, 'page')"`
  controls. Detail parsing uses `.page_content`.
- **Ministry of Law, Justice and Parliamentary Affairs (MOLJPA)** renders
  notices as cards that open Bootstrap modals. The source appends modal markup
  after `</html>`, so this adapter parses with Python's `html.parser` and builds
  notice URLs as `/notice#notice-modal-N`. Attachments may be PDF/Word links or
  `window.open(...)` handlers; unsupported Word files are skipped.

**Scholarship and university pages (`page` adapter)**

- Each configured entry URL is one notice record; the page itself is the detail
  page, fetched and parsed with the same schema and attachment pipeline as
  government notices. There is no generated/summarized scholarship metadata.
- `SourceConfig.settings["entries"]` holds 1–2 verified URLs per organization
  (for example a scholarship overview and an application/funding page).
- Content and attachment selectors are tailored per site through config where
  the default extractor would include site navigation or miss PDFs.
- Several international sites are unreachable from the test environment or
  block automated access (see Known limitations); only live-verified,
  content-bearing URLs are kept in the registry.

---

## 6. `run_summary.json` counts

Numeric keys appear under each source and aggregated under `totals`:

| Key | Meaning |
| --- | --- |
| `listing_pages_fetched` / `listing_pages_failed` | Listing requests that produced a page vs. failed |
| `notices_discovered` | Stubs found on fetched listing pages |
| `notices_selected` | Stubs actually queued for detail capture after dedupe/limits |
| `notices_skipped_duplicate` | Repeated notice URL skipped |
| `notices_skipped_limit` | Stubs skipped due to `--max-notices` |
| `notices_processed` / `notices_succeeded` / `notices_failed` | Detail capture outcomes |
| `attachments_referenced` | Attachment objects included in notice JSON |
| `attachments_skipped_limit` | Attachments omitted by `--max-attachments` |
| `attachments_downloaded` | Successful HTTP downloads for new URLs (includes identical-hash reuse) |
| `attachments_fetch_failed` | Unique URLs failing download or file inspection/storage |
| `attachments_cache_hits` | Repeated attachment URLs reused from the URL cache |
| `attachments_reused_identical_file` | New URL downloaded but extraction reused by SHA-256 |
| `attachments_processed` | Unique files dispatched to PDF/image extraction (including extraction failures) |
| `attachments_extraction_failed` | Processed attachments whose `success` is `false` |
| `attachment_pages_total` | Page objects processed in this run's extraction work |
| `attachment_pages_embedded_text` / `attachment_pages_ocr` | Page split by `requires_ocr` |
| `attachment_pages_ocr_failed` | OCR-required pages with non-null `ocr_error` |

`errors` at the top level aggregates OCR verification problems, per-source
errors (prefixed with source key), and unexpected source-level failures.
Per-source errors remain in `sources[].errors`.

---

## 7. Tests

```powershell
python -m pytest -q
```

The suite uses synthetic HTML, generated PDFs/images, fake HTTP sessions, and
a deterministic fake OCR backend, so normal unit tests need no network and do
not depend on OCR accuracy. Included coverage:

- **HTTP client:** session reuse, UTF-8 decoding with misleading headers/BOMs,
  retries on connection errors/503/429 with `Retry-After`, non-retryable 404,
  exhaustion diagnostics, streaming downloads, partial-file cleanup, size
  limits, chunked read interruption.
- **HTML extraction:** Unicode/ZWJ cleanup, script/style/exclusion skipping,
  title priority, date formats/fallbacks/unparseable preservation, author and
  publisher meta, URL resolution, attachment link filtering/deduplication.
- **Adapters:** KMC cards/ticker exclusion/pagination/RSC page count/detail
  metadata/attachments; LMC table columns, title-vs-post URL fallback,
  unsupported file filtering, listing-only rows, detail scoping, content image
  variant filtering, date/author fallbacks.
- **Extraction engine:** magic-byte identification, embedded-text quality
  reasons, embedded-only PDFs (no OCR), scanned PDFs (OCR all pages), PDFs
  with digital letterheads, mixed PDFs (OCR only needed pages), page-level OCR
  failure continuation, unavailable OCR, corrupt/encrypted PDFs, Unicode PDF
  extraction, image OCR for PNG/JPEG/GIF/WebP, image failures, corrupt images,
  unsupported files, failed downloads, URL/hash deduplication.
- **Capture and end-to-end:** exact key order/schema, detail-failure behavior
  with listing attachments, parse failures, attachment limits/no-attachment
  mode, UTF-8 non-escaped JSON serialization, `main()` end-to-end with fake
  network/OCR, source listing failure continuation, CLI source listing.
- **Per-notice `.txt` export:** combined HTML + PDF embedded + Tesseract OCR
  text ordering, empty text for notices without text, UTF-8/LF output, stable
  hashed filenames, exact manifest character offsets and provenance fields,
  end-to-end `.txt`/`text_manifest.json` generation, and `--no-text-files`.
- **Expanded catalog adapters:** shared CMS listing/detail/pagination,
  Kirtipur HTML listing/detail, MOHA table listing/Livewire pagination/detail,
  direct configured pages (dedupe, fallback titles, selector overrides),
  MOLJPA modal parsing with markup after `</html>`, adapter factory creation,
  catalog counts/categories/countries, and CLI category/country/list filtering.
- **TLS fallback:** SSL error switches only the failing host to unverified TLS,
  remembers it for that host, keeps verification for other hosts, and can be
  disabled with `verify_ssl=False`/`allow_insecure_tls_fallback=False` or
  `--strict-ssl`.
- **OCR backend:** executable detection overrides, version/language
  verification, missing `ne` detection with `nep` present, missing executable,
  command config/timeout forwarding, wrapped errors.
- **Real Tesseract integration (optional):** verifies the installed executable
  and languages, and runs OCR on a clean synthetic `HELLO 2083` image. Skipped
  automatically if Tesseract/languages are absent.

### Validation performed during development

- Full test suite passed locally on Windows/Python 3.12.5 (92 tests at the
  time of writing; the real-Tesseract tests ran, not skipped).
- Live LMC smoke run with `.txt` export (`--max-notices 1 --max-attachments 2`):
  1/1 notice succeeded; the generated `.txt` combined the HTML notice text
  with Tesseract `ne+eng` OCR text from the attached JPEG, and
  `text_manifest.json` recorded the exact offsets, URL, page number, engine,
  and retrieval timestamp.
- Live bounded KMC run (`--max-notices 2`): 2/2 notices succeeded; 1 PDF with 2
  embedded-text pages (no OCR) and 1 JPEG OCR page; 0 failures.
- Live bounded LMC run (`--max-notices 5 --max-pages 1`): 5/5 notices, 6
  attachments (2 embedded-text PDFs, 4 OCR images), 0 download/OCR failures;
  listing discovery saw 1,105 rows.
- Expanded-catalog live probe: all 33 configured scholarship page entries
  succeeded (title, text, and where present attachments); all 20 new
  municipalities returned listing cards and detail pages. Representative CMS,
  Kirtipur, MOHA, MOLJPA, and ICCR sources also passed a bounded CLI smoke run
  (`--max-notices 1 --no-attachments`: 5/5 succeeded, 0 failed), including the
  per-host TLS fallback on `moljpa.gov.np` and `iccr.gov.in`.
- Some Nepali government hosts intermittently return HTTP 500/503 for both
  home and category URLs; fresh requests and retries then return normal pages
  with cards (observed for `opmcm`, `mofa`, `moest`, `moald`, `mohp`,
  `tourism`, `moid`, `moud`, `mof`, and `moys`). These are server-side
  transient failures; use `--retries`/`--delay` or rerun the source.
- **OCR accuracy:** no accuracy percentage is claimed. Real LMC/KMC scans
  produced mixed-quality OCR (some lines readable, some garbled/misrecognized),
  which is why raw OCR is stored separately and not corrected. Accuracy should
  be evaluated on a labelled sample for each document type before relying on
  OCR text for automated decisions.

---

## 8. Adding another source

For another site using existing markup, just add a `SourceConfig` to
`config/sources.py` (key, name, URLs, `category`/`country`, adapter name, and
`settings` selectors) — no new code is required. The `cms` adapter covers the
shared municipal/ministry CMS; `html` covers configurable listing/table pages;
`page` covers directly configured entries; `moljpa` covers modal notices.

For a new markup family:

1. Add a `SourceConfig` to `SOURCES` in `config/sources.py` with key, names,
   URLs, category/country, adapter name, and site settings/selectors.
2. Implement `adapters/<name>.py` with `discover_notices(page)` and
   `parse_notice(html, url, stub)` returning the shared dataclasses from
   `adapters/__init__.py`.
3. Register the adapter name in `adapters.create_adapter`.
4. Add synthetic adapter tests. The HTTP client, HTML helper, extraction
   engine, capture function, CLI, output schemas, and summary require no
   source-specific changes.

---

## 9. Known limitations

- This is an HTML scraper for the current server-rendered sites. Major markup
  changes may require selector/config updates; failures are recorded instead
  of crashing a whole run.
- Several Nepali government hosts intermittently return HTTP 500/503 under
  repeated requests (see the transient-failure note in section 7). The
  catalog keeps only sites verified to return content; a failed source in one
  run should be retried before being treated as removed.
- The following candidate sites were probed and excluded because they were
  unreachable or blocked at verification time: Nepali municipality sites for
  Bharatpur, Dharan, Janakpur, Bhaktapur, Mithimi, Jitpur Simara, and
  Mundhulikhel; ministry sites `moewri.gov.np`, `mows.gov.np`, `mofe.gov.np`,
  and `mofaga.gov.np`. Scholarship candidates excluded: `csc.edu.cn` /
  `campuschina.org` / `studyinchina.csc.edu.cn` (HTTP 412 WAF),
  `www.studyinchina.edu.cn` (TLS error), DAAD (`daad.de`, `daad.in` timeouts),
  Stanford financial-aid pages (timeouts), and `princeton.edu` main site
  (Cloudflare 403; `admission.princeton.edu` works and is used instead).
- KMC dates are naive source-local timestamps; no timezone is guessed. Some
  sites' date labels may be Bikram Sambat and are preserved rather than
  converted.
- LMC publishes no explicit publisher field, so `publisher` is `null`; `admin`
  is recorded only as `author`.
- Scanned PDFs/images rely on Tesseract. Rotated, skewed, blurred, handwritten,
  or low-resolution scans can produce incorrect OCR; no PaddleOCR fallback,
  image deskewing, or text correction is applied (per requirements).
- Animated GIF/WebP files are OCR'd from their first frame only.
- OCR is sequential and CPU-bound; 300 DPI rendering plus OCR on large scanned
  PDFs is intentionally bounded by `--max-notices`, `--max-pages`,
  `--max-attachments`, `--max-download-mb`, and `--ocr-timeout`.
