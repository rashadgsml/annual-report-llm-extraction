# Annual-report figure extraction, with verification

A small pipeline that pulls a handful of key figures (revenue, net income, total assets, total liabilities,
total equity, plus company / fiscal year / currency / unit) out of annual-report PDFs with an LLM, and is designed
so that **no number is trusted just because the model said it**: every figure must come with a page and an exact
quote, and our own code checks it.

The scope is deliberately small: 5 consolidated IFRS annual reports of large German listed companies
(BASF, Beiersdorf, Siemens, adidas, SAP), 9 fields each. The point is the *method*, not coverage.

## Status

All 8 steps are built: ingest, parse, page selection, LLM extraction, validation, PostgreSQL storage with a review
list, evaluation, and tests.

| Result | Value |
|---|---|
| Evaluation on 5 reports x 5 numeric fields (hand-labelled) | **25 / 25 correct**, 0 wrong, 0 false alarms |
| Wrong values caught by validation / slipped through | 0 / 0 (see caveat: there were no real errors to catch) |
| Cost | $0 (no paid API call was made; see "How the LLM step was run") |
| Tests | 36 pytest tests, mocked LLM, ~0.2 s |

**Read the 25/25 with care.** The model replies were written by Claude in a coding session after reading the same
pages (not by an independent API run), and the page-selection rules were tuned on these same 5 PDFs. The number shows
the pipeline works end to end on this set. It is not a benchmark of an LLM.

## Design

```
PDF -> ingest (hash) -> parse (text per page) -> select pages -> LLM -> validate -> PostgreSQL -> evaluate
```

- **Validate:** each number is checked by our own code, not trusted. Checks: the quote exists on the stated page;
  the number appears in the quote; it sits in the current-year column (not the prior year); unit and currency do not
  contradict the page; assets = liabilities + equity within 0.1%; plausibility (0, negative revenue, equity above
  assets, ...). A failed check marks the figure `failed_check` with a reason. If a check cannot be done (for example
  the report prints no total liabilities), that is written in the reason as "not checked", never counted as a pass.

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
.venv/bin/python scripts/run_pipeline.py   # extract + validate + store; prints the review list
.venv/bin/python -m fin_extract.evaluate   # accuracy vs data/ground_truth.csv
.venv/bin/pytest                           # tests (needs the database running)
```

A document that already has a succeeded run is skipped (`--force` re-runs it). A failed run (unreadable reply,
scanned PDF, cache miss) is stored with its error message instead of crashing the batch.

## Tests

- `tests/test_validate.py` (30): every check with a good and a bad case, number formats (`1.234,5`, `(48,515)`),
  reversed columns, "cannot tell" cases.
- `tests/test_pipeline.py` (6): whole pipeline with a fake LLM and made-up pages: happy path, second run makes no LLM
  call, wrong column flagged, unreadable reply stored as failed, cache miss, database constraint.
- Each test runs in a database transaction that is rolled back.
- I broke the code on purpose to check the tests fail. One regression test did not fail at first, so I rewrote it.
  These tests prove my code handles good and bad replies; they say nothing about a real model's accuracy.

## Limitations

- **Wrong page is the main gap.** Validation proves a number is in the quote and on the page, not that it is the right
  page. Example: SAP's parent-company net income (7,090) passes every check; the group figure is 7,326. The selector
  and the prompt are the only protection.
- The balance identity needs all three numbers: only Siemens and SAP print total liabilities, so for the other 3
  reports it is skipped (and says so). It is also blind if all three numbers come from the wrong year.
- 25/25 is not independent (see Status).
- Page-selection rules were tuned on these 5 reports and may not generalise.
- English-language IFRS group statements only; no HGB / "TEUR" / `1.234,5` number formats yet.
- Banks and insurers are out of scope (no normal "revenue" line).
- No OCR for scanned PDFs.
- Values are stored as printed, in the report's own scale; no currency conversion.

## Built with AI assistance

Built with AI assistance (Claude Code), which wrote the code. I review each step and work through each milestone
until I can explain how it works and why it was designed that way.
