"""Step 2: turn a PDF into a list of page texts.

Page numbers are the PDF's physical page numbers, starting at 1 (the number your PDF viewer shows
in its page box). They can differ from the number printed on the page itself (cover, roman numerals).
"""
import json
from pathlib import Path

from pypdf import PdfReader

from fin_extract.config import CACHE_DIR


def parse_pages(pdf_path: Path, sha256: str) -> list[str]:
    """Return the text of every page. Index 0 = page 1. Cached on disk by file hash."""
    cache_file = CACHE_DIR / "pages" / f"{sha256}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text())

    reader = PdfReader(pdf_path)
    pages = [(page.extract_text() or "") for page in reader.pages]

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(pages))
    return pages


def looks_scanned(pages: list[str]) -> bool:
    """A PDF with (almost) no extractable text is probably scanned images -> needs OCR, which we skip."""
    chars = sum(len(p.strip()) for p in pages)
    return chars < 100 * len(pages) * 0.2   # less than ~20 chars/page on average
