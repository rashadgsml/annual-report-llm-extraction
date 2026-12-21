"""Step 4: ask the LLM for the figures and turn its reply into a validated Extraction object."""
import json
import re

from pydantic import ValidationError

from fin_extract.llm import LLMClient, LLMResult
from fin_extract.schema import Extraction

SYSTEM_PROMPT = """You extract figures from the text of annual-report pages. Reply with ONE JSON object and nothing else.

Rules:
1. Use ONLY the consolidated (group) financial statements. Ignore parent-company-only statements (e.g. "SE", "AG" single-entity, HGB), summaries, and multi-year overviews.
2. Use ONLY the current fiscal year column. Never the prior-year / restated column.
3. Copy each number exactly as printed, without thousands separators, in the report's own scale. Do NOT multiply (if the table says "Million EUR" and shows 59,657, return 59657 and unit_scale "millions"). Numbers in brackets or with a minus sign are negative.
4. If a figure is not printed on the pages, return null for value, page and quote. NEVER calculate a figure, never guess, never return 0 unless the page prints 0.
5. "quote" must be the exact line of text copied from the page, character for character. "page" is the page number from the "=== PAGE n ===" marker the quote is on.
6. revenue = the top-line sales/revenue. net_income = profit/income for the year INCLUDING non-controlling interests (the total, before it is split between owners and minorities).
7. total_liabilities only if a line literally called total liabilities is printed; otherwise null. total_equity = total equity including non-controlling interests.
8. fiscal_year = the year the current period ends in, as an integer. currency as an ISO code (EUR, USD). unit_scale is one of: units, thousands, millions, billions.

JSON shape:
{"company_name": str|null, "fiscal_year": int|null, "currency": str|null, "unit_scale": str|null,
 "revenue": {"value": number|null, "page": int|null, "quote": str|null},
 "net_income": {...}, "total_assets": {...}, "total_liabilities": {...}, "total_equity": {...}}"""


class ExtractionError(Exception):
    """The LLM's reply could not be turned into an Extraction (not JSON, wrong shape, ...)."""


def pages_to_send(selected: dict[str, list[tuple[int, int]]], n_pages: int) -> list[int]:
    """Merge the top pages of both statements into one sorted list without duplicates.

    A balance sheet is often split over two pages (assets first, equity and liabilities on the
    next page), so for every balance-sheet candidate we also send the page after it.
    """
    numbers = {page for results in selected.values() for page, _score in results}
    for page, _score in selected["balance_sheet"]:
        if page + 1 <= n_pages:
            numbers.add(page + 1)
    return sorted(numbers)


def build_prompt(pages: list[str], page_numbers: list[int]) -> tuple[str, str]:
    parts = [f"=== PAGE {n} ===\n{pages[n - 1]}" for n in page_numbers]   # page n is pages[n-1]
    return SYSTEM_PROMPT, "\n\n".join(parts)


def parse_reply(text: str) -> Extraction:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)      # models sometimes wrap JSON in ``` fences
    try:
        return Extraction.model_validate_json(text)
    except ValidationError as e:
        raise ExtractionError(f"Reply does not match the schema: {e}") from e


def extract(llm: LLMClient, pages: list[str], page_numbers: list[int]) -> tuple[Extraction, LLMResult]:
    system, user = build_prompt(pages, page_numbers)
    result = llm.complete(system, user)
    try:
        return parse_reply(result.text), result
    except ExtractionError as error:
        error.result = result          # keep the raw reply so the caller can still store it for audit
        raise
