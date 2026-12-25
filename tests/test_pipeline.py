"""Pipeline tests. The LLM is a MOCK (FakeLLM): a stand-in that returns a canned reply and costs nothing.
The 'PDF' is three made-up pages, and parsing is replaced so no real PDF is needed."""
import json

import psycopg
import pytest

from fin_extract import pipeline
from fin_extract.llm import CachedLLM, FakeLLM
from fin_extract.pipeline import process_document

FILLER = "\n".join(f"Other item {i} {1000 + i} {900 + i}" for i in range(12))      # numbers, so the page looks like a statement

PAGES = [
    f"Consolidated Income Statement\n€ million Note 2025 2024\nRevenue 5 1,000 900\n"
    f"Profit before tax 150 130\nNet income 120 100\nEarnings per share 1.20 1.00\n{FILLER}",
    f"Consolidated Balance Sheet\n€ million Note 2025 2024\nCurrent assets 2,000 1,900\nNon-current assets 3,000 2,900\n"
    f"Total assets 5,000 4,800\nTotal liabilities 3,000 2,900\nTotal equity 2,000 1,900\n{FILLER}",
    "Notes to the accounts. Nothing numeric here.",
]


def good_reply() -> dict:
    return {
        "company_name": "Test AG", "fiscal_year": 2025, "currency": "EUR", "unit_scale": "millions",
        "revenue": {"value": 1000, "page": 1, "quote": "Revenue 5 1,000 900"},
        "net_income": {"value": 120, "page": 1, "quote": "Net income 120 100"},
        "total_assets": {"value": 5000, "page": 2, "quote": "Total assets 5,000 4,800"},
        "total_liabilities": {"value": None, "page": None, "quote": None},          # not found -> null
        "total_equity": {"value": 2000, "page": 2, "quote": "Total equity 2,000 1,900"},
    }


@pytest.fixture(autouse=True)
def fake_pdf_parsing(monkeypatch):
    monkeypatch.setattr(pipeline, "parse_pages", lambda path, sha: PAGES)


def run(conn, document_id, llm, **kwargs):
    return process_document(conn, document_id, "fake.pdf", "unused", llm, **kwargs)


def statuses(conn, document_id):
    rows = conn.execute(
        "SELECT v.field_name, v.status, v.value FROM extracted_values v JOIN extraction_runs r ON r.id = v.run_id "
        "WHERE r.document_id = %s", (document_id,)).fetchall()
    return {field: (status, value) for field, status, value in rows}


def test_happy_path_stores_run_values_and_raw_reply(conn, document_id):
    llm = FakeLLM(json.dumps(good_reply()))
    assert run(conn, document_id, llm) == "succeeded"
    assert llm.calls == 1

    got = statuses(conn, document_id)
    assert got["revenue"][0] == "verified" and got["revenue"][1] == 1000
    assert got["total_liabilities"] == ("missing", None)                  # null in the DB, not 0

    run_row = conn.execute("SELECT status, n_verified, n_failed, n_missing FROM extraction_runs WHERE document_id=%s", (document_id,)).fetchone()
    assert run_row == ("succeeded", 4, 0, 1)
    raw = conn.execute("SELECT raw FROM raw_llm_outputs").fetchall()[-1][0]
    assert raw["model"] == "fake" and raw["reply_text"] == json.dumps(good_reply())


def test_running_twice_does_not_call_the_llm_again(conn, document_id):
    llm = FakeLLM(json.dumps(good_reply()))
    assert run(conn, document_id, llm) == "succeeded"
    assert run(conn, document_id, llm) == "skipped"                       # idempotent
    assert llm.calls == 1
    assert run(conn, document_id, llm, force=True) == "succeeded"         # unless forced
    assert llm.calls == 2


def test_wrong_column_is_flagged_not_silently_stored(conn, document_id):
    reply = good_reply()
    reply["revenue"]["value"] = 900                                       # prior-year number, present in the quote
    assert run(conn, document_id, FakeLLM(json.dumps(reply))) == "succeeded"
    assert statuses(conn, document_id)["revenue"][0] == "failed_check"
    assert conn.execute("SELECT count(*) FROM review_list WHERE field_name='revenue'").fetchone()[0] >= 1


def test_unreadable_reply_becomes_a_failed_run_with_the_raw_text_kept(conn, document_id):
    assert run(conn, document_id, FakeLLM("Sorry, I cannot do that.")) == "failed"
    status, error = conn.execute("SELECT status, error_message FROM extraction_runs WHERE document_id=%s", (document_id,)).fetchone()
    assert status == "failed" and "schema" in error
    assert statuses(conn, document_id) == {}                              # no figures stored
    assert conn.execute("SELECT raw->>'reply_text' FROM raw_llm_outputs").fetchall()[-1][0] == "Sorry, I cannot do that."


def test_cache_miss_is_a_failed_run_and_never_calls_anything(conn, document_id):
    assert run(conn, document_id, CachedLLM("model-that-was-never-cached")) == "failed"
    error = conn.execute("SELECT error_message FROM extraction_runs WHERE document_id=%s", (document_id,)).fetchone()[0]
    assert "No saved reply" in error


def test_database_refuses_a_zero_marked_as_missing(conn, document_id):
    run_id = conn.execute("INSERT INTO extraction_runs (document_id, status, model) VALUES (%s,'succeeded','x') RETURNING id", (document_id,)).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():
            conn.execute("INSERT INTO extracted_values (run_id, field_name, value, status) VALUES (%s,'revenue',0,'missing')", (run_id,))
