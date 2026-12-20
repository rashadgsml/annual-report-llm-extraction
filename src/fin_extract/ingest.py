"""Step 1: register every PDF in data/raw/ in the database, once."""
import hashlib
from pathlib import Path

from pypdf import PdfReader

from fin_extract.config import RAW_DIR
from fin_extract.db import connect


def sha256_of_file(path: Path) -> str:
    """Hash the file's bytes in 1 MB chunks (PDFs can be 50 MB; don't load all at once)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def ingest_all() -> None:
    with connect() as conn:
        for path in sorted(RAW_DIR.glob("*.pdf")):
            digest = sha256_of_file(path)
            page_count = len(PdfReader(path).pages)
            cur = conn.execute(
                """INSERT INTO documents (filename, sha256, page_count)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (sha256) DO NOTHING""",
                (path.name, digest, page_count),
            )
            # rowcount is 1 if inserted, 0 if the hash already existed
            print(f"{'NEW ' if cur.rowcount else 'SKIP'} {path.name} ({page_count} pages)")


if __name__ == "__main__":
    ingest_all()
