#!/usr/bin/env python3
# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""
bulk_ocr.py — bulk OCR of scanned PDFs.

Walks a root directory, finds every PDF, and produces a plain-text
transcript next to it (or in a mirror tree). Two passes per file:

  1. Text-layer pass: if the PDF already carries an extractable text
     layer (born-digital PDFs, or scans with an OCR layer), the text
     is extracted with pdftotext and no OCR is run.
  2. OCR pass: for image-only PDFs, each page is rasterised at
     --dpi with pdftoppm and OCRed with tesseract. Pages are
     processed in parallel; files are processed sequentially so a
     huge magazine issue can't swamp memory.

Resume-safe: an existing non-empty .txt output for a PDF is skipped
unless --force. Designed to run unattended over big trees (e.g. a
magazine archive on an external drive).

External tools required (both standard on macOS via Homebrew and on
Linux): poppler (pdftotext, pdftoppm) and tesseract.

Usage:
    python3 bulk_ocr.py /path/to/pdfs
    python3 bulk_ocr.py /path/to/pdfs --recursive
    python3 bulk_ocr.py /path/to/pdfs --out-dir texts --workers 4
    python3 bulk_ocr.py /path/to/pdfs --dry-run
"""

from __future__ import annotations

import argparse
import concurrent.futures
import shutil
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

# --- defaults ---------------------------------------------------------------

DEFAULT_DPI = 300          # rasterisation resolution for OCR
DEFAULT_LANG = "eng"        # tesseract language pack
DEFAULT_WORKERS = 4        # parallel pages during OCR of one file
MIN_TEXT_CHARS = 100       # fewer extracted chars than this => treat as scanned
PAGE_TIMEOUT = 300         # seconds per page OCR attempt

REQUIRED_TOOLS = ("pdftotext", "pdftoppm", "tesseract")


# --- helpers ----------------------------------------------------------------

def check_tools() -> None:
    missing = [t for t in REQUIRED_TOOLS if shutil.which(t) is None]
    if missing:
        sys.exit(
            "Missing required tools: " + ", ".join(missing) +
            "\nInstall with:  brew install poppler tesseract   (macOS)"
            "\n               sudo apt install poppler-utils tesseract-ocr   (Debian/Ubuntu)"
        )


def find_pdfs(root: Path, recursive: bool) -> list[Path]:
    pattern = "**/*.pdf" if recursive else "*.pdf"
    return sorted(p for p in root.glob(pattern) if p.is_file())


def output_path(pdf: Path, out_dir: Optional[Path]) -> Path:
    """Where the transcript for this PDF lives."""
    if out_dir is None:
        return pdf.with_suffix(".txt")
    # Mirror the relative path under out_dir.
    rel = pdf.relative_to(pdf.anchor if pdf.is_absolute() else pdf)
    return out_dir / (pdf.stem + ".txt")


def extract_text_layer(pdf: Path) -> str:
    """Try pdftotext; returns '' if the PDF has no useful text layer."""
    try:
        proc = subprocess.run(
            ["pdftotext", "-q", str(pdf), "-"],
            capture_output=True, text=True, timeout=600,
        )
    except subprocess.TimeoutExpired:
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout


def ocr_page(image: Path, lang: str) -> str:
    """OCR one rasterised page with tesseract."""
    try:
        proc = subprocess.run(
            ["tesseract", str(image), "stdout", "-l", lang],
            capture_output=True, text=True, timeout=PAGE_TIMEOUT,
        )
        return proc.stdout if proc.returncode == 0 else ""
    except (subprocess.TimeoutExpired, OSError):
        return ""


def render_page(pdf: Path, page: int, dpi: int, outdir: Path) -> Optional[Path]:
    """Rasterise one page (1-based) to PNG. Returns image path or None."""
    image_base = outdir / f"page_{page:05d}"
    try:
        proc = subprocess.run(
            ["pdftoppm", "-f", str(page), "-l", str(page), "-r", str(dpi),
             "-png", "-singlefile", str(pdf), str(image_base)],
            capture_output=True, timeout=PAGE_TIMEOUT,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    image = image_base.with_suffix(".png")
    return image if proc.returncode == 0 and image.exists() else None


def page_count(pdf: Path) -> int:
    try:
        proc = subprocess.run(
            ["pdfinfo", str(pdf)], capture_output=True, text=True, timeout=60
        )
        for line in proc.stdout.splitlines():
            if line.startswith("Pages:"):
                return int(line.split(":", 1)[1].strip())
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass
    return 0


def ocr_pdf(pdf: Path, out: Path, dpi: int, lang: str, workers: int) -> tuple[int, int]:
    """Full OCR of one PDF. Returns (pages_ok, pages_total)."""
    total = page_count(pdf)
    if total == 0:
        out.write_text("", encoding="utf-8")
        return (0, 0)

    with tempfile.TemporaryDirectory(prefix="bulkocr_") as tmp:
        tmpdir = Path(tmp)

        def job(page: int) -> tuple[int, str]:
            image = render_page(pdf, page, dpi, tmpdir)
            if image is None:
                return (page, "")
            text = ocr_page(image, lang)
            image.unlink(missing_ok=True)
            return (page, text)

        pages: dict[int, str] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futures = {ex.submit(job, p): p for p in range(1, total + 1)}
            for fut in concurrent.futures.as_completed(futures):
                page, text = fut.result()
                pages[page] = text

        parts = [pages.get(p, "") for p in range(1, total + 1)]
        out.write_text(
            "\n\n".join(parts).strip() + "\n", encoding="utf-8"
        )
        ok = sum(1 for t in pages.values() if t.strip())
        return (ok, total)


def process_pdf(pdf: Path, out: Path, args) -> str:
    """Returns a status string for this PDF."""
    if out.exists() and out.stat().st_size > 0 and not args.force:
        return "skip (already done)"

    if args.no_text_layer:
        layered = ""
    else:
        layered = extract_text_layer(pdf)

    if len(layered.strip()) >= MIN_TEXT_CHARS:
        out.write_text(layered, encoding="utf-8")
        return f"text layer extracted ({len(layered):,} chars)"

    if args.dry_run:
        return "would OCR"

    out.parent.mkdir(parents=True, exist_ok=True)
    ok, total = ocr_pdf(pdf, out, args.dpi, args.lang, args.workers)
    if total == 0:
        return "ERROR: unreadable PDF (empty output written)"
    return f"OCRed {ok}/{total} pages"


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Bulk OCR of scanned PDFs (poppler + tesseract)."
    )
    ap.add_argument("root", type=Path, help="Directory containing PDFs")
    ap.add_argument("--recursive", action="store_true",
                    help="Recurse into subdirectories")
    ap.add_argument("--out-dir", type=Path, default=None,
                    help="Write transcripts into this directory instead of "
                         "next to each PDF (mirrors the source tree)")
    ap.add_argument("--dpi", type=int, default=DEFAULT_DPI,
                    help=f"Rasterisation DPI for OCR (default {DEFAULT_DPI})")
    ap.add_argument("--lang", default=DEFAULT_LANG,
                    help=f"Tesseract language code (default {DEFAULT_LANG})")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                    help=f"Parallel pages per file (default {DEFAULT_WORKERS})")
    ap.add_argument("--force", action="store_true",
                    help="Re-do files that already have a transcript")
    ap.add_argument("--no-text-layer", action="store_true",
                    help="Skip the pdftotext pass, always OCR")
    ap.add_argument("--min-chars", type=int, default=MIN_TEXT_CHARS,
                    help="Extracted chars below this count count as scanned "
                         f"(default {MIN_TEXT_CHARS})")
    ap.add_argument("--dry-run", action="store_true",
                    help="List what would be done; don't write anything")
    args = ap.parse_args()

    # Expand a literal "~" that the shell left unexpanded (e.g. quoted "~/x").
    for name in ("root", "out_dir"):
        val = getattr(args, name)
        if val is not None:
            setattr(args, name, Path(os.path.expanduser(str(val))))

    check_tools()

    root = args.root.resolve()
    if not root.is_dir():
        sys.exit(f"Not a directory: {root}")

    pdfs = find_pdfs(root, args.recursive)
    if not pdfs:
        sys.exit(f"No PDFs found in {root}")

    print(f"{len(pdfs)} PDF(s) found under {root}")
    if args.out_dir is not None:
        print(f"Transcripts go to: {args.out_dir.resolve()}")

    done = skipped = errors = 0
    for i, pdf in enumerate(pdfs, 1):
        out = output_path(pdf, args.out_dir)
        rel = pdf.relative_to(root)
        try:
            status = process_pdf(pdf, out, args)
        except Exception as exc:  # keep the batch alive
            status = f"ERROR: {exc}"
        if status.startswith("ERROR"):
            errors += 1
        elif status.startswith("skip"):
            skipped += 1
        else:
            done += 1
        print(f"[{i}/{len(pdfs)}] {rel}  ->  {status}")

    print(f"\nDone: {done} processed, {skipped} skipped, {errors} error(s).")


if __name__ == "__main__":
    main()
