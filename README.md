# Annual-report figure extraction, with verification

A small pipeline that pulls a handful of key figures (revenue, net income, total assets, total liabilities,
total equity, plus company / fiscal year / currency / unit) out of annual-report PDFs with an LLM, and is designed
so that **no number is trusted just because the model said it**: every figure must come with a page and an exact
quote, and our own code checks it.

The scope is deliberately small: 5 consolidated IFRS annual reports of large German listed companies
(BASF, Beiersdorf, Siemens, adidas, SAP), 9 fields each. The point is the *method*, not coverage.

## Status (read this first)

| Step | State |
|---|---|
| 1. Ingest PDFs, SHA-256 hash, idempotent | done |
| 2. Per-page text extraction (pypdf), cached by hash | done |
| 3. Keyword page selection (~6 pages out of 300-450) | done |
| 4. LLM extraction into a Pydantic schema (value + page + quote) | done (see "How the LLM step was run") |
| 5. Validation (grounding, number-in-quote, balance-sheet identity, plausibility) | **not built yet** |
| 6. Store results in PostgreSQL with a review list | schema done, writing results **not built yet** |
| 7. Accuracy evaluation against hand-labelled values | **not built yet** |
| 8. pytest suite with a mocked LLM | **not built yet** |

There are no accuracy results yet, so none are claimed here.

## Design

```
PDF -> ingest (hash) -> parse (text per page) -> select pages -> LLM -> validate -> PostgreSQL -> evaluate
```

- **Ingest:** each PDF is fingerprinted with SHA-256. `documents.sha256` is `UNIQUE` and the insert uses
  `ON CONFLICT DO NOTHING`, so re-running never duplicates a file. A renamed file is skipped; an edited file is new.
- **Parse:** `pypdf`, one string per page, page numbers = physical PDF page (starting at 1). About 3x faster than
  `pdfplumber` on these files with cleaner text; `pdfplumber` would be the choice if we needed table geometry.
  Scanned PDFs have no text layer and are detected (`looks_scanned`), not OCR'd.
- **Select pages:** plain keyword scoring (statement line items + a title bonus in the page header, and a penalty for
  decoy words in it). Sends ~6 pages (~2k-3k tokens) instead of a whole report (~350k tokens for BASF).
  The page after each balance-sheet candidate is also sent, because balance sheets are often split in two.
- **Extract:** the LLM sits behind a tiny interface (`complete(system, user) -> LLMResult`). The reply must parse into
  a Pydantic model; each figure is `{value, page, quote}` and is `null` when not printed (never 0, never computed).
- **Database:** `documents`, `extraction_runs` (status, counts, tokens, cost, error), `extracted_values`
  (value, unit, page, quote, status `verified | failed_check | missing`, reason), `raw_llm_outputs` (JSONB for replay),
  and a `review_list` view for everything that is not verified. A `CHECK` constraint makes "missing means NULL"
  true at the database level.

## What real annual reports taught me (found while building, not assumed)

- Every report contains **decoy pages** that look like the statement you want: parent-company statements
  (BASF SE, Siemens AG, adidas AG, SAP SE) with different numbers, management-report summaries, multi-year overviews.
- **Column order differs:** most reports print current year first; Beiersdorf prints `2024 | 2025`.
- **Prior-year columns can be restated** (BASF).
- **Balance sheets are split over two pages** (BASF, adidas) - my first page selector missed this and I fixed it.
- **Labels vary or are missing:** some reports print no "Total liabilities" line; Beiersdorf prints its balance
  sheet total with no label at all.
- "Net income" is ambiguous (before or after minority interests); the prompt fixes one definition.
- Subtotals rounded to millions do not always add up (Siemens: 97,830 + 68,371 = 166,201 vs 166,202 printed),
  so any balance-sheet check needs a tolerance.

## How the LLM step was run (important)

To avoid paying for API calls, the replies for these 5 documents were **not produced by a live API call**. They were
written by Claude inside a Claude Code session after reading the same pages the pipeline sends, and saved to the
cache by `scripts/seed_llm_cache.py` (the script is the audit trail: it shows the page, line and value chosen for
every figure; only the verbatim quote text is copied by code). The pipeline then reads them through the same interface
a real model client would use. A cache miss raises an error and never calls anything.

Consequence: the extraction replies are not an independent model benchmark. Validation and evaluation are still
meaningful, because they check any reply against the PDF text and against values I label by hand.

## Run it

```bash
docker compose up -d                       # PostgreSQL on localhost:5433
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp .env.example .env
.venv/bin/python scripts/init_db.py        # create tables
# put the 5 PDFs into data/raw/ (not in the repo), then:
.venv/bin/python -m fin_extract.ingest     # hash + register; run twice to see SKIP
.venv/bin/python scripts/seed_llm_cache.py # needs exactly those 5 PDFs
```

## Limitations

- Page-selection rules were tuned on these 5 reports and may not generalise.
- English-language IFRS group statements only; no HGB / "TEUR" / `1.234,5` number formats yet.
- Banks and insurers are out of scope (no normal "revenue" line).
- No OCR for scanned PDFs.
- Values are stored as printed, in the report's own scale; no currency conversion.

## Built with AI assistance

Built with AI assistance (Claude Code), which wrote the code. I review each step and work through each milestone
until I can explain how it works and why it was designed that way.
