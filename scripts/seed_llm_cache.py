"""Save the model replies for the 5 documents into the LLM cache.

HONESTY NOTE: these replies were NOT produced by a live API call. They were written by Claude (in a Claude Code
session) after reading the exact pages the pipeline sends. For each figure, the author chose the page, a text
marker that identifies the line, and typed the value by hand. The script only copies the quote verbatim from the
page text (to avoid typos). Validation and evaluation then treat these replies like any other model output.
Run: python scripts/seed_llm_cache.py
"""
import json

from fin_extract.db import connect
from fin_extract.extract import build_prompt, pages_to_send
from fin_extract.llm import CachedLLM, LLMResult
from fin_extract.select_pages import select_pages

MODEL_NAME = "claude-code-session"

# (filename-prefix): company, year, currency, scale, and per field: (page, line marker, value) or None
ANSWERS = {
    "BASF": dict(company="BASF SE", year=2025, currency="EUR", scale="millions",
        revenue=(302, "Sales revenue [7] 59,657", 59657),
        net_income=(302, "Income after taxes 1,726", 1726),
        total_assets=(304, "Total assets 76,174", 76174),
        total_liabilities=None,                      # BASF prints only "Total equity and liabilities"
        total_equity=(305, "Equity 34,338", 34338)),
    "Beiersdorf": dict(company="Beiersdorf AG", year=2025, currency="EUR", scale="millions",
        revenue=(233, "Sales 01  9,850  9,852", 9852),            # columns are 2024 | 2025 -> take the SECOND number
        net_income=(233, "Profit after tax 928  955", 955),
        total_assets=(235, "13,011  12,758", 12758),             # the report prints this total without a label
        total_liabilities=None,
        total_equity=(235, "Equity  8,495  8,618", 8618)),
    "Siemens": dict(company="Siemens AG", year=2025, currency="EUR", scale="millions",
        revenue=(43, "Revenue 2, 30 78,914", 78914),
        net_income=(43, "Net income  10,387", 10387),
        total_assets=(44, "Total assets  166,202", 166202),
        total_liabilities=(44, "Total liabilities  97,830", 97830),
        total_equity=(44, "Total equity  68,371", 68371)),
    "annual-report-adidas": dict(company="adidas AG", year=2025, currency="EUR", scale="millions",
        revenue=(311, "Net sales 36  24,811", 24811),
        net_income=(311, "Net income  1,385", 1385),             # NOT "attributable to shareholders" (1,340)
        total_assets=(309, "Total assets  20,262", 20262),
        total_liabilities=None,                                  # only current / non-current subtotals are printed
        total_equity=(310, "Total equity  6,125", 6125)),
    "sap": dict(company="SAP SE", year=2025, currency="EUR", scale="millions",
        revenue=(211, "Total revenue (A.1), (C.2) 36,800", 36800),
        net_income=(211, "Profit after tax1  7,326", 7326),
        total_assets=(213, "Total assets  70,362", 70362),
        total_liabilities=(213, "Total liabilities  25,288", 25288),
        total_equity=(213, "Total equity (E.2) 45,073", 45073)),
}

FIELDS = ["revenue", "net_income", "total_assets", "total_liabilities", "total_equity"]


def find_quote(pages: list[str], page: int, marker: str) -> str:
    """Locate the line holding the marker (ignoring spacing differences) and return it VERBATIM."""
    squash = lambda t: " ".join(t.split())
    lines = [l.strip() for l in pages[page - 1].splitlines() if squash(marker) in squash(l)]
    assert lines, f"marker {marker!r} not found on page {page}"
    return lines[0]


def main() -> None:
    llm = CachedLLM(MODEL_NAME)
    with connect() as conn:
        docs = conn.execute("SELECT filename, sha256 FROM documents ORDER BY id").fetchall()
    for filename, sha in docs:
        key = next(k for k in ANSWERS if filename.startswith(k))
        a = ANSWERS[key]
        pages = json.load(open(f"data/cache/pages/{sha}.json"))
        numbers = pages_to_send(select_pages(pages), len(pages))
        reply = {"company_name": a["company"], "fiscal_year": a["year"], "currency": a["currency"], "unit_scale": a["scale"]}
        for f in FIELDS:
            if a[f] is None:
                reply[f] = {"value": None, "page": None, "quote": None}
            else:
                page, marker, value = a[f]
                reply[f] = {"value": value, "page": page, "quote": find_quote(pages, page, marker)}
        system, user = build_prompt(pages, numbers)
        llm.save(system, user, LLMResult(text=json.dumps(reply, ensure_ascii=False)))
        print(f"saved reply for {filename} (pages sent: {numbers})")


if __name__ == "__main__":
    main()
