"""Step 6: write results to PostgreSQL. Only SQL in here, no business logic."""
from collections import Counter

import psycopg
from psycopg.types.json import Jsonb

from fin_extract.llm import LLMResult
from fin_extract.schema import FIELD_NAMES, Extraction
from fin_extract.validate import FieldResult


def already_succeeded(conn: psycopg.Connection, document_id: int, model: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM extraction_runs WHERE document_id = %s AND model = %s AND status = 'succeeded' LIMIT 1",
        (document_id, model),
    ).fetchone()
    return row is not None


def _save_raw(conn: psycopg.Connection, run_id: int, model: str, reply_text: str | None, pages_sent: list[int] | None) -> None:
    raw = {"model": model, "pages_sent": pages_sent, "reply_text": reply_text}
    conn.execute("INSERT INTO raw_llm_outputs (run_id, raw) VALUES (%s, %s)", (run_id, Jsonb(raw)))


def save_success(
    conn: psycopg.Connection, document_id: int, model: str, ex: Extraction,
    results: dict[str, FieldResult], llm_result: LLMResult, pages_sent: list[int],
) -> int:
    counts = Counter(r.status for r in results.values())
    run_id = conn.execute(
        """INSERT INTO extraction_runs
             (document_id, status, model, finished_at, n_verified, n_failed, n_missing,
              input_tokens, output_tokens, cost_usd)
           VALUES (%s, 'succeeded', %s, now(), %s, %s, %s, %s, %s, %s) RETURNING id""",
        (document_id, model, counts["verified"], counts["failed_check"], counts["missing"],
         llm_result.input_tokens, llm_result.output_tokens, llm_result.cost_usd),
    ).fetchone()[0]

    for name in FIELD_NAMES:
        fig, res = getattr(ex, name), results[name]
        conn.execute(
            """INSERT INTO extracted_values
                 (run_id, field_name, value, unit_scale, currency, page, quote, status, reason)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (run_id, name, fig.value, ex.unit_scale, ex.currency, fig.page, fig.quote, res.status, res.reason),
        )
    _save_raw(conn, run_id, model, llm_result.text, pages_sent)
    return run_id


def save_failure(
    conn: psycopg.Connection, document_id: int, model: str, error: str,
    llm_result: LLMResult | None = None, pages_sent: list[int] | None = None,
) -> int:
    run_id = conn.execute(
        """INSERT INTO extraction_runs (document_id, status, model, finished_at, error_message)
           VALUES (%s, 'failed', %s, now(), %s) RETURNING id""",
        (document_id, model, error),
    ).fetchone()[0]
    if llm_result is not None:
        _save_raw(conn, run_id, model, llm_result.text, pages_sent)
    return run_id
