# bulk_ocr

Bulk OCR of scanned PDFs: walks a directory tree, extracts any existing
PDF text layer with `pdftotext`, and OCRs image-only pages with
Tesseract. Resume-safe, parallel per-page, designed to run unattended
over large archives (e.g. a magazine archive on an external drive).

## Requirements

- Python 3.10+
- poppler (`pdftotext`, `pdftoppm`, `pdfinfo`)
- tesseract

macOS: `brew install poppler tesseract` or `sudo port install poppler tesseract`
Debian/Ubuntu: `sudo apt install poppler-utils tesseract-ocr`

## Usage

```bash
python3 bulk_ocr.py /path/to/pdfs                # top-level PDFs
python3 bulk_ocr.py /path/to/pdfs --recursive   # recurse into subdirs
python3 bulk_ocr.py /path/to/pdfs --out-dir texts --workers 4
python3 bulk_ocr.py /path/to/pdfs --dry-run
```

## Key flags

| Flag | Effect |
|---|---|
| `--recursive` | Walk subdirectories |
| `--out-dir DIR` | Mirror transcripts into DIR instead of next to each PDF |
| `--dpi N` | Rasterisation DPI for OCR (default 300) |
| `--lang CODE` | Tesseract language (default `eng`) |
| `--workers N` | Parallel pages per file (default 4) |
| `--force` | Re-do files that already have a transcript |
| `--no-text-layer` | Skip the pdftotext pass, always OCR |
| `--min-chars N` | Extracted chars below this count as scanned (default 100) |
| `--dry-run` | Report what would be done, write nothing |

## How it works

1. **Text-layer pass** - if `pdftotext` extracts a real text layer
   (born-digital PDFs, or scans that already carry an OCR layer), that
   text is saved and no OCR runs.
2. **OCR pass** - image-only PDFs are rasterised per page at the chosen
   DPI and OCRed with Tesseract; pages run in parallel, files
   sequentially so one huge issue can't swamp memory.

Existing non-empty `.txt` transcripts are skipped, so an interrupted
run resumes where it left off. One unreadable PDF logs an error but
never stops the batch.

## License

[MIT](LICENSE) - Copyright (c) 2026 Andrew Christison
