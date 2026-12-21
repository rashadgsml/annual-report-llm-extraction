"""Process every ingested document, then print the review list. Usage: python scripts/run_pipeline.py [--force]"""
import sys

from fin_extract.db import connect
from fin_extract.llm import CachedLLM
from fin_extract.pipeline import process_document

MODEL_NAME = "claude-code-session"      # replies seeded by scripts/seed_llm_cache.py (no paid API call)

force = "--force" in sys.argv
llm = CachedLLM(MODEL_NAME)
with connect() as conn:
    for doc_id, filename, sha in conn.execute("SELECT id, filename, sha256 FROM documents ORDER BY id").fetchall():
        print(f"{process_document(conn, doc_id, filename, sha, llm, force):10} {filename}")

    print("\nREVIEW LIST (everything that is not verified):")
    for row in conn.execute("SELECT filename, field_name, status, reason FROM review_list ORDER BY filename, field_name"):
        print("  ", row)
