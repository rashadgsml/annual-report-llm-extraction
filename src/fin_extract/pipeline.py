"""Glue: run ONE document through every step and store the outcome."""
import psycopg

from fin_extract.config import RAW_DIR
from fin_extract.extract import ExtractionError, extract, pages_to_send
from fin_extract.llm import CacheMiss, LLMClient
from fin_extract.parse import looks_scanned, parse_pages
from fin_extract.select_pages import select_pages
from fin_extract.store import already_succeeded, save_failure, save_success
from fin_extract.validate import validate_extraction


def process_document(
    conn: psycopg.Connection, document_id: int, filename: str, sha256: str, llm: LLMClient, force: bool = False,
) -> str:
    """Returns 'skipped', 'succeeded' or 'failed'. One transaction: all rows are written, or none."""
    if not force and already_succeeded(conn, document_id, llm.name):
        return "skipped"

    with conn.transaction():
        pages = parse_pages(RAW_DIR / filename, sha256)
        if looks_scanned(pages):
            save_failure(conn, document_id, llm.name, "PDF has no text layer (scanned?). OCR is not supported.")
            return "failed"

        numbers = pages_to_send(select_pages(pages), len(pages))
        try:
            ex, llm_result = extract(llm, pages, numbers)
        except ExtractionError as error:                       # reply unreadable: keep it for audit
            save_failure(conn, document_id, llm.name, str(error)[:500], getattr(error, "result", None), numbers)
            return "failed"
        except CacheMiss as error:                             # no saved reply and no paid call allowed
            save_failure(conn, document_id, llm.name, str(error))
            return "failed"

        results = validate_extraction(ex, pages)
        save_success(conn, document_id, llm.name, ex, results, llm_result, numbers)
        return "succeeded"
